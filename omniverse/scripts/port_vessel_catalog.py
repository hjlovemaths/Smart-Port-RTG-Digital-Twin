"""Join the local low-rate IECS cache to current MQTT berths, never across calls."""
import json

# Berth broadcasts are less frequent than equipment fixes. H103 can
# finish a lift between two broadcasts from the same moored vessel.
BERTH_HOLD_MS = 45_000


# Reference mooring starts (metres) from the Waisi overview. These are not
# surveyed berth boundaries; the UI marks this fallback as approximate.
_STARTS = ((40,1),(160,1),(300,2),(410,2),(536,3),(746,3),(966,4),(1140,4),
           (1263,5),(1460,6),(1550,6))


def ship_card(row):
    """Whitelisted overview fields only, without a per-ship detail request."""
    info = row.get('info') or {}
    code = str(info.get('vslVtpcode') or info.get('vesselType') or '').strip().upper()
    line = {'FCS':'干线','BAR':'支线','干线':'干线','支线':'支线'}.get(code)
    berth = info.get('vbtAbthno') or info.get('berthNo')
    try:
        start = float(info.get('vbtAstpst'))
        if not 0 <= start < 10000:
            start = None
    except (ValueError,TypeError,OverflowError):
        start = None
    estimated = not berth and start is not None and start <= 1700
    if estimated:
        berth = min(_STARTS,key=lambda item:abs(item[0]-start))[1]
    flag = str(info.get('actuaInOutFlag') or info.get('actualInOutFlag') or '').strip().upper()
    tier = {'I':'内档','O':'外档','内档':'内档','外档':'外档'}.get(flag)
    rank = row.get('mooringRank')
    state = str(info.get('berthStatus') or '').strip().upper()
    # Planned departure times can pass while a ship is still at its mooring.
    departed = state in ('离泊','已离泊','DEPARTED')
    return dict(english=info.get('vesselEnName'), start=start, line=line, berth=berth,
                estimatedBerth=estimated, tier=tier or (('内档' if rank==1 else '外档') if rank else None),
                estimatedTier=bool(rank and not tier), direction=info.get('vbtAbthdirect'),
                arrival=info.get('vbtAbthdt'), departure=info.get('vbtAdptdt'),
                state='离泊' if departed else '靠泊')


def ship_bays(key, row):
    """Compact, anonymous layout requested only while a vessel detail is open."""
    info = row.get('info') or {}
    limits, slots, moves = [], [], []
    for bay in row.get('structure') or ():
        for lane in bay.get('vesselRowDTOs') or ():
            try:
                b, r = int(bay['bayNo']), int(lane['rowNo'])
                hold, total = int(lane['vesselHNum']), int(lane['tierNum'])
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if 1 <= b <= 199 and 0 <= r <= 40 and 0 <= hold <= 39 and 0 <= total-hold <= 15:
                limits.append([b, r, hold, total-hold])

    def valid(b, r, t):
        return (all(type(v) is int for v in (b,r,t)) and 1 <= b <= 199 and 0 <= r <= 40
                and t % 2 == 0 and (2 <= t < 80 or 82 <= t <= 110))

    for field, kind in (('slots','box'), ('plannedSlots','plan')):
        for cell in row.get(field) or ():
            b,r,t,size = (cell.get(k) for k in ('bay','row','tier','size'))
            if valid(b,r,t) and size in (20,40,45):
                entry = [b,r,t,size,'loaded' if kind=='box' and cell.get('loaded') else kind]
                traits = cell.get('traits') or {}
                safe = {k:traits[k] for k in ('gp','cold','tank','frame','danger','empty')
                        if isinstance(traits.get(k),bool)}
                if safe:
                    entry.append(safe)
                slots.append(entry)
    for b,r,t,flow,done,seconds in row.get('bayMoves') or ():
        if valid(b,r,t) and flow in ('LOAD','DSCH'):
            elapsed = seconds if done and type(seconds) is int and 0 <= seconds <= 86400 else None
            moves.append([b,r,t,flow,bool(done),elapsed])
    return dict(key=key, schedule=info.get('scheduleId') or info.get('vbtScdId'),
                layoutVersion=row.get('layoutVersion'), limits=limits, slots=slots, moves=moves,
                geometry=row.get('shipGeometry'))


