"""Estimate a longitudinal grid from this call's holds, then sample raw QC stations.

Positions are in the unscaled cargo frame (increasing towards the stern).
No inferred location is fed back to PLC, task or inventory data.
"""
import math

from port_mqtt_motion import feedback


PITCH = 6.32
BRIDGE_Y = 162.8
BRIDGE_HALF = 9.85


def short_cells(centers, bridge, length):
    """Short bay, start and end, in the same unscaled metres as the stock."""
    sy = length/248.
    for start,end in ((12.*sy,bridge-BRIDGE_HALF*sy),(bridge+BRIDGE_HALF*sy,231.*sy)):
        run = sorted((y,b) for b,y in centers.items() if b%2 and start<y<end)
        for index,(y,bay) in enumerate(run):
            edge = .5*(y+run[index+1][0]) if index+1<len(run) else end
            yield bay,start,edge
            start = edge


def paired_bays(centers):
    """Only full adjacent halves can be treated as a long physical bay."""
    return {n for n in centers if not n%2 and n-1 in centers and n+1 in centers
            and abs(centers[n+1]-centers[n-1]-PITCH)<.001}


def structural_grid(row, paired):
    """Use a contiguous deck-only stern block as evidence for the house gap.

    The IECS rows give capacities, not physical offsets. Keep full-size paired
    cells together and distribute the extra length between hatch groups.
    Ambiguous, incomplete and over-capacity structures keep the CAD layout.
    """
    try:
        depths = {}
        for bay in row.get('structure') or ():
            number = int(bay['bayNo'])
            if not number % 2:
                continue
            limits = [int(r['vesselHNum']) for r in bay['vesselRowDTOs']]
            if not limits or min(limits) < 0 or number in depths:
                return
            depths[number] = max(limits)
    except (KeyError, TypeError, ValueError, OverflowError):
        return
    odd = sorted(depths)
    if len(odd) < 6 or odd != list(range(1, len(odd)*2, 2)):
        return
    split = next((j for j,b in enumerate(odd) if not depths[b]), len(odd))
    if (split < 4 or split > len(odd)-2 or any(depths[b] for b in odd[split:])
            or odd[split]-1 in paired):
        return
    sy = row['length']/248
    lo, hi = 12*sy, 231*sy
    free = hi-lo-len(odd)*PITCH-2*BRIDGE_HALF*sy
    if free < 0:
        return
    # Adjacent cells used together by an actual long box cannot straddle
    # a hatch seam. This also covers ships with nonstandard even bay IDs.
    # An odd fore run starts with an isolated bow cell, e.g. 01, then
    # long bays 04=(03,05), 08=(07,09), ... 28=(27,29). Never move a
    # half of the last pair across the accommodation block.
    seams = [i for i in range(1,len(odd)) if i!=split and (i-split)%2==0
             and odd[i]-1 not in paired]
    # Leave room aft of an unpaired stern cell as well.
    gap = free/(len(seams)+3+(len(odd)-split)%2)
    centers = {}
    start = lo+gap
    for i,b in enumerate(odd):
        if i == split:
            bridge = start+gap+BRIDGE_HALF*sy
            start = bridge+BRIDGE_HALF*sy+gap
        elif i in seams:
            start += gap
        centers[b] = start+PITCH/2
        if i and i != split:
            centers[b-1] = (centers[b-2]+centers[b])/2
        start += PITCH
    return centers, bridge, odd[split-1], odd[split]


def stations(rows, rigs, now):
    """Use only a registered QC's uncorrected contact axis, before box alignment."""
    result = {}
    for row in rows:
        if row['kind'] != 'qc' or row.get('site') != 'quay' or not row.get('good'):
            continue
        rig = rigs.get(('qc',row['name']))
        info = row.get('info') or {}
        if (not rig or not isinstance(info.get('positionReceived'),(float,int))
                or not 0 <= now*1000-info['positionReceived'] < 3000
                or info.get('qcLocationNormal') is False):
            continue
        motion = feedback(row,now)
        if not motion or motion['state'] != 'ready' or not motion['size_ft']:
            continue
        axes = rig.contact(motion)
        if not axes:
            continue
        a = math.radians(row['yaw'])
        c,s = math.cos(a),math.sin(a)
        result[row['name']] = (row['x']+c*axes[0]-s*axes[1],row['y']+s*axes[0]+c*axes[1],
                               info['positionReceived'],motion['size_ft'])
    return result


def _current(info, now):
    updated = info.get('tasksUpdated')
    return (info.get('scheduleId') and not info.get('stale') and not info.get('berthHeld')
            and not info.get('hasShift') and isinstance(updated,(int,float))
            and 0 <= now*1000-updated <= 90000)


