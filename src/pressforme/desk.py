import json
from datetime import datetime, timezone
from pathlib import Path
from .settings import REQUEST_FIELDS
from .stock_phrase.contracts import InputProblem, key
from .stock_phrase.service import classified_intent, parse
from .imposition_editions.service import Editions
from .plate_features.service import recall_channel_receipt, retrieve
from .press_constraints.service import duty_review, evaluate
from .forme_dispatch.contracts import Principal
from .forme_dispatch.service import approval_deadline, choose, decision_envelope, review_offer, verify_handover
from .press_lineup.contracts import parse_lineup
from .press_lineup.service import plan
from .press_queue_book import service as journal


class Desk:
    def __init__(self, db):
        self.editions = Editions(db, journal.setup)

    def publish(self, payload):
        if not isinstance(payload, dict):
            raise InputProblem('expected_object', 'publication')
        if set(payload) - {'publication', 'expected_cursor', 'changes'}:
            raise InputProblem('unexpected_publication_field', 'publication')
        return self.editions.publish(payload)

    def status(self):
        with self.editions.connection() as con:
            return self.editions.status(con)

    def history(self):
        with self.editions.connection() as con:
            return self.editions.history(con)

    def rollback(self, generation, cursor):
        return self.editions.rollback(generation, cursor)

    def query(self, payload, principal):
        request = parse(payload, REQUEST_FIELDS)
        if request.subject != principal.subject:
            raise InputProblem('subject_mismatch', 'subject')
        if 'at' in payload and not principal.operator:
            raise InputProblem('clock_override_requires_operator', 'at')
        with self.editions.connection(write=True) as con:
            view = self.editions.view(con, request.at, request.scope)
            identity, prior = journal.check_replay(con, request, principal, view, payload)
            if prior is not None:
                return prior

            candidates, metadata = retrieve(request=request, view=view, groups=principal.groups)

            metadata['intent'] = classified_intent(request)
            metadata['source_tally'] = recall_channel_receipt(candidates, view)
            findings = evaluate(candidates, view, request, principal.groups)
            metadata['intake_review'] = duty_review(findings, request)
            chosen = choose(findings, request, metadata, {})
            decision = decision_envelope(chosen, request, view, metadata)
            decision['handover'] = review_offer(chosen, request)
            decision['handover_check'] = verify_handover(decision)
            decision['decision_window'] = approval_deadline(decision)

            return journal.file_receipt(con, decision, request, principal, view, payload, identity)

    def receipt(self, ticket, scope, principal, *, clock=None):
        key(scope, 'pressroom')
        key(ticket, 'receipt')
        with self.editions.connection() as con:
            moment = clock or datetime.now(timezone.utc)
            view = self.editions.view(con, moment, scope)
            saved = journal.open_receipt(con, ticket, principal, view)
            if saved is None or saved['pressroom'] != scope or journal.potential_expiry(saved, moment):
                raise InputProblem('unknown_or_invalidated_receipt', 'receipt')
            return saved

    def activity(self, scope, principal):
        key(scope, 'pressroom')
        with self.editions.connection() as con:
            view = self.editions.view(con, datetime.now(timezone.utc), scope)
            return journal.summarize(con, principal, scope, view)

    def seed(self, data_dir):
        source = Path(data_dir) / 'press-opening.json'
        with source.open(encoding='utf-8') as stream:
            return self.publish(json.load(stream))

    def handover(self, ticket, scope, payload, principal, *, clock=None):
        key(scope, 'pressroom')
        key(ticket, 'receipt')
        if not principal.operator and principal.subject == 'public':
            raise InputProblem('authenticated_handover_required', 'subject')
        if not isinstance(payload, dict) or set(payload) != {'choice'}:
            raise InputProblem('expected_handover_choice', 'choice')
        moment = clock or datetime.now(timezone.utc)
        with self.editions.connection(write=True) as con:
            view = self.editions.view(con, moment, scope)
            return journal.register_handover(con, ticket, payload['choice'], scope, view, principal, moment)

    def lineup(self, payload, principal):
        batch = parse_lineup(payload, REQUEST_FIELDS)
        if batch.subject != principal.subject:
            raise InputProblem('subject_mismatch', 'subject')
        if 'at' in payload and not principal.operator:
            raise InputProblem('clock_override_requires_operator', 'at')
        with self.editions.connection(write=True) as con:
            view = self.editions.view(con, batch.at, batch.scope)
            identity, prior = journal.check_replay(con, batch, principal, view, payload)
            if prior is not None:
                return prior
            busy = journal.signed_windows(con, batch.scope)
            decision = plan(view, batch, principal.groups, busy)
            return journal.file_receipt(con, decision, batch, principal, view, payload, identity)

    def lineup_handover(self, ticket, scope, principal, *, clock=None):
        key(scope, 'pressroom')
        key(ticket, 'receipt')
        if not principal.operator and principal.subject == 'public':
            raise InputProblem('authenticated_handover_required', 'subject')
        moment = clock or datetime.now(timezone.utc)
        with self.editions.connection(write=True) as con:
            view = self.editions.view(con, moment, scope)
            return journal.register_lineup_handover(con, ticket, scope, view, principal, moment)

    def lineup_status(self, ticket, scope, principal, *, clock=None):
        key(scope, 'pressroom')
        key(ticket, 'receipt')
        with self.editions.connection() as con:
            moment = clock or datetime.now(timezone.utc)
            view = self.editions.view(con, moment, scope)
            saved = journal.open_receipt(con, ticket, principal, view)
            if saved is None or saved['pressroom'] != scope or journal.potential_expiry(saved, moment):
                raise InputProblem('unknown_or_invalidated_receipt', 'receipt')
            if 'lineup' not in saved:
                raise InputProblem('not_a_lineup_receipt', 'receipt')
            return journal.lineup_status(con, saved, view)



def demonstration(data_dir, db):
    root = Path(data_dir)
    desk = Desk(db)
    def file(name):
        return json.loads((root / name).read_text(encoding='utf-8'))
    published = desk.seed(root)
    request = file('first-press-request.json')
    identity = Principal(request['subject'], frozenset(('press-desk',)), True)
    baseline = desk.query(request, identity)
    incident = desk.publish(file('press-change-notice.json'))
    later = desk.query(request, identity)
    outcome = desk.rollback(published['generation'], incident['cursor'])
    restored = desk.query(request, identity)
    return {'opening': published, 'normal': baseline, 'incident': incident,'degraded': later,
            'switch': outcome, 'after_switch': restored}
