import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from ..covers import cover_dir
from ..db import get_db
from ..deps import get_current_user
from ..models import Book, BookAuthor, Copy, Loan, Member, Reservation, User, now_ms
from ..schemas import PortalReserveIn
from ..sync import record_change, reservation_payload

router = APIRouter(prefix='/portal', tags=['portal'])

MAX_ACTIVE_RESERVATIONS = 5


def _availability(db: Session, book_id: str) -> tuple[int, int, int]:
    copies = db.query(Copy).filter(Copy.book_id == book_id, Copy.deleted_at.is_(None)).all()
    available = sum(1 for c in copies if (c.availability or 'available') == 'available')
    loaned = sum(1 for c in copies if c.availability == 'loaned')
    return available, loaned, len(copies)


def _active_queue(db: Session, book_id: str) -> list[Reservation]:
    return (
        db.query(Reservation)
        .filter(Reservation.book_id == book_id, Reservation.status.in_(['pending', 'ready']), Reservation.deleted_at.is_(None))
        .order_by(Reservation.created_at)
        .all()
    )


def _book_public(db: Session, book: Book) -> dict:
    available, loaned, total = _availability(db, book.id)
    return {
        'id': book.id,
        'title': book.title,
        'subtitle': book.subtitle,
        'authors': [a.name for a in book.authors],
        'publisher': book.publisher,
        'year': book.year,
        'language': book.language,
        'category': book.category,
        'docType': book.doc_type,
        'subjects': book.subjects or [],
        'summary': book.summary,
        'ddc': book.ddc,
        'callCode': book.call_code,
        'isbn': book.isbn,
        'hasCover': bool(book.cover_path),
        'available': available,
        'loaned': loaned,
        'copies': total,
        'queue': len(_active_queue(db, book.id)),
    }


def _reservation_public(db: Session, r: Reservation) -> dict:
    queue = _active_queue(db, r.book_id)
    pos = next((i + 1 for i, x in enumerate(queue) if x.id == r.id), 0)
    return {
        'id': r.id,
        'bookId': r.book_id,
        'bookTitle': r.book_title,
        'status': r.status,
        'createdAt': r.created_at,
        'readyAt': r.ready_at,
        'queuePos': pos,
    }


def _promote_ready(db: Session, book_id: str) -> None:
    available, _, _ = _availability(db, book_id)
    queue = _active_queue(db, book_id)
    ready = sum(1 for r in queue if r.status == 'ready')
    for r in queue:
        if ready >= available:
            break
        if r.status != 'pending':
            continue
        r.status = 'ready'
        r.ready_at = now_ms()
        r.updated_at = now_ms()
        r.rev = (r.rev or 0) + 1
        db.flush()
        record_change(db, 'reservations', r.id, 'upsert', r.rev, reservation_payload(r))
        ready += 1


@router.get('/search')
def search(
    q: str = '',
    language: str = '',
    category: str = '',
    limit: int = 20,
    offset: int = 0,
    db: Session = Depends(get_db),
):
    limit = max(1, min(limit, 100))
    offset = max(0, offset)
    query = db.query(Book).filter(Book.deleted_at.is_(None))
    term = q.strip()
    if term:
        like = f'%{term.lower()}%'
        author_ids = db.query(BookAuthor.book_id).filter(func.lower(BookAuthor.name).like(like))
        query = query.filter(or_(
            func.lower(Book.title).like(like),
            func.lower(Book.subtitle).like(like),
            func.lower(Book.isbn).like(like),
            func.lower(Book.ddc).like(like),
            func.lower(Book.publisher).like(like),
            Book.id.in_(author_ids),
        ))
    if language:
        query = query.filter(Book.language == language)
    if category:
        query = query.filter(Book.category == category)
    total = query.count()
    books = query.order_by(Book.title).offset(offset).limit(limit).all()
    return {'total': total, 'items': [_book_public(db, b) for b in books]}


@router.get('/books/{book_id}')
def book_detail(book_id: str, db: Session = Depends(get_db)):
    book = db.get(Book, book_id)
    if not book or book.deleted_at is not None:
        raise HTTPException(status_code=404, detail='book_not_found')
    return _book_public(db, book)


