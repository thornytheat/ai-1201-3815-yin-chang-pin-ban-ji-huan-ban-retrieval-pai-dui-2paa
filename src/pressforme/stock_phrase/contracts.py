from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import math
import re
import unicodedata as ud


@dataclass(frozen=True, slots=True)
class Term:
    value: str
    start: int
    end: int
    excluded: bool = False


@dataclass(frozen=True, slots=True)
class Request:
    text: str
    subject: str
    scope: str
    at: datetime
    terms: tuple[Term, ...]
    facts: Mapping[str, object]
    limit: int
    conversation: str | None
    request_id: str | None


class InputProblem(ValueError):
    def __init__(self, code, field):
        self.code = code
        self.field = field
        super().__init__(f'{field}: {code}')


KEY = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}\Z')
TOKEN = re.compile(r'[\u3400-\u9fff]+|[^\W_]+(?:[-./][^\W_]+)*', re.UNICODE)
NEGATIVE = re.compile(r'(?<!\S)[!−-]$')


def instant(value, field='at'):
    if isinstance(value, str):
        try:
            moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError as error:
            raise InputProblem('invalid_timestamp', field) from error
        if moment.tzinfo is not None:
            return moment.astimezone(timezone.utc)
    raise InputProblem('timestamp_requires_offset', field)


def key(value, field):
    if not isinstance(value, str) or not KEY.fullmatch(value):
        raise InputProblem('invalid_identifier', field)
    return value


def finite(value):
    if type(value) in (int, float):
        try:
            if math.isfinite(value) and abs(value) <= 1e12:
                return float(value)
        except OverflowError:
            pass
    return None


def mapped_surface(raw):
    chars = []
    spans = []
    start = 0
    for end in range(1, len(raw) + 1):
        if end < len(raw) and ud.combining(raw[end]):
            continue
        cluster = ud.normalize('NFKC', raw[start:end]).casefold()
        for char in cluster:
            chars.append(char)
            spans.append((start, end))
        start = end
    return ''.join(chars), spans


def tokenize(raw):
    text, offsets = mapped_surface(raw)
    terms = []
    for match in TOKEN.finditer(text):
        start, end = match.span()
        value = match.group()
        excluded = bool(NEGATIVE.search(text[:start]))
        a, b = offsets[start][0], offsets[end - 1][1]
        terms.append(Term(value, a, b, excluded))
    return tuple(terms)


def words(text):
    return tuple(term.value for term in tokenize(text) if not term.excluded)


def checked_facts(payload, fields):
    if not isinstance(payload, dict):
        raise InputProblem('expected_object', 'facts')
    facts = {}
    for name, kind in fields.items():
        if name not in payload:
            continue
        value = payload[name]
        if kind == 'number':
            result = finite(value)
        elif kind == 'time':
            result = instant(value, name)
        elif kind == 'flag':
            result = value if type(value) is bool else None
        elif kind == 'tokens':
            result = tuple(value) if isinstance(value, list) and len(value) <= 32 and all(
                isinstance(part, str) and 0 < len(part) <= 80 for part in value
            ) else None
        else:
            result = value.strip().casefold() if isinstance(value, str) and 0 < len(value.strip()) <= 80 else None
        if result is None:
            raise InputProblem('invalid_fact', name)
        facts[name] = result
    unknown = sorted(payload.keys() - fields.keys())
    if unknown:
        raise InputProblem('unknown_fact', unknown[0])
    return facts
