"""World-space, metre-wide IECS lane markings. No viewport or USD dependencies."""

from math import atan2, ceil, cos, hypot, isfinite, pi, sin


# All path layers share a 2.08 m strip with two 9 cm edges. Colours are
# linear RGB, in draw order from the background to the permission layers.
BAND_COLORS = {
    'topology': ((.87, .93, 1.), (.98, .98, 1.)),
    'plan':     ((.075, .38, .90), (.12, .52, .94)),
    'detour':   ((.56, .105, .94), (.73, .25, 1.)),
    'granted':  ((.045, .78, .265), (.11, .90, .42)),
    'pending':  ((1., .70, .025), (1., .83, .10)),
}
BAND_WIDTH = 2.08
EDGE_WIDTH = .09
BAND_OPACITY = .30
MATERIALS = {
    'conflict':      ((1., .025, .048), .32),
    'conflict_edge': ((1., .033, .073), 1.),
    'prediction':    ((.76, .24, .021), .10),
}
_HEIGHT = dict(prediction=.012, conflict=.014, conflict_edge=.016)
for index, (kind, (fill, edge)) in enumerate(BAND_COLORS.items()):
    MATERIALS[kind] = fill, BAND_OPACITY
    MATERIALS[kind + '_edge'] = edge, BAND_OPACITY
    _HEIGHT[kind] = index * .002
    _HEIGHT[kind + '_edge'] = index * .002 + .001


def _line(points):
    result = []
    for x, y, z in points:
        if not (isfinite(x) and isfinite(y) and isfinite(z)):
            raise ValueError('Invalid AIV route coordinates')
        if not result or hypot(x-result[-1][0], y-result[-1][1]) > .001:
            result.append((x, y, z))
    return result


