"""Bridge PLC twistlocks and the session-local Waisi vessel instances."""
from port_mqtt_stacks import SHORT, LONG, HEIGHT
from port_mqtt_vessels import PITCH


LENGTHS = {20: SHORT, 40: LONG, 45: 13.716}
TWIN_OFFSETS = (-(LONG-SHORT)/2, (LONG-SHORT)/2)
BRIDGE_CLEARANCE = .20


def attach_hints(rows, now):
    """A queued loading destination is never evidence of a box to lift."""
    hints, calls = {}, {}
    for row in rows:
        if row['kind'] != 'ship':
            continue
        info = row['info']
        call = dict(ship=row['name'], schedule=str(info.get('scheduleId') or info.get('vbtScdId') or ''))
        # A crane assigned to exactly one port call can be associated with
        # that ship even when the active-task poll missed its current lift.
        for name in info.get('cranes', ()):
            calls[name] = None if name in calls else call
        updated = info.get('tasksUpdated')
        if info.get('stale') or not updated or not 0 <= now*1000-updated <= 90000:
            continue
        for name,hint in info.get('liftHints',{}).items():
            hints[name] = None if name in hints else dict(hint, **call)
    for row in rows:
        if row['model'] == 'QC':
            row['lift'] = hints.get(row['name']) or calls.get(row['name'])


def _near(hit, x, y, c, s, directed=False):
    dx,dy = hit['x']-x,hit['y']-y
    limit = PITCH+.25 if directed and hit['size'] >= 40 else 3.2
    return abs(c*dx+s*dy) <= limit and abs(c*dy-s*dx) <= 1.35


