"""Port-call-local cover observations. A render cutaway is not a cover event."""
from port_mqtt_ship_grid import PITCH, short_cells


def cover_layout(deck, width, length, beam):
    """Lay out individually maskable steel sections at actual slot boundaries."""
    sx,sy = width/40.6,length/248.
    for bay,lo,hi in short_cells(deck.centers,deck.bridge_y,length):
        centered = deck.centered.get(bay,deck.row_count%2==1)
        # Split at cell edges, not at the centre of a neighbouring stack.
        # Retain the corner seats for structurally present rows on the bow.
        half = min(beam(lo/sy),beam(hi/sy))*sx
        half = min(width/2,max(half,deck.row_reach.get(bay,0.)))
        edges = [-half]
        for i in range(-24,25):
            x = (i+(.5 if centered else 0.))*deck.spacing
            if abs(x)<half-.04:
                edges.append(x)
        edges.append(half)
        for left,right in zip(edges,edges[1:]):
            # Inset the panels slightly so the deck seams remain visible.
            yield ((left+right)/2/sx, (lo+hi)/2/sy, 9.4), (
                (right-left-.006)/sx,(hi-lo-.006)/sy,.25),'HatchSteel'


class HatchLog:
    """Remember individual model panels, not a single flag per crane or ship."""
    def __init__(self):
        self.geometry = None
        self.panels = {}
        self.completed = set()
        self.initialized = False

    def mount(self, geometry):
        # Panel indices are meaningful only on the same hull and cover layout.
        if self.geometry != geometry:
            self.panels.clear()
            self.geometry = geometry

    def observe(self, deck, footprint, stamp, reason, crane=None, bay=None):
        info = deck.row['info']
        if (not deck.call or not footprint or not stamp or not deck.covers
                or info.get('hasShift') or info.get('berthHeld') or info.get('stale')):
            return False
        x,y,size = footprint
        if bay is None:
            candidates = deck.candidates(size)
            bay = min(candidates,key=lambda b:abs(deck.centers[b]-y),default=None)
        if (bay not in deck.centers or abs(deck.centers[bay]-y)>PITCH/2+.25
                or (deck.fit and bay>=deck.fit.between[1]) or deck.bridge_at(x,y,size)):
            return False
        opened = reason in ('entry','hold')
        event = dict(bay=bay,open=opened,received=stamp,reason=reason,crane=crane)
        changed = False
        # A raw stop may overlap a second bay by centimetres. Persist only
        # the cover directly under the selected bay and row.
        x = deck.row_center(bay,x)
        for index in deck.cover_ids(x,deck.centers[bay],size):
            if deck.covers[index][3] <= .15:
                continue  # Fixed coaming, not a movable cover.
            # A stretched CAD panel can straddle two distinct hatches.
            # Keep each bay's observation independent on shared geometry.
            key = (bay,index)
            previous = self.panels.get(key)
            if previous:
                if stamp < previous['received']:
                    continue
                if stamp == previous['received'] and reason != 'hold':
                    continue
                # A deep unlock is stronger evidence than the empty spreader
                # rising back through the same opening.
                if opened and previous['open'] and reason=='entry' and stamp-previous['received']<3000:
                    continue
            if not opened:
                # A long bay and its adjacent short cells share a footprint.
                for adjacent in ((bay-1,index),(bay+1,index)):
                    other = self.panels.get(adjacent)
                    if other and other['open'] and stamp>other['received']:
                        previous = previous or self.panels[adjacent]
                        del self.panels[adjacent]
            if reason=='confirmed' and previous:
                # Route the update to the prior observer's card without
                # attributing the completed job to that crane.
                self.panels[key] = dict(event,observer=previous.get('observer') or previous['crane'])
            else:
                self.panels[key] = event
            changed = True
        return changed

    def reconcile(self, deck):
        """Only a newly completed LOAD can replace a previous observation."""
        info = deck.row['info']
        if deck.row.get('slots') is None or info.get('stale') or info.get('berthHeld'):
            return
        current = {s['bay']*10000+s['row']*100+s['tier'] for s in deck.row['slots']
                   if s.get('loaded') and s['tier']>=82}
        if self.initialized and self.panels:
            for code in sorted(current-self.completed):
                box = deck.boxes.get(code)
                if box:
                    x,y,_,size,_ = box
                    self.observe(deck,(x,y,size),info.get('tasksUpdated'),'confirmed',bay=code//10000)
        self.completed.update(current)
        self.initialized = True

    def visible_state(self):
        """Report a bay as partly open while any of its panels is open."""
        bays,hidden = {},set()
        for (bay,index),event in self.panels.items():
            if event['open']:
                hidden.add(index)
            old = bays.get(bay)
            if not old or (event['open'],event['received']) > (old['open'],old['received']):
                bays[bay] = event
        return hidden, [bays[b] for b in sorted(bays)]
