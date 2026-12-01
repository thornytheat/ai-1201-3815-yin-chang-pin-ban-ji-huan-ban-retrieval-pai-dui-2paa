from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from pressforme.api import create_app
from pressforme.desk import Desk
from pressforme.forme_dispatch.contracts import Principal
from pressforme.imposition_editions.contracts import ShiftConflict
from pressforme.stock_phrase.contracts import InputProblem


CLOCK = datetime.fromisoformat('2030-06-05T14:00:00+00:00')
DATA = Path(__file__).resolve().parents[1] / 'sample_data'
SCOPE = 'north-plate-room'


def lineup_payload(request_id='lineup-1', **overrides):
    payload = {
        'subject': 'preview-operator',
        'pressroom': SCOPE,
        'at': '2030-06-05T14:00:00Z',
        'request_id': request_id,
        'shift_handover': '2030-06-05T15:30:00Z',
        'orders': [
            {'order_id': 'rush-cover', 'urgent': True, 'text': 'ＤＥＭＹ',
             'facts': {'stock_width': 460, 'grain': 'long-grain', 'colors': 4, 'wait_limit': 45},
             'occupy_minutes': 60, 'latest_start': '2030-06-05T15:00:00Z'},
            {'order_id': 'standard-insert', 'urgent': False, 'text': 'ＤＥＭＹ',
             'facts': {'stock_width': 460, 'grain': 'long-grain', 'colors': 4, 'wait_limit': 45},
             'occupy_minutes': 90, 'latest_start': '2030-06-05T16:30:00Z'},
        ],
    }
    payload.update(overrides)
    return payload


@pytest.fixture
def second_press():
    return {
        'publication': 'press-second-machine',
        'expected_cursor': 1,
        'changes': [
            {'id': 'press-002', 'kind': 'press', 'op': 'put', 'body': {
                'label': 'Demy imposition press C07',
                'text': 'Imposition plate desk for legacy demy-format short runs',
                'scope': SCOPE,
                'attributes': {'min_width': 440, 'max_width': 530,
                               'grain_directions': ['long-grain'],
                               'color_towers': 6, 'reserved_wait': 40},
                'terms': ['imposition']}},
        ],
    }


def test_urgent_takes_shortest_wait_and_trailing_order_may_pass_handover(desk, principal):
    decision = desk.lineup(lineup_payload(), principal)
    assert decision['action'] == 'dispatch-press-lineup'
    assert decision['shift_handover'] == '2030-06-05T15:30:00+00:00'
    rush, standard = decision['lineup']
    assert rush['urgent'] and rush['priority'] == 1
    assert rush['press_choice'] == 'press-001'
    assert rush['start'] == '2030-06-05T14:06:00+00:00'
    assert rush['past_handover'] is False
    # 只有一台可用机台时，另一张顺延到急单时段之后，绝不重叠
    assert standard['press_choice'] == 'press-001'
    assert standard['start'] == rush['end']
    assert standard['past_handover'] is True


def test_colliding_first_choices_resolve_and_signoff_shows_machines(desk, principal, second_press):
    desk.publish(second_press)
    decision = desk.lineup(lineup_payload(), principal)
    rush, standard = decision['lineup']
    # 两张单首选都是 press-001：急单先拿，另一张改分次优机台
    assert rush['press_choice'] == 'press-001'
    assert standard['press_choice'] == 'press-002'
    assert standard['start'] == '2030-06-05T14:40:00+00:00'
    signed = desk.lineup_handover(decision['receipt'], SCOPE, principal, clock=CLOCK)
    assert signed['signed'] and signed['changed']
    status = desk.lineup_status(decision['receipt'], SCOPE, principal, clock=CLOCK)
    assert status['signed'] and not status['pending']
    machines = {order['order_id']: order['press_choice'] for order in status['orders']}
    assert machines == {'rush-cover': 'press-001', 'standard-insert': 'press-002'}
    assert all(order['signed'] for order in status['orders'])


