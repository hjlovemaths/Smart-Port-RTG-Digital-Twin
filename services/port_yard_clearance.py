"""Surveyed Waisi stack boundaries in local ENU metres. No Kit dependencies."""
from collections import defaultdict
from functools import lru_cache
import math
from pathlib import Path


# Only the yards with six physical rows in /World/PortPopulation/Yards.
# Other GIS polygons include administrative areas crossing active roads.
_STACKS = frozenset("""
    10 11 12 13 14 15 16 17 18 19 1A 1B 1C 1D 1E 1F 1G 1H 1J 1K 1L
    20 21 22 23 24 25 26 27 28 29 2A 2B 2C 2D 2E 2F 2G 2H 2J 2K 2L
    30 31 32 33 34 35 36 37 38 39 3A 3B 3C 3D 3E 3F 3G 3H 3K 3L
    40 41 42 43 44 45 46 47 4A 4B 4C 4D 4E 4F 4G 4H 4J N8 N9
""".split())
_CELL = 32.
_BOX_WIDTH = 2.438
_SHORT = 6.058


@lru_cache(maxsize=2)
def _yard_ends(source, version):
    """Decode once per map revision even when a new Kit stage creates a projector."""
    try:
        from waigaoqiao_iecs import shapefile_features
    except ModuleNotFoundError:
        from blender.waigaoqiao_iecs import shapefile_features

    yards = defaultdict(dict)
    for props, parts in shapefile_features(source):
        area = props['area']
        if area not in _STACKS or not parts:
            continue
        bay = int(props['bayno'])
        if bay%2 and len(parts[0])>=4:
            yards[area][bay] = parts[0][:4]
    return tuple((area, bays[min(bays)], bays[max(bays)], bays.get(45) if area=='1C' else None)
                 for area,bays in yards.items() if len(bays)>=2)


def _envelopes(records, project):
    def center(ring):
        x,y = zip(*(project(p) for p in ring))
        return sum(x)/4, sum(y)/4

    # Same datum as build_waigaoqiao_survey_operations.author_yard. Each
    # end is a 20 ft cell. The 1C survey uses bay 45 for lateral registration.
    for area, first, last, reference in records:
        x,y = center(first)
        u,v = center(last)
        span = math.hypot(u-x,v-y)
        if span < .01:
            continue
        a,b = (u-x)/span,(v-y)/span
        cx,cy = (x+u)*.5,(y+v)*.5
        if reference:
            rx,ry = center(reference)
            cross = (ry-cy)*a-(rx-cx)*b
            cx,cy = cx-b*cross,cy+a*cross
        # build_waisi_yard_row_spacing widens the five gaps on RTG_220.
        gap = .38 if area in ('2C','3C','4C') else .20
        yield cx,cy,a,b,(span+_SHORT)*.5,(6*_BOX_WIDTH+5*gap)*.5


class YardClearance:
    """Spatial index of oriented stack rectangles, excluding the truck lanes."""
    SIZE = {'ITK': (15.21, 2.60), 'OTK': (17.27, 2.51), 'AIV': (13.71, 3.07),
            'VEHICLE': (14., 2.8)}
    _RADIUS = max(math.hypot(*size) for size in SIZE.values())*.5

    @classmethod
    def load(cls, root, project):
        source = Path(root)/'doc/map/iecs/obj_bayposition.shp'
        dbf = source.with_suffix('.dbf')
        if not source.is_file() or not dbf.is_file():
            return cls()
        revision = source.stat().st_mtime_ns,dbf.stat().st_mtime_ns
        return cls(_envelopes(_yard_ends(source,revision),project))

    def __init__(self, rectangles=()):
        self._all = tuple(rectangles)
        self._cells = defaultdict(list)
        # Index the radius as well, so the common query needs a single lookup.
        for rect in self._all:
            x,y,a,b,along,across = rect
            dx = abs(a)*along + abs(b)*across + self._RADIUS
            dy = abs(b)*along + abs(a)*across + self._RADIUS
            for i in range(math.floor((x-dx)/_CELL),math.floor((x+dx)/_CELL)+1):
                for j in range(math.floor((y-dy)/_CELL),math.floor((y+dy)/_CELL)+1):
                    self._cells[i,j].append(rect)

    def overlaps(self, x, y, yaw, length, width):
        """Test the entire vehicle on both rectangles' longitudinal and lateral axes."""
        candidates = self._cells.get((math.floor(x/_CELL),math.floor(y/_CELL)),())
        if math.hypot(length,width) > 2*self._RADIUS:
            candidates = self._all
        if not candidates:
            return False
        angle = math.radians(yaw)
        c,s = math.cos(angle),math.sin(angle)
        length,width = length*.5,width*.5
        for cx,cy,a,b,along,across in candidates:
            dx,dy = x-cx,y-cy
            cos,sin = abs(a*c+b*s),abs(a*s-b*c)
            if (abs(a*dx+b*dy) < along + length*cos + width*sin
                    and abs(a*dy-b*dx) < across + width*cos + length*sin
                    and abs(c*dx+s*dy) < length + along*cos + across*sin
                    and abs(c*dy-s*dx) < width + across*cos + along*sin):
                return True
        return False
