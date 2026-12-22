import json
import re
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy.orm import Session

from ..covers import save_cover
from ..db import get_db
from ..deps import require_roles
from ..models import Book, BookAuthor, Copy, Loan, Member, Reservation, Setting, User, now_ms
from ..schemas import MigrationReport
from ..sync import book_payload, loan_payload, member_payload, record_change, reservation_payload

router = APIRouter(prefix='/migration', tags=['migration'])

MAX_BYTES = 50 * 1024 * 1024
SETTINGS_ALLOW = [
    'libraryName', 'ddcSystem', 'invPrefix', 'invPad', 'loanDays',
    'memberPrefix', 'memberPad', 'backupReminderDays', 'lang', 'theme',
]


def _normalize_isbn(value) -> str:
    return re.sub(r'[^0-9Xx]', '', str(value or '')).upper()


def _upsert(db: Session, model, pk: str, values: dict):
    obj = db.get(model, pk)
    created = obj is None
    if created:
        obj = model(id=pk)
        db.add(obj)
    for key, value in values.items():
        setattr(obj, key, value)
    return created, obj


def _set_setting(db: Session, key: str, value) -> None:
    row = db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=value, updated_at=now_ms()))
    else:
        row.value = value
        row.updated_at = now_ms()


@router.post('/import-pwa', response_model=MigrationReport)
async def import_pwa_backup(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles('admin', 'librarian')),
):
    raw = await file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(status_code=413, detail='file_too_large')
    try:
        data = json.loads(raw.decode('utf-8-sig'))
    except Exception:
        raise HTTPException(status_code=400, detail='invalid_json')
    if not isinstance(data, dict) or not isinstance(data.get('books'), list):
        raise HTTPException(status_code=400, detail='invalid_backup')

    report = MigrationReport()
    cover_files: dict[str, str] = {}

    def err(msg: str) -> None:
        if len(report.errors) < 200:
            report.errors.append(msg)

    for cov in data.get('covers') or []:
        try:
            cov = cov or {}
            cid = str(cov.get('id') or '')
            if not cid:
                continue
            filename = save_cover(cid, cov.get('data'))
            if not filename:
                continue
            cover_files[cid] = filename
            report.covers += 1
            record_change(db, 'covers', cid, 'upsert', 0, {'id': cid, 'data': cov.get('data')})
        except Exception as exc:
            err(f'cover: {exc}')

    for raw_member in data.get('members') or []:
        if not isinstance(raw_member, dict) or not raw_member.get('id') or not str(raw_member.get('name') or '').strip():
            err('member skipped: invalid record')
            continue
        try:
            with db.begin_nested():
                mid = str(raw_member['id'])
                _, member = _upsert(db, Member, mid, {})
                member.member_no = str(raw_member.get('memberNo') or f'M-{mid[-5:]}')
                member.name = str(raw_member.get('name')).strip()
                member.contact = str(raw_member.get('contact') or '')
                member.card_code = str(raw_member.get('cardCode') or member.member_no)
                member.max_loans = max(1, int(raw_member.get('maxLoans') or 3))
                member.notes = str(raw_member.get('notes') or '')
                member.created_at = int(raw_member.get('createdAt') or now_ms())
                member.updated_at = int(raw_member.get('updatedAt') or member.created_at)
                member.rev = max(int(raw_member.get('rev') or 0), member.rev or 0, 1)
                report.members += 1
                record_change(db, 'members', mid, 'upsert', member.rev, member_payload(member))
        except Exception as exc:
            err(f"member {raw_member.get('id')}: {exc}")

    for raw_book in data.get('books') or []:
        if not isinstance(raw_book, dict) or not raw_book.get('id') or not str(raw_book.get('title') or '').strip():
            err('book skipped: missing id or title')
            continue
        try:
            with db.begin_nested():
                bid = str(raw_book['id'])
                created = db.get(Book, bid) is None
                book = Book(id=bid) if created else db.get(Book, bid)
                if created:
                    db.add(book)
                book.title = str(raw_book.get('title') or '')
                book.subtitle = str(raw_book.get('subtitle') or '')
                book.isbn = str(raw_book.get('isbn') or '')
                book.isbn_norm = _normalize_isbn(book.isbn)
                book.publisher = str(raw_book.get('publisher') or '')
                book.year = str(raw_book.get('year') or '')
                book.edition = str(raw_book.get('edition') or '')
                book.series = str(raw_book.get('series') or '')
                book.pages = str(raw_book.get('pages') or '')
                book.needs_verify = list(raw_book.get('needsVerify') or [])
                book.language = str(raw_book.get('language') or '')
                book.category = str(raw_book.get('category') or '')
                book.doc_type = str(raw_book.get('docType') or 'book')
                book.summary = str(raw_book.get('summary') or '')
                book.subjects = list(raw_book.get('subjects') or [])
                book.ddc = str(raw_book.get('ddc') or '')
                book.call_code = str(raw_book.get('callCode') or '')
                book.notes = str(raw_book.get('notes') or '')
                book.cover_path = cover_files.get(bid) or book.cover_path or ''
                book.added_at = int(raw_book.get('addedAt') or now_ms())
                book.updated_at = int(raw_book.get('updatedAt') or book.added_at)
                book.rev = max(int(raw_book.get('rev') or 0), book.rev or 0, 1)

                db.query(BookAuthor).filter(BookAuthor.book_id == bid).delete()
                for pos, author in enumerate(raw_book.get('authors') or []):
                    name = author.get('name') if isinstance(author, dict) else str(author)
                    if not str(name or '').strip():
                        continue
                    db.add(BookAuthor(
                        book_id=bid, name=str(name).strip(), position=pos,
                        role=str(author.get('role') or 'author') if isinstance(author, dict) else 'author',
                    ))

                for raw_copy in raw_book.get('copies') or []:
                    if not isinstance(raw_copy, dict):
                        continue
                    cid = str(raw_copy.get('id') or uuid.uuid4().hex)
                    _, copy = _upsert(db, Copy, cid, {})
                    loc = raw_copy.get('location') or {}
                    copy.book_id = bid
                    copy.copy_no = int(raw_copy.get('copyNo') or 1)
                    copy.inv_no = str(raw_copy.get('invNo') or '')
                    copy.availability = str(raw_copy.get('availability') or 'available')
                    copy.condition = str(raw_copy.get('condition') or 'good')
                    copy.acquired_at = str(raw_copy.get('acquiredAt') or '')
                    copy.acquisition = str(raw_copy.get('acquisition') or 'purchase')
                    copy.location_room = str(loc.get('room') or '')
                    copy.location_shelf = str(loc.get('shelf') or '')
                    copy.location_level = str(loc.get('level') or '')
                    copy.notes = str(raw_copy.get('notes') or '')
                    copy.created_at = int(raw_copy.get('createdAt') or book.added_at)
                    copy.updated_at = int(raw_copy.get('updatedAt') or book.updated_at)
                    copy.rev = max(int(raw_copy.get('rev') or 0), copy.rev or 0, 1)
                    report.copies += 1

                if created:
                    report.books_created += 1
                else:
                    report.books_updated += 1
                record_change(db, 'books', bid, 'upsert', book.rev, book_payload(db, book))
        except Exception as exc:
            err(f"book {raw_book.get('id')}: {exc}")

    for raw_loan in data.get('loans') or []:
        if not isinstance(raw_loan, dict) or not raw_loan.get('id') or not raw_loan.get('copyId') or not raw_loan.get('bookId'):
            err('loan skipped: missing id/book/copy')
            continue
        try:
            with db.begin_nested():
                if not db.get(Book, str(raw_loan['bookId'])) or not db.get(Copy, str(raw_loan['copyId'])):
                    err(f"loan {raw_loan.get('id')}: book or copy not found")
                    continue
                _, loan = _upsert(db, Loan, str(raw_loan['id']), {})
                member_id = str(raw_loan.get('memberId') or '') or None
                loan.book_id = str(raw_loan['bookId'])
                loan.copy_id = str(raw_loan['copyId'])
                loan.member_id = member_id if member_id and db.get(Member, member_id) else None
                loan.inv_no = str(raw_loan.get('invNo') or '')
                loan.book_title = str(raw_loan.get('bookTitle') or '')
                loan.borrower = str(raw_loan.get('borrower') or '')
                loan.contact = str(raw_loan.get('contact') or '')
                loan.loaned_at = str(raw_loan.get('loanedAt') or '')
                loan.due_at = str(raw_loan.get('dueAt') or '')
                loan.returned_at = str(raw_loan.get('returnedAt') or '') or None
                loan.renewed = int(raw_loan.get('renewed') or 0)
                loan.created_at = int(raw_loan.get('createdAt') or now_ms())
                loan.updated_at = int(raw_loan.get('updatedAt') or loan.created_at)
                loan.rev = max(int(raw_loan.get('rev') or 0), loan.rev or 0, 1)
                report.loans += 1
                record_change(db, 'loans', loan.id, 'upsert', loan.rev, loan_payload(loan))
        except Exception as exc:
            err(f"loan {raw_loan.get('id')}: {exc}")

    for raw_res in data.get('reservations') or []:
        if not isinstance(raw_res, dict) or not raw_res.get('id') or not raw_res.get('bookId'):
            err('reservation skipped: missing id/book')
            continue
        try:
            with db.begin_nested():
                if not db.get(Book, str(raw_res['bookId'])):
                    err(f"reservation {raw_res.get('id')}: book not found")
                    continue
                _, res = _upsert(db, Reservation, str(raw_res['id']), {})
                member_id = str(raw_res.get('memberId') or '') or None
                res.book_id = str(raw_res['bookId'])
                res.member_id = member_id if member_id and db.get(Member, member_id) else None
                res.book_title = str(raw_res.get('bookTitle') or '')
                res.member_name = str(raw_res.get('memberName') or '')
                res.status = str(raw_res.get('status') or 'pending')
                res.notes = str(raw_res.get('notes') or '')
                res.created_at = int(raw_res.get('createdAt') or now_ms())
                res.ready_at = raw_res.get('readyAt')
                res.fulfilled_at = raw_res.get('fulfilledAt')
                res.cancelled_at = raw_res.get('cancelledAt')
                res.updated_at = int(raw_res.get('updatedAt') or res.created_at)
                res.rev = max(int(raw_res.get('rev') or 0), res.rev or 0, 1)
                report.reservations += 1
                record_change(db, 'reservations', res.id, 'upsert', res.rev, reservation_payload(res))
        except Exception as exc:
            err(f"reservation {raw_res.get('id')}: {exc}")

    incoming_settings = data.get('settings') or {}
    for key in SETTINGS_ALLOW:
        if key in incoming_settings:
            _set_setting(db, key, incoming_settings[key])
            report.settings.append(key)

    inv_nos = [c.inv_no for c in db.query(Copy.inv_no).all() if c.inv_no]
    prefix = str((db.get(Setting, 'invPrefix').value if db.get(Setting, 'invPrefix') else 'INV-'))
    max_inv = 0
    for inv in inv_nos:
        if inv.startswith(prefix):
            digits = re.match(r'\d+', inv[len(prefix):])
            if digits:
                max_inv = max(max_inv, int(digits.group(0)))
    if max_inv:
        current = db.get(Setting, 'invCounter')
        if current is None or int(current.value or 0) < max_inv:
            _set_setting(db, 'invCounter', max_inv)

    member_nos = [m.member_no for m in db.query(Member.member_no).all() if m.member_no]
    m_prefix = str((db.get(Setting, 'memberPrefix').value if db.get(Setting, 'memberPrefix') else 'M-'))
    max_member = 0
    for no in member_nos:
        if no.startswith(m_prefix):
            digits = re.match(r'\d+', no[len(m_prefix):])
            if digits:
                max_member = max(max_member, int(digits.group(0)))
    if max_member:
        current = db.get(Setting, 'memberCounter')
        if current is None or int(current.value or 0) < max_member:
            _set_setting(db, 'memberCounter', max_member)

    db.commit()
    return report
