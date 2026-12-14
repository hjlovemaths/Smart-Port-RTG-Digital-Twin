"""Solve one isolated grab cycle with the installed Isaac Sim runtime.

Run with Isaac Sim's bundled Python. The worker uses an anonymous USD stage and
writes a JSON trajectory for the Sim2Real viewer. It opens no network endpoint.
"""

import argparse
import json
import math
import os
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path


STEP = 1 / 120
SAMPLE_RATE = 30
GRAVITY = 9.81
SPREADER_MASS_KG = 5800
ALIGNMENT_TOLERANCE_M = 0.055
AIR_DRAG_FACTOR = 0.5 * 1.225 * 1.2
DEFAULTS = {
    "massKg": (24000, 2500, 36000),
    "ropeLengthM": (10.5, 6, 10.8),
    "ropeDamping": (0.23, 0.05, 0.8),
    "windSpeedMps": (10, 0, 25),
    "windDirectionDeg": (90, 0, 359),
    "gantrySpeedMps": (2.3, 0.2, 3),
    "trolleySpeedMps": (2, 0.2, 3),
    "hoistSpeedMps": (1, 0.2, 1),
}
PHASES = {
    "pickLower": "下降对位", "grip": "锁箱", "pickRaise": "起吊提箱",
    "transfer": "带箱行走", "settle": "停车观摆", "dropLower": "对位落箱",
    "release": "解锁放箱", "clear": "空吊具回升", "complete": "循环完成",
}


def read_parameters(payload):
    parameters = {}
    for key, (default, minimum, maximum) in DEFAULTS.items():
        value = payload.get(key, default)
        if type(value) not in (int, float) or not minimum <= value <= maximum:
            raise ValueError(f"{key} must be between {minimum} and {maximum}")
        parameters[key] = float(value)
    return parameters


def range_limit(value, low, high):
    return max(low, min(high, value))


def wind_components(parameters):
    angle = math.radians(parameters["windDirectionDeg"])
    speed = parameters["windSpeedMps"]
    return speed * math.cos(angle), speed * math.sin(angle)


def wind_force(size, wind, velocity=(0, 0)):
    areas = (size[1] * size[2], size[0] * size[2])
    relative = (speed - body_speed for speed, body_speed in zip(wind, velocity))
    return tuple(AIR_DRAG_FACTOR * area * speed * abs(speed) for area, speed in zip(areas, relative))


@dataclass(frozen=True)
class Geometry:
    pickup: tuple = (-6.0, -4.0, 5.182)
    dropoff: tuple = (6.0, 4.0, 1.2)
    anchor_height: float = 20.5516
    container: tuple = (6.058, 2.438, 2.591)
    spreader: tuple = (6.15, 2.55, 1.8122)
    fixed_gantry: bool = False

    @classmethod
    def read(cls, payload, parameters):
        default = cls()

        def vector(key, axes, fallback):
            values = payload.get(key, dict(zip(axes, fallback)))
            return tuple(values[axis] for axis in axes)

        pickup = vector("pickup", ("x", "y", "z"), default.pickup)
        fixed_gantry = payload.get("fixedGantry", default.fixed_gantry)
        if type(fixed_gantry) is not bool:
            raise ValueError("fixedGantry must be a boolean")
        dropoff_default = (pickup[0], *default.dropoff[1:]) if fixed_gantry else default.dropoff
        geometry = cls(
            pickup=pickup,
            dropoff=vector("dropoff", ("x", "y", "z"), dropoff_default),
            anchor_height=payload.get("anchorHeight", default.anchor_height),
            container=vector("container", ("length", "width", "height"), default.container),
            spreader=vector("spreader", ("length", "width", "height"), default.spreader),
            fixed_gantry=fixed_gantry,
        )
        values = (*geometry.pickup, *geometry.dropoff, geometry.anchor_height, *geometry.container, *geometry.spreader)
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
            raise ValueError("geometry requires finite numbers in metres")
        if min(*geometry.container, *geometry.spreader) <= 0:
            raise ValueError("container and spreader dimensions must be positive")
        geometry.validate_fixed_gantry(parameters)
        clearance = geometry.anchor_height - max(geometry.pickup[2], geometry.dropoff[2])
        if clearance <= geometry.container[2] + geometry.spreader[2] + parameters["ropeLengthM"] + 0.05:
            raise ValueError("travel rope length leaves insufficient clearance over the pickup or dropoff")
        return geometry

    def validate_fixed_gantry(self, parameters):
        if not self.fixed_gantry:
            return
        if abs(self.pickup[0] - self.dropoff[0]) > 1e-6:
            raise ValueError("固定大车模式要求抓箱与落箱位于同一贝位（相同的 X 坐标）")

        wind = wind_components(parameters)
        empty_force = wind_force(self.spreader, wind)[0]
        loaded_force = empty_force + wind_force(self.container, wind)[0]
        stops = (
            ("抓箱", self.pickup, empty_force, SPREADER_MASS_KG),
            ("落箱", self.dropoff, loaded_force, SPREADER_MASS_KG + parameters["massKg"]),
        )
        for name, stop, force, mass in stops:
            vertical_gap = self.anchor_height - stop[2] - self.container[2] - self.spreader[2]
            drift = abs(vertical_gap * force / (mass * GRAVITY))
            if drift >= ALIGNMENT_TOLERANCE_M:
                raise ValueError(
                    f"固定大车模式下，沿大车方向的风使{name}位稳态偏移约 {drift * 100:.1f} 厘米，"
                    f"超过 {ALIGNMENT_TOLERANCE_M * 100:.1f} 厘米的对位容差。"
                    "请降低风速，或将风向调整到小车行走方向（90° 或 270°）。"
                )


