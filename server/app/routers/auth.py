from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import get_current_user
from ..models import User, UserSession, now_ms
from ..schemas import LoginIn, PasswordChange, UserOut
from ..security import hash_password, hash_token, new_session_token, verify_password

router = APIRouter(prefix='/auth', tags=['auth'])


@router.post('/login', response_model=UserOut)
def login(payload: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == payload.username.strip()).first()
    if not user or not user.active or not verify_password(user.password_hash, payload.password):
        raise HTTPException(status_code=401, detail='invalid_credentials')
    settings = get_settings()
    token = new_session_token()
    db.add(UserSession(
        id=hash_token(token),
        user_id=user.id,
        created_at=now_ms(),
        expires_at=now_ms() + settings.session_days * 86_400_000,
        user_agent=(request.headers.get('user-agent') or '')[:255],
    ))
    db.commit()
    response.set_cookie(
        settings.session_cookie,
        token,
        max_age=settings.session_days * 86_400,
        httponly=True,
        samesite='lax',
        secure=settings.cookie_secure,
        path='/',
    )
    return user


@router.post('/token')
def token_login(payload: LoginIn, db: Session = Depends(get_db)):
    """Jeton de session pour la PWA (en-tête Authorization: Bearer)."""
    user = db.query(User).filter(User.username == payload.username.strip()).first()
    if not user or not user.active or not verify_password(user.password_hash, payload.password):
        raise HTTPException(status_code=401, detail='invalid_credentials')
    settings = get_settings()
    token = new_session_token()
    expires_at = now_ms() + settings.session_days * 86_400_000
    db.add(UserSession(
        id=hash_token(token),
        user_id=user.id,
        created_at=now_ms(),
        expires_at=expires_at,
        user_agent='device-token',
    ))
    db.commit()
    return {'token': token, 'expiresAt': expires_at, 'user': UserOut.model_validate(user)}


@router.post('/logout')
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    token = request.cookies.get(get_settings().session_cookie)
    if not token:
        auth = request.headers.get('authorization') or ''
        if auth.lower().startswith('bearer '):
            token = auth[7:].strip()
    if token:
        sess = db.get(UserSession, hash_token(token))
        if sess:
            db.delete(sess)
            db.commit()
    response.delete_cookie(get_settings().session_cookie, path='/')
    return {'ok': True}


@router.get('/me', response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user


@router.post('/password')
def change_password(payload: PasswordChange, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not verify_password(user.password_hash, payload.current_password):
        raise HTTPException(status_code=400, detail='wrong_password')
    user.password_hash = hash_password(payload.new_password)
    user.updated_at = now_ms()
    db.commit()
    return {'ok': True}
