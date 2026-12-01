from dataclasses import dataclass
from ..stock_phrase.contracts import finite, instant, InputProblem


@dataclass(frozen=True, slots=True)
class Finding:
    candidate: object
    eligible: bool
    reason: str
    operational: float | None = None
    source: str | None = None
    facts: dict | None = None


def number(attributes, field, *, minimum=0, maximum=1e6):
    result = finite(attributes.get(field))
    if result is None or not minimum <= result <= maximum:
        return None
    return result


def clean_time(raw, field):
    try:
        return instant(raw, field)
    except InputProblem:
        return None


def supports(attributes, required, field):
    values = attributes.get(field)
    if not isinstance(values, list) or any(not isinstance(item, str) for item in values):
        return False
    if isinstance(required, str):
        return required in values
    return set(required).issubset(values)


def inside(minimum, maximum, measure):
    return minimum is not None and maximum is not None and minimum <= measure < maximum


def coverage(expected, proposed):
    if not expected:
        return True
    if not isinstance(proposed, (list, tuple)):
        return False
    return set(expected).issubset(item for item in proposed if isinstance(item, str))


def private_groups(row):
    return frozenset(row.get('groups', ()))


def relevant_rows(records, request, *, kind, target=None):
    for row in records:
        if (row['kind'] == kind and row['scope'] in (request.scope, 'global') and
                (target is None or row.get('target') == target)):
            yield row
