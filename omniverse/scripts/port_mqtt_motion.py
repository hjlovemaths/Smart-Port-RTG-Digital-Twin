"""Map the WaiSi PID 12 feedback to the coordinate frames of the two CAD rigs."""
import math


# Truck lanes 1-6 use the 41.7 ... 21.7 m encoder marks in QcMonitor.
# The midpoint is a reference, not an individual survey of each STS.
QC_RAIL_CENTRE = (41.7 + 21.7) / 2


class GantryRun:
    """Interpolate a registered, travelling RTG and its camera between fixes."""

    def __init__(self, origin, target, now, distance):
        self.origin = origin
        self.target = target
        self.start = now
        # The survey already caps travel at 2.5 m/s. Absorb several
        # collector ticks of a sparse fix without extrapolating past it.
        self.duration = max(.45, distance / 2.5)

    @classmethod
    def plan(cls, previous, row, now, ongoing=None):
        info = row.get('info') or {}
        if (not previous or not row.get('site') or row.get('site') != previous.get('site')
                or row.get('template') != previous.get('template') or row['yaw'] != previous['yaw']
                or row.get('pin') or previous.get('pin') or row.get('alignedBay') or row.get('dockingBay')
                or info.get('trackingState') or info.get('positionConflict')
                or str(info.get('mgRunning', info.get('gantryState'))) != '1'):
            return None
        # Keep all lock edges, contacts and holds at their surveyed position.
        # A world-space load must never trail its lifting point.
        before = previous.get('motion') or {}
        if before.get('load') or before.get('deck_vehicle') or before.get('state') == 'held':
            return None
        reading = feedback(row, now)
        if row.get('plc') or before:
            if (not reading or reading['state'] != 'ready' or reading['locked'] is not False
                    or reading['landed'] is not False):
                return None
        origin = previous['x'], previous['y']
        target = row['x'], row['y']
        if target == origin:
            return None
        if ongoing and ongoing.target == target and now < ongoing.start + ongoing.duration:
            return ongoing
        distance = math.dist(origin, target)
        # A relocation or a reacquired fix isn't an observed journey.
        return cls(origin, target, now, distance) if 0. < distance <= 1.5 else None

    def sample(self, now):
        t = max(0., (now-self.start)/self.duration)
        if t >= 1.:
            return self.target
        x, y = self.origin
        return x+(self.target[0]-x)*t, y+(self.target[1]-y)*t


def _value(sample, key):
    value = sample.get('values', {}).get(key)
    if (key not in sample.get('invalid', ()) and type(value) in (int, float)
            and math.isfinite(value)):
        return value
    return None


def feedback(row, now):
    """Keep the encoder and the scene coordinate distinct. Never synthesize a zero."""
    model = row['model']
    sample = row.get('plc')
    if model not in ('QC', 'RTG') or not sample:
        return None
    if not 0 <= int(now*1000) - sample['received'] < 3000:
        return None
    rtg = model == 'RTG'
    prefix = 'ADDR_' if rtg else 'SOP_'
    trolley = _value(sample, prefix+'MTROLLEYPOS')
    hoist = _value(sample, prefix+'MHOISTPOS')
    # IECS transmitters use different codes for the two types of cranes.
    lock = _value(sample, 'ADDR_MH_SPR_LOCK_SEA' if rtg else 'SOP_MHSPREADERLOCKSEA')
    landed = _value(sample, 'ADDR_MH_SPR_LANDED_SEA' if rtg else 'SOP_MHSPREADERLANDEDSEA')
    lock_map = {1: False, 2: True} if rtg else {1: True, 2: False}
    result = dict(locked=lock_map.get(lock), landed={1: True, 2 if rtg else 0: False}.get(landed),
                  site=row.get('site'), state='invalid')
    size = _value(sample, 'ADDR_MH_SPR_SIZE_SEA' if rtg else 'SOP_MHSPREADERSIZESEA')
    result['size_ft'] = {1:20, 2:40, 20:20, 40:40, 45:45}.get(size)
    if not rtg:
        result['land_locked'] = lock_map.get(_value(sample, 'SOP_MHSPREADERLOCKLAND'))
        mm = _value(sample, 'SOP_MTROLLEYPOSMm')
        if mm is not None:
            if trolley is not None and abs(trolley - mm/1000) > .02:
                result['state'] = 'disagree'
                return result
            trolley = mm / 1000
    if trolley is None or hoist is None or (trolley == 0 and hoist == 0):
        return result
    encoder = trolley / 100 if rtg else trolley
    result.update(encoder_m=encoder, hoist_m=hoist / (100 if rtg else 1000),
                  trolley_m=encoder if rtg else round(encoder - QC_RAIL_CENTRE, 5),
                  state='unregistered' if row.get('pin') or not row.get('site') else 'ready')
    return result
