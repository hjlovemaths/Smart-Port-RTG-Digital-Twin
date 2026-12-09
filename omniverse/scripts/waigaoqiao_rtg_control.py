"""Reversible, mutually exclusive control of the surveyed RTG06 model."""
import builtins

from pxr import Sdf

from waigaoqiao_rtg06_motion import ALIGN_Z, PIN_CLEARANCE, SurveyRTGMotion, UP, rig_status


POSE_FRAME = 'waigaoqiao-1c46-m'
KEY = '_smartport_survey_rtg06_control'
AXES = ('gantry', 'trolley', 'hoist')


def active_control(stage):
    control = getattr(builtins, KEY, None)
    return control if control and control.stage == stage else None


class SurveyControl:
    always_enforce_limits = True

    def __init__(self, stage, owner):
        self.stage, self.owner = stage, owner
        state = rig_status(stage)
        self.datum = state['hoist_m']
        self.limits = tuple(state['limits_m'][axis] for axis in AXES)
        self.motion = self.layer = None
        self.enabled = False
        self.backend = self
        self.blocked = None
        self.last_release = None

    def check(self):
        if active_control(self.stage) is not self:
            raise ValueError('RTG06 仿真控制权已释放')

    def claim(self):
        if self.motion:
            return
        from rtg06_driver_runtime import active_rtg06_driver
        from waigaoqiao_iecs_runtime import active_simulation, truck_deck

        other = active_control(self.stage)
        iecs = active_simulation(self.stage)
        if active_rtg06_driver(self.stage) or (iecs and (iecs.motion or iecs.batch)) or (other and other is not self):
            raise ValueError('RTG06 已被驾驶、IECS 或另一条仿真链路占用')
        self.layer = Sdf.Layer.CreateAnonymous('waigaoqiao_rtg06_' + self.owner + '.usda')
        self.stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)
        try:
            self.motion = SurveyRTGMotion(self.stage, self.layer, truck_floor=truck_deck(self.stage),
                                         plc_spreader=self.owner == 'plc')
            self.datum = self.motion.origin[2]
            limits = self.motion.state()['limits_m']
            self.limits = tuple(limits[axis] for axis in AXES)
            setattr(builtins, KEY, self)
        except Exception:
            self.close()
            raise

    def get_positions(self):
        if not self.motion:
            from rtg06_driver_runtime import survey_rtg06_status

            state = survey_rtg06_status(self.stage)
            return tuple(state[axis + '_m'] for axis in AXES)
        gantry, trolley, hoist = self.motion.position
        return gantry, trolley, hoist + self.datum

    def set_pose(self, values):
        if any(not lo <= value <= hi for value, (lo, hi) in zip(values, self.limits)):
            raise ValueError('坐标超出外高桥 RTG06 已标定的 1C46 行程')
        self.claim()
        gantry, trolley, hoist = values
        reason = self.motion.move((gantry, trolley, hoist - self.datum))
        self.blocked = reason if reason and any(abs(a - b) > 1e-8 for a, b in zip(self.get_positions(), values)) else None
        return reason

    def move_axis(self, index, value):
        pose = list(self.get_positions())
        pose[index] = min(self.limits[index][1], max(self.limits[index][0], value))
        self.set_pose(pose)
        return self.get_positions()[index]

    def set_gantry_safe(self, value):
        return self.move_axis(0, value)

    def set_trolley_safe(self, value):
        return self.move_axis(1, value)

    def set_hoist_safe(self, value):
        return self.move_axis(2, value)

    def current_spreader_size_ft(self):
        return self.motion.spreader_size_ft if self.motion else 40

    def set_spreader_size(self, size, *, smooth=False):
        self.claim()
        return self.motion.set_spreader_size(size)

    def get_spreader_trim(self):
        return self.motion.trim.pose if self.motion and self.motion.trim else (0., 0.)

    def set_spreader_trim(self, yaw, shift):
        return self.move_trim((yaw, shift))

    def move_trim(self, target):
        self.claim()
        self.blocked = self.motion.move_trim(target) or None
        return self.get_spreader_trim()

    @property
    def carried(self):
        return self.motion.sample_id if self.motion and self.motion.locked else None

    def set_enabled(self, enabled):
        if not enabled and self.motion and (self.carried or self.motion.lock_target is not None):
            raise ValueError('请先落稳演示箱并开锁，再关闭 RTG06 接触联锁')
        if enabled:
            self.claim()
        self.enabled = enabled

    def set_lock(self, locked):
        self.claim()
        self.motion.set_lock(locked)

    def tick(self, dt):
        if self.motion:
            released = self.motion.locked and self.motion.lock_target is False
            self.motion.advance_lock(dt)
            if released and not self.motion.locked:
                supports = ['truck'] if self.motion._on_truck(self.motion.box_floor) else ['ground']
                self.last_release = dict(container=self.motion.sample_path, supports=supports)

    def snapshot(self):
        if not self.enabled:
            return {'enabled': False}
        motion = self.motion
        delta = motion.contact() - UP * motion.height - motion.box_floor
        aligned = motion.matches_pickup()
        inserted = not motion.locked and aligned and delta.GetLength() <= PIN_CLEARANCE
        contact = (dict(container=motion.sample_path, feet=[True] * 4, size_matches=True,
                        alignment_error_m=float((delta[0] ** 2 + delta[1] ** 2) ** .5)) if inserted else None)
        landed = motion.locked and abs(motion.box_floor[2] - motion._support_height(motion.box_floor)) <= ALIGN_Z
        return dict(enabled=True, backend='survey_kinematic', locked=motion.locked,
                    carried_container=self.carried, contact=contact, landed=landed,
                    collision=self.blocked, last_release=self.last_release)

    def close(self):
        if self.layer:
            layers = self.stage.GetSessionLayer().subLayerPaths
            if self.layer.identifier in layers:
                layers.remove(self.layer.identifier)
        if active_control(self.stage) is self:
            setattr(builtins, KEY, None)
        self.motion = self.layer = None
        self.enabled = False
        self.blocked = None
        self.last_release = None