@dataclass
class Axis:
    position: float
    speed: float
    acceleration: float
    velocity: float = 0.0

    def accelerate(self, acceleration):
        previous = self.velocity
        change = range_limit(acceleration, -self.acceleration, self.acceleration) * STEP
        self.velocity = range_limit(previous + change, -self.speed, self.speed)
        self.position += (previous + self.velocity) * STEP / 2

    def move(self, target):
        distance = target - self.position
        maximum_delta = self.acceleration * STEP
        if abs(distance) < 0.001 and abs(self.velocity) <= maximum_delta:
            self.position, self.velocity = target, 0.0
            return
        direction = 1 if distance >= 0 else -1
        braking_distance = abs(distance) - direction * self.velocity * STEP / 2
        stopping_speed = math.sqrt(max(0, maximum_delta ** 2 / 4 + 2 * self.acceleration * braking_distance))
        requested = direction * range_limit(stopping_speed - maximum_delta / 2, 0, self.speed)
        self.accelerate((requested - self.velocity) / STEP)

    def arrived(self, target):
        return self.position == target and self.velocity == 0


class PhysxScene:
    def __init__(self, geometry, parameters):
        import omni.physx
        from pxr import Gf, PhysicsSchemaTools, PhysxSchema, Sdf, Usd, UsdGeom, UsdPhysics, UsdUtils

        self.gf = Gf
        self.usd_geom = UsdGeom
        self.usd_physics = UsdPhysics
        self.physx_schema = PhysxSchema
        self.stage = Usd.Stage.CreateInMemory("Sim2Real.usda")
        UsdGeom.SetStageMetersPerUnit(self.stage, 1)
        UsdGeom.SetStageUpAxis(self.stage, UsdGeom.Tokens.z)
        UsdGeom.Xform.Define(self.stage, "/RTG")
        scene = UsdPhysics.Scene.Define(self.stage, "/RTG/Scene")
        scene.CreateGravityDirectionAttr(Gf.Vec3f(0, 0, -1))
        scene.CreateGravityMagnitudeAttr(GRAVITY)
        configuration = PhysxSchema.PhysxSceneAPI.Apply(scene.GetPrim())
        configuration.CreateEnableGPUDynamicsAttr(False)
        configuration.CreateBroadphaseTypeAttr("MBP")
        configuration.CreateSolverTypeAttr("TGS")
        configuration.CreateEnableCCDAttr(True)
        configuration.CreateTimeStepsPerSecondAttr(120)
        self.scene_id = PhysicsSchemaTools.sdfPathToInt(Sdf.Path("/RTG/Scene"))

        x, y, z = geometry.pickup
        length, width, box_height = geometry.container
        spreader_height = geometry.spreader[2]
        anchor = (x, y, geometry.anchor_height)
        spreader = (x, y, anchor[2] - parameters["ropeLengthM"] - spreader_height / 2)
        self.anchor = self.body("Sheave", anchor, mass=80, kinematic=True)
        self.spreader = self.body("Spreader", spreader, mass=SPREADER_MASS_KG, size=geometry.spreader)
        self.container = self.body("Container", (x, y, z + box_height / 2), mass=parameters["massKg"], size=geometry.container)
        for name, target in (("Stack", geometry.pickup), ("Deck", geometry.dropoff)):
            support = (target[0], target[1], target[2] - 0.15)
            self.body(name, support, size=(length + 0.2, width + 0.2, 0.30))

        # A distance-limited D6 joint represents the net suspension of the four
        # CAD ropes. The free translation swings under tension, and locked
        # rotation keeps the spreader level as the reeving moves together.
        rope = UsdPhysics.Joint.Define(self.stage, "/RTG/Rope")
        rope.CreateBody0Rel().SetTargets([self.anchor.GetPath()])
        rope.CreateBody1Rel().SetTargets([self.spreader.GetPath()])
        rope.CreateLocalPos1Attr(Gf.Vec3f(0, 0, spreader_height / 2))
        for direction in (UsdPhysics.Tokens.rotX, UsdPhysics.Tokens.rotY, UsdPhysics.Tokens.rotZ):
            limit = UsdPhysics.LimitAPI.Apply(rope.GetPrim(), direction)
            limit.CreateLowAttr(1)
            limit.CreateHighAttr(-1)
        distance = UsdPhysics.LimitAPI.Apply(rope.GetPrim(), UsdPhysics.Tokens.distance)
        self.rope_length = distance.CreateHighAttr(parameters["ropeLengthM"])
        self.spreader_force = self.force(self.spreader, parameters["ropeDamping"])
        self.container_force = self.force(self.container, parameters["ropeDamping"])

        self.simulation = omni.physx.get_physx_simulation_interface()
        self.native = omni.physx.get_physx_interface()
        self.cache = UsdUtils.StageCache.Get()
        self.stage_id = self.cache.Insert(self.stage).ToLongInt()
        self.simulation.attach_stage(self.stage_id)

    def body(self, name, center, *, size=None, mass=None, kinematic=False):
        gf, usd = self.gf, self.usd_physics
        xform = self.usd_geom.Xform.Define(self.stage, f"/RTG/{name}")
        xform.AddTranslateOp().Set(gf.Vec3d(*center))
        prim = xform.GetPrim()
        if mass is not None:
            rigid = usd.RigidBodyAPI.Apply(prim)
            rigid.CreateKinematicEnabledAttr(kinematic)
            usd.MassAPI.Apply(prim).CreateMassAttr(mass)
            settings = self.physx_schema.PhysxRigidBodyAPI.Apply(prim)
            settings.CreateSolverPositionIterationCountAttr(24)
            settings.CreateSolverVelocityIterationCountAttr(4)
            settings.CreateEnableCCDAttr(not kinematic)
            settings.CreateSleepThresholdAttr(0.0)
        if size is not None:
            cube = self.usd_geom.Cube.Define(self.stage, f"/RTG/{name}/Collider")
            cube.CreateSizeAttr(1)
            cube.AddScaleOp().Set(gf.Vec3d(*size))
            usd.CollisionAPI.Apply(cube.GetPrim())
            self.physx_schema.PhysxCollisionAPI.Apply(cube.GetPrim()).CreateContactOffsetAttr(0.003)
        return prim

    def force(self, body, damping):
        settings = self.physx_schema.PhysxRigidBodyAPI(body)
        settings.CreateLinearDampingAttr(2 * damping)
        settings.CreateAngularDampingAttr(2 * damping)
        force = self.physx_schema.PhysxForceAPI.Apply(body)
        force.CreateModeAttr("force")
        force.CreateWorldFrameEnabledAttr(True)
        return force.CreateForceAttr(self.gf.Vec3f(0))

    def lock(self, spreader, box):
        joint = self.usd_physics.FixedJoint.Define(self.stage, "/RTG/Twistlock")
        joint.CreateBody0Rel().SetTargets([self.spreader.GetPath()])
        joint.CreateBody1Rel().SetTargets([self.container.GetPath()])
        joint.CreateLocalPos0Attr(self.gf.Vec3f(*(cargo - grip for cargo, grip in zip(box, spreader))))
        joint.CreateCollisionEnabledAttr(False)

    def unlock(self):
        self.stage.RemovePrim("/RTG/Twistlock")

    def advance(self, anchor, length, wind_spreader, wind_cargo, time):
        self.anchor.GetAttribute("xformOp:translate").Set(self.gf.Vec3d(*anchor))
        self.rope_length.Set(length)
        self.spreader_force.Set(self.gf.Vec3f(*wind_spreader, 0))
        self.container_force.Set(self.gf.Vec3f(*wind_cargo, 0))
        self.simulation.simulate_scene(self.scene_id, STEP, time)
        self.simulation.fetch_results_scene(self.scene_id)

    def position(self, prim):
        state = self.native.get_rigidbody_transformation(str(prim.GetPath()))
        if not state.get("ret_val"):
            raise RuntimeError(f"PhysX failed to solve the body {prim.GetPath()}")
        return tuple(float(component) for component in state["position"])

    def close(self):
        self.simulation.detach_stage()
        self.cache.Erase(self.stage)


