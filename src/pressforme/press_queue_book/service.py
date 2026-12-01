import json
from secrets import token_hex
from .contracts import audience_signature, input_signature, same_edition, same_principal, ticket_id
from ..stock_phrase.contracts import InputProblem
from ..imposition_editions.contracts import ShiftConflict, serialize


LOG_DDL = """
CREATE TABLE IF NOT EXISTS press_receipts (
    ticket TEXT PRIMARY KEY, subject TEXT NOT NULL, scope TEXT NOT NULL,
    audience TEXT NOT NULL, generation INTEGER NOT NULL, cursor INTEGER NOT NULL,
    safety_epoch INTEGER NOT NULL, request_hash TEXT NOT NULL, created TEXT NOT NULL,
    result TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS press_subject_receipts ON press_receipts(scope, subject, cursor, created);
"""


def setup(con):
    con.executescript(LOG_DDL)
    con.executescript(OPERATIONS_DDL)
    con.executescript(FOLLOWUP_DDL)
    con.executescript(LINEUP_DDL)



def look_up(con, ticket):
    return con.execute('SELECT * FROM press_receipts WHERE ticket=?', (ticket,)).fetchone()


def check_replay(con, request, principal, view, payload):
    identity = ticket_id(request, principal, view) if request.request_id is not None else token_hex(14)
    existing = look_up(con, identity)
    if existing is None:
        return identity, None
    if not same_principal(existing, principal) or not same_edition(existing, view):
        raise ShiftConflict('receipt_identity_conflict', head=view.cursor)
    if existing['request_hash'] != input_signature(payload):
        raise ShiftConflict('request_id_reused', head=view.cursor)
    recorded = json.loads(existing['result'])
    if safety_changed(recorded, view) or potential_expiry(recorded, request.at):
        raise ShiftConflict('request_receipt_expired', head=view.cursor)
    return identity, recorded


def file_receipt(con, evidence, request, principal, view, payload, ticket):
    result = dict(evidence, receipt=ticket)
    con.execute('INSERT INTO press_receipts VALUES (?,?,?,?,?,?,?,?,?,?)',
                (ticket, principal.subject, request.scope, audience_signature(principal.groups),
                 view.generation, view.cursor, view.safety_epoch, input_signature(payload),
                 request.at.isoformat(), serialize(result)))
    store_duty_projection(con, ticket, result)
    return result


def open_receipt(con, ticket, principal, view):
    stored = look_up(con, ticket)
    if stored is not None and same_principal(stored, principal) and same_edition(stored, view):
        saved = json.loads(stored['result'])
        if not safety_changed(saved, view):
            return saved
    return None


def summarize(con, principal, scope, view):
    counters = {}
    for row in con.execute('SELECT result FROM press_receipts WHERE scope=? AND subject=? AND audience=? AND cursor=? LIMIT 500',
                           (scope, principal.subject, audience_signature(principal.groups), view.cursor)):
        action = json.loads(row['result'])['action']
        counters[action] = counters.get(action, 0) + 1
    return {'counts': counters, 'cursor': view.cursor, 'generation': view.generation,
            'duty_readings': duty_readings(con, scope, principal, view.cursor),
            'recent_handovers': handover_history(con, principal, scope, view.cursor)}


OPERATIONS_DDL = """
CREATE TABLE IF NOT EXISTS press_duty_projection (
    receipt TEXT NOT NULL REFERENCES press_receipts(ticket) ON DELETE CASCADE,
    choice_id TEXT NOT NULL, choice_position INTEGER NOT NULL,
    label TEXT NOT NULL, source TEXT, operational_value REAL,
    press_stock_width_mm REAL,
    remaining_gripper_margin REAL,
    stock_grain TEXT,
    PRIMARY KEY(receipt, choice_id)
);
"""


def operational_evidence(item):
    source = item['evidence']
    press_stock_width_mm = source.get('stock_width')
    remaining_gripper_margin = source.get('remaining_gripper_width')
    stock_grain = source.get('grain')
    return (
        press_stock_width_mm,
        remaining_gripper_margin,
        stock_grain,
    )


