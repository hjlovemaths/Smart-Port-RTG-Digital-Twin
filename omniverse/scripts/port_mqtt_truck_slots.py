"""Single-box trailer stations. All longitudinal offsets use the truck's +X (cab)."""
from port_mqtt_otk import DECK as OTK_DECK
from truck_deck_layout import SHORT_SLOT_OFFSET


SEATS = {'ITK': (-1.43435,1.3785), 'AIV': (0.,2.076), 'OTK': OTK_DECK}
SMALL = {'front':SHORT_SLOT_OFFSET, 'rear':-SHORT_SLOT_OFFSET}


def crane_task(row, tasks, now):
    """Resolve only a fresh, unique executing instruction for this machine."""
    data = (tasks or {}).get(row['kind']+'/'+row['name']) or {}
    if (data.get('model')!=row['model'] or data.get('state')!='active'
            or not 0<=now-data.get('updated',0)/1000<12.):
        return {}
    reported = row.get('info',{}).get('taskId')
    items = data.get('items',())
    if reported:
        if data.get('reported')!=reported:
            return {}
        items = [item for item in items if item.get('id')==reported]
    elif data.get('count',len(items))!=1:
        return {}
    return items[0] if len(items)==1 else {}


def single(item):
    return (not item.get('secondSize') and item.get('size')!='20*2'
            and item.get('workflow') not in ('双箱吊','双吊具'))


def position_hint(truck,item,now):
    """A load report is evidence about a box already on the trailer."""
    info = truck.get('info',{})
    actual = {'1':'front','2':'rear'}.get(str(info.get('containerLocation')))
    stamp = info.get('containerStamp',truck.get('timestamp'))
    if (actual and str(info.get('withContainer')) in ('1','Y') and
            stamp is not None and abs(stamp-truck.get('timestamp',stamp))<=3000
            and -1000<=now*1000-stamp<8000):
        return actual,'vehicle'
    if (item.get('deckSlot') in SMALL and single(item) and item.get('size') in (None,'20')):
        return item['deckSlot'],'task'
    return None,None


def short_seat(model,hint=(None,None),*,job=None,previous=None,parallel=None):
    """Never turn an unknown 20 ft position into a third, centred station."""
    center = SEATS[model][0]
    slot,source = hint
    if not slot and job and single(job) and job.get('deckSlot') in SMALL:
        slot,source = job['deckSlot'],'crane'
    if not slot and previous and previous.slot in SMALL and previous.slot_source!='default':
        slot,source = previous.slot,previous.slot_source
    if not slot and parallel is not None:
        delta = parallel-center
        if abs(abs(delta)-SHORT_SLOT_OFFSET)<=1.35:
            slot,source = ('front' if delta>0 else 'rear'),'geometry'
    if not slot:
        slot,source = 'front','default'
    return center+SMALL[slot],slot,source
