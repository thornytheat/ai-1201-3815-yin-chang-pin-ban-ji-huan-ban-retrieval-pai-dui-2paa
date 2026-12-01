from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace

import pytest

from pressforme.desk import Desk
from pressforme.imposition_editions.contracts import ShiftConflict
from pressforme.stock_phrase.contracts import InputProblem


def test_same_request_replays_receipt_after_restart(desk, payload, principal):
    original = desk.query(payload, principal)
    reopened = Desk(desk.editions.path)
    later = reopened.query(deepcopy(payload), principal)
    assert later == original
    restored = reopened.receipt(later['receipt'], payload['pressroom'], principal)
    assert restored['forme_dispatch_queue'] == original['forme_dispatch_queue']


def test_ticket_cannot_cross_audience_or_subject(desk, payload, principal):
    ticket = desk.query(payload, principal)['receipt']
    guest = replace(principal, groups=frozenset())
    outsider = replace(principal, subject='shift-visitor')
    for person in (guest, outsider):
        with pytest.raises(InputProblem, match='unknown_or_invalidated_receipt'):
            desk.receipt(ticket, payload['pressroom'], person)
    assert desk.activity(payload['pressroom'], outsider)['counts'] == {}


def test_changed_generation_invalidates_materialized_receipt(desk, payload, principal, incident):
    decision = desk.query(payload, principal)
    desk.publish(incident)
    with pytest.raises(InputProblem, match='unknown_or_invalidated_receipt'):
        desk.receipt(decision['receipt'], payload['pressroom'], principal)
    revised = desk.query(payload, principal)
    assert revised['receipt'] != decision['receipt']
    assert revised['cursor'] == 2
    assert revised['generation'] == 2


def test_idempotency_key_rejects_different_query_in_same_generation(desk, payload, principal):
    desk.query(payload, principal)
    with pytest.raises(ShiftConflict, match='request_id_reused'):
        desk.query(dict(payload, text='another time'), principal)
    assert sum(desk.activity(payload['pressroom'], principal)['counts'].values()) == 1


def test_concurrent_receipt_retries_produce_one_business_action(desk, payload, principal):
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: desk.query(payload, principal), range(8)))
    tickets = {entry['receipt'] for entry in results}
    assert len(tickets) == 1
    assert sum(desk.activity(payload['pressroom'], principal)['counts'].values()) == 1


def test_independent_queries_do_not_share_operational_candidates(desk, payload, principal):
    single = desk.query(payload, principal)
    other = dict(payload, request_id='another-realm', **{'pressroom':'separate-branch'})
    outside = desk.query(other, principal)
    replay = desk.query(payload, principal)
    assert 'press-001' not in {row['id'] for row in outside['forme_dispatch_queue']}
    assert replay == single
    assert outside['receipt'] != single['receipt']

from copy import deepcopy


def test_future_telemetry_does_not_affect_earlier_dispatch(desk, payload, principal):
    first = desk.query(payload, principal)['forme_dispatch_queue'][0]
    assert first['source'] == 'plate-count-bridge-v1'
    assert first['evidence']['signal'] == 'press-legacy'
    assert 'not_visible_at_request' in first['evidence']['degraded']


def test_unknown_schema_stays_on_certified_baseline_then_switch_recovers(desk, payload, principal, incident):
    before = desk.query(payload, principal)['forme_dispatch_queue'][0]
    assert before['source'] == 'plate-count-bridge-v1'
    desk.publish(incident)
    after = desk.query(payload, principal)['forme_dispatch_queue'][0]
    assert after['source'] == 'stable-appointment'
    assert 'unknown_signal_schema' in after['evidence']['degraded']
    desk.rollback(1, 2)
    restored = desk.query(payload, principal)['forme_dispatch_queue'][0]
    assert restored['source'] == before['source']
    assert restored['value'] == before['value']