def anchors(row, now):
    """Use fresh assigned slots, including a verified inbound DSCH box."""
    info = row['info']
    if not _current(info,now):
        return {}
    targets = {}
    for crane,hint in info.get('liftHints',{}).items():
        slot = str(hint.get('slot',''))
        if (crane not in info.get('cranes',()) or hint.get('count',1)!=1
                or len(slot) not in (6,7) or not slot.isdecimal()):
            continue
        code = int(slot)
        if hint.get('type')=='LOAD':
            targets[crane] = code
        elif hint.get('type')=='DSCH' and any(
                not box.get('loaded') and box.get('size')==hint.get('size')
                and (box.get('bay'),box.get('row'),box.get('tier'))==(code//10000,code//100%100,code%100)
                for box in row.get('slots') or ()):
            targets[crane] = code
    return targets


class StationFit:
    """Lock each measured pair once per call. Never follow a travelling crane."""
    def __init__(self, centers, bridge, length, between):
        self.base = centers
        self.bridge = bridge
        self.between = between
        self.sy = length/248
        self.samples = {}
        self.fitted = {}

    def observe(self, deck, stations, targets, now):
        info = deck.row['info']
        if not deck.call or not _current(info,now):
            self.samples.clear()
            return
        # For a queue with no current instruction, require two independent
        # stationary cranes on this call. Reject distant and ambiguous bays.
        ready = {}
        previous, self.samples = self.samples, {}
        for crane in info.get('cranes',()):
            if crane not in stations:
                continue
            x,y,stamp,size = stations[crane]
            u,v = deck.local(x,y)
            # Allow travel as far as the nearby truck interchange lanes.
            if abs(u)>info['shipWidthUsed']/2+16:
                continue
            direct = targets.get(crane)
            if direct:
                if info['liftHints'][crane].get('size',size)!=size:
                    continue
                candidates = {direct//10000}
            elif crane in info.get('liftHints',{}):
                continue
            else:
                candidates = {p['bay'] for p in deck.row.get('plannedSlots') or ()
                              if p.get('crane')==crane and p.get('size')==size}
            close = [b for b in candidates if b in self.base and abs(self.base[b]-v) <= 2.5]
            if len(close)!=1:
                continue
            bay = close[0]
            if (size==20) != bool(bay%2):
                continue
            old = previous.get(crane)
            if not old or bay!=old[0] or abs(old[1]-v)>.20 or not 0<=stamp-old[3]<=2000:
                self.samples[crane] = (bay,v,stamp,stamp)
                continue
            self.samples[crane] = (bay,old[1],old[2],stamp)
            if stamp-old[2]>=500:
                ready[bay] = (v-self.base[bay],bool(direct))
        # Fit a whole short-bay pair, with room for 45 ft boxes at hatch
        # boundaries. A fit cannot move a neighbour or the house.
        changed = False
        for bay,(delta,direct) in ready.items():
            if not direct and len(ready)<2:
                continue
            # Select the intact physical pair, independent of bow parity.
            pairs = [p for p in ((bay-1,bay+1) if bay%2 else (bay,))
                     if p in self.base and p-1 in self.base and p+1 in self.base
                     and abs(self.base[p+1]-self.base[p-1]-PITCH)<.001]
            if len(pairs)!=1:
                continue
            pair = pairs[0]
            if pair in self.fitted:
                continue
            left, right = pair-1,pair+1
            if left not in self.base or right not in self.base:
                continue
            # No seam means a long box may also span into the next pair.
            if any(k in self.base and abs(self.base[k]-self.base[pair])<=1.5*PITCH+.001
                   for k in (left-2,right+2)):
                continue
            low,high = 12*self.sy,231*self.sy
            if self.base[pair]<self.bridge:
                high = self.bridge-BRIDGE_HALF*self.sy
            else:
                low = self.bridge+BRIDGE_HALF*self.sy
            for key,sign in ((left-2,-1),(right+2,1)):
                if key in deck.centers:
                    if sign<0:
                        low=max(low,deck.centers[key]+PITCH/2)
                    else:
                        high=min(high,deck.centers[key]-PITCH/2)
            # Only move intact pairs. Leave unconventional pairs untouched.
            if any(abs(self.base[k]-self.base[pair])>PITCH/2+.001 for k in (left,right)):
                continue
            slack = max(0.,(high-low-2*PITCH)/2)
            pad = min(.55,slack)
            shift = min(high-PITCH-pad-self.base[pair],max(low+PITCH+pad-self.base[pair],delta))
            if abs(shift-delta)>.65 or abs(shift)>2.5:
                continue
            self.fitted[pair] = round(shift,3)
            for key in (left,pair,right):
                deck.centers[key] = self.base[key]+shift
            for key in (left-1,right+1):
                if key in deck.centers:
                    deck.centers[key] = (deck.centers[key-1]+deck.centers[key+1])/2
            changed = True
        return changed
