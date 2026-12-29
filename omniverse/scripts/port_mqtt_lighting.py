"""Session lights for the live, metre-scale Waisi CAD fleet (Z up, +X forward)."""
import math

from pxr import Gf, Sdf, UsdGeom, UsdLux, UsdShade

from waisi_crane_lighting import DECK_POWER, PORTAL_RATIO
from waisi_streetlights import NIGHT_POWER, SHARED

ROOT = '/World/KitDaylight/MonitorLights'
PORTAL_POWER = DECK_POWER * PORTAL_RATIO * 1.55
# The highest five-high stack is only ~4.4 m below the RTG lamps.
# Keep their contribution below a portal lamp's on the lower rows.
YARD_POWER = .55 * PORTAL_POWER
# Lens face centres in the normalized CAD, in metres. A zero height denotes
# a round lens. Keep the trailer's reflective tape and reverse lamps unlit.
FRONT = {
    'ITK': ((7.582, .915, .962, .388, .088), (7.571, .811, .836, .092, 0),
            (7.571, .969, .836, .092, 0)),
    'OTK': ((8.6225, .861, .951, .321, .027), (8.622, .788, .860, .100, 0),
            (8.622, .910, .860, .100, 0)),
    'AIV': ((6.2374, .9744, 1.2124, .106, 0),),
}
REAR = {
    'ITK': ((-7.599, .598, .891, .142, 0), (-7.599, .768, .891, .142, 0)),
    'OTK': ((-8.6235, .746, .837, .138, .113),),
    'AIV': ((-6.2374, .9744, 1.2124, .106, 0),),
}


def _lenses(stage, path, model, faces, material):
    """One face mesh for both sides. The AIV end panels wrap around the corners."""
    points, counts = [], []
    for x, y, z, width, height in faces:
        direction = 1 if x > 0 else -1
        if height:
            outline = [(-1, -1), (1, -1), (1, 1), (-1, 1)]
        else:
            height = width
            outline = [(math.cos(i*math.pi/8), math.sin(i*math.pi/8)) for i in range(16)]
        for side in (-1, 1):
            c, s = (.9687, side*.2481) if model == 'AIV' else (1., 0.)
            for u, v in outline:
                points.append((x + direction*.004*c - s*u*width/2,
                               side*y + .004*s + direction*c*u*width/2, z + v*height/2))
            counts.append(len(outline))
    mesh = UsdGeom.Mesh.Define(stage, path + '/Lenses')
    mesh.CreatePointsAttr(points)
    mesh.CreateFaceVertexCountsAttr(counts)
    mesh.CreateFaceVertexIndicesAttr(list(range(len(points))))
    mesh.CreateSubdivisionSchemeAttr('none')
    mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(mesh.GetPointsAttr().Get()))
    UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material)
    return mesh


