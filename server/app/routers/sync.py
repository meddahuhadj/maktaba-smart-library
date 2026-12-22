from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import require_roles
from ..models import SyncChange, User
from ..schemas import SyncPullOut, SyncPushIn, SyncPushOut
from ..sync import apply_change, current_cursor

router = APIRouter(prefix='/sync', tags=['sync'])

MAX_CHANGES = 500
SYNC_ROLES = ('admin', 'librarian', 'assistant')


@router.post('/push', response_model=SyncPushOut)
def push(payload: SyncPushIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*SYNC_ROLES))):
    results = []
    for change in payload.changes[:MAX_CHANGES]:
        try:
            with db.begin_nested():
                res = apply_change(db, change, payload.device_id)
        except Exception as exc:  # a bad record must not abort the whole batch
            res = {'table': change.table, 'id': change.id, 'status': 'error', 'rev': 0, 'error': str(exc)[:300]}
        results.append(res)
    db.commit()
    return {'results': results, 'cursor': current_cursor(db)}


@router.get('/pull', response_model=SyncPullOut)
def pull(
    since: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
    device_id: str = Query('', max_length=64),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(*SYNC_ROLES)),
):
    q = db.query(SyncChange).filter(SyncChange.seq > since)
    if device_id:
        q = q.filter(SyncChange.device_id != device_id)
    rows = q.order_by(SyncChange.seq).limit(limit + 1).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    changes = [
        {'seq': r.seq, 'table': r.table_name, 'id': r.record_id, 'op': r.op, 'rev': r.rev, 'data': r.payload}
        for r in rows
    ]
    cursor = rows[-1].seq if rows else since
    return {'changes': changes, 'cursor': cursor, 'has_more': has_more}


@router.get('/status')
def status(db: Session = Depends(get_db), user: User = Depends(require_roles(*SYNC_ROLES))):
    return {'cursor': current_cursor(db), 'user': user.username, 'role': user.role}
