"""Build the eight-yard demo inventory, site map and second full vessel overlay."""

import argparse
from collections import Counter
import json
from pathlib import Path
from zlib import crc32

from large_vessel_layout import (
    ROOT, ROWS, SHIP, STRUCTURE_BAY_PITCH, row_x,
)
from ship_structure_data import normalize_structure
from yard_coordinate_mapping import MOVING_RTG_YARD_COLUMN_INDEX, YARD_COLUMN_CENTERS_X, YARD_BLOCKS
from yard_inventory import DEFAULT_LIVE_INVENTORY_PATH, YardInventory
from yard_inventory_loader import PORT_DEMO_YARDS_ROOT, iter_stacks

DATA = ROOT / "omniverse/data"
INVENTORY = DATA / "yard_inventory.port_demo.json"
VESSEL = DATA / "vessel_structure.port_demo.json"
SCENES = ROOT / "omniverse/scenes"
LAYER = SCENES / "port_expansion_demo.usdc"
SECOND_SHIP = SHIP + "_BERTH_02"
SECOND_SHIP_OFFSET_Y = 240
# Measured on the reused display hull, in ship-local units. Reserve the
# forecastle fittings, stern fittings and access around the accommodation.
SECOND_CARGO_Y_RANGE = (16.25, 123.65)
BRIDGE_ACCESS_M = .55
REPLACED_FEEDERS = (
    "/World/PortAndRTG/SMART_PORT_LOCAL_SHIP_4c40_shoreline_west_IMPORTED",
    "/World/PortAndRTG/SMART_PORT_REMOTE_CARGO_SHIP_01",
)
MAP = ROOT / "outputs/port_expansion/yard_map.png"


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")


def build_inventory():
    primary = YardInventory.load(DEFAULT_LIVE_INVENTORY_PATH)
    occupied_blocks = {stack["block"] for stack in primary.stacks.values()}
    yards = []
    for number, center in enumerate(reversed(YARD_COLUMN_CENTERS_X), 1):
        demo = YardInventory.random(seed=20261130 + number, occupancy_ratio=.32, max_tiers=5)
        demo_blocks = [block.name for block in YARD_BLOCKS]
        if number == 5:
            demo_blocks = [block for block in ("1C", "2C") if block not in occupied_blocks]
        demo_stacks = {bay: stack for bay, stack in demo.stacks.items() if stack["block"] in demo_blocks}
        for stack in demo_stacks.values():
            for row in stack["rows"]:
                for box in row:
                    box["containerId"] = f"Y{number:02d}-" + box["containerId"]
                    box["containerNo"] = f"Y{number:02d}-" + box["containerNo"]
        if number == 5:
            inventory = YardInventory(stacks={**primary.stacks, **demo_stacks},
                                      completed_tasks=primary.completed_tasks, seed=primary.seed,
                                      created_at_utc=primary.created_at_utc,
                                      updated_at_utc=primary.updated_at_utc)
        else:
            inventory = demo
        yards.append({"number": number, "centerX": center,
                      "source": "live-with-demo-fill" if number == 5 else "synthetic",
                      "demoBlocks": demo_blocks, "inventory": inventory.to_dict()})
    assert yards[4]["centerX"] == YARD_COLUMN_CENTERS_X[MOVING_RTG_YARD_COLUMN_INDEX]
    write_json(INVENTORY, {"schemaVersion": 1, "numbering": "descending scene X", "yards": yards})


def import_vessel(path):
    source = json.loads(path.read_text(encoding="utf-8-sig"))
    bays = source["data"]["vesselBay"]
    # Null lists mark empty structural groups in this response.
    source["data"]["vesselBay"] = [
        bay for bay in bays if any(bay.get(key) for key in ("rowList", "tierList", "locationList"))
    ]
    normalized = normalize_structure(source)
    slots = [{key: slot[key] for key in ("location", "bay", "row", "tier", "zone", "size_ft")}
             for slot in normalized["slots"]]
    write_json(VESSEL, {"source": path.name, "occupancy": "all supplied slots filled for simulation", "slots": slots})


