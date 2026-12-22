from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db
from .models import User, UserSession, now_ms
from .security import hash_token


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = request.cookies.get(get_settings().session_cookie)
    if not token:
        auth = request.headers.get('authorization') or ''
        if auth.lower().startswith('bearer '):
            token = auth[7:].strip()
    if not token:
        raise HTTPException(status_code=401, detail='not_authenticated')
    sess = db.get(UserSession, hash_token(token))
    if not sess or sess.expires_at < now_ms():
        raise HTTPException(status_code=401, detail='session_expired')
    user = db.get(User, sess.user_id)
    if not user or not user.active:
        raise HTTPException(status_code=401, detail='not_authenticated')
    return user


def require_roles(*roles: str):
    def dep(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status_code=403, detail='forbidden')
        return user

    return dep