def test_machine_missing_latest_start_is_not_a_candidate(desk, principal, second_press):
    desk.publish(second_press)
    payload = lineup_payload()
    payload['orders'][1]['latest_start'] = '2030-06-05T14:30:00Z'
    decision = desk.lineup(payload, principal)
    rush, standard = decision['lineup']
    assert rush['status'] == 'assigned'
    assert standard['status'] == 'unassigned'
    assert standard['candidates'] == []
    assert standard['rejected']['latest_start_missed'] == 2
    assert decision['action'] == 'hold-lineup-for-review'
    with pytest.raises(InputProblem, match='lineup_not_ready_for_signoff'):
        desk.lineup_handover(decision['receipt'], SCOPE, principal, clock=CLOCK)


def test_signoff_is_atomic_and_recovers_after_restart(desk, principal, second_press):
    desk.publish(second_press)
    decision = desk.lineup(lineup_payload(), principal)
    ticket = decision['receipt']
    signed = desk.lineup_handover(ticket, SCOPE, principal, clock=CLOCK)
    assert signed['changed']
    again = desk.lineup_handover(ticket, SCOPE, principal, clock=CLOCK)
    assert not again['changed']
    assert again['first_checked_at'] == signed['first_checked_at']
    reopened = Desk(desk.editions.path)
    status = reopened.lineup_status(ticket, SCOPE, principal, clock=CLOCK)
    assert status['signed'] and not status['pending']
    assert {order['signed'] for order in status['orders']} == {True}


def test_conflicting_signoff_is_rejected_and_leaves_both_orders_pending(desk, principal, second_press):
    desk.publish(second_press)
    first = desk.lineup(lineup_payload('lineup-a'), principal)
    second = desk.lineup(lineup_payload('lineup-b'), principal)
    assert desk.lineup_handover(first['receipt'], SCOPE, principal, clock=CLOCK)['changed']
    with pytest.raises(ShiftConflict, match='lineup_window_conflict'):
        desk.lineup_handover(second['receipt'], SCOPE, principal, clock=CLOCK)
    status = desk.lineup_status(second['receipt'], SCOPE, principal, clock=CLOCK)
    assert status['pending'] and not status['signed']
    assert {order['signed'] for order in status['orders']} == {False}


def test_concurrent_signoff_never_double_books_a_machine(desk, principal, second_press):
    desk.publish(second_press)
    first = desk.lineup(lineup_payload('race-a'), principal)
    second = desk.lineup(lineup_payload('race-b'), principal)

    def attempt(ticket):
        try:
            desk.lineup_handover(ticket, SCOPE, principal, clock=CLOCK)
            return 'signed'
        except ShiftConflict:
            return 'conflict'

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = sorted(pool.map(attempt, [first['receipt'], second['receipt']]))
    assert outcomes == ['conflict', 'signed']


def test_signed_windows_steer_the_next_lineup_away(desk, principal, second_press):
    desk.publish(second_press)
    first = desk.lineup(lineup_payload('steer-a'), principal)
    desk.lineup_handover(first['receipt'], SCOPE, principal, clock=CLOCK)
    payload = lineup_payload('steer-b')
    payload['orders'][0]['latest_start'] = '2030-06-05T16:00:00Z'
    follow = desk.lineup(payload, principal)
    rush = follow['lineup'][0]
    # press-001 的 14:06 首选时段已被上一批签收占去，急单顺延到其之后
    assert rush['press_choice'] == 'press-001'
    assert rush['start'] == '2030-06-05T15:06:00+00:00'
    assert follow['action'] == 'dispatch-press-lineup'
    assert desk.lineup_handover(follow['receipt'], SCOPE, principal, clock=CLOCK)['changed']


def test_lineup_receipt_replays_under_same_request_id(desk, principal):
    first = desk.lineup(lineup_payload('replay'), principal)
    again = desk.lineup(lineup_payload('replay'), principal)
    assert again == first
    changed = lineup_payload('replay')
    changed['orders'][0]['occupy_minutes'] = 45
    with pytest.raises(ShiftConflict, match='request_id_reused'):
        desk.lineup(changed, principal)