class QuayCargo:
    """One lift per main spreader. The vessel inventory stays authoritative."""
    def __init__(self, stacks, vessels, trucks=None):
        self.stacks, self.vessels = stacks, vessels
        self.trucks = trucks
        self.loads = []
        self.size = None
        self.source = None
        self.hint = {}
        self.hatch = self.release = self.marker = None
        self.sample = self.dock = self.target = self.departure = None

    def _opening(self, deck=None, footprint=None):
        if self.hatch is not None and self.hatch is not deck:
            if self.hatch in self.vessels.cache.values():
                self.hatch.opening(self, None)
                if self.marker is self.hatch and self.release and self.release['kind']=='hold':
                    self.marker.clear_marker(self)
                    self.marker = None
        self.hatch = deck
        if deck is not None:
            deck.opening(self, footprint)

    def _clear_release(self):
        if self.marker is not None and self.marker in self.vessels.cache.values():
            self.marker.clear_marker(self)
        self.marker = None
        self.release = None
        self.departure = None

    def reset(self):
        self._opening()
        self._clear_release()
        for box,_,hit in self.loads:
            self.stacks.discard(box)
            if hit:
                self.vessels.put(hit)
        self.loads.clear()
        self.size = self.source = None
        self.hint = {}
        self.sample = self.dock = self.target = None

    def _discharge(self, deck, hint, x, y, c, s):
        """Only a named, exposed source can extend the normal pickup radius."""
        code = hint.get('slot')
        if (not deck or hint.get('type')!='DSCH' or not str(code).isdigit()
                or hint.get('schedule')!=deck.call or hint.get('ship')!=deck.row['name']
                or hint.get('size',self.size)!=self.size or int(code) in deck.hidden):
            return None
        box = deck.boxes.get(int(code))
        if box and box[3]==self.size:
            hit = deck.hit(box)
            if (_near(hit,x,y,c,s,True)
                    and not any(b[2]>box[2] for b in deck.overlaps(box[0],box[1],self.size))):
                return hit

    def _pick(self, row, x, y, c, s, height, twin, deck, blocked):
        self._clear_release()
        self.hint = row.get('lift') or {}
        size = 20 if twin else self.size
        offsets = TWIN_OFFSETS if twin else (0.,)
        hits = []
        # A lock inside the house only proves a load on the spreader. It
        # cannot justify taking a nearby box out of the displayed inventory.
        for offset in (() if blocked else offsets):
            tx,ty = x+c*offset,y+s*offset
            directed = None if twin else self._discharge(deck,self.hint,tx,ty,c,s)
            hit = directed
            if (deck and not hit and height<deck.row['info']['deckZ']-.35
                    and self.hint.get('type')!='LOAD' and row['motion']['landed']):
                hit = deck.hold_source(tx,ty,size,None if twin else self.hint.get('slot'))
            if not hit and self.hint.get('type') != 'LOAD':
                hit = self.vessels.surface(tx,ty,size,ship=self.hint.get('ship'),
                                           slot=None if twin else self.hint.get('slot'))
            # A connection can start mid-air, or above a truck. Only remove
            # the top box at a compatible observed contact, never a plan.
            if (not hit or hit['slot'] is None or hit['size'] != size
                    or (self.hint.get('schedule') and self.hint['schedule'] != hit['schedule'])
                    or not _near(hit,tx,ty,c,s,bool(directed)) or abs(height-hit['top']) > 1.35
                    or not self.vessels.take(hit)):
                for taken in hits:
                    self.vessels.put(taken)
                hits = []
                break
            hits.append(hit)
        if self.dock and not blocked and not hits and self.hint.get('type')!='DSCH':
            box = self.trucks.take(self.dock,height,size)
            if box:
                self.loads.append((box,0.,None))
                return
        for offset,hit in zip(offsets, hits or [None]*len(offsets)):
            box = self.stacks.fallback(LENGTHS[size], hit['color'] if hit else None)
            self.loads.append((box,offset,hit))

    def _seat(self, row, deck, x, y, height, *, approach=False):
        """Use the same supported position for landed contact and unlock."""
        if (not deck or len(self.loads) != 1 or self.loads[0][2] or not (approach or row['motion']['landed'])
                or self.hint.get('type') == 'DSCH' or self.hint.get('size',self.size) != self.size
                or self.hint.get('schedule') != deck.call or self.hint.get('ship') != deck.row['name']
                or height-HEIGHT < deck.row['info']['deckZ']-.35):
            return None
        target = self.hint.get('slot')
        if target and not str(target).isdigit():
            return None
        return deck.landing(x,y,self.size,height-HEIGHT,int(target) if target else None,
                            row['name'],landed=row['motion']['landed'],approach=approach)

    def _release(self, row, x, y, c, s, height):
        twin = len(self.loads) == 2
        size = 20 if twin else self.size
        deck, footprint = self.vessels.work_deck(x,y,self.size,row['name'],self.hint)
        result = dict(received=row['plc']['received'], count=len(self.loads), slots=[],
                      kind='land' if row['motion']['trolley_m'] <= 14. else 'unmatched')
        if deck:
            result.update(ship=deck.row['name'], schedule=deck.call)
        below_deck = deck and height-HEIGHT < deck.row['info']['deckZ']-.35
        obstruction = self.vessels.bridge_at(x,y,self.size)
        blocked = obstruction and height-HEIGHT < obstruction[0]+BRIDGE_CLEARANCE
        in_hold = (footprint and below_deck and row['motion']['trolley_m'] > 14.
                   and self.hint.get('type') != 'DSCH')
        for box,offset,hit in self.loads:
            tx,ty = x+c*offset,y+s*offset
            if (self.dock and result['kind']=='land' and not deck
                    and self.trucks.place(self.dock,box,result['received'],height)):
                result['truck'] = self.dock.name
                continue
            self.stacks.discard(box)
            if blocked:
                # An unlock inside the model cannot confirm stock or a hatch.
                result.update(kind='unmatched', obstruction=obstruction[1])
                continue
            directed = hit and str(self.hint.get('slot'))==str(hit['slot']).zfill(6)
            if hit and _near(hit,tx,ty,c,s,directed) and abs(height-hit['top']) <= 1.35:
                if self.vessels.put(hit):
                    result.update(kind='returned', ship=hit['ship'], schedule=hit['schedule'])
                    result['slots'].append(str(hit['slot']).zfill(6))
                    if not twin:
                        self.departure = hit
            elif in_hold:
                # Never promote a below-deck transfer to a stack on top of
                # the deck. An active LOAD target is still only a target.
                result['kind'] = 'hold'
                target = self.hint.get('slot')
                if (not twin and self.hint.get('type') == 'LOAD' and str(target).isdigit()
                        and 0 < int(target)%100 < 80 and self.hint.get('size',size) == size):
                    result['target'] = str(target).zfill(6)
            elif result['kind']=='unmatched' and (seat := self._seat(row,deck,tx,ty,height)):
                deck.land(seat,'weathered_blue')
                result.update(kind='deck', slots=[str(seat[4]).zfill(6)])
            elif deck and not below_deck and self.hint.get('type') != 'DSCH':
                slot = self.hint.get('slot') if not twin else None
                call = hit or self.hint
                placed = self.vessels.place(tx,ty,size,hit['color'] if hit else 'weathered_blue',
                                            height-box.height,ship=call.get('ship') or deck.row['name'],slot=slot,
                                            schedule=call.get('schedule') or deck.call,crane=row['name'])
                if placed:
                    result.update(kind='deck', ship=placed['ship'], schedule=placed['schedule'])
                    result['slots'].append(placed['slot'])
        if deck and result['kind'] in ('deck','returned'):
            for code in result['slots']:
                box = deck.boxes.get(int(code))
                if box:
                    bx,by,_,feet,_ = box
                    deck.record_hatch((bx,by,feet),row,'deck',int(code)//10000)
        if result['kind']=='deck':
            # End any preceding cutaway before publishing the unlocked pose.
            self._opening()
            codes = result['slots']
            if deck and codes and all(int(k) in deck.placed for k in codes):
                deck.mark_release(self,x,y,height-HEIGHT,codes)
                self.marker = deck
                result['marker'] = 'slot'
                if not twin:
                    self.departure = deck.hit(deck.placed[int(codes[0])])
        elif in_hold and result['kind'] == 'hold':
            deck.record_hatch(footprint,row,'hold')
            if not twin:
                observed = deck.land_inside(footprint,height)
                if observed:
                    result['observedHold'] = observed
            self._opening(deck,footprint)
            deck.mark_release(self,x,y,height-HEIGHT)
            self.marker = deck
            result['marker'] = 'point'
        elif (deck and not blocked and result['kind']=='unmatched' and row['motion']['landed']
              and self.hint.get('type') != 'DSCH' and not below_deck):
            # Show an observation only. No support, inventory or pickable
            # solid is created, even if there is an outstanding LOAD plan.
            deck.mark_release(self,x,y,height-HEIGHT)
            self.marker = deck
            result['marker'] = 'point'
        self.release = result
        self.loads.clear()
        self.hint = {}

    def bridge_floor(self, motion, x, y, height):
        motion.pop('bridge_guard',None)
        obstacle = self.vessels.bridge_at(x,y,self.size)
        if obstacle:
            top,part,ship = obstacle
            minimum = top+BRIDGE_CLEARANCE+(HEIGHT if self.loads else 0.)
            if height < minimum:
                motion['bridge_guard'] = dict(ship=ship,part=part,top=round(top,3),
                                              minimum=round(minimum,3))
                return minimum
        return None

    def _target(self,row,deck,x,y,c,s,hits):
        """Resolve once from the raw sample, never from a corrected pose."""
        motion = row['motion']
        height = motion['hoist_m']
        if self.departure:
            hit = self.departure
            if (deck and hit['slot'] in deck.boxes and hit['slot'] not in deck.hidden
                    and deck.hit(deck.boxes[hit['slot']])==hit and self.size==hit['size']
                    and _near(hit,x,y,c,s,True) and abs(height-hit['top'])<5.35):
                return hit
            self.departure = None
        if self.dock:
            tx,ty = self.dock.locks
            return dict(x=tx,y=ty,top=self.dock.floor+HEIGHT,truck=self.dock.name)
        if not deck or len(self.loads)>1:
            return None
        if hits:
            hit = hits[0]
            if hit.get('inside'):
                return None
            if (deck.call==hit['schedule'] and deck.row['name']==hit['ship']
                    and _near(hit,x,y,c,s,True)):
                return hit
        elif self.loads:
            seat = self._seat(row,deck,x,y,height,approach=not motion['landed'])
            if seat:
                return deck.hit(seat)
        else:
            hit = self._discharge(deck,row.get('lift') or {},x,y,c,s)
            if hit and height>=hit['top']-1.35:
                return hit

    def _align(self,motion,draw,x,y,c,s,height,delta):
        target = self.target
        motion['alignment'] = None
        motion['deck_contact'] = None
        if not target:
            return x,y
        tolerance = .85 if 'truck' in target else 1.35
        # A single PLC packet may contain both the final approach and the
        # lock edge. The load is already at the seat on that very frame.
        landed = motion['landed'] and abs(motion['hoist_m']-target['top'])<=tolerance
        if not landed and abs(delta)>1.35:
            return x,y
        # Ease off over the first four metres of lift. The raw encoders,
        # vehicle positions and vessel inventory never inherit this offset.
        gap = 0. if landed else abs(height-target['top'])
        t = min(1.,max(0.,(5.35-gap)/4.))
        if not t:
            return x,y
        weight = t*t*(3.-2.*t)
        dx,dy = (target['x']-x)*weight,(target['y']-y)*weight
        along,cross = c*dx+s*dy,c*dy-s*dx
        draw['contact_shift'] = along,cross
        alignment = dict(along=round(along,3),across=round(cross,3))
        if 'truck' in target:
            alignment['truck'] = target['truck']
        else:
            alignment['slot'] = str(target['slot']).zfill(6)
        motion['alignment'] = alignment
        if landed:
            draw['seated'] = True
            motion['deck_contact'] = alignment.get('slot')
        return x+dx,y+dy

    def contact(self, row, draw, x, y, c, s, height):
        motion = row['motion']
        hint = row.get('lift') or {}
        locked = motion['locked']
        if (self.loads and hint.get('ship') and not self.hint.get('type')
                and (not self.hint or (self.hint.get('ship'),self.hint.get('schedule')) ==
                     (hint['ship'],hint.get('schedule')))):
            # A task update may arrive between the truck pickup and release.
            self.hint = hint
        delta = motion['trolley_m']-draw['trolley_m']
        raw_x,raw_y = x-s*delta,y+c*delta
        sample = motion is not self.sample
        if sample:
            self.sample = motion
            self.dock = None
            if self.trucks and motion['trolley_m']<=14. and len(self.loads)<2 and hint.get('count')!=2:
                feet = self.size if self.loads else motion.get('size_ft') or hint.get('size') or self.size
                self.dock = self.trucks.quay_dock(row,raw_x,raw_y,c,s,feet)
        if locked is False and self.loads:
            # The first unlocked sample may also contain the last trolley
            # and hoist readings. Its interpolated CAD pose is still in flight.
            self._release(row,raw_x,raw_y,c,s,motion['hoist_m'])
        if (locked is True and self.loads and self.source == 'default'
                and motion.get('size_ft') in LENGTHS and not any(hit for _,_,hit in self.loads)):
            # We joined a lift before its first valid size sample. Correct a
            # placeholder once without attempting another deck pickup.
            self.size,self.source = motion['size_ft'],'plc'
            for box,_,_ in self.loads:
                self.stacks.discard(box)
            self.loads = [(self.stacks.fallback(LENGTHS[self.size]),0.,None)]
        if not self.loads:
            twin = hint.get('count') == 2 and hint.get('size') == 20
            task_size = 40 if twin else hint.get('size')
            if motion.get('size_ft') in LENGTHS:
                self.size,self.source = motion['size_ft'],'plc'
            elif task_size in LENGTHS:
                self.size,self.source = task_size,'task'
            elif self.size is None:
                self.size,self.source = 20,'default'
            elif self.source != 'default':
                self.source = 'last'
        if sample:
            deck = None
            obstacle = self.vessels.bridge_at(raw_x,raw_y,self.size)
            bottom = motion['hoist_m'] - (HEIGHT if locked or self.loads else 0.)
            blocked = obstacle and bottom < obstacle[0]+BRIDGE_CLEARANCE
            if motion['trolley_m']>14.:
                deck,area = self.vessels.work_deck(raw_x,raw_y,self.size,row['name'],self.hint or hint)
                # A real below-deck contact is evidence even on discharge.
                # An interpolated approach or a cut through old stock is not.
                if (area and not blocked and motion['landed'] is True
                        and motion['hoist_m'] < deck.row['info']['deckZ']-.35):
                    deck.record_hatch(area,row,'entry')
            if locked is True and not self.loads:
                self._pick(row,raw_x,raw_y,c,s,motion['hoist_m'],twin and self.size==40,deck,blocked)
        # Once airborne, a transient zero or conflicting size must not
        # change the box identity, length, or the separation of its locks.
        draw.update(size_ft=self.size, locked=bool(self.loads))
        hits = [hit for _,_,hit in self.loads if hit]
        if sample:
            self.target = None if blocked else self._target(row,deck,raw_x,raw_y,c,s,hits)
        x,y = self._align(motion,draw,x,y,c,s,height,delta)
        motion.update(display_size_ft=self.size, size_source=self.source,
                      load_count=len(self.loads), load='ship' if hits else 'estimated' if self.loads else None,
                      load_slots=[str(hit['slot']).zfill(6) for hit in hits],
                      load_ship=hits[0]['ship'] if hits else None)
        surface = self.vessels.surface(x,y,self.size)
        roof = max(0.,surface['top']) if surface else 0.
        cargo_height = HEIGHT if self.loads else 0.
        deck, footprint = None, None
        if draw['trolley_m'] > 14. and surface:
            deck, footprint = self.vessels.hatch_at(x,y,self.size,row['name'],self.hint or hint)
        # A current crane can descend through a hatch long before crossing
        # deck level. Once the measured bottom is outside the deck pickup
        # tolerance, do not hold the tool on a stale stack for the whole descent.
        # Use the rendered XY for the cut, and keep it open through unlock.
        bottom = height-cargo_height
        seat = motion['deck_contact']
        if seat and deck:
            support = self.target['top']-cargo_height
            if roof > support+.01:
                self._opening(deck,(*footprint,support))
            else:
                self._opening()
        elif deck and (bottom < deck.row['info']['deckZ']-.35
                     or (surface.get('slot') and surface['ship']==deck.row['name'] and bottom < roof-1.35)
                     or (self.hatch is deck and bottom < roof+.10)):
            self._opening(deck,footprint)
        else:
            self._opening()
        if self.release and (row['plc']['received']-self.release['received'] >= 90000 or
                (self.marker and self.marker not in self.vessels.cache.values()) or
                (hint.get('schedule') and self.release.get('schedule') not in (None,hint['schedule']))):
            self._clear_release()
        motion.update(hatch_ship=self.hatch.row['name'] if self.hatch and not seat else None,
                      last_release=self.release)
        floor = self.bridge_floor(motion,x,y,self.target['top'] if draw.get('seated') else height)
        if floor is not None:
            self._opening()
            draw.pop('seated',None)
            motion.update(hatch_ship=None,deck_contact=None)
            return max(floor,roof+cargo_height)
        if draw.get('seated'):
            return self.target['top']
        if self.hatch:
            return max(-20.,self.hatch.hold_top(x,y,self.size)+cargo_height)
        return max(1.,roof + cargo_height)

    def carry(self, row, x, y, c, s, z):
        for box,offset,_ in self.loads:
            self.stacks.carry(box,x+c*offset,y+s*offset,row['yaw'],z-box.height,'qc/'+row['name'])