class FleetLighting:
    """Share fixture definitions and let USD's existing transforms carry the lights."""

    def __init__(self, stage):
        self.stage = stage
        self.level = None
        self.outputs = []
        self.lenses = []
        self.beams = {}
        self.glow = []
        self._cranes()
        white = self._paint('White', (42., 46., 49.))
        red = self._paint('Red', (21., .35, .09))
        for model, faces in FRONT.items():
            front, rear = ROOT+'/'+model+'Front', ROOT+'/'+model+'Rear'
            for path in (front, rear):
                self._template(path)
            self.lenses.append(_lenses(stage, front, model, faces, white).GetVisibilityAttr())
            self.lenses.append(_lenses(stage, rear, model, REAR[model], red).GetVisibilityAttr())
            UsdGeom.Xform.Define(stage, front+'/Beams')
            x, y, z = faces[0][:3]
            for sign, name in ((1, 'Left'), (-1, 'Right')):
                # Forward, slightly outboard and dipped toward the road.
                light = UsdLux.SphereLight.Define(stage, front+'/Beams/'+name)
                light.CreateTreatAsPointAttr(True)
                self._aim(light, (x+.08, sign*y, z), (1., sign*.025, -.21))
                self._spot(light, 225000., .05, 26., 5100.)
        self._sync_power()

    def _template(self, path):
        UsdGeom.Xform.Define(self.stage, path).GetPrim().SetSpecifier(Sdf.SpecifierClass)

    def _paint(self, name, color):
        material = UsdShade.Material.Define(self.stage, ROOT+'/Looks/'+name)
        shader = UsdShade.Shader.Define(self.stage, material.GetPath().AppendChild('Surface'))
        shader.CreateIdAttr('UsdPreviewSurface')
        shader.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(.18))
        emitter = shader.CreateInput('emissiveColor', Sdf.ValueTypeNames.Color3f)
        self.glow.append((emitter, Gf.Vec3f(*color)))
        material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), 'surface')
        return material

    def _output(self, light, power):
        light.CreateNormalizeAttr(True)
        light.GetPrim().CreateAttribute('visibleInPrimaryRay', Sdf.ValueTypeNames.Bool).Set(False)
        UsdLux.ShadowAPI.Apply(light.GetPrim()).CreateShadowEnableAttr(False)
        self.outputs.append((light.CreateIntensityAttr(), light.GetVisibilityAttr(), power))

    @staticmethod
    def _aim(fixture, position, axis):
        fixture.AddTranslateOp().Set(Gf.Vec3d(*position))
        rotation = Gf.Rotation(-Gf.Vec3d.ZAxis(), Gf.Vec3d(*axis).GetNormalized())
        fixture.AddOrientOp(UsdGeom.XformOp.PrecisionDouble).Set(rotation.GetQuat())

    def _spot(self, light, power, radius, angle, kelvin):
        light.CreateRadiusAttr(radius)
        light.CreateSpecularAttr(.25)
        light.CreateEnableColorTemperatureAttr(True)
        light.CreateColorTemperatureAttr(kelvin)
        shape = UsdLux.ShapingAPI.Apply(light.GetPrim())
        shape.CreateShapingConeAngleAttr(angle)
        shape.CreateShapingConeSoftnessAttr(.65)
        self._output(light, power)

    def _flood(self, path, mount, axis, power, angle, material):
        # One soft emitter for the two LED panels. Keep the bracket, housing
        # and unlit lenses on the beam when the dimmer hides the emitter.
        x, y, underside = mount
        fixture = UsdGeom.Xform.Define(self.stage, path)
        self._aim(fixture, (x, y, underside-.315), axis)
        for part, center, size in (
                ('Bracket', (0., 0., .26), (.14, .14, .24)),
                ('Housing', (0., 0., .098), (.53, .86, .15)),
                ('LensA', (0., -.20, .014), (.46, .36, .026)),
                ('LensB', (0., .20, .014), (.46, .36, .026))):
            cube = UsdGeom.Cube.Define(self.stage, path+'/'+part)
            cube.CreateSizeAttr(1.)
            cube.AddTranslateOp().Set(Gf.Vec3d(*center))
            cube.AddScaleOp().Set(Gf.Vec3f(*size))
            if part.startswith('Lens'):
                UsdShade.MaterialBindingAPI.Apply(cube.GetPrim()).Bind(material)
            else:
                cube.CreateDisplayColorAttr([(.075, .097, .12)])
        light = UsdLux.DiskLight.Define(self.stage, path+'/Beam')
        self._spot(light, power, .43, angle, 4300.)

    def _cranes(self):
        path = ROOT+'/Portal'
        self._template(path)
        material = self._paint('WorkLED', (36., 32., 26.))
        # The live QC's two crossbeams have undersides at Z=11.665 m.
        # Each pair aims inward over three lanes, clear of the rail cameras.
        for sx, end in ((1, 'East'), (-1, 'West')):
            for sy, side in ((1, 'Sea'), (-1, 'Land')):
                self._flood(path+'/'+end+side, (sx*8.43, sy*6.79, 11.665),
                            (-sx*5.93, 0., -11.45), PORTAL_POWER, 52., material)
        # Soft diffuse return to reveal cab fronts under the bridge without
        # adding another specular reflection to the wet pavement.
        bounce = UsdLux.RectLight.Define(self.stage, path+'/GroundReturn')
        bounce.AddTranslateOp().Set(Gf.Vec3d(0., 0., .17))
        bounce.AddRotateXOp().Set(180.)
        bounce.CreateWidthAttr(18.)
        bounce.CreateHeightAttr(23.)
        bounce.CreateSpecularAttr(0.)
        bounce.CreateColorAttr(Gf.Vec3f(1., .83, .67))
        self._output(bounce, PORTAL_POWER*.36)

        # Normalized QC CAD: +Y outboard. The two boom girders run from
        # |X|=2.5 to 3.5 m. Stagger the deck floods along the trolley run
        # and put the third over the inland transfer road, outside the portal.
        path = ROOT+'/Boom'
        self._template(path)
        self._flood(path+'/InnerDeck', (-3.15, 31., 40.93), (3.15, 1., -22.),
                    DECK_POWER, 64., material)
        self._flood(path+'/OuterDeck', (3.15, 57., 40.93), (-3.15, -1., -22.),
                    DECK_POWER, 64., material)
        self._flood(path+'/Backreach', (3.15, -21., 40.93), (-3.15, -3., -37.),
                    DECK_POWER*.65, 44., material)

        # Both RTG gauges have the same 0.6 m girders at |X|=3.2 m.
        # Opposing beams reach across the six rows and the -Y truck lane.
        path = ROOT+'/Yard'
        self._template(path)
        self._flood(path+'/LaneSide', (-3.2, -4.35, 19.17), (2.5, .5, -9.),
                    YARD_POWER, 72., material)
        self._flood(path+'/StackSide', (3.2, 5.95, 19.17), (-2.5, -.5, -9.),
                    YARD_POWER, 72., material)

    def _sync_power(self):
        # The clock may initialize before or after the fleet. Pick up the
        # same solar/weather dimmer without a second time-of-day calculation.
        source = UsdLux.DiskLight.Get(self.stage, SHARED)
        level = min(1., max(0., source.GetIntensityAttr().Get()/NIGHT_POWER)) if source else 0.
        if self.level == level:
            return
        self.level = level
        visible = 'inherited' if level else 'invisible'
        with Sdf.ChangeBlock():
            for intensity, visibility, power in self.outputs:
                intensity.Set(level*power)
                visibility.Set(visible)
            for attr in self.lenses:
                attr.Set(visible)
            for emitter, color in self.glow:
                emitter.Set(color*level)

    def _mount(self, path, template):
        prim = UsdGeom.Xform.Define(self.stage, path).GetPrim()
        prim.GetInherits().AddInherit(ROOT+'/'+template)
        return prim

    def attach(self, key, path, model, articulated):
        if model == 'QC':
            self._mount(path+'/WorkLights', 'Portal')
            self._mount(path+'/BoomLights', 'Boom')
        elif model == 'RTG':
            self._mount(path+'/WorkLights', 'Yard')
        elif model in FRONT:
            cab = path+'/Tractor' if articulated else path
            front = self._mount(cab+'/Headlights', model+'Front')
            self._mount(path+'/Taillights', model+'Rear')
            self.beams[key] = front.GetChild('Beams'), True

    def update(self, objects, camera_path):
        self._sync_power()
        if not self.level or not camera_path:
            return
        camera = self.stage.GetPrimAtPath(camera_path)
        if not camera:
            return
        eye = UsdGeom.XformCache().GetLocalToWorldTransform(camera).ExtractTranslation()
        # Distant vehicles retain both illuminated lenses. Limit moving light
        # sources to the camera neighbourhood, with hysteresis at the edge.
        x, y, z = eye
        for key, (beams, on) in self.beams.items():
            row = objects[key][-1]
            near = (row['x']-x)**2 + (row['y']-y)**2 + z*z < (190. if on else 160.)**2
            if near != on:
                # Retire the two emitters from Fabric, leaving the cab and
                # its emissive lens mesh continuously present.
                beams.SetActive(near)
                self.beams[key] = beams, near

    def summary(self, rows):
        active = [r for r in rows if self.level and not r.get('pin') and not r.get('offSurface')]
        vehicles = [(r['kind'], r['name']) for r in active if r['model'] in FRONT]
        return dict(level=round(self.level, 3), quay_cranes=sum(r['model']=='QC' for r in active),
                    yard_cranes=sum(r['model']=='RTG' for r in active),
                    vehicles=len(vehicles), low_beam_pairs=sum(self.beams[key][1] for key in vehicles))

    def close(self):
        self.stage.RemovePrim(ROOT)