def test_lineup_request_validation(desk, principal):
    cases = []
    two_urgent = lineup_payload('v1')
    two_urgent['orders'][1]['urgent'] = True
    cases.append((two_urgent, 'lineup_requires_one_urgent_order'))
    none_urgent = lineup_payload('v2')
    none_urgent['orders'][0]['urgent'] = False
    cases.append((none_urgent, 'lineup_requires_one_urgent_order'))
    zero_occupy = lineup_payload('v3')
    zero_occupy['orders'][0]['occupy_minutes'] = 0
    cases.append((zero_occupy, 'invalid_fact'))
    no_occupy = lineup_payload('v4')
    del no_occupy['orders'][0]['occupy_minutes']
    cases.append((no_occupy, 'invalid_fact'))
    unknown_order_field = lineup_payload('v5')
    unknown_order_field['orders'][0]['color'] = 4
    cases.append((unknown_order_field, 'unknown_request_field'))
    single = lineup_payload('v6')
    single['orders'] = single['orders'][:1]
    cases.append((single, 'lineup_requires_2_to_8_orders'))
    duplicate = lineup_payload('v7')
    duplicate['orders'][1]['order_id'] = 'rush-cover'
    cases.append((duplicate, 'duplicate_order_id'))
    early_handover = lineup_payload('v8', shift_handover='2030-06-05T13:00:00Z')
    cases.append((early_handover, 'shift_handover_before_dispatch'))
    bad_start = lineup_payload('v9')
    bad_start['orders'][0]['latest_start'] = 'not-a-time'
    cases.append((bad_start, 'invalid_timestamp'))
    unknown_top = lineup_payload('v10', extra=1)
    cases.append((unknown_top, 'unknown_request_field'))
    for payload, code in cases:
        with pytest.raises(InputProblem, match=code):
            desk.lineup(payload, principal)


def test_lineup_auth_rules(desk, principal):
    reader = Principal('preview-operator', frozenset(), False)
    with pytest.raises(InputProblem, match='clock_override_requires_operator'):
        desk.lineup(lineup_payload('clock'), reader)
    with pytest.raises(InputProblem, match='subject_mismatch'):
        desk.lineup(lineup_payload('subj'), replace(principal, subject='other-operator'))
    guest = Principal('public', frozenset())
    decision = desk.lineup(lineup_payload('auth'), principal)
    with pytest.raises(InputProblem, match='authenticated_handover_required'):
        desk.lineup_handover(decision['receipt'], SCOPE, guest, clock=CLOCK)


def test_http_lineup_flow(desk, second_press, monkeypatch):
    monkeypatch.setenv('APP_OPERATOR_TOKEN', 'lineup-check')
    monkeypatch.setenv('APP_OPERATOR_GROUPS', 'press-desk')
    with TestClient(create_app(desk.editions.path)) as client:
        auth = {'Authorization': 'Bearer lineup-check'}
        published = client.post('/press/publications', json=second_press, headers=auth)
        assert published.status_code == 201
        payload = lineup_payload('http', subject='operator')
        anonymous = client.post('/press/lineup-forme', json=payload)
        assert anonymous.status_code == 403
        decided = client.post('/press/lineup-forme', json=payload, headers=auth)
        assert decided.status_code == 200, decided.text
        body = decided.json()
        assert body['action'] == 'dispatch-press-lineup'
        status = client.get(f"/press/receipts/{body['receipt']}/lineup",
                            params={'scope': SCOPE}, headers=auth)
        assert status.status_code == 200, status.text
        reading = status.json()
        assert reading['pending'] is True and reading['signed'] is False
        assert {order['press_choice'] for order in reading['orders']} == {'press-001', 'press-002'}


def test_cli_lineup_forme_from_sample_file(tmp_path):
    db = tmp_path / 'lineup.sqlite'
    env = os.environ | {'PYTHONPATH': str(DATA.parent / 'src')}
    seed = subprocess.run([sys.executable, '-m', 'pressforme.cli', '--db', str(db),
                           '--data', str(DATA), 'seed'],
                          text=True, capture_output=True, timeout=10, env=env)
    assert seed.returncode == 0, seed.stderr
    decided = subprocess.run([sys.executable, '-m', 'pressforme.cli', '--db', str(db),
                              'lineup-forme', '--from', str(DATA / 'press-lineup-request.json'),
                              '--groups', 'press-desk'],
                             text=True, capture_output=True, timeout=10, env=env)
    assert decided.returncode == 0, decided.stderr
    body = json.loads(decided.stdout)
    assert body['action'] == 'dispatch-press-lineup'
    rush = body['lineup'][0]
    assert rush['order_id'] == 'rush-cover'
    assert rush['press_choice'] == 'press-001'
    assert body['lineup'][1]['past_handover'] is True
