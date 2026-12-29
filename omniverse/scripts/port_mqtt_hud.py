"""Kit viewport annotations for the shared Waisi camera and its WebRTC stream."""
import time

DEFAULT_LABELS = frozenset()
LABEL_KINDS = frozenset(('RTG', 'QC', 'AIV', 'SHIP', 'ITK', 'OTK', 'ECH', 'WORKER'))
_HEIGHT = {'RTG': 22.5, 'QC': 64., 'SHIP': 17., 'WORKER': 2., 'ECH': 10.4}
_MAX_LABELS = 128
_WIDTH, _HEIGHT_PX = 80, 25


def placements(view, width, height, matrix, now):
    """Place one tag per anchor, preferring the focused rig in crowded views."""
    from pxr import Gf
    enabled = view.label_kinds
    candidates = []

    def project(key, model, name, x, y, good, pin=False):
        z = 5. if pin and model=='QC' else _HEIGHT.get(model, 4.)
        clip = Gf.Vec4d(x, y, z, 1.) * matrix
        if clip[3] <= 0 or abs(clip[2]) > clip[3]:
            return
        left = round((.5+.5*clip[0]/clip[3])*width - _WIDTH/2)
        top = round((.5-.5*clip[1]/clip[3])*height - _HEIGHT_PX - 3)
        if not (0 <= left <= width-_WIDTH and 0 <= top <= height-_HEIGHT_PX):
            return
        priority = 0 if key == view.focus else 1 if model in ('QC','RTG') else 2
        candidates.append((priority, key, left, top, name, good))

    replay = getattr(view, 'replay', None)
    if replay and replay.active and replay.pose:
        project('', getattr(replay,'model','ITK'), replay.label, replay.pose['x'], replay.pose['y'], True)
        for partner in getattr(replay,'partners',()):
            if partner.pose:
                project('',partner.model,partner.name,partner.pose['x'],partner.pose['y'],True)
        for _,key,left,top,name,good in candidates:
            yield key,left,top,name,good
        return
    for key,row in view.rows.items():
        if key == view.focus and (getattr(view, 'ship_overlay', None) or getattr(view, 'truck_bounds', None)):
            continue  # The focused view draws its own callout.
        if row['model'] in enabled and not row.get('offSurface'):
            project(key, row['model'], row['name'], row['x'], row['y'], row['good'], row.get('pin'))
    if 'WORKER' in enabled and view.worker_layer:
        for key,(x,y,expires) in view.worker_layer.current[1].items():
            if now < expires:
                project(key, 'WORKER', '人员', x, y, True)

    # Test neighbouring cells too. Anchors on opposite sides of a cell edge
    # can otherwise produce nearly coincident labels.
    occupied = {}
    dx, dy = _WIDTH+4, _HEIGHT_PX+3
    for _,key,left,top,name,good in sorted(candidates):
        i,j = left//dx, top//dy
        if any(abs(left-u)<dx and abs(top-v)<dy
               for a in range(i-1,i+2) for b in range(j-1,j+2)
               for u,v in occupied.get((a,b), ())):
            continue
        occupied[i,j] = [(left,top)]
        yield key,left,top,name,good
        if len(occupied) == _MAX_LABELS:
            break


def bay_labels(yard, slot, width, height, matrix):
    """Align the six lane badges with the front plane, below the lowest tier."""
    from pxr import Gf
    if not yard or not slot or len(slot)!=6 or getattr(yard, 'overhead', False):
        return []
    bay = yard.focus_bay
    right = (yard.at(bay,6)-yard.at(bay,1)).GetNormalized()
    depth = max((b.length*.5 for b in yard.bay_boxes(bay)), default=6.1)
    front = Gf.Cross(right, Gf.Vec3d.ZAxis()) * depth
    rows = []
    for lane in range(1,7):
        point = yard.at(bay,lane) + front
        x,y,_,w = Gf.Vec4d(*point,1.) * matrix
        if w <= 0:
            return []
        left = round((.5+.5*x/w)*width-12)
        top = round((.5-.5*y/w)*height+8)
        if not (0 <= left <= width-24 and 0 <= top <= height-24):
            return []
        if rows and left-rows[-1][0] < 26:
            return []
        rows.append((left,top,int(slot[4])==lane))
    return rows


