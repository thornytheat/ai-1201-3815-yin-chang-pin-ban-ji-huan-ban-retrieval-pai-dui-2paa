from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import pytest

from pressforme.desk import Desk
from pressforme.imposition_editions.contracts import ShiftConflict
from pressforme.stock_phrase.contracts import InputProblem


def test_publication_replay_preserves_cursor_and_rejects_changed_payload(desk, opening):
    same = desk.publish(opening)
    assert same['cursor'] == 1
    same['accepted'].clear()
    assert desk.publish(opening)['accepted']
    opening['changes'].reverse()
    with pytest.raises(ShiftConflict, match='publication_id_reused'):
        desk.publish(opening)


def test_concurrent_operator_writes_use_one_cursor(desk, incident):
    def apply(name):
        message = dict(incident, publication=name)
        try:
            return desk.publish(message)['cursor']
        except ShiftConflict as error:
            return error.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(apply, ('duty-east', 'duty-west')))
    assert result.count(2) == 1
    assert result.count('stale_cursor') == 1
    assert desk.status()['cursor'] == 2


def test_half_open_visibility_window_retains_only_live_records(desk, request_args):
    cut = request_args.at.isoformat()
    desk.publish({'publication':'close-at-dispatch', 'expected_cursor':1, 'changes':[
        {'id':'at-cut','kind':'press','op':'put','body':{'label':'the counterpart','scope':request_args.scope,'valid_until':cut}},
        {'id':'from-cut','kind':'press','op':'put','body':{'label':'next counterpart','scope':request_args.scope,'valid_from':cut}},
    ]})
    from pressforme.plate_features.contracts import reachable
    with desk.editions.connection() as connection:
        view = desk.editions.view(connection, request_args.at, request_args.scope)
    row_by_id = {row['id']: row for row in view.records}
    assert reachable(row_by_id['from-cut'], request_args)
    assert not reachable(row_by_id['at-cut'], request_args)


def test_invalid_destructive_change_rolls_back_prior_control(desk, request_args):
    block = {'id':'stop-only','kind':'block','op':'put','body':{'target':'press-001','scope':request_args.scope}}
    damaged = {'id':'broken','kind':'block','op':'put','body':{'scope':request_args.scope}}
    with pytest.raises(InputProblem, match='invalid_control_event'):
        desk.publish({'publication':'invalid-control','expected_cursor':1,'changes':[block, damaged]})
    with desk.editions.connection() as con:
        view = desk.editions.view(con, request_args.at, request_args.scope)
    assert view.cursor == 1
    assert view.safety_epoch == 0
    assert 'press-001' not in view.masked


def test_publish_quarantines_record_and_reports_precise_row(desk, incident):
    output = desk.publish(incident)
    assert output['quarantined'] == [
        {'row': len(incident['changes']), 'field':'label', 'reason':'missing_label'},
    ]
    assert 'press-incomplete' not in output['accepted']
    assert desk.status()['generation'] == 2
    assert desk.history()[0] == output


def test_switch_restores_catalog_without_resetting_write_cursor(desk, incident, request_args):
    prior = desk.publish(incident)
    result = desk.rollback(1, prior['cursor'])
    assert result == {'generation':1, 'cursor':3, 'safety_epoch':prior['safety_epoch']}
    reopened = Desk(desk.editions.path)
    assert reopened.status() == result
    with reopened.editions.connection() as con:
        view = reopened.editions.view(con, request_args.at, request_args.scope)
    assert view.generation == 1
    if prior['safety_epoch']:
        assert 'press-001' in view.masked



def test_duplicate_identity_cannot_replace_in_same_publication(desk, opening):
    row = deepcopy(opening['changes'][0])
    amended = deepcopy(row)
    amended['body']['label'] = 'different description'
    with pytest.raises(InputProblem, match='duplicate_record_in_publication'):
        desk.publish({'publication':'conflicting-id','expected_cursor':1,'changes':[row, amended]})
    assert desk.status()['cursor'] == 1
