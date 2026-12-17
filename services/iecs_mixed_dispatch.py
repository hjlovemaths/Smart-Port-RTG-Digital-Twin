"""Batch assignment and rolling dispatch for the IECS mixed yard fleet."""

from collections import Counter

from iecs_edge_identity import vehicle_kind
from iecs_edge_order_plan import default_manifest


def mixed_manifest(registry):
    """Bind the default jobs before route and PID registration. Never rewrite a submitted manifest."""
    jobs = default_manifest()
    slots = [j['vehicle'] for j in jobs if 'vehicle' in j]
    kinds = {key: vehicle_kind(registry.get(key, {})) for key in slots}
    if not all(kind in ('ITK', 'AIV') for kind in kinds.values()):
        return jobs
    # Give the unattended vehicles independent first trips. Avoid concentrating
    # them at the same RTG or assigning all of them to one flow.
    demand = Counter(j['rtg'] for j in jobs if 'external_vehicle' in j)
    usage = Counter()
    available = [j for j in jobs if 'vehicle' in j]
    for key in sorted(slots, key=lambda k: kinds[k] != 'AIV'):
        def cost(job):
            cranes = [job[k] for k in ('qc', 'rtg', 'source_rtg', 'target_rtg') if k in job]
            return (sum(demand[c] for c in cranes), usage[job['flow']], job['vehicle'] != key, job['id'])

        chosen = min(available, key=cost)
        available.remove(chosen)
        chosen['vehicle'] = key
        usage[chosen['flow']] += 1
        demand.update(chosen[k] for k in ('qc', 'rtg', 'source_rtg', 'target_rtg') if k in chosen)
    return jobs


def dispatch_queue(orders, registry, timings, busy):
    """Re-rank only unissued jobs as the crane and lane reservations change."""
    queue = [j for j in orders if j['status'] == 'queued']
    if not queue or not registry or not timings:
        return queue
    demand = Counter(s['device'] for j in queue for s in j['steps'] if s['operation'] == 'pick')

    def priority(job):
        # Start direct work before moving a truck to a staging area.
        keys = set(job['devices'].values()) | {job['source'], job['target']}
        kind = vehicle_kind(registry.get(job.get('vehicle'), {}))
        lead = sum(timings.get(s['command_id'], 0.) for s in job['steps']
                   if s['operation'] in ('approach', 'transport'))
        return (bool(keys & busy), kind == 'ITK', -demand[job['source_device']], -lead)

    return sorted(queue, key=priority)
