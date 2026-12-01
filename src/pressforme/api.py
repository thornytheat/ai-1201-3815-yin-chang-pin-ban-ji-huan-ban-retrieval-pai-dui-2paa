import hmac
import json
import os
import sqlite3

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse

from .forme_dispatch.contracts import Principal
from .imposition_editions.contracts import ShiftConflict
from .stock_phrase.contracts import InputProblem, key
from .desk import Desk


def current_principal(authorization: str | None = Header(default=None)):
    if authorization is None:
        return Principal('public', frozenset())
    scheme, _, bearer = authorization.partition(' ')
    if scheme.casefold() != 'bearer' or not bearer:
        raise HTTPException(401, 'bearer_required')
    ops = os.getenv('APP_OPERATOR_TOKEN')
    if ops and hmac.compare_digest(bearer.encode(), ops.encode()):
        groups = frozenset(group.strip() for group in os.getenv('APP_OPERATOR_GROUPS', '').split(',') if group.strip())
        return Principal('operator', groups, True)
    raw = os.getenv('APP_READERS_JSON') or '{}'
    try:
        readers = json.loads(raw)
        for expected, profile in readers.items():
            if hmac.compare_digest(bearer.encode(), expected.encode()):
                subject = key(profile['subject'], 'subject')
                groups = profile.get('groups', [])
                if not isinstance(groups, list) or any(not isinstance(entry, str) for entry in groups):
                    raise ValueError('invalid reader groups')
                return Principal(subject, frozenset(groups))
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise HTTPException(503, 'reader_configuration_invalid') from error
    raise HTTPException(401, 'credential_not_recognized')


def operator(principal: Principal = Depends(current_principal)):
    if not principal.operator:
        raise HTTPException(403, 'operator_required')
    return principal


def create_app(database=None):
    instance = FastAPI(title='印厂拼版机换版检索与排队', version='1.0.0')
    api = APIRouter(prefix='/press')

    def get_desk():
        if not hasattr(instance.state, 'desk'):
            instance.state.desk = Desk(database or os.getenv('APP_DB', 'state/pressforme.sqlite'))
        return instance.state.desk

    @instance.exception_handler(InputProblem)
    async def invalid_input(request, error):
        status = 404 if error.code.startswith('unknown_or_invalidated') else 422
        return JSONResponse(status_code=status, content={'reason': error.code, 'field': error.field})

    @instance.exception_handler(ShiftConflict)
    async def conflict(request, error):
        return JSONResponse(status_code=409, content={'reason': error.code, 'cursor': error.head})

    @instance.exception_handler(sqlite3.OperationalError)
    async def storage_unavailable(request, error):
        return JSONResponse(status_code=503, content={'reason': 'state_temporarily_unavailable'})

    @instance.get('/health')
    def health(desk: Desk = Depends(get_desk)):
        state = desk.status()
        return dict(state, service='pressforme', status='ready')

    @api.post('/queue-forme')
    def decide(data: dict, principal: Principal = Depends(current_principal), desk: Desk = Depends(get_desk)):
        subject = data.get('subject', principal.subject)
        if not principal.operator and subject != principal.subject:
            raise HTTPException(403, 'subject_mismatch')
        actor = Principal(subject, principal.groups, principal.operator)
        return desk.query(dict(data, subject=subject), actor)

    @api.get('/receipts/{identity}')
    def receipt(identity: str, scope: str, principal: Principal = Depends(current_principal), desk: Desk = Depends(get_desk)):
        return desk.receipt(identity, scope, principal)

    @api.get('/activity')
    def activity(scope: str, principal: Principal = Depends(current_principal), desk: Desk = Depends(get_desk)):
        return desk.activity(scope, principal)

    @api.get('/publications')
    def history(auth: Principal = Depends(operator), desk: Desk = Depends(get_desk)):
        return {'editions': desk.history()}

    @api.post('/publications', status_code=201)
    def publish(data: dict, auth: Principal = Depends(operator), desk: Desk = Depends(get_desk)):
        return desk.publish(data)

    @api.post('/edition-switch')
    def switch(data: dict, auth: Principal = Depends(operator), desk: Desk = Depends(get_desk)):
        return desk.rollback(data.get('generation'), data.get('expected_cursor'))

    @api.post('/receipts/{identity}/queue-plate')
    def confirm(identity: str, scope: str, data: dict, principal: Principal = Depends(current_principal),
                desk: Desk = Depends(get_desk)):
        return desk.handover(identity, scope, data, principal)

    @api.post('/lineup-forme')
    def lineup(data: dict, principal: Principal = Depends(current_principal), desk: Desk = Depends(get_desk)):
        subject = data.get('subject', principal.subject)
        if not principal.operator and subject != principal.subject:
            raise HTTPException(403, 'subject_mismatch')
        actor = Principal(subject, principal.groups, principal.operator)
        return desk.lineup(dict(data, subject=subject), actor)

    @api.post('/receipts/{identity}/lineup-plate')
    def lineup_confirm(identity: str, scope: str, principal: Principal = Depends(current_principal),
                       desk: Desk = Depends(get_desk)):
        return desk.lineup_handover(identity, scope, principal)

    @api.get('/receipts/{identity}/lineup')
    def lineup_read(identity: str, scope: str, principal: Principal = Depends(current_principal),
                    desk: Desk = Depends(get_desk)):
        return desk.lineup_status(identity, scope, principal)

    instance.include_router(api)
    return instance


app = create_app()