def _same_berth(info, details):
    try:
        return all(abs(float(details[k])-float(info[k])) < .01 for k in ('vbtAstpst','vbtAedpst')
                   if k in details and k in info)
    except (TypeError, ValueError):
        return False


class VesselCatalog:
    def __init__(self, folder):
        self.path = folder / 'vessels.json'
        self.version = None
        self.records = {}
        self.berths = {}

    def update(self, rows, now, *, allow_hold=True, vessel_status=None):
        try:
            version = self.path.stat().st_mtime_ns
            if version != self.version:
                data = json.loads(self.path.read_bytes())
                if isinstance(data, dict):
                    self.records, self.version = data, version
        except (OSError, ValueError):
            pass
        # Remember only raw berth positions, before _berths changes the
        # frame. Never refresh the original MQTT timestamp from this cache.
        if not allow_hold:
            self.berths.clear()
        current = {r['name'] for r in rows if r['kind'] == 'ship'}
        for name, raw in list(self.berths.items()):
            if name in current:
                del self.berths[name]
                continue
            record = self.records.get(' '.join(name.upper().split()), {})
            details = record.get('info', {})
            if (not 0 <= now*1000-raw['timestamp'] < BERTH_HOLD_MS
                    or str(details.get('scheduleId')) != str(raw['info']['vbtScdId'])
                    or not 0 <= now*1000-(details.get('updated') or 0) < 300_000
                    or not _same_berth(raw['info'], details)):
                del self.berths[name]
                continue
            rows.append(dict(raw, good=False, info=dict(raw['info'], berthHeld=True)))
        for row in rows:
            if row['kind'] != 'ship':
                continue
            info = row['info'] = dict(row.get('info') or {})
            if vessel_status and vessel_status.get('error'):
                info['vesselError'] = vessel_status['error']
            else:
                info.pop('vesselError', None)
            record = self.records.get(' '.join(row['name'].upper().split()))
            if not record:
                source = '等待船期和船图'
                if info.get('vesselError'):
                    source = '船期查询失败，暂不能关联船图'
                elif vessel_status is not None:
                    source = '本次 IECS 在泊清单未匹配此船'
                info.update(status='在泊 · 仅有定位', pictureSource=source)
                continue
            details = record['info']
            call = info.get('vbtScdId')
            if not call or str(call) != str(details.get('scheduleId')):
                info.update(status='在泊 · 船期待核实', pictureSource='船期号不一致，未套用船图')
                continue
            if (allow_hold and not info.get('berthHeld') and not info.get('hasShift')
                    and row.get('timestamp') and 'x' in row and 'y' in row):
                self.berths[row['name']] = dict(row, info=info.copy())
            info.update(details)
            if now - info['updated'] / 1000 > 300:
                info['stale'] = True
            for key in ('structure', 'slots', 'plannedSlots', 'layoutVersion'):
                row[key] = record[key]
            row['bayMoves'] = record.get('bayMoves', [])

    @staticmethod
    def summary(rows):
        fields = ('scheduleId', 'taskCount', 'cranes', 'working', 'pictureTotal', 'pictureCount',
                  'deckRendered', 'deckEstimated', 'holdCount', 'planRendered', 'unknownSlots', 'duplicateSlots',
                  'berthHeld', 'inboundConflicts', 'cutawayCount', 'deckAdjusted', 'deckUnseated',
                  'placement', 'status', 'stale', 'pictureUpdated', 'vesselError', 'pictureError',
                  'bridgeBetween','bayAdjustments','planMode','activePlans','hatches',
                  'holdRendered','holdEstimated','holdFloorZ')
        return {r['name']: {k: r['info'][k] for k in fields if k in r.get('info', {})}
                for r in rows if r['kind'] == 'ship'}
