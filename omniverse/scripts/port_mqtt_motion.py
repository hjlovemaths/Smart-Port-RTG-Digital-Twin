"""Map the WaiSi PID 12 feedback to the coordinate frames of the two CAD rigs."""
import math


# Truck lanes 1-6 use the 41.7 ... 21.7 m encoder marks in QcMonitor.
# The midpoint is a reference, not an individual survey of each STS.
QC_RAIL_CENTRE = (41.7 + 21.7) / 2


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
