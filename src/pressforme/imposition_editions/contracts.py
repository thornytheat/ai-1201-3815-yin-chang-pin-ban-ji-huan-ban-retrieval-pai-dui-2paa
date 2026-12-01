import hashlib
import json
from dataclasses import dataclass
from ..stock_phrase.contracts import InputProblem, instant, key


class ShiftConflict(RuntimeError):
    def __init__(self, code, *, head):
        self.code = code
        self.head = head
        super().__init__(code)


def serialize(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':'))


def fingerprint(value):
    return hashlib.sha256(serialize(value).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class View:
    generation: int
    cursor: int
    safety_epoch: int
    digest: str
    records: tuple[dict, ...]
    masked: frozenset[str]


KINDS = frozenset({'press', 'alias', 'signal', 'block'})


def canonical_row(body, record, kind):
    if not isinstance(body, dict):
        raise InputProblem('expected_object', 'body')
    if set(body) - {'label', 'text', 'scope', 'attributes', 'valid_from', 'valid_until', 'groups', 'terms', 'target'}:
        raise InputProblem('unknown_record_field', 'body')
    row = dict(body, id=record, kind=kind)
    for field in ('valid_from', 'valid_until'):
        if field in row:
            row[field] = instant(row[field], field).isoformat()
    if row.get('valid_from') and row.get('valid_until') and row['valid_from'] >= row['valid_until']:
        raise InputProblem('invalid_effective_window', 'valid_until')
    key(row.get('scope'), 'scope')
    if 'attributes' in row and not isinstance(row['attributes'], dict):
        raise InputProblem('expected_object', 'attributes')
    for field in ('terms', 'groups'):
        if field in row and (not isinstance(row[field], list) or len(row[field]) > 64 or any(
            not isinstance(item, str) or not 0 < len(item) <= 120 for item in row[field]
        )):
            raise InputProblem('invalid_string_list', field)
    for field in ('label', 'text'):
        if field in row and (not isinstance(row[field], str) or len(row[field]) > 16000):
            raise InputProblem('invalid_record_text', field)
    if kind in ('alias', 'signal', 'block'):
        key(row.get('target'), 'target')
    if kind == 'press' and not row.get('label', '').strip():
        raise InputProblem('missing_label', 'label')
    try:
        serialize(row)
    except (ValueError, TypeError, RecursionError) as error:
        raise InputProblem('invalid_json_value', 'attributes') from error
    return row


def change(event):
    if not isinstance(event, dict):
        raise InputProblem('expected_object', 'event')
    unknown = set(event) - {'id', 'kind', 'op', 'body'}
    if unknown:
        raise InputProblem('unknown_event_field', sorted(unknown)[0])
    identity = key(event.get('id'), 'id')
    kind = event.get('kind')
    if not isinstance(kind, str) or kind not in KINDS:
        raise InputProblem('unknown_record_kind', 'kind')
    operation = event.get('op')
    if operation == 'delete':
        if event.get('body') is not None:
            raise InputProblem('delete_must_omit_body', 'body')
        return identity, kind, None
    if operation != 'put':
        raise InputProblem('unknown_operation', 'op')
    return identity, kind, canonical_row(event.get('body'), identity, kind)
