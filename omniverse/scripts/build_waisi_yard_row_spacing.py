"""Build the waisi-only USD override for wider RTG_220 box rows."""

from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, Vt

from waigaoqiao_kit_population import ROOT as STOCK_ROOT
from waigaoqiao_rtg220_live import AREAS
from waigaoqiao_runtime import MAP_ROOT


PROJECT = Path(__file__).resolve().parents[2]
SOURCE = PROJECT / 'outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda'
OUTPUT = PROJECT / 'omniverse/scenes/waisi_rtg220_row_spacing.usdc'
ROW_GAP_M = .38


def build():
    stage = Usd.Stage.Open(str(SOURCE))
    layer = Sdf.Layer.CreateAnonymous('waisi_rtg220_row_spacing.usdc')
    stage.GetSessionLayer().subLayerPaths.insert(0, layer.identifier)
    cache = UsdGeom.XformCache()

    with Usd.EditContext(stage, layer):
        for area in AREAS:
            yard = stage.GetPrimAtPath(f'{MAP_ROOT}/Yard_{area}')

            def field(name):
                return yard.GetAttribute(f'iecs:{name}')

            rows = field('stackRowCenters').Get()
            first, last = rows[0], rows[-1]
            across = (last - first).GetNormalized()
            width = field('stackContainerWidthM').Get()
            pitch = width + ROW_GAP_M
            shift = pitch - field('stackRowPitchM').Get()
            middle = (len(rows) - 1) * .5
            outer_shift = middle * shift
            clearance = field('minimumBoxToFixedHardwareClearanceM').Get() - outer_shift
            margin = field('fixedGearLaneMarginM').Get()

            # Check each mapped bay, including the narrowest ends of the yard.
            corners = field('bayCornersENU').Get()
            limits = []
            for start in range(0, len(corners), 4):
                lateral = [Gf.Dot(Gf.Vec3d(*point, 0.) - first, across)
                           for point in corners[start:start + 4]]
                limits.append((min(lateral), max(lateral)))
            left = -outer_shift - width * .5
            right = (last - first).GetLength() + outer_shift + width * .5
            if clearance < margin or any(left < low or right > high for low, high in limits):
                raise ValueError(f'{area} 加宽后的箱排超出可用铺面或设备净距')

            shifts = [across * ((index - middle) * shift) for index in range(len(rows))]
            field('stackRowCenters').Set(Vt.Vec3dArray([row + delta for row, delta in zip(rows, shifts)]))
            field('stackRowPitchM').Set(pitch)
            field('stackRowEnvelopeWidthM').Set(field('stackRowEnvelopeWidthM').Get() + 2 * outer_shift)
            field('minimumBoxToFixedHardwareClearanceM').Set(clearance)

            stock = UsdGeom.PointInstancer.Get(stage, f'{STOCK_ROOT}/Yards/Yard_{area}')
            to_local = cache.GetLocalToWorldTransform(stock.GetPrim()).GetInverse()
            local_shifts = [Gf.Vec3f(to_local.TransformDir(delta)) for delta in shifts]
            positions = stock.GetPositionsAttr()
            positions.Set(Vt.Vec3fArray([
                point + local_shifts[identity // 10 % 10 - 1]
                for point, identity in zip(positions.Get(), stock.GetIdsAttr().Get())
            ]))
            now = Usd.TimeCode.Default()
            stock.GetExtentAttr().Set(stock.ComputeExtentAtTime(now, now))

    if not layer.Export(str(OUTPUT)):
        raise OSError(f'无法写入 {OUTPUT}')


if __name__ == '__main__':
    build()