def point(position):
    return dict(zip(("x", "y", "z"), position))


class GrabCycle:
    def __init__(self, physics, geometry, parameters):
        self.physics, self.geometry, self.parameters = physics, geometry, parameters
        self.x = Axis(geometry.pickup[0], parameters["gantrySpeedMps"], 0.65)
        self.y = Axis(geometry.pickup[1], parameters["trolleySpeedMps"], 0.65)
        self.travel_axes = ((1, self.y),) if geometry.fixed_gantry else ((0, self.x), (1, self.y))
        self.winch = Axis(parameters["ropeLengthM"], parameters["hoistSpeedMps"], 0.8)
        self.wind = wind_components(parameters)
        self.spreader = (self.x.position, self.y.position,
                         geometry.anchor_height - self.winch.position - geometry.spreader[2] / 2)
        self.container = (*geometry.pickup[:2], geometry.pickup[2] + geometry.container[2] / 2)
        self.spreader_velocity = (0.0, 0.0, 0.0)
        self.container_velocity = (0.0, 0.0, 0.0)
        self.attached = False
        self.phase = "pickLower"
        self.phase_step = self.tick = 0

    @property
    def anchor(self):
        return (self.x.position, self.y.position, self.geometry.anchor_height)

    @property
    def rope_end(self):
        return (*self.spreader[:2], self.spreader[2] + self.geometry.spreader[2] / 2)

    @property
    def phase_elapsed(self):
        return (self.tick - self.phase_step) * STEP

    def change_phase(self, phase):
        self.phase = phase
        self.phase_step = self.tick

    def align(self, destination):
        spreader_force = wind_force(self.geometry.spreader, self.wind)
        cargo_force = wind_force(self.geometry.container, self.wind) if self.attached else (0, 0)
        mass = SPREADER_MASS_KG + (self.parameters["massKg"] if self.attached else 0)
        payload = self.container if self.attached else self.spreader
        velocity = self.container_velocity if self.attached else self.spreader_velocity
        for i, axis in self.travel_axes:
            force = spreader_force[i] + cargo_force[i]
            offset = self.winch.position * math.sin(math.atan2(force, mass * GRAVITY))
            sway = payload[i] - axis.position - offset
            sway_speed = velocity[i] - axis.velocity
            target = destination[i] - offset
            axis.accelerate(0.65 * (target - axis.position) - 1.7 * axis.velocity + 0.5 * sway + 0.9 * sway_speed)

    def lower(self, destination):
        body = self.container if self.attached else self.spreader
        velocity = self.container_velocity if self.attached else self.spreader_velocity
        distance = math.hypot(body[0] - destination[0], body[1] - destination[1])
        aligned = distance < ALIGNMENT_TOLERANCE_M and math.hypot(*velocity[:2]) < 0.12
        top = destination[2] + self.geometry.container[2] + self.geometry.spreader[2]
        clearance = 0.015 if aligned else 0.17
        length = math.hypot(self.geometry.anchor_height - top - clearance,
                            self.rope_end[0] - self.x.position, self.rope_end[1] - self.y.position)
        self.winch.move(length)
        return aligned and abs(top - self.rope_end[2]) < 0.06 and abs(self.spreader_velocity[2]) < 0.075

    def box_is_on_deck(self):
        x, y, z = self.geometry.dropoff
        return math.hypot(self.container[0] - x, self.container[1] - y) <= 0.065 and (
            abs(self.container[2] - self.geometry.container[2] / 2 - z) <= 0.02
            and math.hypot(*self.container_velocity) < 0.04
        )

    def update(self):
        self.tick += 1
        pickup = self.geometry.pickup
        dropoff = self.geometry.dropoff
        transit = self.parameters["ropeLengthM"]
        phase = self.phase
        if phase in ("pickLower", "grip", "dropLower", "release"):
            target = pickup if phase in ("pickLower", "grip") else dropoff
            self.align(target)
            ready = self.lower(target)
            if phase == "pickLower" and ready:
                self.change_phase("grip")
            elif phase == "dropLower" and ready:
                self.change_phase("release")
            elif phase in ("grip", "release") and not ready:
                self.change_phase("pickLower" if phase == "grip" else "dropLower")
            elif phase == "grip" and self.phase_elapsed >= 0.7:
                self.physics.lock(self.spreader, self.container)
                self.attached = True
                self.change_phase("pickRaise")
            elif phase == "release" and self.phase_elapsed >= 0.7:
                self.physics.unlock()
                self.attached = False
                self.change_phase("clear")
        elif phase in ("pickRaise", "clear"):
            for _, axis in self.travel_axes:
                axis.accelerate(-axis.velocity / STEP)
            self.winch.move(transit)
            if phase == "pickRaise" and self.winch.arrived(transit):
                self.change_phase("transfer")
            elif phase == "clear" and self.winch.arrived(transit) and self.box_is_on_deck():
                self.change_phase("complete")
        elif phase == "transfer":
            for i, axis in self.travel_axes:
                axis.move(dropoff[i])
            if all(axis.arrived(dropoff[i]) for i, axis in self.travel_axes):
                self.change_phase("settle")
        elif phase == "settle" and self.phase_elapsed >= 7:
            self.change_phase("dropLower")

        spreader_force = wind_force(self.geometry.spreader, self.wind, self.spreader_velocity)
        cargo_force = wind_force(self.geometry.container, self.wind, self.container_velocity) if self.attached else (0, 0)
        self.physics.advance(self.anchor, self.winch.position, spreader_force, cargo_force, self.tick * STEP)
        self.spreader, self.spreader_velocity = self.read_body(self.physics.spreader, self.spreader)
        self.container, self.container_velocity = self.read_body(self.physics.container, self.container)

    def read_body(self, body, previous):
        actual = self.physics.position(body)
        return actual, tuple((new - old) / STEP for new, old in zip(actual, previous))

    def snapshot(self):
        x, y, z = (end - start for end, start in zip(self.rope_end, self.anchor))
        offset = math.hypot(x, y)
        return {
            "time": self.tick * STEP, "phase": self.phase, "phaseLabel": PHASES[self.phase],
            "phaseElapsed": self.phase_elapsed, "complete": self.phase == "complete", "attached": self.attached,
            "anchor": point(self.anchor), "ropeEnd": point(self.rope_end), "spreader": point(self.spreader),
            "container": point(self.container), "ropeLength": self.winch.position,
            "sway": {"x": x, "y": y, "offset": offset, "angleDeg": math.degrees(math.atan2(offset, -z))},
            "velocity": {"gantry": self.x.velocity, "trolley": self.y.velocity, "hoist": -self.winch.velocity},
        }


