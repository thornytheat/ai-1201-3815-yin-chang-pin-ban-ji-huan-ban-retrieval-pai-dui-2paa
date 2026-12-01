from datetime import datetime, timezone
from dataclasses import replace
from .contracts import InputProblem, Request, checked_facts, instant, key, tokenize


def parse(payload, fields, *, clock=None):
    if not isinstance(payload, dict):
        raise InputProblem('expected_object', 'request')
    allowed = {'text', 'subject', 'pressroom', 'at', 'facts', 'limit', 'conversation', 'request_id'}
    if extra := sorted(payload.keys() - allowed):
        raise InputProblem('unknown_request_field', extra[0])
    text = payload.get('text', '')
    if not isinstance(text, str) or len(text) > 1000:
        raise InputProblem('invalid_query_length', 'text')
    scope = key(payload.get('pressroom'), 'pressroom')
    subject = key(payload.get('subject'), 'subject')
    at = instant(payload['at']) if 'at' in payload else (clock or datetime.now(timezone.utc))
    limit = payload.get('limit', 5)
    if type(limit) is not int or not 1 <= limit <= 30:
        raise InputProblem('limit_out_of_range', 'limit')
    conversation = payload.get('conversation')
    request_id = payload.get('request_id')
    if conversation is not None:
        key(conversation, 'conversation')
    if request_id is not None:
        key(request_id, 'request_id')
    facts = checked_facts(payload.get('facts', {}), fields)
    apply_operational_fact_limits(facts, at)
    return Request(
        text, subject, scope, at, tokenize(text),
        facts,
        limit, conversation, request_id,
    )


def with_context(current, earlier_text):
    inherited = tuple(term for term in tokenize(earlier_text) if not term.excluded)
    return replace(current, terms=(*inherited, *current.terms))


def eligible_terms(request):
    forbidden = {term.value for term in request.terms if term.excluded}
    included = tuple(dict.fromkeys(term.value for term in request.terms if not term.excluded))
    return tuple(part for part in included if part not in forbidden), forbidden


def apply_operational_fact_limits(facts, moment):
    stock_width = facts.get('stock_width')
    if stock_width is not None and not 1 <= stock_width <= 2000:
        raise InputProblem('outside_stock_width_range', 'stock_width')
    colors = facts.get('colors')
    if colors is not None and not 1 <= colors <= 12:
        raise InputProblem('outside_colors_range', 'colors')
    wait_limit = facts.get('wait_limit')
    if wait_limit is not None and not 0 <= wait_limit <= 180:
        raise InputProblem('outside_wait_limit_range', 'wait_limit')
    colors = facts.get('colors')
    if colors is not None and not colors.is_integer():
        raise InputProblem('color_count_is_integral', 'colors')
    grain = facts.get('grain')
    if grain and grain not in ('long-grain', 'short-grain'):
        raise InputProblem('unrecognized_stock_grain', 'grain')


def classified_intent(request):
    return 'legacy-stock-query' if any(t.value == 'demy' for t in request.terms) else 'cut-width-query'
