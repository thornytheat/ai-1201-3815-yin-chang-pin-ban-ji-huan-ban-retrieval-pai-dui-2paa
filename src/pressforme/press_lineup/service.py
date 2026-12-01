from datetime import datetime, timedelta

from ..plate_features.service import retrieve
from ..press_constraints.service import evaluate


def to_windows(busy):
    windows = {}
    for machine, slots in busy.items():
        windows[machine] = sorted((datetime.fromisoformat(start), datetime.fromisoformat(end))
                                  for start, end in slots)
    return windows


def first_fit(start, duration, slots):
    # Slots on one machine never overlap and are sorted by start, so one pass suffices.
    for opens, closes in slots:
        if start < closes and start + duration > opens:
            start = closes
    return start


def assign(order, findings, at, windows, handover):
    duration = timedelta(minutes=order.occupy)
    rejected = {}
    options = []
    for finding in findings:
        if not finding.eligible:
            rejected[finding.reason] = rejected.get(finding.reason, 0) + 1
            continue
        machine = finding.candidate.identity
        start = first_fit(at + timedelta(minutes=finding.operational), duration, windows.get(machine, ()))
        if start > order.latest_start:
            rejected['latest_start_missed'] = rejected.get('latest_start_missed', 0) + 1
            continue
        options.append((start, finding.operational, machine, finding))
    ranked = sorted(options, key=lambda option: (option[0], option[1], option[2]))
    slot = {'order_id': order.order_id, 'urgent': order.urgent,
            'occupy_minutes': order.occupy, 'latest_start': order.latest_start.isoformat(),
            'candidates': [{'id': machine, 'start': start.isoformat(), 'wait_minutes': wait}
                           for start, wait, machine, _ in ranked],
            'rejected': dict(sorted(rejected.items()))}
    if not ranked:
        return dict(slot, status='unassigned', press_choice=None, label=None, start=None, end=None,
                    wait_minutes=None, past_handover=False, source=None, evidence={})
    start, wait, machine, finding = ranked[0]
    end = start + duration
    windows.setdefault(machine, []).append((start, end))
    windows[machine].sort()
    return dict(slot, status='assigned', press_choice=machine,
                label=finding.candidate.row.get('label'), start=start.isoformat(), end=end.isoformat(),
                wait_minutes=wait, past_handover=end > handover, source=finding.source,
                evidence=finding.facts or {})


def decision_window(slots):
    limits = {}
    for slot in slots:
        proof = slot.get('evidence', {}).get('proof_expires')
        if slot.get('press_choice') and isinstance(proof, str):
            limits[slot['order_id']] = proof
    return {'earliest_recheck_at': min(limits.values(), default=None), 'valid_by_order': limits}


def plan(view, lineup, groups, busy):
    windows = to_windows(busy)
    sequence = sorted(lineup.orders, key=lambda order: (not order.urgent, order.latest_start, order.order_id))
    scheduled = {}
    for order in sequence:
        candidates, _metadata = retrieve(request=order.request, view=view, groups=groups)
        findings = evaluate(candidates, view, order.request, groups)
        scheduled[order.order_id] = assign(order, findings, lineup.at, windows, lineup.shift_handover)
    priority = {order.order_id: rank for rank, order in enumerate(sequence, start=1)}
    slots = []
    for order in lineup.orders:
        slot = scheduled[order.order_id]
        slot['priority'] = priority[order.order_id]
        slots.append(slot)
    ready = all(slot['status'] == 'assigned' for slot in slots)
    return {
        'action': 'dispatch-press-lineup' if ready else 'hold-lineup-for-review',
        'pressroom': lineup.scope,
        'as_of': lineup.at.isoformat(),
        'generation': view.generation,
        'cursor': view.cursor,
        'safety_epoch': view.safety_epoch,
        'snapshot': view.digest,
        'shift_handover': lineup.shift_handover.isoformat(),
        'lineup': slots,
        'decision_window': decision_window(slots),
    }