def store_duty_projection(con, ticket, outcome):
    for position, choice in enumerate(outcome.get('forme_dispatch_queue', ()), start=1):
        detail = operational_evidence(choice)
        con.execute(
            'INSERT INTO press_duty_projection VALUES (?,?,?,?,?,?,?,?,?)',
            (ticket, choice['id'], position, choice['label'], choice['source'], choice['value'], *detail),
        )


def duty_readings(con, scope, principal, cursor):
    return dict(con.execute("""
        SELECT COUNT(*) AS offered_choices,
            MAX(press_stock_width_mm) AS press_stock_width_mm,
            MIN(remaining_gripper_margin) AS remaining_gripper_margin,
            COUNT(DISTINCT stock_grain) AS distinct_stock_grain
        FROM press_duty_projection offer
        JOIN press_receipts review ON review.ticket=offer.receipt
        WHERE review.scope=? AND review.subject=? AND review.audience=? AND review.cursor=?
        """, (scope, principal.subject, audience_signature(principal.groups), cursor)).fetchone())


from ..stock_phrase.contracts import key


FOLLOWUP_DDL = """
CREATE TABLE IF NOT EXISTS press_duty_acceptance (
    origin TEXT NOT NULL REFERENCES press_receipts(ticket),
    press_choice TEXT NOT NULL, operator_subject TEXT NOT NULL,
    checked_at TEXT NOT NULL, plate_preparation TEXT NOT NULL,
    PRIMARY KEY(origin, press_choice)
);
CREATE INDEX IF NOT EXISTS press_handover_clock ON press_duty_acceptance(checked_at);
"""


def register_handover(con, receipt, choice, scope, view, principal, moment):
    key(choice, 'press_choice')
    source = open_receipt(con, receipt, principal, view)
    if source is None or source['pressroom'] != scope:
        raise InputProblem('unknown_or_invalidated_receipt', 'receipt')
    limit = source['decision_window']['valid_by_choice'].get(choice)
    if limit is not None and not source['as_of'] <= moment.isoformat() < limit:
        raise InputProblem('handover_outside_current_proof_window', 'choice')
    if choice in view.masked:
        raise ShiftConflict('press_choice_on_operational_hold', head=view.cursor)
    candidates = [entry for entry in source['forme_dispatch_queue'] if entry['id'] == choice]
    if len(candidates) != 1:
        raise InputProblem('not_on_press_decision', 'choice')
    evidence = candidates[0]['evidence']
    if 'plate_preparation' not in evidence:
        raise InputProblem('missing_plate_preparation', 'evidence')
    marker = serialize(evidence['plate_preparation'])
    sql = ('INSERT OR IGNORE INTO press_duty_acceptance '
           '(origin,press_choice,operator_subject,checked_at,plate_preparation) VALUES (?,?,?,?,?)')
    status = con.execute(sql, (receipt, choice, principal.subject, moment.isoformat(), marker))
    recorded = con.execute('SELECT * FROM press_duty_acceptance WHERE origin=? AND press_choice=?',
                           (receipt, choice)).fetchone()
    return {'receipt': receipt, 'press_choice': choice, 'action': 'queue-plate', 'label': '版房换版队列签收',
             'first_checked_at': recorded['checked_at'], 'changed':status.rowcount == 1,
             'plate_preparation':json.loads(recorded['plate_preparation']), 'cursor':view.cursor}


def handover_history(con, principal, scope, cursor):
    query = """SELECT h.press_choice, h.checked_at, h.plate_preparation
        FROM press_duty_acceptance h JOIN press_receipts r ON r.ticket=h.origin
        WHERE r.scope=? AND r.subject=? AND r.audience=? AND r.cursor=?
        ORDER BY h.checked_at DESC, h.press_choice LIMIT 40"""
    values = con.execute(query, (scope, principal.subject, audience_signature(principal.groups), cursor))
    return [dict(row) | {'plate_preparation':json.loads(row['plate_preparation'])} for row in values]


LINEUP_DDL = """
CREATE TABLE IF NOT EXISTS press_lineup_acceptance (
    origin TEXT NOT NULL REFERENCES press_receipts(ticket) ON DELETE CASCADE,
    order_id TEXT NOT NULL, press_choice TEXT NOT NULL,
    window_start TEXT NOT NULL, window_end TEXT NOT NULL,
    operator_subject TEXT NOT NULL, checked_at TEXT NOT NULL,
    PRIMARY KEY(origin, order_id)
);
CREATE INDEX IF NOT EXISTS press_lineup_machine_window
    ON press_lineup_acceptance(press_choice, window_start, window_end);
"""