def demo_bay_positions(bridge_min, bridge_max):
    """Fill the two usable cargo areas at the native 20-foot box pitch."""
    start, end = SECOND_CARGO_Y_RANGE
    sections = ((start, bridge_min - BRIDGE_ACCESS_M), (bridge_max + BRIDGE_ACCESS_M, end))
    centers = []
    for low, high in sections:
        count = int((high - low) // STRUCTURE_BAY_PITCH)
        first = (high + low - (count - 1) * STRUCTURE_BAY_PITCH) / 2
        centers.extend(first + index * STRUCTURE_BAY_PITCH for index in range(count))
    return dict(zip(range(1, len(centers) * 2, 2), centers))


def demo_cargo_cells(bays, zone, count):
    """Build independent simulated stacks, tapering the rows at the hull ends."""
    bays = list(bays)
    footprints = []
    for index, bay in enumerate(bays):
        end_distance = min(index, len(bays) - 1 - index)
        if zone == "H" and end_distance < 2:
            continue
        row_limit = 6 if end_distance < 2 else 8 if end_distance < 4 else 10
        if zone == "H":
            row_limit = min(row_limit, 8)
        footprints.extend((bay, row) for row in ROWS if row <= row_limit)

    # Fill the deck footprint first, then add higher stacks in groups.
    # The top of each visible group varies towards its ends and outboard rows.
    upper = sorted(footprints, key=lambda cell: ((cell[0] // 2 + 1) % 6, abs(row_x(cell[1]))))
    limit = 5 if zone == "H" else 3
    if count > len(footprints) * limit:
        raise ValueError(f"Demo cargo needs {count} {zone} cells, exceeding the hull layout")
    cells = [(bay, row, 0) for bay, row in footprints]
    for level in range(1, limit):
        cells.extend((bay, row, level) for bay, row in upper)
    return cells[:count]


def render_map(yards):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib.patches import Rectangle

    font = Path("C:/Windows/Fonts/msyh.ttc")
    if font.exists():
        from matplotlib import font_manager
        font_manager.fontManager.addfont(str(font))
        plt.rcParams["font.family"] = font_manager.FontProperties(fname=str(font)).get_name()
    plt.rcParams["axes.unicode_minus"] = False
    fig, ax = plt.subplots(figsize=(15, 9), facecolor="#101e2b")
    ax.set_facecolor("#101e2b")
    colors = ["#3aafc2", "#55c6c0", "#81d1a8", "#e3cf83", "#ef966c", "#ed7069"]
    for yard in yards:
        number = yard["number"]
        for block in YARD_BLOCKS:
            ax.add_patch(Rectangle((number - .40, block.start_m), .8, block.length_m,
                                   facecolor="#21384a", edgecolor="#436478", linewidth=.6))
        for stack in iter_stacks(yard["inventory"]):
            for slot in stack.slots:
                if slot.tier != slot.row_height:
                    continue
                ax.add_patch(Rectangle((number - .36 + (slot.row - 1) * .12, slot.center_y - slot.length_y / 2),
                                       .112, slot.length_y, color=colors[slot.row_height - 1], linewidth=0))
        count = yard["inventory"]["stats"]["containerCount"]
        ax.text(number, -14, f"{number} 号场\n{count:,} 箱", ha="center", va="center",
                color="#7ce0ee" if number == 5 else "#e0edf4", fontsize=11)
    for block in YARD_BLOCKS:
        ax.text(.45, (block.start_m + block.end_m) / 2, block.name, color="#c0d7e4",
                ha="right", va="center", fontsize=11)
    for height, color in enumerate(colors, 1):
        ax.scatter([], [], color=color, marker="s", label=f"{height} 层")
    ax.legend(loc="lower center", bbox_to_anchor=(.5, -.08), ncol=6, frameon=False, labelcolor="white")
    ax.set(xlim=(.35, 8.55), ylim=(YARD_BLOCKS[-1].end_m + 8, -35))
    ax.axis("off")
    fig.text(.085, .945, "虚拟港区箱区图", color="white", fontsize=23, weight="bold")
    fig.text(.085, .912, "八条堆场 · 每场包含 1C–4C · 第 5 场保留已有箱堆并补充模拟箱", color="#a5c5d5", fontsize=11)
    MAP.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(MAP, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)


def author_demo_box(stage, path, feet, paint, center):
    from pxr import Gf, UsdGeom

    xform = UsdGeom.Xform.Define(stage, path)
    prim = xform.GetPrim()
    prim.GetReferences().AddInternalReference(f"{SHIP}/YardContainerPrototypes/C{feet}_{paint}")
    prim.SetInstanceable(True)
    xform.AddTranslateOp().Set(Gf.Vec3d(*center))
    return prim


def author_yard_inventory(stage, yards, primary_center):
    from pxr import Gf, Sdf, UsdGeom
    from ship_yard_container_models import PAINTS

    for yard in yards:
        if not yard["demoBlocks"]:
            continue
        number = yard["number"]
        path = f"{PORT_DEMO_YARDS_ROOT}/Yard_{number:02d}"
        root = UsdGeom.Xform.Define(stage, path)
        root.AddTranslateOp().Set(Gf.Vec3d(yard["centerX"] - primary_center, 0, 0))
        root.GetPrim().CreateAttribute("yard:number", Sdf.ValueTypeNames.Int, custom=True).Set(number)
        for stack in iter_stacks(yard["inventory"]):
            if stack.block not in yard["demoBlocks"]:
                continue
            for slot in stack.slots:
                prim = author_demo_box(stage, f"{path}/{slot.prim_suffix}", slot.container_size_ft,
                                       PAINTS[slot.container.color_index % len(PAINTS)],
                                       (slot.center_x, slot.center_y, slot.center_z))
                for name, kind, value in (
                    ("bayId", Sdf.ValueTypeNames.String, slot.bay_id),
                    ("row", Sdf.ValueTypeNames.Int, slot.row),
                    ("tier", Sdf.ValueTypeNames.Int, slot.tier),
                    ("containerId", Sdf.ValueTypeNames.String, slot.container.container_id),
                    ("containerNo", Sdf.ValueTypeNames.String, slot.container.container_no),
                ):
                    prim.CreateAttribute(f"live:{name}", kind, custom=True).Set(value)


def build_scene(yards, vessel):
    from pxr import Gf, Sdf, Usd, UsdGeom
    from build_ship_structure import support_height
    from ship_yard_container_models import PAINTS
    from rtg_transfer_motion import author_port_rtgs
    from large_vessel_layout import STRUCTURE_DECK_Z, TIER_PITCH

    stage = Usd.Stage.Open(str(SCENES / "smart_port.usda"))
    if LAYER.exists():
        stage.MuteLayer(str(LAYER))
    layer = Sdf.Layer.CreateAnonymous("port_expansion_demo.usda")
    stage.GetSessionLayer().subLayerPaths.insert(0, layer.identifier)
    stage.SetEditTarget(layer)
    author_port_rtgs(stage)
    author_yard_inventory(stage, yards, yards[4]["centerX"])

    def tag(prim, name, datatype, value):
        prim.CreateAttribute(name, datatype, custom=True).Set(value)

    ship = UsdGeom.Xform.Define(stage, SECOND_SHIP)
    ship.GetPrim().GetReferences().AddInternalReference(SHIP)
    position = Gf.Vec3d(stage.GetPrimAtPath(SHIP).GetAttribute("xformOp:translate").Get())
    position[1] += SECOND_SHIP_OFFSET_Y
    ship_prim = ship.GetPrim()
    ship_prim.GetAttribute("xformOp:translate").Set(position)
    stage.OverridePrim(SECOND_SHIP + "/StructureSlots").SetActive(False)
    stage.OverridePrim(SECOND_SHIP + "/ReferenceBayLayout").SetActive(False)
    stage.OverridePrim(SECOND_SHIP + "/Deck/BayNumbers").SetActive(False)
    tag(ship_prim, "ship:visualization", Sdf.ValueTypeNames.String, "simulated cargo arranged to fit the reused hull")
    slots = vessel["slots"]
    quantities = Counter(slot["zone"] for slot in slots)
    tag(ship_prim, "ship:containerCount", Sdf.ValueTypeNames.Int, sum(quantities.values()))
    tag(ship_prim, "ship:structureSlotCount", Sdf.ValueTypeNames.Int, 0)
    tag(ship_prim, "source:quantityReference", Sdf.ValueTypeNames.String, vessel["source"])
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
    bridge = bounds.ComputeWorldBound(ship_prim.GetChild("Bridge")).ComputeAlignedRange()
    centers = demo_bay_positions(bridge.GetMin()[1] - position[1], bridge.GetMax()[1] - position[1])
    tag(ship_prim, "ship:referenceBays", Sdf.ValueTypeNames.IntArray, list(centers))
    tag(ship_prim, "ship:displayBayPitch", Sdf.ValueTypeNames.Double, STRUCTURE_BAY_PITCH)
    for bay, y in centers.items():
        marker = UsdGeom.Xform.Define(stage, f"{SECOND_SHIP}/DemoBayLayout/Bay{bay:02d}")
        marker.AddTranslateOp().Set(Gf.Vec3d(0, y, STRUCTURE_DECK_Z))
        tag(marker.GetPrim(), "ship:bay", Sdf.ValueTypeNames.Int, bay)

    for zone, quantity in sorted(quantities.items()):
        on_deck = zone == "D"
        for bay, row, level in demo_cargo_cells(centers, zone, quantity):
            y = centers[bay]
            if on_deck:
                tier = 82 + 2 * level
                z = support_height(y, 20) + (level + .5) * TIER_PITCH
            else:
                tier = 10 - 2 * level
                z = STRUCTURE_DECK_Z - .07 - (level + .5) * TIER_PITCH
            location = f"{bay:02d}{row:02d}{tier:02d}"
            for folder in (SHIP + "/DispatchCargo", SECOND_SHIP + "/DemoCargo"):
                prim = author_demo_box(stage, f"{folder}/Bay{bay:02d}_{zone}/L{location}", 20,
                                       PAINTS[crc32(location.encode()) % len(PAINTS)], (row_x(row), y, z))
                tag(prim, "ship:location", Sdf.ValueTypeNames.String, location)
                tag(prim, "ship:representation", Sdf.ValueTypeNames.String, "simulated_occupied")
                tag(prim, "ship:sizeFt", Sdf.ValueTypeNames.Int, 20)
                tag(prim, "ship:bay", Sdf.ValueTypeNames.Int, bay)
                tag(prim, "ship:row", Sdf.ValueTypeNames.Int, row)
                tag(prim, "ship:tier", Sdf.ValueTypeNames.Int, tier)
                tag(prim, "ship:zone", Sdf.ValueTypeNames.String, zone)
    UsdGeom.Imageable(stage.GetPrimAtPath(SHIP + "/DispatchCargo")).MakeInvisible()
    stage.OverridePrim(SECOND_SHIP + "/DispatchCargo").SetActive(False)
    for feeder in REPLACED_FEEDERS:
        stage.OverridePrim(feeder).SetActive(False)

    cranes = list(stage.GetPrimAtPath("/World/STSControls").GetChildren())
    homes = [crane.GetAttribute("sts:homeY").Get() for crane in cranes]
    homes[3:7] = [262.85, 294.95, 329., 358.]
    for index in range(3, 7):
        original = cranes[index]
        path = str(original.GetPath())
        home = homes[index]
        position = Gf.Vec3d(original.GetAttribute("xformOp:translate").Get())
        footprint = bounds.ComputeWorldBound(original).ComputeAlignedRange()
        half_width = max(position[1] - footprint.GetMin()[1], footprint.GetMax()[1] - position[1])
        position[1] = home
        crane = stage.OverridePrim(path)
        crane.CreateAttribute("xformOp:translate", Sdf.ValueTypeNames.Double3).Set(position)
        tag(crane, "sts:homeY", Sdf.ValueTypeNames.Double, home)
        tag(crane, "sts:gantryMin", Sdf.ValueTypeNames.Double, (homes[index - 1] - home) / 2 + half_width + 1.5)
        end = (homes[index + 1] + home) / 2 if index + 1 < len(homes) else 381.
        tag(crane, "sts:gantryMax", Sdf.ValueTypeNames.Double, end - home - half_width - 1.5)
        tag(crane, "sts:servingVessel", Sdf.ValueTypeNames.String, SECOND_SHIP)
    temporary = LAYER.with_name("port_expansion_demo.building.usdc")
    layer.Export(str(temporary))
    temporary.replace(LAYER)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--inventory", action="store_true")
    parser.add_argument("--vessel-source", type=Path)
    parser.add_argument("--scene", action="store_true")
    parser.add_argument("--map", action="store_true")
    args = parser.parse_args()
    if args.inventory:
        build_inventory()
    if args.vessel_source:
        import_vessel(args.vessel_source)
    if args.scene or args.map:
        yards = json.loads(INVENTORY.read_text(encoding="utf-8"))["yards"]
        if args.scene:
            build_scene(yards, json.loads(VESSEL.read_text(encoding="utf-8")))
        if args.map:
            render_map(yards)


if __name__ == "__main__":
    main()
