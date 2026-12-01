from dataclasses import replace

from pressforme.forme_dispatch.contracts import assignment_key, list_rejections, safe_scalar
from pressforme.forme_dispatch.service import choose, decision_envelope
from pressforme.press_constraints.service import evaluate
from pressforme.plate_features.service import retrieve


def materialize(snapshot, request_args, principal):
    candidates, metadata = retrieve(snapshot, request_args, principal.groups)
    return evaluate(candidates, snapshot, request_args, principal.groups), metadata


def test_empty_admissible_slate_has_a_structured_manual_action(snapshot, request_args):
    selected = choose([], request_args, {}, {})
    payload = decision_envelope(selected, request_args, snapshot, {})
    assert payload['action'] == 'hold-for-plate-inspection'
    assert payload['forme_dispatch_queue'] == []
    assert selected.evidence['eligible_count'] == 0
    assert payload['generation'] == snapshot.generation


def test_receipt_retains_catalog_generation_and_real_operational_evidence(snapshot, request_args, principal):
    findings, metadata = materialize(snapshot, request_args, principal)
    choices = choose(findings, request_args, metadata, {})
    receipt = decision_envelope(choices, request_args, snapshot, metadata)
    assert receipt['snapshot'] == snapshot.digest
    assert receipt['safety_epoch'] == snapshot.safety_epoch
    assert receipt['forme_dispatch_queue'][0]['evidence']
    assert receipt['forme_dispatch_queue'][0]['channels']


def test_response_limits_and_identifier_uniqueness(snapshot, request_args, principal):
    findings, metadata = materialize(snapshot, request_args, principal)
    request_args = replace(request_args, limit=1)
    selected = choose(findings, request_args, metadata, {})
    assert len(selected.ordered) == 1
    assert selected.evidence['unique_selected'] == 1
    assert selected.evidence['eligible_count'] >= selected.evidence['unique_selected']


def test_rejection_counts_do_not_expose_candidate_names(snapshot, request_args, principal):
    findings, _ = materialize(snapshot, request_args, principal)
    rejected = list_rejections(findings)
    assert sum(rejected.values()) == sum(not item.eligible for item in findings)
    assert 'press-004' not in rejected
    assert all(type(count) is int for count in rejected.values())


def test_assignment_encoding_keeps_subject_boundaries_intact():
    assert assignment_key('west', 'a.bc') != assignment_key('west.a', 'bc')
    assert assignment_key('west', 1) == assignment_key('west', 1)
    assert len(assignment_key('west', 'account')) == 64


def test_malformed_config_scalars_do_not_poison_ordering():
    assert safe_scalar(float('nan'), default=30) == 30
    assert safe_scalar(float('inf'), default=30) == 30
    assert safe_scalar(True, default=5) == 5
    assert safe_scalar(2.5) == 2.5
