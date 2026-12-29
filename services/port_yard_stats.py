"""Read-only IECS enrichment. Only block totals leave the collection process."""
from collections import Counter
from contextlib import closing
import http.client
import json
import queue
import re
import time

if __package__:
    from .iecs_quay_tasks import TianjiConnection, _response
else:
    from iecs_quay_tasks import TianjiConnection, _response


def _read(path, **params):
    with closing(TianjiConnection()) as conn:
        conn.request('POST', path, json.dumps(params), {'Content-Type': 'application/json'})
        reply = _response(conn, 'report')
    data = reply.get('resultData')
    if str(reply.get('resultCode')) != '200' or not isinstance(data, dict):
        raise RuntimeError('IECS yard report unavailable')
    return data


def capacities():
    result = _read('/monitor/iecsRpsRtg/getCntrAreaList')
    return {r['cntrArea']: r['totalCntrNum'] for r in result.get('list') or []
            if isinstance(r, dict) and isinstance(r.get('cntrArea'), str)
            and type(r.get('totalCntrNum')) is int and r['totalCntrNum'] > 0}


def inventory_status(block):
    # The page may include prior visits. Match by both address and box ID,
    # never by the last four digits of the address alone.
    lookup = {}
    if not re.fullmatch('[A-Z0-9]{2}', block):
        return lookup
    for page in range(1, 4):
        data = _read('/monitor/iecsYardContainers/selectIecsYardContainersPage',
                     page=page, rows=1000, iycYlocation=block)
        rows = data.get('rows')
        if not isinstance(rows, list) or len(rows) > 1000:
            raise ValueError
        for r in rows:
            if not isinstance(r, dict):
                raise ValueError
            slot = str(r.get('iycYlocation') or '').strip().upper()
            number = str(r.get('iycCntrno') or '').strip().upper()
            if not slot.startswith(block) or not number:
                continue
            key = slot, number
            if key not in lookup or str(r.get('iycLstupddt') or '') > str(lookup[key].get('iycLstupddt') or ''):
                lookup[key] = r
        if len(rows) < 1000 or page*1000 >= int(data.get('total') or 0):
            break
    return lookup


def summarize(block, rows, lookup):
    counts = Counter()
    teu = matched = 0
    known_sizes = True
    for box in rows:
        slot = block + str(box['bay']).lstrip('0').zfill(2) + str(box['row']).lstrip('0') + str(box['level']).lstrip('0')
        info = lookup.get((slot, str(box.get('containerNo') or '').strip().upper()), {})
        matched += bool(info)
        status = str(info.get('iycStsCstatuscd') or '').upper()
        if status in ('IF','IE'):
            counts['进口箱'] += 1
        elif status in ('OF','OE'):
            counts['出口箱'] += 1
        elif status in ('T','TE','IZ','OZ','ZE'):
            counts['中转箱'] += 1
        if str(info.get('iycDtpDnggcd') or '').strip().upper() not in ('', '0', 'N'):
            counts['危险箱'] += 1
        iso = str(box.get('isoCd') or '').upper()
        kind = str(box.get('containerType') or '').upper()
        if kind[-2:] in ('FR','OT','FL') or iso[:1] in ('P','U') or iso[2:3] in ('P','U') or str(info.get('iycOvlmtcd') or '').strip() not in ('','0','N'):
            counts['框超箱'] += 1
        size = str(box.get('containerSize') or info.get('iycCszCsizecd') or '')
        if size.startswith('20') or (not size and iso.startswith('2')):
            teu += 1
        elif size.startswith(('40','45')) or (not size and iso.startswith(('4','L'))):
            teu += 2
        else:
            known_sizes = False
    return dict(flows=dict(counts), matched=matched, teu=teu if known_sizes else None)


def enrich(jobs, results, stop):
    # Do not delay the crane/stock refresh if the reporting gateway stalls.
    sizes, refresh = {}, 0.
    errors = (OSError, http.client.HTTPException, ValueError, RuntimeError, TypeError)
    while not stop.is_set():
        try:
            block, stamp, rows = jobs.get(timeout=1.)
        except queue.Empty:
            continue
        if time.monotonic() >= refresh:
            try:
                sizes = capacities()
            except errors:
                pass
            refresh = time.monotonic()+600
        try:
            lookup = inventory_status(block) if rows else {}
        except errors:
            lookup = {}
        results[block] = (stamp, dict(summarize(block, rows, lookup), capacity=sizes.get(block)))
        del rows, lookup
