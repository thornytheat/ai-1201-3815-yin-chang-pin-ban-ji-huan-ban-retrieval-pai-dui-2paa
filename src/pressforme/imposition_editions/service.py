from contextlib import closing, contextmanager
from pathlib import Path
import json
import sqlite3

from .contracts import InputProblem, ShiftConflict, View, change, fingerprint, serialize


DDL = """
CREATE TABLE IF NOT EXISTS press_head (
    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
    active INTEGER NOT NULL, serial INTEGER NOT NULL, safety INTEGER NOT NULL
);
INSERT OR IGNORE INTO press_head VALUES (1, 0, 0, 0);
CREATE TABLE IF NOT EXISTS press_editions (
    generation INTEGER PRIMARY KEY, parent INTEGER NOT NULL,
    publication TEXT NOT NULL UNIQUE, payload_hash TEXT NOT NULL,
    snapshot TEXT NOT NULL, receipt TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS press_safety (
    identity TEXT PRIMARY KEY, body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS press_switches (
    serial INTEGER PRIMARY KEY, old_generation INTEGER NOT NULL, new_generation INTEGER NOT NULL
);
"""


class Editions:
    def __init__(self, path, setup=lambda con: None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=8)) as con:
            con.execute('PRAGMA journal_mode=WAL')
            con.executescript(DDL)
            setup(con)
            con.commit()

    @contextmanager
    def connection(self, *, write=False):
        con = sqlite3.connect(self.path, timeout=8, isolation_level=None)
        con.row_factory = sqlite3.Row
        try:
            con.execute('PRAGMA foreign_keys=ON')
            con.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield con
            con.commit()
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()

    @staticmethod
    def head(con):
        row = con.execute('SELECT active, serial, safety FROM press_head WHERE singleton=1').fetchone()
        return tuple(row)

    @staticmethod
    def snapshot(con, generation):
        if generation == 0:
            return {}
        row = con.execute('SELECT snapshot FROM press_editions WHERE generation=?', (generation,)).fetchone()
        if row is None:
            raise ShiftConflict('unknown_generation', head=generation)
        return json.loads(row['snapshot'])

    def view(self, con, at, scope):
        generation, cursor, safety = self.head(con)
        snapshot = self.snapshot(con, generation)
        rows = tuple(value for value in snapshot.values() if value['scope'] in (scope, 'global'))
        active_blocks = set()
        when = at.isoformat()
        for raw in con.execute('SELECT body FROM press_safety'):
            block = json.loads(raw['body'])
            if block['scope'] in (scope, 'global') and block.get('valid_from', '') <= when < block.get('valid_until', '9999'):
                active_blocks.add(block['target'])
        return View(generation, cursor, safety, fingerprint(snapshot), rows, frozenset(active_blocks))

    @staticmethod
    def status(con):
        generation, cursor, safety = Editions.head(con)
        return {'generation': generation, 'cursor': cursor, 'safety_epoch': safety}

    def history(self, con):
        rows = con.execute('SELECT receipt FROM press_editions ORDER BY generation DESC LIMIT 80')
        return [json.loads(row['receipt']) for row in rows]

    def publish(self, payload):
        pub = payload.get('publication')
        from ..stock_phrase.contracts import key
        key(pub, 'publication')
        parent = payload.get('expected_cursor')
        if type(parent) is not int or parent < 0:
            raise InputProblem('nonnegative_cursor_required', 'expected_cursor')
        rows = payload.get('changes')
        if not isinstance(rows, list) or not 1 <= len(rows) <= 3000:
            raise InputProblem('changes_requires_1_to_3000_events', 'changes')
        try:
            digest = fingerprint(payload)
        except (ValueError, TypeError, RecursionError) as error:
            raise InputProblem('invalid_publication_json', 'changes') from error
        with self.connection(write=True) as con:
            active, current, safety = self.head(con)
            prior = con.execute('SELECT payload_hash, receipt FROM press_editions WHERE publication=?', (pub,)).fetchone()
            if prior:
                if prior['payload_hash'] != digest:
                    raise ShiftConflict('publication_id_reused', head=current)
                return json.loads(prior['receipt'])
            if parent != current:
                raise ShiftConflict('stale_cursor', head=current)
            snapshot = self.snapshot(con, active)
            effects = []
            errors = []
            seen = set()
            for line, event in enumerate(rows, start=1):
                try:
                    identity, kind, value = change(event)
                except InputProblem as error:
                    if isinstance(event, dict) and (event.get('kind') == 'block' or event.get('op') != 'put'):
                        raise InputProblem('invalid_control_event', f'changes[{line}]') from error
                    errors.append({'row': line, 'field': error.field, 'reason': error.code})
                    continue
                if identity in seen:
                    raise InputProblem('duplicate_record_in_publication', f'changes[{line}]')
                seen.add(identity)
                old = snapshot.get(identity)
                if old is not None and old['kind'] != kind:
                    raise InputProblem('record_kind_is_immutable', identity)
                if kind == 'block':
                    self._safety_update(con, identity, value)
                    safety += 1
                elif value is None:
                    snapshot.pop(identity, None)
                else:
                    snapshot[identity] = value
                effects.append(identity)
            if not effects:
                raise InputProblem('all_records_quarantined', 'changes')
            following = current + 1
            receipt = {'publication': pub, 'generation': following, 'cursor': following,
                       'parent': active, 'accepted': effects, 'quarantined': errors,
                       'safety_epoch': safety, 'digest': fingerprint(snapshot)}
            con.execute('INSERT INTO press_editions VALUES (?,?,?,?,?,?)',
                        (following, active, pub, digest, serialize(snapshot), serialize(receipt)))
            con.execute('UPDATE press_head SET active=?, serial=?, safety=? WHERE singleton=1',
                        (following, following, safety))
            return receipt

    @staticmethod
    def _safety_update(con, identity, value):
        if value is None:
            con.execute('DELETE FROM press_safety WHERE identity=?', (identity,))
        else:
            con.execute('INSERT INTO press_safety VALUES (?,?) ON CONFLICT(identity) DO UPDATE SET body=excluded.body',
                        (identity, serialize(value)))

    def rollback(self, generation, expected):
        if type(generation) is not int or generation <= 0 or type(expected) is not int:
            raise InputProblem('invalid_switch_request', 'generation')
        with self.connection(write=True) as con:
            active, serial, safety = self.head(con)
            if serial != expected:
                raise ShiftConflict('stale_cursor', head=serial)
            self.snapshot(con, generation)
            if active == generation:
                return self.status(con)
            con.execute('INSERT INTO press_switches VALUES (?,?,?)', (serial + 1, active, generation))
            con.execute('UPDATE press_head SET active=?, serial=? WHERE singleton=1', (generation, serial + 1))
            return {'generation': generation, 'cursor': serial + 1, 'safety_epoch': safety}
