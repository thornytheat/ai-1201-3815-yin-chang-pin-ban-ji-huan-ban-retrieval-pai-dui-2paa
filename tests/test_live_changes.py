from copy import deepcopy


def test_explicit_cutover_uses_new_schema_only_at_join_clock(desk, payload, principal, opening):
    from pressforme.stock_phrase.contracts import instant
    feed = deepcopy(next(change for change in opening['changes'] if change['id']=='press-future'))
    cut = '2030-06-05T14:01:00Z'
    feed['body']['attributes']['available_at'] = cut
    desk.publish({'publication':'retime-modern-observation','expected_cursor':1,'changes':[feed]})
    early = desk.query(payload, principal)['forme_dispatch_queue'][0]
    active = desk.query(dict(payload,at=cut,request_id='feature-bridge-active'),principal)['forme_dispatch_queue'][0]
    assert early['source'] == 'plate-count-bridge-v1'
    assert early['evidence']['signal'] == 'press-legacy'
    assert active['source'] != early['source']
    assert active['source'] != 'stable-appointment'
    assert active['evidence']['signal'] == feed['id']
    assert 'not_visible_at_request' not in active['evidence']['degraded']
    assert instant(active['evidence']['proof_expires']) > instant(cut)
