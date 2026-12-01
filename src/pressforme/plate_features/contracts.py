from collections import Counter
from dataclasses import dataclass
from math import log1p
from ..stock_phrase.contracts import words


@dataclass(frozen=True, slots=True)
class Candidate:
    row: dict
    strength: float
    channels: tuple[str, ...]
    terms: frozenset[str]

    @property
    def identity(self):
        return self.row['id']


def content(row):
    return ' '.join((row.get('label', ''), *row.get('terms', ()), row.get('text', '')))


def text_counts(text):
    frequencies = Counter()
    for token in words(text):
        if len(token) >= 2 and all('\u3400' <= char <= '\u9fff' for char in token):
            frequencies.update(token[i:i+2] for i in range(len(token) - 1))
        else:
            frequencies[token] += 1
    return frequencies


def rank_fuse(channels, offset=25):
    index = {}
    for name, sequence in channels.items():
        seen = set()
        for position, identity in enumerate(dict.fromkeys(sequence), start=1):
            if identity in seen:
                continue
            seen.add(identity)
            total, evidence = index.get(identity, (0, ()))
            index[identity] = total + 1 / (offset + position), (*evidence, name)
    return index


def bm25(query, bag, document_frequency, n, mean_length):
    if not query or not bag or n <= 0 or mean_length <= 0:
        return 0.0
    ratio = sum(bag.values()) / mean_length
    length_factor = 1.2 * (0.25 + 0.75 * ratio)
    score = 0.0
    for term in query:
        tf = bag.get(term, 0)
        if tf:
            df = document_frequency[term]
            inverse = log1p((n - df + 0.5) / (df + 0.5))
            score += inverse * tf * 2.2 / (tf + length_factor)
    return score


def reachable(row, request):
    moment = request.at.isoformat()
    return row['scope'] in (request.scope, 'global') and row.get('valid_from', '') <= moment < row.get('valid_until', '9999')