def covered_outline(stacks, width, height, matrix):
    """Keep a lower-tier pick legible without hiding the boxes above it."""
    box = stacks.outlined if stacks else None
    if not box:
        return []
    yard = stacks.yards[box.block]
    if not any(slot in yard.boxes and yard.in_view(slot)
               for slot in range(box.slot+1, (box.slot//10+1)*10)):
        return []
    from pxr import Gf
    from port_mqtt_stacks import box_corners
    corners = []
    for point in box_corners(box):
        x,y,z,w = Gf.Vec4d(*point,1.)*matrix
        if w<=0 or max(abs(x),abs(y),abs(z))>w:
            return []
        corners.append((round((.5+.5*x/w)*width),round((.5-.5*y/w)*height)))
    return corners


class ViewportLabels:
    """Retained Kit controls. The browser sends normalised video picks only."""

    def __init__(self, frame):
        import omni.ui as ui

        self.frame = frame
        self.items = []
        self.badges = []
        self.previous_badges = []
        self.box_pins = []
        self.box_edges = []
        self.previous_corners = []
        self.hits = []
        self.previous = []
        self.previous_matrix = None
        self.next_update = 0.
        with frame:
            with ui.ZStack():
                for _ in range(_MAX_LABELS):
                    with ui.Placer(stable_size=True, width=_WIDTH, height=_HEIGHT_PX, visible=False) as pin:
                        with ui.ZStack(width=_WIDTH, height=_HEIGHT_PX):
                            ui.Rectangle(style={'background_color':0xEE23170C, 'border_radius':12,
                                                'border_width':1, 'border_color':0x99584232})
                            with ui.HStack(height=_HEIGHT_PX):
                                ui.Spacer(width=8)
                                with ui.VStack(width=7):
                                    ui.Spacer()
                                    dot = ui.Rectangle(width=7, height=7, style={'border_radius':3.5})
                                    ui.Spacer()
                                ui.Spacer(width=6)
                                label = ui.Label('', alignment=ui.Alignment.LEFT_CENTER,
                                                 elided_text=True, style={'font_size':15,'color':0xFFF8F5ED})
                                ui.Spacer(width=4)
                    self.items.append((pin,label,dot))
                for lane in range(1,7):
                    with ui.Placer(stable_size=True, width=24, height=24, visible=False) as badge:
                        with ui.ZStack(width=24, height=24):
                            background = ui.Rectangle()
                            ui.Label(str(lane), alignment=ui.Alignment.CENTER,
                                     style={'font_size':16,'color':0xFFF8F5ED})
                    self.badges.append((badge,background))
                anchors = []
                for _ in range(8):
                    with ui.Placer(stable_size=True,width=1,height=1) as pin:
                        anchors.append(ui.Spacer(width=1,height=1))
                    self.box_pins.append(pin)
                for i,anchor in enumerate(anchors):
                    for bit in (1,2,4):
                        if not i & bit:
                            self.box_edges.append(ui.FreeLine(
                                anchor,anchors[i+bit],alignment=ui.Alignment.UNDEFINED,
                                visible=False,style={'color':0xEF32ABFF,'border_width':2}))

    def update(self, view, now):
        import omni.ui as ui

        width,height = self.frame.computed_width, self.frame.computed_height
        if min(width,height) <= 0:
            self.hits = []
            return
        clock = time.monotonic()
        matrix = view.viewport.world_to_ndc
        if matrix is None:
            return
        if clock < self.next_update and self.previous_matrix == matrix:
            return
        self.next_update = clock + .05
        self.previous_matrix = matrix
        yard = view.stacks.focus_yard if view.stacks else None
        mark = view.highlight
        corners = covered_outline(view.stacks,width,height,matrix)
        if corners != self.previous_corners:
            for pin,(x,y) in zip(self.box_pins,corners):
                pin.offset_x,pin.offset_y = ui.Pixel(x),ui.Pixel(y)
            for line in self.box_edges:
                line.visible = bool(corners)
            self.previous_corners = corners
        badges = bay_labels(yard, mark[1] if mark and len(mark)>3 and mark[3] else None, width,height,matrix)
        if badges != self.previous_badges:
            for i,(pin,bg) in enumerate(self.badges):
                pin.visible = bool(badges)
                if badges:
                    x,y,chosen = badges[i]
                    pin.offset_x, pin.offset_y = ui.Pixel(x), ui.Pixel(y)
                    bg.style = {'background_color':0xFF765408 if chosen else 0xEE302011,
                                'border_color':0xFFDBED59 if chosen else 0xFF614735,
                                'border_width':2 if chosen else 1,'border_radius':6}
            self.previous_badges = badges
        current = [] if yard else list(placements(view,width,height,matrix,now))
        hits = []
        for index,entry in enumerate(current):
            key,x,y,name,good = entry
            hits.append((x/width,y/height,(x+_WIDTH)/width,(y+_HEIGHT_PX)/height,key))
            old = self.previous[index] if index<len(self.previous) else None
            if entry == old:
                continue
            pin,label,dot = self.items[index]
            if not old or old[3:] != entry[3:]:
                label.text = name
                dot.style = {'background_color':0xFFC6E14E if good else 0xFF4DB6FF, 'border_radius':3.5}
            pin.offset_x, pin.offset_y = ui.Pixel(x), ui.Pixel(y)
            pin.visible = True
        for index in range(len(current),len(self.previous)):
            self.items[index][0].visible = False
        self.hits = hits
        self.previous = current

    def pick(self, x, y):
        return next((key for left,top,right,bottom,key in self.hits
                     if left <= x <= right and top <= y <= bottom), None)

    def close(self):
        self.frame.clear()
        self.items.clear()
        self.badges.clear()
        self.box_pins.clear()
        self.box_edges.clear()
        self.hits.clear()