def solve(parameters, geometry):
    geometry.validate_fixed_gantry(parameters)
    scene = PhysxScene(geometry, parameters)
    try:
        cycle = GrabCycle(scene, geometry, parameters)
        frames = [cycle.snapshot()]
        while cycle.phase != "complete" and cycle.tick * STEP < 300:
            cycle.update()
            if cycle.tick % (120 // SAMPLE_RATE) == 0 or cycle.phase == "complete":
                frames.append(cycle.snapshot())
        if cycle.phase != "complete":
            raise RuntimeError(f"PhysX grab cycle could not finish within 300 simulation seconds: {cycle.snapshot()}")
        return {"engine": "PhysX", "sampleRate": SAMPLE_RATE, "frames": frames}
    finally:
        scene.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="JSON {parameters, layout}, with metre-based layout overrides")
    parser.add_argument("--output", type=Path, required=True, help="Path for the solved JSON trajectory")
    args = parser.parse_args()
    payload = json.loads(args.input.read_text(encoding="utf-8")) if args.input else {}
    parameters = read_parameters(payload.get("parameters", payload))
    geometry = Geometry.read(payload.get("layout", {}), parameters)

    from isaacsim import AppFramework

    isaac_home = Path(os.environ["ISAAC_PATH"])
    app = AppFramework("Sim2RealPhysX", [
        "--no-window", "--portable-root", str(args.output.resolve().parent / "kit"),
        "--/app/extensions/registryEnabled=false", "--/app/settings/persistent=false",
        "--/plugins/carb.tasking.plugin/threadCount=4", "--/plugins/omni.tbb.globalcontrol/maxThreadCount=4",
        "--/exts/omni.kit.async_engine/event_loop_policy_windows=WindowsSelectorEventLoopPolicy",
        "--ext-folder", str(isaac_home / "exts"), "--ext-folder", str(isaac_home / "extscache"),
        "--enable", "omni.physx",
    ])
    try:
        result = solve(parameters, geometry)
        args.output.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    except Exception:
        traceback.print_exc(file=sys.__stderr__)
        sys.__stderr__.flush()
        app.app.post_quit(1)
        raise
    finally:
        app.close()


if __name__ == "__main__":
    main()
