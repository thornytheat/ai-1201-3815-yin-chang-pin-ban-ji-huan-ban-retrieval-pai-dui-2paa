from datetime import timedelta

import pytest

from pressforme.stock_phrase.contracts import InputProblem, instant


@pytest.fixture
def issued(desk, payload, principal):
    result = desk.query(payload, principal)
    lead = result['forme_dispatch_queue'][0]
    assert isinstance(lead['evidence']['proof_boundary'], str)
    return result, lead


def test_choice_time_window_is_included_with_matching_handover_policy(issued):
    receipt, lead = issued
    validity = receipt['decision_window']
    cutoff = instant(lead['evidence']['proof_expires'])
    assert cutoff > instant(receipt['as_of'])
    assert validity['valid_by_choice'][lead['id']] == lead['evidence']['proof_expires']
    intervals = validity['valid_by_choice'].values()
    assert min(intervals) == validity['earliest_recheck_at']
    assert len(validity['valid_by_choice']) == len(receipt['forme_dispatch_queue'])
    assert receipt['handover_check']['can_confirm'] is True


def test_handover_deadline_is_half_open(desk, issued, payload, principal):
    result, lead = issued
    close = instant(lead['evidence']['proof_expires'])
    who, where = result['receipt'], payload['pressroom']
    request = {'choice':lead['id']}
    before = desk.handover(who, where, request, principal, clock=close-timedelta(microseconds=1))
    assert before['press_choice'] == lead['id']
    with pytest.raises(InputProblem, match='handover_outside_current_proof_window'):
        desk.handover(who, where, request, principal, clock=close)
    with pytest.raises(InputProblem, match='handover_outside_current_proof_window'):
        desk.handover(who, where, request, principal, clock=instant(result['as_of'])-timedelta(seconds=1))
    sheet = desk.activity(where, principal)
    assert len(sheet['recent_handovers']) == 1


def test_edition_proof_read_uses_opting_operator_timestamp(desk, issued, payload, principal):
    value, chosen = issued
    moment = instant(value['as_of'])
    before = desk.receipt(value['receipt'], payload['pressroom'], principal, clock=moment)
    assert before == value
    expiry = instant(value['decision_window']['earliest_recheck_at'])
    with pytest.raises(InputProblem, match='unknown_or_invalidated_receipt'):
        desk.receipt(value['receipt'], payload['pressroom'], principal, clock=expiry)
    still_stored = desk.activity(payload['pressroom'], principal)
    assert still_stored['counts'].get('dispatch-print-forme') == 1
    assert value['decision_window']['valid_by_choice'][chosen['id']]


def test_stale_handover_cannot_write_after_switch_restores_visible_catalog(desk, issued, payload, principal, incident):
    value, chosen = issued
    scope = payload['pressroom']
    desk.publish(incident)
    restored = desk.rollback(1, 2)
    assert restored['generation'] == value['generation']
    assert restored['cursor'] > value['cursor']
    with pytest.raises(InputProblem, match='unknown_or_invalidated_receipt'):
        desk.handover(value['receipt'], scope, {'choice':chosen['id']}, principal, clock=instant(value['as_of']))
    assert desk.activity(scope, principal)['recent_handovers'] == []


def test_published_revision_state_cannot_be_altered_through_returned_view(desk, request_args):
    with desk.editions.connection() as con:
        receipt_view = desk.editions.view(con, request_args.at, request_args.scope)
    rows = [row for row in receipt_view.records if row['id'] == 'press-001']
    assert len(rows) == 1
    original = rows[0]['label']
    rows[0]['label'] = 'discarded local change'
    with desk.editions.connection() as con:
        review = desk.editions.view(con, request_args.at, request_args.scope)
    assert receipt_view.digest == review.digest
    assert next(row['label'] for row in review.records if row['id']=='press-001') == original
