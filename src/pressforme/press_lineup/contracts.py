from dataclasses import dataclass
from datetime import datetime, timezone

from ..stock_phrase.contracts import InputProblem, finite, instant, key
from ..stock_phrase.service import parse


@dataclass(frozen=True, slots=True)
class LineupOrder:
    order_id: str
    urgent: bool
    occupy: float
    latest_start: datetime
    request: object


@dataclass(frozen=True, slots=True)
class Lineup:
    subject: str
    scope: str
    at: datetime
    shift_handover: datetime
    orders: tuple
    request_id: str | None


ORDER_FIELDS = {'order_id', 'urgent', 'text', 'facts', 'limit', 'occupy_minutes', 'latest_start'}


def parse_order(entry, subject, scope, at, fields, position):
    if not isinstance(entry, dict):
        raise InputProblem('expected_object', f'orders[{position}]')
    extra = sorted(set(entry) - ORDER_FIELDS)
    if extra:
        raise InputProblem('unknown_request_field', f'orders[{position}].{extra[0]}')
    order_id = key(entry.get('order_id'), 'order_id')
    urgent = entry.get('urgent', False)
    if type(urgent) is not bool:
        raise InputProblem('invalid_fact', 'urgent')
    occupy = finite(entry.get('occupy_minutes'))
    if occupy is None or not 1 <= occupy <= 480:
        raise InputProblem('invalid_fact', 'occupy_minutes')
    latest_start = instant(entry.get('latest_start'), 'latest_start')
    request = parse({
        'text': entry.get('text', ''),
        'subject': subject,
        'pressroom': scope,
        'at': at.isoformat(),
        'facts': entry.get('facts', {}),
        'limit': entry.get('limit', 5),
    }, fields)
    return LineupOrder(order_id, urgent, occupy, latest_start, request)


def parse_lineup(payload, fields):
    if not isinstance(payload, dict):
        raise InputProblem('expected_object', 'request')
    allowed = {'subject', 'pressroom', 'at', 'request_id', 'shift_handover', 'orders'}
    extra = sorted(set(payload) - allowed)
    if extra:
        raise InputProblem('unknown_request_field', extra[0])
    subject = key(payload.get('subject'), 'subject')
    scope = key(payload.get('pressroom'), 'pressroom')
    at = instant(payload['at']) if 'at' in payload else datetime.now(timezone.utc)
    handover = instant(payload.get('shift_handover'), 'shift_handover')
    if handover <= at:
        raise InputProblem('shift_handover_before_dispatch', 'shift_handover')
    request_id = payload.get('request_id')
    if request_id is not None:
        key(request_id, 'request_id')
    raw = payload.get('orders')
    if not isinstance(raw, list) or not 2 <= len(raw) <= 8:
        raise InputProblem('lineup_requires_2_to_8_orders', 'orders')
    orders = tuple(parse_order(entry, subject, scope, at, fields, position)
                   for position, entry in enumerate(raw, start=1))
    if len({order.order_id for order in orders}) != len(orders):
        raise InputProblem('duplicate_order_id', 'orders')
    if sum(order.urgent for order in orders) != 1:
        raise InputProblem('lineup_requires_one_urgent_order', 'orders')
    return Lineup(subject, scope, at, handover, orders, request_id)