@router.get('/books/{book_id}/cover')
def book_cover(book_id: str, db: Session = Depends(get_db)):
    book = db.get(Book, book_id)
    if not book or not book.cover_path:
        raise HTTPException(status_code=404, detail='cover_not_found')
    root = cover_dir().resolve()
    path = (root / book.cover_path).resolve()
    if root not in path.parents or not path.exists():
        raise HTTPException(status_code=404, detail='cover_not_found')
    media = {'.png': 'image/png', '.webp': 'image/webp', '.gif': 'image/gif'}.get(path.suffix.lower(), 'image/jpeg')
    return FileResponse(path, media_type=media)


@router.get('/me')
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    member = db.get(Member, user.member_id) if user.member_id else None
    loans = []
    reservations = []
    if member:
        loans = (
            db.query(Loan)
            .filter(Loan.member_id == member.id, Loan.returned_at.is_(None), Loan.deleted_at.is_(None))
            .order_by(Loan.due_at)
            .all()
        )
        reservations = (
            db.query(Reservation)
            .filter(Reservation.member_id == member.id, Reservation.status.in_(['pending', 'ready']), Reservation.deleted_at.is_(None))
            .order_by(Reservation.created_at.desc())
            .all()
        )
    today = date.today().isoformat()
    return {
        'user': {'id': user.id, 'username': user.username, 'role': user.role},
        'member': {'id': member.id, 'memberNo': member.member_no, 'name': member.name} if member else None,
        'loans': [
            {
                'id': l.id, 'bookTitle': l.book_title, 'loanedAt': l.loaned_at,
                'dueAt': l.due_at, 'overdue': bool(l.due_at and l.due_at < today),
            }
            for l in loans
        ],
        'reservations': [_reservation_public(db, r) for r in reservations],
    }


@router.post('/reservations', status_code=201)
def reserve(payload: PortalReserveIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not user.member_id:
        raise HTTPException(status_code=403, detail='member_required')
    member = db.get(Member, user.member_id)
    if member is None:
        raise HTTPException(status_code=403, detail='member_required')
    book = db.get(Book, payload.book_id)
    if not book or book.deleted_at is not None:
        raise HTTPException(status_code=404, detail='book_not_found')
    active = db.query(Reservation).filter(
        Reservation.member_id == member.id,
        Reservation.status.in_(['pending', 'ready']),
        Reservation.deleted_at.is_(None),
    )
    if active.filter(Reservation.book_id == book.id).first():
        raise HTTPException(status_code=409, detail='already_reserved')
    if active.count() >= MAX_ACTIVE_RESERVATIONS:
        raise HTTPException(status_code=400, detail='reservation_limit')
    r = Reservation(
        id=uuid.uuid4().hex, book_id=book.id, member_id=member.id,
        book_title=book.title, member_name=member.name, status='pending', notes='',
        created_at=now_ms(), updated_at=now_ms(), rev=1,
    )
    db.add(r)
    db.flush()
    _promote_ready(db, book.id)
    if r.status == 'pending':
        record_change(db, 'reservations', r.id, 'upsert', r.rev, reservation_payload(r))
    db.commit()
    return _reservation_public(db, r)


@router.delete('/reservations/{reservation_id}')
def cancel_reservation(reservation_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    r = db.get(Reservation, reservation_id)
    if not r or r.deleted_at is not None:
        raise HTTPException(status_code=404, detail='reservation_not_found')
    if not user.member_id or r.member_id != user.member_id:
        raise HTTPException(status_code=403, detail='forbidden')
    if r.status not in ('pending', 'ready'):
        raise HTTPException(status_code=400, detail='reservation_closed')
    r.status = 'cancelled'
    r.cancelled_at = now_ms()
    r.updated_at = now_ms()
    r.rev = (r.rev or 0) + 1
    db.flush()
    record_change(db, 'reservations', r.id, 'upsert', r.rev, reservation_payload(r))
    _promote_ready(db, r.book_id)
    db.commit()
    return {'ok': True}
