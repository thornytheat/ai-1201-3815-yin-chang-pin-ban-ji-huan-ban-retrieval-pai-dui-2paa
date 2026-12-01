from dataclasses import replace

from pressforme.press_constraints.service import admit, check, evaluate
from pressforme.plate_features.contracts import Candidate
from pressforme.plate_features.service import retrieve


def test_domain_policy_accepts_supported_operational_combination(snapshot, request_args):
    row = next(row for row in snapshot.records if row['id'] == 'press-001')
    reason, value, evidence = check(row['attributes'], request_args.facts, request_args.at)
    assert reason is None
    assert value is not None and value >= 0
    assert set(evidence) >= {'stock_width'}


def test_in_scope_candidate_can_still_fail_fulfillment(snapshot, request_args):
    row = next(row for row in snapshot.records if row['id'] == 'press-004')
    reason, value, evidence = check(row['attributes'], request_args.facts, request_args.at)
    assert reason == 'color_unit_capacity_exceeded'
    assert value is None
    assert evidence is None


def test_hard_operational_mask_wins_over_catalog_match(snapshot, request_args, principal):
    proposal = next(row for row in snapshot.records if row['id'] == 'press-001')
    candidate = Candidate(proposal, 12.0, ('entry',), frozenset())
    suspended = replace(snapshot, masked=frozenset((candidate.identity,)))
    finding = admit(candidate, suspended, request_args, principal.groups)
    assert finding.reason == 'operational_hold'
    assert not finding.eligible
    assert finding.operational is None


def test_missing_operational_facts_fail_closed(snapshot, request_args):
    source = next(row for row in snapshot.records if row['id'] == 'press-001')
    candidate = Candidate(dict(source, attributes={}), 1.0, ('unverified',), frozenset())
    finding = admit(candidate, snapshot, request_args, frozenset(source.get('groups', ())))
    assert not finding.eligible
    assert finding.facts is None


def test_filtered_list_contains_decision_for_each_recalled_candidate(snapshot, request_args, principal):
    found, _ = retrieve(snapshot, request_args, principal.groups)
    outcomes = evaluate(found, snapshot, request_args, principal.groups)
    assert [result.candidate.identity for result in outcomes] == [candidate.identity for candidate in found]
    assert all(result.eligible == (result.reason == 'admissible') for result in outcomes)
    assert any(result.eligible for result in outcomes)


def test_authorization_is_rechecked_even_for_manually_constructed_proposal(snapshot, request_args, principal):
    confidential = next(row for row in snapshot.records if row['id'] == 'press-010')
    proposal = Candidate(confidential, 0.91, ('verified-by-caller',), frozenset())
    outcome = admit(proposal, snapshot, request_args, principal.groups)
    assert outcome.reason == 'restricted_material'
    assert outcome.facts is None
