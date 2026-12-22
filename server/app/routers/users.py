import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import require_roles
from ..models import Member, User, now_ms
from ..schemas import UserCreate, UserOut, UserUpdate
from ..security import hash_password

router = APIRouter(prefix='/users', tags=['users'])


def _other_active_admins(db: Session, exclude_id: str) -> int:
    return (
        db.query(User)
        .filter(User.role == 'admin', User.active.is_(True), User.id != exclude_id)
        .count()
    )


@router.get('', response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), _: User = Depends(require_roles('admin'))):
    return db.query(User).order_by(User.username).all()


@router.get('/by-member/{member_id}', response_model=Optional[UserOut])
def member_account(member_id: str, db: Session = Depends(get_db), _: User = Depends(require_roles('admin', 'librarian'))):
    return db.query(User).filter(User.member_id == member_id).first()


@router.post('', response_model=UserOut, status_code=201)
def create_user(payload: UserCreate, db: Session = Depends(get_db), _: User = Depends(require_roles('admin'))):
    username = payload.username.strip()
    if db.query(User).filter(User.username == username).first():
        raise HTTPException(status_code=409, detail='username_taken')
    if payload.member_id and not db.get(Member, payload.member_id):
        raise HTTPException(status_code=400, detail='member_not_found')
    user = User(
        id=uuid.uuid4().hex,
        username=username,
        password_hash=hash_password(payload.password),
        role=payload.role,
        member_id=payload.member_id,
        active=True,
        created_at=now_ms(),
        updated_at=now_ms(),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.patch('/{user_id}', response_model=UserOut)
def update_user(user_id: str, payload: UserUpdate, db: Session = Depends(get_db), _: User = Depends(require_roles('admin'))):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail='user_not_found')
    loses_admin = user.role == 'admin' and user.active and (
        (payload.role is not None and payload.role != 'admin') or payload.active is False
    )
    if loses_admin and _other_active_admins(db, user.id) == 0:
        raise HTTPException(status_code=400, detail='last_admin')
    if payload.password:
        user.password_hash = hash_password(payload.password)
    if payload.role is not None:
        user.role = payload.role
    if payload.active is not None:
        user.active = payload.active
    if payload.member_id is not None:
        if payload.member_id and not db.get(Member, payload.member_id):
            raise HTTPException(status_code=400, detail='member_not_found')
        user.member_id = payload.member_id or None
    user.updated_at = now_ms()
    db.commit()
    db.refresh(user)
    return user
