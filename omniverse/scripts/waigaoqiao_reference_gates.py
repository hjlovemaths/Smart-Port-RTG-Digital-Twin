"""Guard booth and paired entry/exit barriers on the visitor access road."""

from pxr import Gf, UsdGeom


ACCESS_FOCUS = (263, -723, 1)
GUARD_CENTER = (243.5, -766)
GATES = (
    ("GateFront", "前道闸机", (274.1, -759), 10.25),
    ("GateRear", "后道闸机", (279.7, -684), 10.40),
)
# Separation between cabinet centrelines, along each station's cross-road axis.
CABINET_SEPARATION = {"GateFront": 20.55, "GateRear": 21.30}
HINGE_OFFSET = 0.26
HINGE_HEIGHT = 1.60


def group_at(scene, path, title, center, yaw=0):
    prim = scene.group(path, title)
    xform = UsdGeom.Xformable(prim)
    xform.AddTranslateOp().Set(Gf.Vec3d(*center))
    if yaw:
        xform.AddRotateZOp().Set(yaw)
    return xform


def guard_booth(scene, path):
    group_at(scene, path, "保安室", (*GUARD_CENTER, 0))

    def box(name, center, size, color):
        scene.box(f"{path}/{name}", center, size, 0, color)

    box("Foundation", (0, 0, 0.13), (9.96, 7.04, 0.27), "9CA09F")
    box("Walls", (0, 0.10, 1.90), (9.40, 6.20, 3.28), "D6DACF")
    box("BaseCourse", (0, 0.10, 0.49), (9.44, 6.24, 0.44), "A4ABA3")
    box("Roof", (0, 0.10, 3.66), (9.90, 6.71, 0.25), "50716F")
    box("Fascia", (0, 0.10, 3.54), (9.82, 6.63, 0.10), "768583")
    for i in range(12):
        box(f"RoofSeam_{i:02d}", ((i - 5.5) * 0.80, 0.10, 3.80), (0.04, 6.55, 0.04), "778987")

    # A sheltered door and waiting bay share the south elevation with the front windows.
    box("SouthDoor", (-2.50, -3.03, 1.51), (1.20, 0.15, 2.48), "45585B")
    box("DoorGlass", (-2.50, -3.13, 1.85), (0.87, 0.045, 1.40), "506B79")
    box("Handle", (-2.10, -3.19, 1.34), (0.095, 0.09, 0.29), "AEB6B7")
    box("Landing", (-2.23, -3.47, 0.18), (3.76, 1.30, 0.19), "ADB1A8")
    box("PorchTread", (-2.23, -4.28, 0.11), (3.75, 0.33, 0.15), "9CA09F")
    box("PorchRoof", (-2.23, -3.46, 3.03), (4.24, 1.43, 0.18), "50716F")
    for i, x in enumerate((-4.04, -0.42)):
        box(f"PorchPost_{i}", (x, -3.92, 1.62), (0.13, 0.13, 2.69), "788582")
        box(f"PorchFoot_{i}", (x, -3.92, 0.32), (0.26, 0.26, 0.12), "9CA09F")
    box("EntranceLight", (-2.50, -3.11, 2.88), (0.40, 0.15, 0.11), "DDD8BD")
    box("NamePanel", (1.74, -3.08, 3.08), (2.38, 0.12, 0.29), "50716F")

    box("FrontFrame", (1.76, -3.05, 1.98), (4.12, 0.14, 1.55), "788582")
    box("FrontGlazing", (1.76, -3.14, 1.98), (3.94, 0.055, 1.37), "506B79")
    for i, x in enumerate((1.10, 2.42)):
        box(f"FrontMullion_{i}", (x, -3.18, 1.98), (0.065, 0.045, 1.40), "AAB4AE")

    box("ServiceWindowFrame", (4.72, 0.18, 2.00), (0.16, 4.72, 1.65), "788582")
    box("RoadsideServiceWindow", (4.82, 0.18, 2.00), (0.055, 4.52, 1.47), "506B79")
    box("ServiceCounter", (4.88, 0.18, 1.19), (0.48, 4.91, 0.13), "ADB4A9")
    for i, y in enumerate((-1.00, 0.18, 1.36)):
        box(f"WindowMullion_{i}", (4.86, y, 2.00), (0.06, 0.07, 1.50), "AAB4AE")
    box("ServiceTransom", (4.86, 0.18, 2.40), (0.06, 4.55, 0.065), "AAB4AE")
    box("RearWindow", (-1.10, 3.24, 2.02), (3.25, 0.10, 1.12), "506B79")


def gate_machine(scene, path, span, arm_label):
    scene.box(f"{path}/Foundation", (0, 0, 0.17), (1.12, 1.40, 0.24), 0, "9CA09F")
    scene.box(f"{path}/Cabinet", (0, 0, 0.93), (0.49, 0.63, 1.28), 0, "D6A746")
    scene.box(f"{path}/PivotHead", (0, 0, HINGE_HEIGHT), (0.55, 0.69, 0.17), 0, "45585B")
    scene.box(f"{path}/ControllerFace", (0, -0.327, 1.02), (0.31, 0.04, 0.42), 0, "626A6B")
    scene.box(f"{path}/RedLens", (0, -0.362, 1.12), (0.075, 0.03, 0.075), 0, "BE463C")
    path = f"{path}/BarrierArm"
    hinge = group_at(scene, path, arm_label, (-HINGE_OFFSET, 0, HINGE_HEIGHT))
    hinge.AddRotateYOp().Set(0)
    scene.box(f"{path}/Boom", (-span / 2, 0, 0), (span, 0.115, 0.14), 0, "E6E1D5")
    for i in range(1, 12):
        scene.box(f"{path}/RedBand_{i:02d}", (-span * i / 12, 0, 0), (0.33, 0.12, 0.145), 0, "BE463C")


def build_access_gates(scene):
    access = "AccessControl"
    scene.group(access, "港建路入口岗亭及前后道闸")
    guard_booth(scene, f"{access}/GuardBooth")
    for name, title, center, entry_span in GATES:
        station = f"{access}/{name}"
        group_at(scene, station, title, (*center, 0), -4)
        gate_machine(scene, station, entry_span, "入口闸杆")
        exit_path = f"{station}/Exit"
        width = CABINET_SEPARATION[name]
        group_at(scene, exit_path, "出口道闸机", (-width, 0, 0), 180)
        # Both arms extend inward. Their tips finish short of one another.
        exit_span = width - 2 * HINGE_OFFSET - entry_span - 0.70
        gate_machine(scene, exit_path, exit_span, "出口闸杆")
