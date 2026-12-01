from dataclasses import replace

from pressforme.plate_features.contracts import bm25, rank_fuse, text_counts
from pressforme.plate_features.service import retrieve, universe


def test_future_and_restricted_rows_do_not_enter_recall(snapshot, request_args, principal):
    visible = {row['id'] for row in universe(snapshot, request_args, principal.groups)}
    assert 'press-001' in visible
    assert 'press-018' not in visible
    assert 'press-025' not in visible
    assert 'press-010' not in visible
    assert 'press-031' not in visible


def test_recall_is_stable_when_publication_rows_are_reordered(snapshot, request_args, principal):
    first, _ = retrieve(snapshot, request_args, principal.groups)
    reordered = replace(snapshot, records=tuple(reversed(snapshot.records)))
    second, _ = retrieve(reordered, request_args, principal.groups)
    assert [(row.identity, row.strength) for row in first] == [(row.identity, row.strength) for row in second]
    assert 'press-001' in {row.identity for row in first}


def test_reciprocal_rank_fusion_counts_each_source_once():
    fused = rank_fuse({'terms': ['north','north','south'], 'neighbors':['south','east']})
    assert fused['south'][0] == 1/27 + 1/26
    assert fused['north'] == (1/26, ('terms',))
    assert fused['east'][1] == ('neighbors',)
    assert fused['south'][0] > fused['north'][0]


def test_bm25_zero_results_are_finite_and_exact():
    assert bm25({'offsite'}, {}, {'offsite':0}, 0, 0) == 0.0
    assert bm25({'missing'}, {'present':2}, {'missing':0}, 3, 9) == 0.0
    from math import isclose, log1p
    expected = log1p((3 - 1 + 0.5) / (1 + 0.5))
    assert isclose(bm25(['present'], {'present':1}, {'present':1}, 3, 1), expected, rel_tol=1e-12)


def test_chinese_query_bigrams_do_not_include_punctuation_or_negatives():
    tokens = text_counts('北区闸门 -ramp ＦＸ－１２')
    assert tuple(tokens) == ('北区','区闸','闸门','fx-12')
    assert tokens['闸门'] == 1
    assert 'ramp' not in tokens


def test_live_control_overlay_removes_match_before_scoring(snapshot, request_args, principal):
    masked = replace(snapshot, masked=frozenset(('press-001',)))
    candidates, _ = retrieve(masked, request_args, principal.groups)
    assert 'press-001' not in {candidate.identity for candidate in candidates}
    assert 'press-001' not in {row['id'] for row in universe(masked, request_args, principal.groups)}
