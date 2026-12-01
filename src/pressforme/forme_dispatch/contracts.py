from dataclasses import dataclass
from hashlib import sha256
from math import isfinite


@dataclass(frozen=True, slots=True)
class Selection:
    ordered: tuple
    reasons: dict
    evidence: dict


@dataclass(frozen=True, slots=True)
class Principal:
    subject: str
    groups: frozenset[str]
    operator: bool = False


def safe_scalar(raw, default=0):
    if type(raw) not in (int, float):
        return default
    try:
        return raw if isfinite(raw) and abs(raw) <= 1e9 else default
    except OverflowError:
        return default


def assignment_key(*atoms):
    material = bytearray()
    for atom in atoms:
        part = str(atom).encode('utf-8')
        material.extend(len(part).to_bytes(4, 'big'))
        material.extend(part)
    return sha256(material).hexdigest()


def list_rejections(findings):
    result = {}
    for finding in findings:
        if not finding.eligible:
            code = finding.reason
            result[code] = result.get(code, 0) + 1
    return result


def eligible(findings):
    return [finding for finding in findings if finding.eligible]


def triplet(row):
    return (row.candidate.identity, row.candidate.strength, row.operational or 0)


def category(finding, name):
    value = finding.candidate.row.get('attributes', {}).get(name)
    return value if isinstance(value, str) and value else 'unclassified'
