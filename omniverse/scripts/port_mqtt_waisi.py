"""Survey registration and reversible removal of Waisi's demonstration fleet."""
import math
import time
from pxr import Sdf
from waigaoqiao_runtime import is_waigaoqiao_kit, parse_bay_id, yard_records

# Keep the original buildings, stacks, vessels, parking pavement and lighting.
DEMO_ROOTS = (
    'SurveyYardRTGs', 'ImportedCranes', 'ParkedYardTrucks', 'SmartPortEquipmentLabels',
    'SoutheastParking/TruckFleet', 'SoutheastParking/AGVFleet',
    'SoutheastParking/TruckNumberPaint', 'SoutheastParking/AGVNumberPaint',
)

# Adjacent reported bay centres are about 3.25 m apart. Keep a gap around
# the midpoint so a stale slot cannot pull a moving crane into the next bay.
BAY_CAPTURE_M = 1.25
# A confirmed stock contact disambiguates adjacent short and long bays.
LANDED_CAPTURE_M = 2.25
_CELL_M = 48.
_CAMERA_SIDE_M = 21.
_CAMERA_END_M = 12.
# Half of the 21.8 m wheel envelope used by PortClearance.equipment.
_QC_HALF_FOOT = 10.9


def _cell_span(origin, along, across, lo, hi):
    start, end = sorted((origin + along*lo, origin + along*hi))
    # Pad only the search bounds for floating point error at a cell edge.
    margin = abs(across)*_CAMERA_SIDE_M + .001
    return range(math.floor((start-margin)/_CELL_M), math.floor((end+margin)/_CELL_M)+1)


def _yard_cells(guides):
    """Index the whole camera corridor, including both sides of each diagonal rail."""
    cells = {}
    for guide in guides:
        _, (x, y), (a, b), (lo, hi) = guide
        # Fall back to the exact scan for a malformed, non-unit survey axis.
        if not math.isclose(a*a + b*b, 1.) or not all(map(math.isfinite, (x, y, lo, hi))):
            return None
        lo, hi = lo - _CAMERA_END_M, hi + _CAMERA_END_M
        xs, ys = _cell_span(x, a, b, lo, hi), _cell_span(y, b, a, lo, hi)
        for i in xs:
            for j in ys:
                cells.setdefault((i, j), []).append(guide)
    return cells


class _Gantry:
    """One crane on one surveyed rail. Only the displayed station is filtered."""
    def __init__(self, site, station, now):
        self.site, self.station, self.seen = site, station, now
        self.direct = None
        self.fallback = None
        self.observation = self.landing = None
        self.stamp = self.source = None
        self.aligned_bay = None

    def stopped(self, pose, station, stock, sample_time):
        info = pose['info']
        source = info['positionSource']
        slot, stamp = pose.get('slot'), pose.get('timestamp')
        running, state = info.get('mgRunning'), info.get('gantryState')
        if (not slot or info.get('positionConflict') or
                any(str(v) == '1' for v in (running, state, info.get('moveBayStatus')))):
            self.observation = self.landing = None
            return False
        # A snapshot can repeat the same monitor packet many times. Require
        # distinct transmitter timestamps before inferring a stationary fix.
        if (not self.observation or self.observation[:2] != (source, slot)
                or abs(station-self.observation[2]) > .12):
            self.observation = source, slot, station, stamp
            self.landing = None
        first = self.observation[3]
        stable = (source == 'monitor_realMsg' and first is not None and stamp is not None
                  and stamp > first and pose.get('plc') is not None)
        if stock and pose.get('plc') and pose.get('reportedBay') and sample_time is not None:
            from port_mqtt_spreader import verified_landing
            lane = verified_landing(stock, pose, pose['reportedBay'], sample_time)
            if lane:
                self.landing = lane
        return (str(running) == '0' or (running is None and str(state) == '0')
                or (running is None and state is None and (stable or self.landing is not None)))

    def update(self, row, station, now, docking=False):
        info = row['info']
        slot = row.get('slot')
        target = station
        if info['positionSource'] == 'device_state':
            stopped = str(info.get('mgRunning')) == '0'
            if not docking and stopped and self.direct and slot == self.direct[1] and abs(station-self.station) < .12:
                target = self.station
            self.direct = now, slot, target
            self.fallback = None
        elif self.direct:
            # The monitor uses a different reference point and lags while
            # travelling. Do not treat its first absolute fix as a displacement.
            last, bay, anchor = self.direct
            if self.fallback is None:
                self.fallback = station
            # At bay boundaries the older packet can still name the previous bay.
            if now-last <= 1.25 and abs(station-anchor) <= 6. and (not docking or slot != bay):
                target = anchor
            elif not docking and slot and slot == bay and abs(station-anchor) <= 6.:
                travel = station-self.fallback
                if now-last <= 12. and abs(travel) < .15:
                    target = anchor
                elif now-last <= 12.:
                    target = anchor+travel
        # Ease a sustained source change back to its absolute location. The
        # budget uses Kit time, independent of the two transmitters' clocks.
        step = min(.75, 2.5*max(0., now-self.seen))
        self.station += max(-step, min(step, target-self.station))
        self.seen = now
        return self.station


