"""Session-only 50 AIV yard on the two sides of the 4J charging spine."""

from math import pi, remainder, tan, tau

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

from build_waigaoqiao_ground import QUAY_ANGLE, ROAD_Z, east_north, rgb
from build_waigaoqiao_parking import (
    HEADING, PARKING_BOUNDS, PARKING_PATH, STALL_ANGLE, STALL_PITCH, STALL_START, paint,
    text_faces, world_point,
)
from waigaoqiao_iecs_routes import (
    PARKING_AISLE, PARKING_ENTRY, PARKING_EXIT, PARKING_EXIT_INNER,
    RoadLink, _curve, _parking_local, _parking_to_quay,
)


SOUTH_AISLE = -31.5
ROWS = ((6., STALL_ANGLE, 25.6, PARKING_EXIT_INNER), (-14.5, -STALL_ANGLE, SOUTH_AISLE, PARKING_EXIT))
# Leave the first of the original 26 bays clear for the turn around the gatehouse.
FIRST_X = STALL_START + 1.5 * STALL_PITCH
COUNT = 25


def _marking_mesh(stage, path, faces, color):
    """Fabric reads the fallback colour of these dynamic meshes as one value per face."""
    surface = UsdGeom.Mesh.Define(stage, path)
    points = [Gf.Vec3f(*point) for face in faces for point in face]
    surface.CreatePointsAttr(points)
    surface.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(points))
    surface.CreateFaceVertexCountsAttr([len(face) for face in faces])
    surface.CreateFaceVertexIndicesAttr(list(range(len(points))))
    surface.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    surface.CreateDoubleSidedAttr(True)
    surface.CreateDisplayColorPrimvar(UsdGeom.Tokens.uniform).Set([rgb(color)] * len(faces))
    UsdShade.MaterialBindingAPI.Apply(surface.GetPrim()).Bind(paint(stage, f'{path}/Paint', color))


def in_parking(pose):
    x, y = _parking_local(pose[:2])
    left, bottom, right, top = PARKING_BOUNDS
    return left <= x <= right and bottom <= y <= top


def _south_link(roads, home, leaving):
    # This pad has a separate connector. Rejoin the public GIS lanes only
    # at the existing west entrance and east exit pavement cutouts.
    key = PARKING_EXIT if leaving else PARKING_ENTRY
    lane = roads.lanes[key]
    start, end = (_parking_local(east_north(p))[1] for p in (lane.points[0], lane.points[-1]))
    distance = lane.length * ((-39.8 if leaving else 12.5) - start) / (end - start)
    road, yaw = roads._lane_position(key, distance)
    east = HEADING - QUAY_ANGLE
    south = east - pi/2
    q = _parking_to_quay
    maneuver = roads._parking_maneuver(home)
    if leaving:
        points = (*maneuver[:-1], *_curve(q((72., SOUTH_AISLE)), east, road, yaw))
    else:
        # Pass to the east of the gatehouse and west of the first charging bay.
        points = (*_curve(road, yaw, q((-65., 23.5)), east),
                  *_curve(q((-65., 23.5)), east, q((-58., 15.)), south),
                  *_curve(q((-58., -18.)), south, q((-48., SOUTH_AISLE)), east), maneuver[-1])
    return RoadLink(key, distance, points)


def parking_homes(roads):
    """Reserve the 50 actual deck centres, with independent parking links per row."""
    homes = []
    for y, heading, aisle, lane in ROWS:
        for i in range(COUNT):
            center = FIRST_X + i * STALL_PITCH
            x, north = world_point(center, y)
            ground = roads.pavement.height(x, north)
            if ground is None:
                raise ValueError('AIV 停车位缺少实测铺装路面')
            home = x, north, ground, remainder(heading + HEADING, tau)
            roads._homes[home] = center, y
            roads._parking_lanes[home] = lane, aisle - PARKING_AISLE
            if y < 0:
                for leaving in (True, False):
                    roads._links[home, leaving] = (_south_link(roads, home, leaving),)
            homes.append((None, home))
    return tuple(homes)


