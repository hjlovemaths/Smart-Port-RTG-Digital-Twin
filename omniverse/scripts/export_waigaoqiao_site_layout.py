"""Export the existing USD ground geometry for metre-based site planning."""

import json
from itertools import accumulate

from pxr import Usd, UsdGeom

from build_waigaoqiao_ground import GROUND_ROOT, PROJECT_ROOT, quay_coordinates


def export_layout():
    stage = Usd.Stage.Open(
        str(PROJECT_ROOT / "omniverse/scenes/waigaoqiao_ground.usdc")
    )
    ground = stage.GetPrimAtPath(GROUND_ROOT)
    transforms = UsdGeom.XformCache()

    def faces(prim):
        mesh = UsdGeom.Mesh(prim)
        transform = transforms.GetLocalToWorldTransform(prim)
        vertices = [
            quay_coordinates(transform.Transform(p)[:2])
            for p in mesh.GetPointsAttr().Get()
        ]
        indices = mesh.GetFaceVertexIndicesAttr().Get()
        offsets = [0, *accumulate(mesh.GetFaceVertexCountsAttr().Get())]
        return [
            [vertices[i] for i in indices[a:b]] for a, b in zip(offsets, offsets[1:])
        ]

    layout = {
        "land": faces(ground.GetChild("Landside")),
        "roads": {
            prim.GetName(): faces(prim)
            for prim in ground.GetChild("Roads").GetChildren()
        },
        "yards": {
            yard.GetName().removeprefix("Yard_"): faces(yard.GetChild("Single"))
            for yard in ground.GetChild("SurveyedBays").GetChildren()
        },
        "operations": {
            yard.GetName().removeprefix("Yard_"): [
                face
                for prim in yard.GetChildren()
                if prim.GetName()
                in (
                    "Pad",
                    "TruckWorkingLane",
                    "TruckLanePaintShoulder",
                    "RoadsideWheelSurface",
                )
                for face in faces(prim)
            ]
            for yard in ground.GetChild("FittedBays").GetChildren()
        },
    }
    output = PROJECT_ROOT / "tmp/waigaoqiao_site_layout.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(layout, separators=(",", ":")), encoding="utf8")


if __name__ == "__main__":
    export_layout()