def mask_demo_fleet(session):
    """Keep the parked fleet out of Fabric from the first frame."""
    mask = Sdf.Layer.CreateAnonymous('production-mask.usda')
    for name in DEMO_ROOTS:
        Sdf.CreatePrimInLayer(mask, '/World/'+name).active = False
    session.subLayerPaths.insert(0, mask.identifier)
    return mask


class Survey:
    def __init__(self, stage, fleet_mask=None):
        self.session = stage.GetSessionLayer()
        self.mask = None
        self.guides = {'RTG': [], 'QC': []}
        self._rtg_by_site = {}
        self._cells = {}
        self.yards = {}
        self.gantries = {}
        self.surface = None
        if not is_waigaoqiao_kit(stage):
            return
        for yard in yard_records(stage):
            tracks = yard.GetAttribute('iecs:wheelTrackCenters').Get()
            axis = yard.GetAttribute('iecs:yardAxisEastNorth').Get()
            limits = yard.GetAttribute('iecs:reachableGantryCenterStationRangeM').Get()
            if not (tracks and len(tracks)==2 and axis and limits):
                continue
            gauge = (tracks[1]-tracks[0]).GetLength()
            if min(abs(gauge - 24.15), abs(gauge - 23.47)) > .002:
                continue
            origin = (tracks[0]+tracks[1])*.5
            axis = axis.GetNormalized()
            lane = yard.GetAttribute('iecs:truckLaneCenter').Get()
            if lane is None:
                continue
            lane_offset = (lane[1]-origin[1])*axis[0] - (lane[0]-origin[0])*axis[1]
            numbers = yard.GetAttribute('iecs:bayNumbers').Get()
            centers = yard.GetAttribute('iecs:bayCentersENU').Get()
            stations = {n: (p[0]-origin[0])*axis[0] + (p[1]-origin[1])*axis[1]
                        for n,p in zip(numbers or (),centers or ())}
            allowance = yard.GetAttribute('iecs:gantryEndHardwareAllowanceM').Get() or 0.
            site = yard.GetName()
            self.yards[site] = (lane_offset, gauge/2, stations, allowance)
            self.guides['RTG'].append((site, origin, axis, limits))
            # Keep the original Gf guides for CAD users. Registration needs
            # just their planar coordinates, read once per stage.
            self._rtg_by_site[site] = (site, (origin[0], origin[1]),
                                       (axis[0], axis[1]), (limits[0], limits[1]))
        self._cells = _yard_cells(self._rtg_by_site.values())
        rails = stage.GetPrimAtPath('/World/WaigaoqiaoProjectRails')
        points = rails.GetAttribute('points').Get() if rails else None
        if points and len(points)==4:
            start, end = (points[0]+points[2])*.5, (points[1]+points[3])*.5
            vector = end-start
            self.guides['QC'].append(('quay',start,vector.GetNormalized(),(0,vector.GetLength())))
        # The mask is detached on exit. Never change the original prim specs.
        self.mask = fleet_mask or mask_demo_fleet(self.session)

    def _nearby(self, row):
        if not self._rtg_by_site:
            return ()
        x, y = row['x'], row['y']
        if self._cells is None or not (math.isfinite(x) and math.isfinite(y)):
            return self._rtg_by_site.values()
        return self._cells.get((math.floor(x/_CELL_M), math.floor(y/_CELL_M)), ())

    def register(self, row, now=None, *, stock=None, sample_time=None):
        if row['kind'] == 'vehicle':
            if row.get('display'):
                # Preserve the measured pose separately from the filtered
                # lane and cab sign. Do not edit the shared MQTT record.
                observed = row
                row = dict(row, **row['display'])
                if row.get('model') in ('ITK','OTK') and 'yaw' in observed:
                    row['_roadFix'] = observed['x'],observed['y'],observed['yaw']
                if row.get('model')=='AIV' and row.get('quay'):
                    row['_quayFix'] = observed['x'],observed['y']
                if row.get('pin') or not row.get('source'):
                    row['good'] = False
            # Identify yard traffic without snapping trucks to RTG rails.
            for _, (x, y), (a, b), (lo, hi) in self._nearby(row):
                dx, dy = row['x']-x, row['y']-y
                if (abs(dy*a - dx*b) < _CAMERA_SIDE_M and
                        lo-_CAMERA_END_M <= dx*a + dy*b <= hi+_CAMERA_END_M):
                    return dict(row, in_yard=True)
            return row
        if row['model'] == 'RTG' and self.mask:
            return self.register_rtg(row, time.monotonic() if now is None else now, stock,
                                     time.time() if sample_time is None else sample_time)
        if row['model']=='QC' and self.guides['QC']:
            return self.register_quay(row)
        return row

    def register_quay(self, row):
        site, origin, axis, (lo, hi) = self.guides['QC'][0]
        dx, dy = row['x']-origin[0], row['y']-origin[1]
        along = dx*axis[0] + dy*axis[1]
        cross = dy*axis[0] - dx*axis[1]
        # Preserve the report for diagnostics. A missed track must not create
        # a free-standing crane at the raw GPS pose or pile rigs at an end.
        excess = max(lo-along,along-hi,0.)
        if excess or abs(cross)>5.5 or min(along-lo,hi-along)<_QC_HALF_FOOT:
            reason = 'quay_end' if excess else 'quay_side' if abs(cross)>5.5 else 'quay_wheels'
            # Rear berths have no registered rail in this stage. Keep a warning
            # pin when both wheel assemblies still have actual deck support.
            yaw = math.radians(row['yaw'])
            supported = bool(self.surface and self.surface.slabs) and all(
                self.surface.supports(row['x']-math.sin(yaw)*side, row['y']+math.cos(yaw)*side,
                                      row['yaw'], 2*_QC_HALF_FOOT, 1.62)
                for side in (-14.18,14.18))
            return dict(row, good=False, offSurface=not supported, pin=supported, issue=reason,
                        railOverrun=round(excess,2), railOffset=round(cross,2))
        return dict(row, site=site, offset=round(cross,3), railStation=round(along-lo,3),
                    x=origin[0]+axis[0]*along, y=origin[1]+axis[1]*along,
                    yaw=math.degrees(math.atan2(axis[1],axis[0]))%360)

    def register_rtg(self, row, now, stock=None, sample_time=None):
        try:
            area, bay = parse_bay_id(row.get('slot'))
            reported = 'Yard_' + area
        except ValueError:
            reported = bay = None
        if reported and reported not in self.yards:
            self.gantries.pop(row.get('name'), None)
            return dict(row, good=False, pin=True, issue='no_track')
        matches = []
        # Only a confirmed bay can permit a wider offset or end overrun.
        # Unreported cranes must fall inside the narrower surveyed rail.
        guides = (self._rtg_by_site[reported],) if reported else self._nearby(row)
        for site, origin, axis, limits in guides:
            lane, half_gauge, stations, allowance = self.yards[site]
            dx, dy = row['x']-origin[0], row['y']-origin[1]
            along = dx*axis[0] + dy*axis[1]
            cross = dy*axis[0] - dx*axis[1]
            station = min(limits[1], max(limits[0], along))
            # Some fixes coincide with the truck lane or one wheel track.
            # Require both the reported slot and a matching surveyed line
            # before accepting a larger displacement or a small end overrun.
            confirmed = bay in stations and abs(stations[bay]-along) <= 5.5
            if station != along and (not confirmed or abs(station-along) > allowance):
                continue
            if abs(cross) > 5.5 and not (
                    confirmed and min(abs(cross-lane), abs(abs(cross)-half_gauge)) <= .75):
                continue
            # The CAD's roadside equipment faces local -Y. Facing yards
            # alternate which side carries the truck lane.
            yaw = math.degrees(math.atan2(axis[1],axis[0])) + (180 if lane > 0 else 0)
            pose = dict(row, site=site, offset=round(cross,3),
                        x=origin[0]+axis[0]*station, y=origin[1]+axis[1]*station, yaw=yaw%360)
            if reported:
                pose['reportedBay'] = bay
            if abs(half_gauge*2-23.47) <= .002:
                pose['template'] = 'RTG1C'
            if station != along:
                pose['end_adjust'] = round(station-along,3)
            matches.append((pose, origin, axis, limits, station))
        if len(matches) == 1:
            pose, origin, axis, limits, station = matches[0]
            # Distance along the surveyed wheel track, distinct from the
            # transverse correction stored in offset.
            pose['railStation'] = round(station-limits[0], 3)
            key = row.get('name')
            if key and row.get('info', {}).get('positionSource') in ('device_state', 'monitor_realMsg'):
                track = self.gantries.get(key)
                initial = not track or track.site != pose['site'] or not 0 <= now-track.seen < 8.
                if initial:
                    track = self.gantries[key] = _Gantry(pose['site'], station, now)
                stamp, source = row.get('timestamp'), row['info']['positionSource']
                # H240: a single delayed monitor fix may be several bays
                # behind. Replaying it every frame must not drive the crane
                # backwards or re-enable docking at an old pickup position.
                if (stamp is not None and track.stamp is not None and
                        (stamp < track.stamp or (stamp == track.stamp and
                         source == 'monitor_realMsg' and track.source == 'device_state'))):
                    pose.update(x=origin[0]+axis[0]*track.station, y=origin[1]+axis[1]*track.station,
                                railStation=round(track.station-limits[0], 3),
                                gantryAdjustment=round(track.station-station,3),
                                info=dict(pose['info'], trackingState='stale'))
                    pose.pop('reportedBay', None)
                    if track.aligned_bay is not None:
                        pose['alignedBay'] = pose['reportedBay'] = track.aligned_bay
                    return pose
                track.stamp, track.source = stamp, source
                stopped = track.stopped(pose, station, stock, sample_time)
                center = self.yards[pose['site']][2].get(bay)
                capture = LANDED_CAPTURE_M if track.landing else BAY_CAPTURE_M
                docking = (center is not None and limits[0] <= center <= limits[1]
                           and 'end_adjust' not in pose and abs(center-station) <= capture and stopped)
                target = center if docking else station
                if initial:
                    track.station = target
                filtered = track.update(row, target, now, docking)
                track.station = min(limits[1], max(limits[0], filtered))
                pose.update(x=origin[0]+axis[0]*track.station, y=origin[1]+axis[1]*track.station,
                            railStation=round(track.station-limits[0], 3),
                            gantryAdjustment=round(track.station-station, 3))
                # When the backup fixes use a different origin, an existing
                # direct anchor may still be holding exactly this same bay.
                if (center is not None and abs(track.station-center) < .001
                        and (docking or (stopped and track.direct
                                         and track.direct[1] == row.get('slot')))):
                    pose['alignedBay'] = bay
                    if track.landing:
                        pose['landingRow'] = track.landing
                elif docking:
                    pose['dockingBay'] = bay
                track.aligned_bay = pose.get('alignedBay')
            return pose
        self.gantries.pop(row.get('name'), None)
        return dict(row, good=False, pin=True, issue='unresolved')

    def close(self):
        if self.mask and self.mask.identifier in self.session.subLayerPaths:
            self.session.subLayerPaths.remove(self.mask.identifier)
