from sqlalchemy import func
from sqlalchemy.orm import Session

from .covers import remove_cover, save_cover
from .models import Book, BookAuthor, Copy, Loan, Member, Reservation, SyncChange, now_ms

SYNC_MODELS = {'books': Book, 'members': Member, 'loans': Loan, 'reservations': Reservation}
SYNC_TABLES = tuple(SYNC_MODELS) + ('covers',)


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def copy_payload(copy: Copy, active_loan: Loan | None = None) -> dict:
    out = {
        'id': copy.id,
        'copyNo': copy.copy_no,
        'invNo': copy.inv_no,
        'availability': copy.availability,
        'condition': copy.condition,
        'acquiredAt': copy.acquired_at,
        'acquisition': copy.acquisition,
        'location': {'room': copy.location_room, 'shelf': copy.location_shelf, 'level': copy.location_level},
        'notes': copy.notes,
        'rev': copy.rev,
    }
    if active_loan is not None:
        out['loan'] = {
            'loanId': active_loan.id,
            'borrower': active_loan.borrower,
            'contact': active_loan.contact,
            'since': active_loan.loaned_at,
            'due': active_loan.due_at,
        }
    return out


def book_payload(db: Session, book: Book) -> dict:
    copies = db.query(Copy).filter(Copy.book_id == book.id, Copy.deleted_at.is_(None)).order_by(Copy.copy_no).all()
    active = {
        loan.copy_id: loan
        for loan in db.query(Loan).filter(Loan.book_id == book.id, Loan.returned_at.is_(None), Loan.deleted_at.is_(None)).all()
    }
    return {
        'id': book.id,
        'title': book.title,
        'subtitle': book.subtitle,
        'isbn': book.isbn,
        'publisher': book.publisher,
        'year': book.year,
        'edition': book.edition,
        'series': book.series,
        'pages': book.pages,
        'language': book.language,
        'category': book.category,
        'docType': book.doc_type,
        'summary': book.summary,
        'subjects': book.subjects or [],
        'needsVerify': book.needs_verify or [],
        'ddc': book.ddc,
        'callCode': book.call_code,
        'notes': book.notes,
        'authors': [{'name': a.name, 'role': a.role} for a in book.authors],
        'copies': [copy_payload(c, active.get(c.id)) for c in copies],
        'addedAt': book.added_at,
        'updatedAt': book.updated_at,
        'rev': book.rev,
    }


def member_payload(m: Member) -> dict:
    return {
        'id': m.id, 'memberNo': m.member_no, 'name': m.name, 'contact': m.contact,
        'cardCode': m.card_code, 'maxLoans': m.max_loans, 'notes': m.notes,
        'createdAt': m.created_at, 'updatedAt': m.updated_at, 'rev': m.rev,
    }


def loan_payload(loan: Loan) -> dict:
    return {
        'id': loan.id, 'bookId': loan.book_id, 'copyId': loan.copy_id, 'memberId': loan.member_id,
        'invNo': loan.inv_no, 'bookTitle': loan.book_title, 'borrower': loan.borrower,
        'contact': loan.contact, 'loanedAt': loan.loaned_at, 'dueAt': loan.due_at,
        'returnedAt': loan.returned_at, 'renewed': loan.renewed,
        'createdAt': loan.created_at, 'updatedAt': loan.updated_at, 'rev': loan.rev,
    }


def reservation_payload(r: Reservation) -> dict:
    return {
        'id': r.id, 'bookId': r.book_id, 'memberId': r.member_id,
        'bookTitle': r.book_title, 'memberName': r.member_name, 'status': r.status,
        'notes': r.notes, 'createdAt': r.created_at, 'readyAt': r.ready_at,
        'fulfilledAt': r.fulfilled_at, 'cancelledAt': r.cancelled_at,
        'updatedAt': r.updated_at, 'rev': r.rev,
    }


def payload_for(db: Session, table: str, record) -> dict | None:
    if record is None:
        return None
    if table == 'books':
        return book_payload(db, record)
    if table == 'members':
        return member_payload(record)
    if table == 'loans':
        return loan_payload(record)
    if table == 'reservations':
        return reservation_payload(record)
    return None


def record_change(db: Session, table: str, record_id: str, op: str, rev: int, payload,
                  device_id: str = '', client_change_id: str | None = None) -> SyncChange:
    change = SyncChange(
        device_id=device_id or '',
        table_name=table,
        record_id=record_id,
        op=op,
        rev=rev,
        client_change_id=client_change_id or None,
        payload=payload,
        created_at=now_ms(),
    )
    db.add(change)
    db.flush()
    return change


def current_cursor(db: Session) -> int:
    return int(db.query(func.max(SyncChange.seq)).scalar() or 0)


# ---------- Application des payloads ----------