def signed_windows(con, scope):
    busy = {}
    for row in con.execute('''SELECT a.press_choice, a.window_start, a.window_end
                              FROM press_lineup_acceptance a
                              JOIN press_receipts r ON r.ticket=a.origin
                              WHERE r.scope=?''', (scope,)):
        busy.setdefault(row['press_choice'], []).append((row['window_start'], row['window_end']))
    return busy


def register_lineup_handover(con, receipt, scope, view, principal, moment):
    source = open_receipt(con, receipt, principal, view)
    if source is None or source['pressroom'] != scope:
        raise InputProblem('unknown_or_invalidated_receipt', 'receipt')
    if 'lineup' not in source:
        raise InputProblem('not_a_lineup_receipt', 'receipt')
    if source.get('action') != 'dispatch-press-lineup':
        raise InputProblem('lineup_not_ready_for_signoff', 'receipt')
    deadline = source.get('decision_window', {}).get('earliest_recheck_at')
    if deadline is not None and not source['as_of'] <= moment.isoformat() < deadline:
        raise InputProblem('handover_outside_current_proof_window', 'receipt')
    slots = [slot for slot in source['lineup'] if slot.get('press_choice')]
    for slot in slots:
        if slot['press_choice'] in view.masked:
            raise ShiftConflict('press_choice_on_operational_hold', head=view.cursor)
        clash = con.execute('''SELECT 1 FROM press_lineup_acceptance a
                               JOIN press_receipts r ON r.ticket=a.origin
                               WHERE r.scope=? AND a.origin<>? AND a.press_choice=?
                               AND a.window_start < ? AND a.window_end > ? LIMIT 1''',
                            (scope, receipt, slot['press_choice'], slot['end'], slot['start'])).fetchone()
        if clash is not None:
            raise ShiftConflict('lineup_window_conflict', head=view.cursor)
    changed = False
    for slot in slots:
        status = con.execute('INSERT OR IGNORE INTO press_lineup_acceptance VALUES (?,?,?,?,?,?,?)',
                             (receipt, slot['order_id'], slot['press_choice'], slot['start'], slot['end'],
                              principal.subject, moment.isoformat()))
        changed = changed or status.rowcount == 1
    recorded = con.execute('SELECT * FROM press_lineup_acceptance WHERE origin=? ORDER BY order_id',
                           (receipt,)).fetchall()
    return {'receipt': receipt, 'action': 'lineup-plate', 'label': '联排换版整批签收',
            'signed': True, 'changed': changed,
            'first_checked_at': min(row['checked_at'] for row in recorded),
            'orders': [{'order_id': row['order_id'], 'press_choice': row['press_choice'],
                        'start': row['window_start'], 'end': row['window_end']} for row in recorded],
            'cursor': view.cursor}


def lineup_status(con, saved, view):
    accepted = {row['order_id']: row for row in
                con.execute('SELECT * FROM press_lineup_acceptance WHERE origin=?', (saved['receipt'],))}
    orders = []
    for slot in saved['lineup']:
        row = accepted.get(slot['order_id'])
        orders.append({'order_id': slot['order_id'], 'urgent': slot['urgent'],
                       'press_choice': slot.get('press_choice'), 'start': slot.get('start'),
                       'end': slot.get('end'), 'signed': row is not None,
                       'checked_at': row['checked_at'] if row else None})
    signed = sum(1 for order in orders if order['signed'])
    return {'receipt': saved['receipt'], 'action': saved['action'],
            'signed': bool(orders) and signed == len(orders), 'pending': signed == 0,
            'orders': orders, 'cursor': view.cursor}



def safety_changed(result, view):
    presses = [choice['id'] for choice in result.get('forme_dispatch_queue', ())]
    presses += [slot['press_choice'] for slot in result.get('lineup', ()) if slot.get('press_choice')]
    return any(press in view.masked for press in presses)


def potential_expiry(result, at):
    deadline = result.get('decision_window', {}).get('earliest_recheck_at')
    return deadline is not None and at.isoformat() >= deadline