def _normal(a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    length = hypot(dx, dy)
    return -dy/length, dx/length, length


def _sections(path, half):
    """Shared mitres for ordinary bends; round the outside of tight corners."""
    u, v, previous = _normal(path[0], path[1])
    yield path[0], u, v
    for p, q in zip(path[1:], path[2:]):
        x, y, length = _normal(p, q)
        dot, cross = u*x+v*y, u*y-v*x
        # Bound the tangent extension by half of each adjacent segment. This
        # also prevents the two inside edges crossing on short survey links.
        if dot > -.5 and 2.*half*abs(cross) < (1.+dot)*min(length, previous):
            yield p, (u+x)/(1.+dot), (v+y)/(1.+dot)
        else:
            yield p, u, v
            if dot > -.9999:
                angle = atan2(cross, dot)
                count = ceil(abs(angle)/(pi/10))
                for i in range(1, count):
                    c, s = cos(angle*i/count), sin(angle*i/count)
                    yield p, u*c-v*s, u*s+v*c
            yield p, x, y
        u, v, previous = x, y, length
    yield path[-1], u, v


def _strip(path, half, faces, edges):
    prev = None
    for p, nx, ny in _sections(path, half + EDGE_WIDTH):
        x, y, z = p
        right = x-half*nx, y-half*ny, z
        left = x+half*nx, y+half*ny, z
        outer_r = x-(half+EDGE_WIDTH)*nx, y-(half+EDGE_WIDTH)*ny, z
        outer_l = x+(half+EDGE_WIDTH)*nx, y+(half+EDGE_WIDTH)*ny, z
        if prev is not None:
            point, ux, uy, prev_r, prev_l, edge_r, edge_l = prev
            ordinary = p != point
            turn = ux*ny-uy*nx if not ordinary and ux*nx+uy*ny > 0. else 0.
            if ordinary:
                faces.append([prev_r, right, left, prev_l])
            elif turn > 0.:
                faces.append([p, prev_r, right])
            elif turn < 0.:
                faces.append([p, left, prev_l])
            if ordinary or turn > 0.:
                edges.append([edge_r, outer_r, right, prev_r])
            if ordinary or turn < 0.:
                edges.append([prev_l, left, outer_l, edge_l])
        prev = p, nx, ny, right, left, outer_r, outer_l


def _area(poly):
    x, y = poly[0][:2]
    return sum((a[0]-x)*(b[1]-y) - (a[1]-y)*(b[0]-x)
               for a, b in zip(poly[1:], poly[2:])) * .5


def _footprint(path, faces, edges):
    # The surveyed obstacle hulls and the predicted vehicle footprints are convex.
    if hypot(path[0][0]-path[-1][0], path[0][1]-path[-1][1]) < .001:
        path = path[:-1]
    if len(path) < 3 or abs(_area(path)) < .00001:
        return
    if _area(path) < 0.:
        path.reverse()
    faces.append(path)
    if edges is None:
        return
    outer = []
    u, v, _ = _normal(path[-1], path[0])
    for a, b in zip(path, path[1:]+path[:1]):
        x, y, _ = _normal(a, b)
        amount = .10 / max(.5, 1.+u*x+v*y)
        outer.append((a[0]-(u+x)*amount, a[1]-(v+y)*amount, a[2]))
        u, v = x, y
    for i in range(len(path)):
        edges.append([outer[i-1], outer[i], path[i], path[i-1]])


def _subtract(face, mask):
    """Subtract a convex mask, emitting convex pieces ready for USD."""
    inside, pieces = face, []
    a = mask[-1]
    for b in mask:
        x, y = a[0], a[1]
        dx, dy = b[0]-x, b[1]-y
        a = b
        sides = [dx*(v-y)-dy*(u-x) for u, v, _ in inside]
        if max(sides) <= 1.e-8:
            return [face]
        if min(sides) >= -1.e-8:
            continue
        keep, out = [], []
        last, start = inside[-1], sides[-1]
        for p, end in zip(inside, sides):
            if start*end < 0.:
                t = start/(start-end)
                cross = tuple(last[i]+t*(p[i]-last[i]) for i in range(3))
                keep.append(cross)
                out.append(cross)
            if end >= 0.:
                keep.append(p)
            if end <= 0.:
                out.append(p)
            last, start = p, end
        # A clipping plane through a vertex may produce a second point
        # indistinguishable from that vertex at USD's float32 precision.
        out = [p for i, p in enumerate(out)
               if hypot(p[0]-out[i-1][0], p[1]-out[i-1][1]) > .0004]
        if len(out) >= 3 and _area(out) > .00001:
            pieces.append(out)
        inside = keep
    return pieces


def _union(faces):
    """Avoid double opacity on shared outbound/return lanes and forecast polygons."""
    def bounds(face):
        x, y, z = zip(*face)
        return min(x), max(x), min(y), max(y), min(z), max(z), face

    active = []
    for x0, x1, y0, y1, z0, z1, face in sorted(map(bounds, faces)):
        active = [item for item in active if item[0] > x0]
        pieces = [face]
        for _, lo, hi, low, high, mask in active:
            if hi <= y0 or lo >= y1 or low > z1+.001 or high < z0-.001:
                continue
            pieces = [piece for f in pieces for piece in _subtract(f, mask)]
            if not pieces:
                break
        if pieces:
            active.append((x1, y0, y1, z0, z1, face))
            yield from pieces


def _mesh(faces, height):
    points, counts, indices = [], [], []
    index = {}
    for face in faces:
        counts.append(len(face))
        for p in face:
            i = index.setdefault(p, len(points))
            if i == len(points):
                points.append((p[0], p[1], p[2]+height))
            indices.append(i)
    return points, counts, indices


def build_layer(layer, lines, *, lift=.025):
    """Build one telemetry layer as {material: (points, face counts, indices)}."""
    if layer not in BAND_COLORS and layer not in ('conflict', 'prediction'):
        raise ValueError(f'Unknown AIV layer {layer}')
    faces = []
    edges = [] if layer + '_edge' in MATERIALS else None
    for line in lines:
        path = _line(line)
        if len(path) < 2:
            continue
        if layer in ('conflict', 'prediction'):
            _footprint(path, faces, edges)
        else:
            _strip(path, BAND_WIDTH/2., faces, edges)
    result = {}
    if faces:
        result[layer] = _mesh(_union(faces), lift+_HEIGHT[layer])
    if edges:
        key = layer+'_edge'
        # Coincident kerbs should only contribute to opacity once.
        unique = {frozenset(face): face for face in edges}
        result[key] = _mesh(unique.values(), lift+_HEIGHT[key])
    return result