def apply_book(db: Session, data: dict, rev: int) -> Book:
    book = db.get(Book, str(data['id']))
    if book is None:
        book = Book(id=str(data['id']))
        db.add(book)
    book.title = str(data.get('title') or '')
    book.subtitle = str(data.get('subtitle') or '')
    book.isbn = str(data.get('isbn') or '')
    book.isbn_norm = ''.join(ch for ch in book.isbn.upper() if ch.isdigit() or ch == 'X')
    book.publisher = str(data.get('publisher') or '')
    book.year = str(data.get('year') or '')
    book.edition = str(data.get('edition') or '')
    book.series = str(data.get('series') or '')
    book.pages = str(data.get('pages') or '')
    book.language = str(data.get('language') or '')
    book.category = str(data.get('category') or '')
    book.doc_type = str(data.get('docType') or 'book')
    book.summary = str(data.get('summary') or '')
    book.subjects = list(data.get('subjects') or [])
    book.needs_verify = list(data.get('needsVerify') or [])
    book.ddc = str(data.get('ddc') or '')
    book.call_code = str(data.get('callCode') or '')
    book.notes = str(data.get('notes') or '')
    book.added_at = _int(data.get('addedAt'), now_ms())
    book.updated_at = _int(data.get('updatedAt'), now_ms())
    book.deleted_at = None
    book.rev = rev
    db.flush()

    db.query(BookAuthor).filter(BookAuthor.book_id == book.id).delete()
    for pos, author in enumerate(data.get('authors') or []):
        name = author.get('name') if isinstance(author, dict) else str(author)
        if not str(name or '').strip():
            continue
        role = author.get('role') if isinstance(author, dict) else 'author'
        db.add(BookAuthor(book_id=book.id, name=str(name).strip(), role=str(role or 'author'), position=pos))

    if isinstance(data.get('copies'), list):
        incoming = set()
        for raw in data['copies']:
            if not isinstance(raw, dict) or not raw.get('id'):
                continue
            cid = str(raw['id'])
            incoming.add(cid)
            copy = db.get(Copy, cid)
            if copy is None:
                copy = Copy(id=cid, created_at=now_ms())
                db.add(copy)
            loc = raw.get('location') or {}
            copy.book_id = book.id
            copy.copy_no = _int(raw.get('copyNo'), 1)
            copy.inv_no = str(raw.get('invNo') or '')
            copy.availability = str(raw.get('availability') or 'available')
            copy.condition = str(raw.get('condition') or 'good')
            copy.acquired_at = str(raw.get('acquiredAt') or '')
            copy.acquisition = str(raw.get('acquisition') or 'purchase')
            copy.location_room = str(loc.get('room') or '')
            copy.location_shelf = str(loc.get('shelf') or '')
            copy.location_level = str(loc.get('level') or '')
            copy.notes = str(raw.get('notes') or '')
            copy.updated_at = book.updated_at
            copy.deleted_at = None
            copy.rev = rev
        db.flush()
        for copy in db.query(Copy).filter(Copy.book_id == book.id, Copy.deleted_at.is_(None)).all():
            if copy.id not in incoming:
                copy.deleted_at = now_ms()
                copy.updated_at = now_ms()
                copy.rev = rev
    return book


def apply_member(db: Session, data: dict, rev: int) -> Member:
    obj = db.get(Member, str(data['id']))
    if obj is None:
        obj = Member(id=str(data['id']))
        db.add(obj)
    obj.member_no = str(data.get('memberNo') or '')
    obj.name = str(data.get('name') or '')
    obj.contact = str(data.get('contact') or '')
    obj.card_code = str(data.get('cardCode') or '')
    obj.max_loans = max(1, _int(data.get('maxLoans'), 3))
    obj.notes = str(data.get('notes') or '')
    obj.created_at = _int(data.get('createdAt'), now_ms())
    obj.updated_at = _int(data.get('updatedAt'), now_ms())
    obj.deleted_at = None
    obj.rev = rev
    return obj


def apply_loan(db: Session, data: dict, rev: int) -> Loan:
    copy = db.get(Copy, str(data.get('copyId') or ''))
    book = db.get(Book, str(data.get('bookId') or ''))
    if copy is None or copy.deleted_at is not None or book is None or book.deleted_at is not None:
        raise ValueError('book_or_copy_missing')
    member_id = str(data.get('memberId') or '') or None
    if member_id and db.get(Member, member_id) is None:
        member_id = None
    obj = db.get(Loan, str(data['id']))
    if obj is None:
        obj = Loan(id=str(data['id']), created_at=_int(data.get('createdAt'), now_ms()))
        db.add(obj)
    obj.book_id = book.id
    obj.copy_id = copy.id
    obj.member_id = member_id
    obj.inv_no = str(data.get('invNo') or '')
    obj.book_title = str(data.get('bookTitle') or '')
    obj.borrower = str(data.get('borrower') or '')
    obj.contact = str(data.get('contact') or '')
    obj.loaned_at = str(data.get('loanedAt') or '')
    obj.due_at = str(data.get('dueAt') or '')
    obj.returned_at = str(data.get('returnedAt') or '') or None
    obj.renewed = _int(data.get('renewed'), 0)
    obj.updated_at = _int(data.get('updatedAt'), now_ms())
    obj.deleted_at = None
    obj.rev = rev
    return obj


