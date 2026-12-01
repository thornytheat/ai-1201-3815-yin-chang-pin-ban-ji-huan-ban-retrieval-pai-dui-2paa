from datetime import datetime, timezone

import pytest

from pressforme.stock_phrase.contracts import InputProblem, instant, tokenize
from pressforme.stock_phrase.service import parse, eligible_terms, with_context
from pressforme.settings import REQUEST_FIELDS


def test_nameplate_offsets_include_source_width_and_combining_mark():
    message = '🔎 ＦＸ－１２ Cafe\u0301'
    parsed = tokenize(message)
    assert [term.value for term in parsed] == ['fx-12', 'café']
    assert message[parsed[0].start:parsed[0].end] == 'ＦＸ－１２'
    assert message[parsed[1].start:parsed[1].end] == 'Cafe\u0301'


def test_excluded_descriptor_wins_over_repeated_positive(payload):
    payload['text'] = 'north -glass glass south'
    request = parse(payload, REQUEST_FIELDS)
    positive, negative = eligible_terms(request)
    assert positive == ('north', 'south')
    assert negative == {'glass'}
    assert request.terms[1].excluded


def test_offsets_remain_valid_for_ligatures_and_apostrophes():
    text = 'ﬂow — １２.５０'
    item, amount = tokenize(text)
    assert item.value == 'flow'
    assert text[item.start:item.end] == 'ﬂow'
    assert text[amount.start:amount.end] == '１２.５０'


def test_timezone_is_normalized_before_window_comparison(payload):
    payload['at'] = '2030-06-05T22:00:00+08:00'
    request = parse(payload, REQUEST_FIELDS)
    assert request.at == datetime(2030, 6, 5, 14, tzinfo=timezone.utc)
    with pytest.raises(InputProblem, match='timestamp_requires_offset'):
        instant('2030-06-05T22:00:00')


def test_unknown_facts_do_not_become_implicit_access_groups(payload):
    payload['facts']['access_groups'] = ['privileged']
    with pytest.raises(InputProblem) as captured:
        parse(payload, REQUEST_FIELDS)
    assert captured.value.field == 'access_groups'
    assert captured.value.code == 'unknown_fact'


def test_cursor_identifiers_keep_precise_text(payload):
    payload['subject'] = '00009223372036854775807'
    request = parse(payload, REQUEST_FIELDS)
    assert request.subject == '00009223372036854775807'
    assert request.limit == payload['limit']
    assert request.scope == payload['pressroom']


def test_followup_rechecks_negative_descriptor_against_inherited_terms(payload):
    payload['text'] = 'where -west'
    request = with_context(parse(payload, REQUEST_FIELDS), 'east west')
    include, exclude = eligible_terms(request)
    assert include == ('east', 'where')
    assert exclude == {'west'}
