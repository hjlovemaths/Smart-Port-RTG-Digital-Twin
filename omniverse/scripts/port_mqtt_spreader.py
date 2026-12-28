"""Render-only crane motion. PLC readings and IECS snapshots are never edited."""
import math

BOX_LENGTH = {20: 6.058, 40: 12.192, 45: 13.716}
TOOL_LENGTH = {20: 6.19, 40: 12.32, 45: 13.82}
ROW_CAPTURE_M = .25
LANDED_ROW_CAPTURE_M = .55
PICKUP_RADIUS_M = .30
CONTACT_HEIGHT_M = 1.25
RECENT_CONTACT_S = 1.
RTG_HOLD_MS = 6000
QC_LOAD_HOLD_MS = 4000
QC_BAD_SAMPLE_MS = 1000


def _feet(box):
    return 20 if box.length < 9 else 45 if box.length > 13 else 40


def _location(box):
    bay, rest = divmod(box.slot, 100)
    return dict(block=box.block, bay=bay, row=rest//10, level=rest%10)


def verified_landing(stacks, pose, bay, now):
    """Extra evidence for a biased backup fix, independent of the drawn crane."""
    from port_mqtt_motion import feedback
    motion = feedback(pose, now)
    if not motion or motion['state'] != 'ready' or not motion['landed'] or not motion['size_ft']:
        return None
    from port_mqtt_rtg_motion import ROWS_M, TROLLEY_STACK_STOPS_M
    block = pose['site'][5:]
    yard = stacks.yards.get(block)
    if not yard or bay not in yard.bays:
        return None
    stops = TROLLEY_STACK_STOPS_M.get(block, ROWS_M)
    reading = motion['trolley_m']
    i = min(range(len(stops)), key=lambda n: abs(reading-stops[n]))
    lane = 6-i
    if abs(reading-stops[i]) > LANDED_ROW_CAPTURE_M or lane not in yard.lanes:
        return None
    x, y, _ = yard.at(bay, lane)
    box = stacks.nearest(x, y, yard.yaw)
    if (box and box.real and box.block == block and box.slot//10 == bay*10+lane
            and _feet(box) == motion['size_ft'] and abs(motion['hoist_m']+.112-box.top) < CONTACT_HEIGHT_M
            and stacks.roof(x, y, yard.yaw, box.length)[1] is box):
        return lane
    return None


class SpreaderDrive:
    def __init__(self, rig, stacks, vessels=None, trucks=None):
        self.rig = rig
        self.stacks = stacks
        self.trucks = trucks if vessels is None else None
        self.dock = None
        self.pending_truck = None
        self.quay = None
        if vessels is not None:
            from port_mqtt_qc_cargo import QuayCargo
            self.quay = QuayCargo(stacks, vessels, trucks)
        self.load = self.target = self.row = None
        self.display = None
        self.pending_draw = None
        self.drawn_contact = None
        self.started = self.last_tick = self.last_sample = 0.
        self.moving = False
        self.origin = None
        self.last_pose = None
        self.last_release = self.trend = None
        self.candidate = self.size_ft = self.waiting_since = None
        self.velocity = self.start_velocity = (0.,0.)
        self.axis_stamp = self.axis_target = None
        self.deck_offset = 0.

    def reset(self):
        self.pending_draw = None
        self.drawn_contact = None
        self.dock = None
        self.pending_truck = None
        if self.quay:
            self.quay.reset()
        if self.load is not None:
            self.stacks.restore(self.load)
        self.load = self.target = self.display = self.row = None
        self.last_pose = None
        self.last_release = self.trend = None
        self.moving = False
        self.last_tick = 0.
        self.candidate = self.size_ft = self.waiting_since = None
        self.velocity = self.start_velocity = (0.,0.)
        self.axis_stamp = self.axis_target = None
        self.deck_offset = 0.

    def _can_hold(self, row, now, bad_sample=False):
        if not self.last_pose or row.get('pin') or not row.get('site'):
            return False
        # Both loaded and empty tools can lose one snapshot around the
        # 3 s freshness boundary. Never extend the original PLC deadline.
        if (self.quay and not self.quay.loads and not bad_sample and
                (not self.row or (self.row.get('motion') or {}).get('locked') is not False)):
            return False
        name, site, received, _, _ = self.last_pose
        limit = QC_LOAD_HOLD_MS if self.quay else RTG_HOLD_MS
        if bad_sample:
            limit = QC_BAD_SAMPLE_MS
        return (row['model'] == ('QC' if self.quay else 'RTG')
                and row['name'] == name and row['site'] == site
                and 0 <= int(now*1000)-received < limit)

    def hold(self, row, now, reason=None):
        """Keep the last drawn axes during a short gap, without replaying PLC edges."""
        if not self._can_hold(row, now, bad_sample=bool(reason)):
            return False
        name, site, received, local_x, local_y = self.last_pose
        if self.pending_draw is not None:
            self.rig.update(self.pending_draw)
            self.pending_draw = None
            self.drawn_contact = None
        # Stop any unfinished interpolation. The next sample starts at the
        # visible pose. Neither polling nor drawing extends the PLC deadline.
        self.moving = False
        self.velocity = self.start_velocity = (0.,0.)
        self.target = self.origin = self.display
        self.last_tick = now
        row['motion'] = dict(state='held', site=site, received=received, display_z=round(self.last_z, 3))
        if reason:
            row['motion']['hold_reason'] = reason
        if self.load or self.quay:
            # The CAD follows its parent gantry, but cargo lives in world space.
            angle = math.radians(row['yaw'])
            c, s = math.cos(angle), math.sin(angle)
            x = row['x'] + c*local_x - s*local_y
            y = row['y'] + s*local_x + c*local_y
            if self.quay:
                # Keep reporting the guard against the held uncorrected height.
                # A gap can raise the display floor but cannot initiate a descent.
                floor = self.quay.bridge_floor(row['motion'],x,y,min(self.last_z,self.display[1]))
                if floor is not None and floor>self.last_z:
                    # During short PLC gaps the held tool still moves with its
                    # gantry. Raise both mesh and box without replaying a lock.
                    draw = dict(self.row['motion'],size_ft=self.quay.size,locked=bool(self.quay.loads),
                                trolley_m=local_y,hoist_m=floor,contact_shift=(local_x-self.rig.contact_x,0.))
                    self.rig.update(draw)
                    self.last_z = floor
                    row['motion']['display_z'] = round(floor,3)
                if floor is not None:
                    row['motion']['constrained'] = True
                self.quay.carry(row,x,y,c,s,self.last_z)
                row['motion'].update(contact_x=x,contact_y=y,load='held' if self.quay.loads else None,
                                     load_count=len(self.quay.loads))
            else:
                self.stacks.carry(self.load, x, y, row['yaw'], self.last_z-self.load.height, owner='rtg/'+name)
                row['motion']['load'] = 'yard' if self.load.real else 'estimated'
        return True

    def _row_target(self, row, drive, raw):
        """Correct only the displayed trolley, in this yard's encoder frame."""
        reading = drive['trolley_m']
        if (not row.get('alignedBay') or len(self.rig.guide) < 7
                or 'lane_reading_m' in drive or 'trolley_direction' in drive):
            return reading
        # The last six stops are R6..R1. Never treat the lane as a stack.
        index, (stop, center) = min(enumerate(self.rig.guide[-6:]),
                                   key=lambda item: abs(item[1][0]-reading))
        distance = abs(stop-reading)
        if distance <= ROW_CAPTURE_M or (row.get('landingRow') == 6-index and distance <= LANDED_ROW_CAPTURE_M):
            drive.update(aligned_row=6-index, row_adjustment_m=round(center-raw[1], 3))
            return stop
        if distance >= 2*ROW_CAPTURE_M:
            return reading
        # Blend out at the edge so a passing trolley cannot jump a quarter metre.
        target = reading + (stop-reading)*(2-distance/ROW_CAPTURE_M)
        corrected = self.rig.contact(dict(drive, trolley_m=target))
        drive['row_adjustment_m'] = round(corrected[1]-raw[1], 3)
        return target

    def accept(self, row, drive, now, batch=None):
        # Preserve the full PLC trajectory. QuayCargo checks the matching
        # hatch before permitting a rendered pose below the normal floor.
        if self.quay and drive:
            drive = dict(drive, hatch_travel=True)
        raw = self.rig.contact(drive) if drive else None
        if raw is None:
            # A single corrupt PID 12 word must not unload the crane and
            # snap the tool to its parked CAD transform. Do not consume its
            # lock edge. Only a valid reading can extend the deadline.
            if self.quay:
                reason = 'limits' if drive else (row.get('motion') or {}).get('state')
                if reason in ('invalid','disagree','limits') and self.hold(row,now,reason):
                    return False
            self.reset()
            return self.rig.update(None)
        if self.row and (self.row['motion']['site'] != drive['site'] or
                         (now-self.last_sample >= 3. and not self._can_hold(row, now))):
            self.reset()
        if not self.quay and self.row:
            # Compare consecutive raw samples, never interpolated screen poses.
            stamp = row['plc']['received']
            before = self.row['motion']
            if 0 < stamp-self.row['plc']['received'] < 3000 and before.get('state') == 'live':
                dz = drive['hoist_m']-before['hoist_m']
                if abs(dz) >= .04:
                    self.trend = stamp, 'up' if dz > 0 else 'down'
                elif abs(drive['trolley_m']-before['trolley_m']) >= .04:
                    self.trend = stamp, 'across'
            if self.trend and 0 <= stamp-self.trend[0] < 900 and not drive['landed']:
                drive['travel'] = self.trend[1]
        trolley = drive['trolley_m'] if self.quay else self._row_target(row, drive, raw)
        if self.trucks:
            self.dock = self.trucks.align(row,drive,self.rig,self.load,now)
            if self.dock:
                trolley = self.dock.reading
        axes = (trolley, drive['hoist_m'])
        if axes != self.target:
            self.origin = self.display or axes
            self.target = axes
            self.started = now
            if self.quay:
                # The collector can publish the same PLC sample several
                # times. Only a new PLC timestamp advances the source clock.
                stamp = row['plc']['received']
                interval = (stamp-self.axis_stamp)/1000 if self.axis_stamp is not None else 0.
                dy,dz = (abs(a-b) for a,b in zip(axes,self.origin))
                self.duration = max(.45, min(.8,interval), min(1.5,max(dy/8.,dz/4.)))
                # Compare two raw positions, not an eased pose to a new
                # packet. A burst after a gap must not snap the trolley.
                limit = 6. if drive.get('landed') else max(6.,min(12.,interval*7.))
                if self.axis_target and max(abs(a-b) for a,b in zip(axes,self.axis_target))>limit:
                    self.origin = axes
                self.axis_target = axes
                self.start_velocity = self.velocity
            else:
                self.duration = min(.35, max(.20, (now-self.last_sample)*1.15))
                if max(abs(a-b) for a,b in zip(axes, self.origin)) > 6.:
                    self.origin = axes
        if self.quay:
            self.axis_stamp = row['plc']['received']
        # A lock/landing can arrive with the final encoder sample. Do not pick
        # the previous row while the viewer is still interpolating toward it.
        if (not self.quay and (drive.get('aligned_row') or self.dock) and
                (drive['landed'] or (drive['locked'] is not None and drive['locked'] != bool(self.load)))):
            self.origin = (trolley, self.origin[1])
        self.last_sample = now
        self.row = row
        return self.step(now, batch)

    def step(self, now, batch=None, *, defer_geometry=False, pixel_scale=None):
        row = self.row
        motion = row['motion']
        t = min(1., max(0., (now-self.started)/self.duration))
        self.moving = t < 1. and self.origin != self.target
        if self.quay and self.moving:
            # Monotone cubic interpolation. Match the incoming speed on a
            # continuous run, brake at a reversal and never pass a measured
            # endpoint. This is display-only: contact() still gets raw axes.
            position,velocity = [],[]
            for a,b,speed in zip(self.origin,self.target,self.start_velocity):
                span = b-a
                slope = max(0.,min(2.5,speed*self.duration/span)) if span else 0.
                position.append(a+span*t*(1.+(slope-1.)*(1.-t)**2))
                velocity.append(span/self.duration*(1.+(slope-1.)*(1.-t)*(1.-3.*t)))
            self.display,self.velocity = tuple(position),tuple(velocity)
        elif self.moving:
            self.display = tuple(a+(b-a)*t for a,b in zip(self.origin, self.target))
        else:
            self.display,self.velocity = self.target,(0.,0.)
        draw = dict(motion, trolley_m=self.display[0], hoist_m=self.display[1])
        if self.quay:
            draw.update(hatch_travel=True)
            if draw['trolley_m'] <= 14.:
                draw['hoist_m'] = max(1., draw['hoist_m'])
        local_x, local_y, rail, ceiling = self.rig.contact(draw)
        angle = math.radians(row['yaw'])
        c, s = math.cos(angle), math.sin(angle)
        x = row['x'] + c*local_x - s*local_y
        y = row['y'] + s*local_x + c*local_y
        yaw = row['yaw']
        height = rail + self.display[1]
        stacks = self.stacks
        if self.quay:
            minimum = self.quay.contact(row,draw,x,y,c,s,height)
            along,cross = draw.get('contact_shift',(0.,0.))
            local_x,local_y = local_x+along,local_y+cross
            x,y = x+c*along-s*cross,y+s*along+c*cross
        else:
            minimum = self._yard_contact(motion, draw, x, y, yaw, rail+motion['hoist_m'], now)
        # Raise immediately on a new obstruction; ease the descent past an edge.
        # A repeated, elevated landed stop is local to this interchange.
        # Ease onto the verified chassis, then ease the offset out during
        # lift-off. All contact tests still use the measured axes.
        if self.quay and (self.deck_offset or draw.get('deck_offset')):
            elapsed = max(0.,now-self.last_tick)
            self.deck_offset = max(draw.get('deck_offset',0.),self.deck_offset-3.*elapsed)
            height -= self.deck_offset
        z = max(height, minimum)
        seated = (not self.quay and motion['landed'] and (self.candidate or self.load or self.dock)
                  and minimum > rail
                  and abs(rail+motion['hoist_m']-minimum) < CONTACT_HEIGHT_M)
        if self.quay and draw.get('seated'):
            # Start the next lift at the final raw reading, not an earlier
            # intermediate sample still in flight when contact was reported.
            self.origin = self.display = self.target
            self.velocity = (0.,0.)
            self.moving = False
            seated = True
        if seated:
            z = minimum
            if draw.get('deck_offset') and self.quay.loads and self.last_tick:
                z = max(z,self.last_z-4.*max(0.,now-self.last_tick))
                self.moving = z>minimum+.0001
        elif self.last_tick and self.last_tick <= now and self.last_z > z:
            z = max(z, self.last_z - 4.*(now-self.last_tick))
            self.moving |= z > max(height, minimum)+.0001
        if self.deck_offset and not draw.get('deck_offset'):
            self.moving = True
        if minimum > rail+ceiling:
            # Never ask a rig to extend beyond the suspension geometry.
            self.reset()
            motion['state'] = 'limits'
            return self.rig.update(None)
        draw['hoist_m'] = min(z-rail, ceiling)
        self.last_z, self.last_tick = z, now
        # Only skip intermediate USD geometry. Still resolve contacts, locks,
        # collision floors and loads every tick. A snapshot, final pose, hold
        # or return to view always publishes the latest tool and rope mesh.
        contact = local_x, local_y, z
        if pixel_scale and self.drawn_contact and not self.quay and not self.dock:
            # In an aerial shot, merge subpixel travel of an empty tool.
            # Recheck the floor and the displacement from the actual mesh,
            # not the last intermediate sample. Publish every contact.
            mpp = pixel_scale[0]*x + pixel_scale[1]*y + pixel_scale[2]
            if (mpp > .4 and not motion['landed'] and min(z, self.drawn_contact[2]) > minimum+.05
                    and math.dist(contact, self.drawn_contact) < .30*mpp):
                defer_geometry = True
        if defer_geometry and self.moving and not seated and not self.load and not (self.quay and self.quay.loads):
            self.pending_draw = draw
            active = True
        else:
            self.pending_draw = None
            active = self.rig.update(draw, batch)
            self.drawn_contact = contact if active else None
        self.last_pose = (row['name'], motion['site'], row['plc']['received'],
                          local_x, local_y) if active else None
        if self.quay:
            if active:
                self.quay.carry(row,x,y,c,s,z)
            motion.update(contact_x=x,contact_y=y,below_deck=bool(motion.get('hatch_ship')) or motion['hoist_m'] < 1.)
        else:
            if active and self.load:
                stacks.carry(self.load, x, y, yaw, z-self.load.height, owner='rtg/'+row['name'])
                if self.load.real:
                    motion['load_origin'] = _location(self.load)
            motion['load'] = ('yard' if self.load.real else 'estimated') if self.load else None
        motion.update(display_z=round(z, 3),
                      constrained=bool(seated) or minimum > height+.001)
        return active

    def _matches(self, box, motion, x, y, height):
        if not box or math.hypot(box.x-x, box.y-y) > PICKUP_RADIUS_M:
            return False
        bay = self.row.get('reportedBay')
        if box.real and (motion['site'] != 'Yard_'+box.block or (bay and bay != box.slot//100)):
            return False
        return (motion.get('size_ft') in (None, _feet(box)) and abs(height-box.top) < CONTACT_HEIGHT_M)

    def _yard_contact(self, motion, draw, x, y, yaw, height, now):
        stacks = self.stacks
        locked = motion['locked']
        feet = motion.get('size_ft') or self.size_ft or 40
        source = 'plc' if motion.get('size_ft') else 'last' if self.size_ft else 'default'
        if self.candidate:
            box, stamp = self.candidate
            if not 0 <= now-stamp <= RECENT_CONTACT_S or not self._matches(box, motion, x, y, height):
                self.candidate = None
        # A stop and a lock may share a packet. Give the existing gantry
        # interpolation a short time to reach its verified bay before deciding
        # whether the load is real or estimated.
        if locked is True and self.load is None and self.row.get('dockingBay'):
            if self.waiting_since is None:
                self.waiting_since = now
        else:
            self.waiting_since = None
        waiting = self.waiting_since is not None and now-self.waiting_since < 1.1
        if locked is True and self.load is None and not waiting:
            self.pending_truck = None
            self.last_release = None
            if self.dock:
                self.load = self.trucks.take(self.dock,height,feet)
            # The previous contact may already have disappeared from IECS.
            # Never take the newly exposed box one tier below it.
            if self.load is None and self.candidate and stacks.take_recent(self.candidate[0]):
                self.load = self.candidate[0]
            self.candidate = None
            box = stacks.nearest(x, y, yaw) if self.load is None else None
            if self._matches(box, motion, x, y, height) and stacks.take(box):
                self.load = box
            if self.load is None:
                self.load = stacks.fallback(BOX_LENGTH[feet])
        elif locked is False and self.load is not None:
            # A vehicle/ship transfer outside mapped slots must not leave a
            # floating container in the yard. The next IECS poll is authoritative.
            received = self.row['plc']['received']
            on_deck = self.dock and self.trucks.place(self.dock,self.load,received,height)
            placed = None if on_deck else stacks.place(self.load, x, y, yaw, max(0., height-self.load.height))
            self.last_release = dict(received=self.row['plc']['received'],
                                     origin=_location(self.load) if self.load.real else None,
                                     destination=_location(placed) if placed else None)
            if on_deck:
                self.last_release['truck'] = self.dock.name
            elif (not placed and self.trucks and not self.dock and self.rig.guide
                  and abs(motion['trolley_m']-self.rig.guide[0][0])<=1.05
                  and .8 < height-self.load.height < 2.8):
                # A position batch can trail the PLC edge. Hold only the
                # identity and original release pose, never a floating box.
                self.pending_truck = self.load,x,y,height
                self.last_release['lane'] = True
            self.load = None
        if self.pending_truck:
            box,px,py,z = self.pending_truck
            received = self.last_release['received']
            if (now-received/1000 > 6. or math.hypot(x-px,y-py)>1.35 or locked is True):
                self.pending_truck = None
            elif (self.dock and locked is False and feet==_feet(box)
                  and self.trucks.place(self.dock,box,received,z)):
                self.last_release = dict(self.last_release,truck=self.dock.name)
                self.pending_truck = None
        if self.last_release and 0 <= self.row['plc']['received']-self.last_release['received'] < 90000:
            motion['yard_release'] = self.last_release
        # An unknown twistlock code during transition is not an unlock.
        draw['locked'] = self.load is not None
        if self.load:
            feet = _feet(self.load)
            if feet != motion.get('size_ft'):
                source = 'load'
        if motion.get('size_ft') or self.load:
            self.size_ft = feet
        draw['size_ft'] = feet if feet in self.rig.sizes else 40
        motion.update(display_size_ft=draw['size_ft'], size_source=source if feet == draw['size_ft'] else 'default')
        length = max(TOOL_LENGTH[draw['size_ft']], self.load.length if self.load else 0.)
        roof, hit = stacks.roof(x, y, yaw, length)
        if self.dock and abs(draw['trolley_m']-self.dock.reading)<.05:
            cargo = self.trucks.at(self.dock)
            # A vehicle report can lead the PLC unlock. It describes the same
            # incoming box, not a second container below the carried load.
            occupied = (cargo and abs(cargo.dock.center-self.dock.center)<.2
                        and not (self.load and cargo.source!='handoff'))
            roof = max(roof,self.dock.floor+(cargo.box.height if occupied else 0.))
        if not self.load and hit and hit.real and self._matches(hit, motion, x, y, height):
            self.candidate = hit, min(now, self.row['plc']['received']/1000)
        return max(0., roof) + (self.load.height if self.load else 0.)