def apply_reservation(db: Session, data: dict, rev: int) -> Reservation:
    book = db.get(Book, str(data.get('bookId') or ''))
    if book is None or book.deleted_at is not None:
        raise ValueError('book_missing')
    member_id = str(data.get('memberId') or '') or None
    if member_id and db.get(Member, member_id) is None:
        member_id = None
    obj = db.get(Reservation, str(data['id']))
    if obj is None:
        obj = Reservation(id=str(data['id']), created_at=_int(data.get('createdAt'), now_ms()))
        db.add(obj)
    obj.book_id = book.id
    obj.member_id = member_id
    obj.book_title = str(data.get('bookTitle') or '')
    obj.member_name = str(data.get('memberName') or '')
    obj.status = str(data.get('status') or 'pending')
    obj.notes = str(data.get('notes') or '')
    obj.created_at = _int(data.get('createdAt'), now_ms())
    obj.ready_at = data.get('readyAt')
    obj.fulfilled_at = data.get('fulfilledAt')
    obj.cancelled_at = data.get('cancelledAt')
    obj.updated_at = _int(data.get('updatedAt'), now_ms())
    obj.deleted_at = None
    obj.rev = rev
    return obj


def _apply(db: Session, table: str, data: dict, rev: int):
    if table == 'books':
        return apply_book(db, data, rev)
    if table == 'members':
        return apply_member(db, data, rev)
    if table == 'loans':
        return apply_loan(db, data, rev)
    if table == 'reservations':
        return apply_reservation(db, data, rev)
    raise ValueError('unknown_table')


def _tombstone(db: Session, table: str, record, rev: int) -> None:
    record.deleted_at = now_ms()
    record.updated_at = now_ms()
    record.rev = rev
    if table == 'books':
        for copy in db.query(Copy).filter(Copy.book_id == record.id, Copy.deleted_at.is_(None)).all():
            copy.deleted_at = record.deleted_at
            copy.updated_at = record.updated_at
            copy.rev = rev


def apply_change(db: Session, change, device_id: str) -> dict:
    table = change.table
    result = {'table': table, 'id': change.id, 'status': 'error', 'rev': 0}
    if table not in SYNC_TABLES:
        result['error'] = 'unknown_table'
        return result

    if change.change_id:
        prev = (
            db.query(SyncChange)
            .filter(SyncChange.device_id == device_id, SyncChange.client_change_id == change.change_id)
            .first()
        )
        if prev is not None:
            result.update(status='applied', rev=prev.rev)
            return result

    if table == 'covers':
        book = db.get(Book, str(change.id))
        if change.op == 'delete':
            remove_cover(str(change.id))
            if book:
                book.cover_path = ''
            payload = {'id': change.id}
        else:
            filename = save_cover(str(change.id), (change.data or {}).get('data'))
            if not filename:
                result['error'] = 'invalid_cover'
                return result
            if book:
                book.cover_path = filename
            payload = {'id': change.id, 'data': (change.data or {}).get('data')}
        record_change(db, table, change.id, change.op, 0, payload, device_id, change.change_id)
        result.update(status='applied', rev=0)
        return result

    model = SYNC_MODELS[table]
    record = db.get(model, change.id)

    if record is None or record.deleted_at is not None:
        if change.op == 'delete':
            result.update(status='applied', rev=record.rev if record else 0)
            return result
        data = dict(change.data or {})
        data['id'] = change.id
        rev = ((record.rev if record else 0) or 0) + 1
        _apply(db, table, data, rev)
        db.flush()
        record_change(db, table, change.id, 'upsert', rev, payload_for(db, table, db.get(model, change.id)), device_id, change.change_id)
        result.update(status='applied', rev=rev)
        return result

    if _int(change.base_rev) != (record.rev or 0):
        result.update(status='conflict', rev=record.rev, server=payload_for(db, table, record))
        return result

    rev = (record.rev or 0) + 1
    if change.op == 'delete':
        _tombstone(db, table, record, rev)
        db.flush()
        record_change(db, table, change.id, 'delete', rev, None, device_id, change.change_id)
        result.update(status='applied', rev=rev)
        return result

    data = dict(change.data or {})
    data['id'] = change.id
    _apply(db, table, data, rev)
    db.flush()
    record_change(db, table, change.id, 'upsert', rev, payload_for(db, table, record), device_id, change.change_id)
    result.update(status='applied', rev=rev)
    return result
