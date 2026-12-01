from .handover import attach_handover, validity_evidence
from .contracts import Finding, clean_time, number, private_groups, relevant_rows, supports
from ..plate_features.contracts import reachable


def admit(candidate, view, request, groups):
    row = candidate.row
    if candidate.identity in view.masked:
        return Finding(candidate, False, 'operational_hold')
    if not reachable(row, request):
        return Finding(candidate, False, 'outside_effective_scope')
    required = private_groups(row)
    if required and required.isdisjoint(groups):
        return Finding(candidate, False, 'restricted_material')
    attributes = row.get('attributes', {})
    reason, value, evidence = check(attributes, request.facts, request.at)
    if reason:
        return Finding(candidate, False, reason)
    return attach_handover(Finding(candidate, True, 'admissible', value, 'catalog', evidence), request)


def evaluate(candidates, view, request, groups):
    return [validity_evidence(enrich(admit(candidate, view, request, groups), view, request, groups), request) for candidate in candidates]


def check(machine, spec, at):
    sheet = spec.get('stock_width')
    floor = number(machine, 'min_width', minimum=1, maximum=2000)
    ceiling = number(machine, 'max_width', minimum=1, maximum=2000)
    if sheet is None or floor is None or ceiling is None or not floor <= sheet <= ceiling:
        return 'sheet_outside_gripper_limits', None, None
    grain = spec.get('grain')
    if not grain or not supports(machine, grain, 'grain_directions'):
        return 'paper_grain_not_supported', None, None
    colors = number(machine, 'color_towers', minimum=1, maximum=12)
    if colors is None or not 1 <= spec.get('colors', 1) <= colors:
        return 'color_unit_capacity_exceeded', None, None
    standing = number(machine, 'reserved_wait', maximum=180)
    if standing is None:
        return 'stable_queue_window_missing', None, None
    return None, standing, {'stock_width': sheet, 'remaining_gripper_width': ceiling - sheet, 'grain': grain}


def decode_signal(values):
    schema = values.get('schema')
    if type(schema) is not int:
        return None, 'unknown_signal_schema'
    if schema == 2:
        queue = number(values, 'queue_min', maximum=180)
        wash = number(values, 'wash_min', maximum=60)
        if queue is not None and wash is not None:
            return queue + wash, 'plate-room-v2'
        return None, 'invalid_queue_and_cleanup'
    if schema == 1:
        waiting = number(values, 'waiting_plates', maximum=40)
        per_plate = number(values, 'seconds_per_plate', minimum=1, maximum=600)
        if waiting is not None and per_plate is not None and waiting.is_integer():
            return waiting * per_plate / 60, 'plate-count-bridge-v1'
        return None, 'invalid_plate_counter'
    return None, 'unknown_signal_schema'


def allow_value(value, facts):
    return value <= facts.get('wait_limit', 40)


from dataclasses import replace


def applicable_signals(view, request, identity, groups):
    data = []
    ignored = set()
    for signal in relevant_rows(view.records, request, kind='signal', target=identity):
        if not reachable(signal, request) or signal['id'] in view.masked or (private_groups(signal) and private_groups(signal).isdisjoint(groups)):
            continue
        attributes = signal.get('attributes', {})
        seen = clean_time(attributes.get('observed_at'), 'observed_at')
        joined = clean_time(attributes.get('available_at'), 'available_at')
        if seen is None or joined is None or seen > joined:
            ignored.add('invalid_signal_clock')
        elif joined > request.at:
            ignored.add('not_visible_at_request')
        elif (request.at - seen).total_seconds() > 480:
            ignored.add('signal_expired')
        else:
            data.append((seen, joined, signal['id'], attributes))
    return sorted(data, reverse=True, key=lambda entry: entry[:3]), sorted(ignored)


def enrich(finding, view, request, groups):
    if not finding.eligible:
        return finding
    signals, ignored = applicable_signals(view, request, finding.candidate.identity, groups)
    selected = None
    rejected = set(ignored)
    source = 'stable-appointment'
    value = finding.operational
    if signals:
        # A newer incompatible producer revision is not silently hidden by an older observation.
        _, _, identity, attributes = signals[0]
        decoded, origin = decode_signal(attributes)
        if decoded is None:
            rejected.add(origin)
        else:
            selected = identity
            source = origin
            value = decoded
    evidence = dict(finding.facts or {}, signal=selected, degraded=sorted(rejected))
    eligible = allow_value(value, request.facts)
    return replace(finding, eligible=eligible, reason='admissible' if eligible else 'operational_budget_exhausted',
                   operational=value, source=source, facts=evidence)



def duty_review(findings, request):
    count = {}
    for finding in findings:
        if not finding.eligible:
            count[finding.reason] = count.get(finding.reason, 0) + 1
    result = {'observed':len(findings), 'admissible':len(findings)-sum(count.values())}
    if result['admissible']:
        return result
    missing = []
    intake = request.facts
    if 'stock_width' not in intake:
        missing.append('stock_width')
    if 'grain' not in intake:
        missing.append('grain')
    if 'colors' not in intake:
        missing.append('colors')
    highest = min(count, key=lambda reason: (-count[reason], reason), default='no_live_candidate')
    result.update(top_blocker=highest, unresolved_fields=missing, operator_action='请复核纸幅、纸纹与拼版色数')
    return result