def mark_bays(stage, layer):
    """Replace only the central stand markings while this dispatch scene exists."""
    with Usd.EditContext(stage, layer):
        fleet = stage.GetPrimAtPath(PARKING_PATH + '/TruckFleet')
        for truck in fleet.GetChildren():
            if UsdGeom.Xformable(truck).GetLocalTransformation().ExtractTranslation()[1] < 32.:
                UsdGeom.Imageable(truck).CreateVisibilityAttr().Set(UsdGeom.Tokens.invisible)
        for name in ('TruckMarkings', 'AGVMarkings', 'CirculationMarkings'):
            path = PARKING_PATH + '/' + name
            markings = UsdGeom.Mesh.Get(stage, path)
            points = markings.GetPointsAttr().Get()
            for i, (x, y, z) in enumerate(points):
                if name == 'CirculationMarkings':
                    if -31. < y < -25. and abs(x) < 57.:
                        cx = round((x + 49.) / 25.) * 25. - 49.
                        points[i] = Gf.Vec3f(2*cx-x, SOUTH_AISLE - 28. - y, z)
                elif -24. < y < 17.:
                    points[i] = Gf.Vec3f(x, y, ROAD_Z-.1)
            markings.GetPointsAttr().Set(points)
            markings.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(points))
        # Preserve the apron material/UVs, outside bays, access signs and charging
        # pedestals. The north row now points out to the eastbound aisle.
        aprons = UsdGeom.Mesh.Get(stage, '/World/WaisiParking/StandAprons')
        slab = aprons.GetPointsAttr().Get()
        faces = []
        for row, (y, heading, _, _) in enumerate(ROWS):
            sign = 1 if heading > 0 else -1
            left, right = FIRST_X - STALL_PITCH / 2, FIRST_X + (COUNT - .5) * STALL_PITCH
            for j, (x, dy) in enumerate(((left-.28, -7.85), (right+.28, -7.85),
                                         (right+.28, 7.85), (left-.28, 7.85))):
                slab[4 + 4*row + j] = Gf.Vec3f(x + dy/tan(heading), y+dy, ROAD_Z+.006)
            rear = y - sign * 7.5
            faces.append([(x - 7.5/tan(STALL_ANGLE), rear + v, ROAD_Z+.012)
                          for x, v in ((left,-.06),(right,-.06),(right,.06),(left,.06))])
            for index in range(COUNT + 1):
                x = FIRST_X + (index - .5) * STALL_PITCH
                faces.append([(x + sign*v/tan(STALL_ANGLE) + u, y + v, ROAD_Z+.012)
                              for u, v in ((-.06, -7.5), (.06, -7.5), (.06, 7.5), (-.06, 7.5))])
                if index < COUNT:
                    center = x + STALL_PITCH/2 + 7.5/tan(STALL_ANGLE)
                    faces.extend(text_faces(f'{row*COUNT+index+1:02}', .76,
                        lambda u, v: (center + u, y + sign * 8.1 + v, ROAD_Z+.012)))
        aprons.GetPointsAttr().Set(slab)
        _marking_mesh(stage, PARKING_PATH + '/AIV50Bays', faces, 'FAFAF2')


def mark_aiv(trucks, key, number):
    """Author visible fleet IDs in CAD coordinates so they follow the rigid vehicle."""
    prim = trucks.vehicles[key]['prim']
    frame = UsdGeom.Xformable(prim.GetChild('Body')).GetLocalTransformation()
    with Usd.EditContext(trucks.stage, trucks.layer):
        prim.SetDisplayName(number)
        prim.CreateAttribute('vehicle:number', Sdf.ValueTypeNames.String).Set(number)
        # Leave the central cargo deck clear. Keep the small rear ID and both side IDs.
        panel = [[frame.Transform(Gf.Vec3d(x, 243., z)) for x, z in
                  ((-872., 86.), (-826., 86.), (-826., -86.), (-872., -86.))]]
        faces = text_faces(number, 36., lambda u, v: frame.Transform(Gf.Vec3d(-849. + v, 244., u)))
        for side in (-1., 1.):
            panel.append([frame.Transform(Gf.Vec3d(side * u, y, side * 221.5)) for u, y in
                          ((-159., 204.), (159., 204.), (159., 282.), (-159., 282.))])
            faces.extend(text_faces(number, 68., lambda u, v: frame.Transform(
                Gf.Vec3d(side * u, 243. + v, side * 222.))))
        _marking_mesh(trucks.stage, str(prim.GetPath()) + '/FleetPanel', panel, '12325B')
        _marking_mesh(trucks.stage, str(prim.GetPath()) + '/FleetNumber', faces, 'FAFAF2')
