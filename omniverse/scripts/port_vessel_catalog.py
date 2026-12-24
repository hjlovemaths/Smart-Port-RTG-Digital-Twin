"""Join the local low-rate IECS cache to current MQTT berths, never across calls."""
import json

# Berth broadcasts are less frequent than equipment fixes. H103 can
# finish a lift between two broadcasts from the same moored vessel.
BERTH_HOLD_MS = 45_000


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

    @staticmethod
    def summary(rows):
        fields = ('scheduleId', 'taskCount', 'cranes', 'working', 'pictureTotal', 'pictureCount',
                  'deckRendered', 'deckEstimated', 'holdCount', 'planRendered', 'unknownSlots', 'duplicateSlots',
                  'berthHeld', 'inboundConflicts', 'cutawayCount',
                  'placement', 'status', 'stale', 'pictureUpdated', 'vesselError', 'pictureError',
                  'bridgeBetween','bayAdjustments','planMode','activePlans','hatches',
                  'holdRendered','holdEstimated','holdFloorZ')
        return {r['name']: {k: r['info'][k] for k in fields if k in r.get('info', {})}
                for r in rows if r['kind'] == 'ship'}
