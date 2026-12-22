import re
import uuid
from datetime import date

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import require_roles
from ..models import Book, BookAuthor, Copy, Setting, User, now_ms
from ..schemas import UnimarcReport
from ..sync import book_payload, record_change
from ..unimarc import book_to_record, build_iso2709, parse_iso2709, record_to_book

router = APIRouter(prefix='/unimarc', tags=['unimarc'])

MAX_BYTES = 100 * 1024 * 1024


def _setting(db: Session, key: str, default=None):
    row = db.get(Setting, key)
    return row.value if row is not None else default


def _set_setting(db: Session, key: str, value) -> None:
    row = db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=value, updated_at=now_ms()))
    else:
        row.value = value
        row.updated_at = now_ms()


def _normalize_isbn(value) -> str:
    return re.sub(r'[^0-9Xx]', '', str(value or '')).upper()


def _default_copy(book_id: str, copy_no: int, inv: str, acquired: str = '', room: str = '', notes: str = '') -> Copy:
    return Copy(
        id=uuid.uuid4().hex, book_id=book_id, copy_no=copy_no, inv_no=inv,
        availability='available', condition='good', acquired_at=acquired or '',
        acquisition='purchase', location_room=room or '', location_shelf='',
        location_level='', notes=notes or '', created_at=now_ms(), updated_at=now_ms(), rev=1,
    )


@router.post('/import', response_model=UnimarcReport)
async def import_unimarc(
    file: UploadFile = File(...),
    dry_run: bool = Query(True),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles('admin', 'librarian')),
):
    raw = await file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(status_code=413, detail='file_too_large')
    records = parse_iso2709(raw)
    if not records:
        raise HTTPException(status_code=400, detail='no_unimarc_records')

    report = UnimarcReport(dry_run=dry_run, records=len(records))

    inv_prefix = str(_setting(db, 'invPrefix', 'INV-'))
    inv_pad = max(1, min(12, int(_setting(db, 'invPad', 5) or 5)))
    inv_counter = int(_setting(db, 'invCounter', 0) or 0)
    inv_set = set()
    for row in db.query(Copy.inv_no).all():
        if row.inv_no:
            inv_set.add(row.inv_no.strip().lower())

    def next_inv() -> str:
        nonlocal inv_counter
        while True:
            inv_counter += 1
            inv = f'{inv_prefix}{str(inv_counter).zfill(inv_pad)}'
            if inv.lower() not in inv_set:
                inv_set.add(inv.lower())
                return inv

    for idx, record in enumerate(records):
        try:
            with db.begin_nested():
                data = record_to_book(record)
                if not data['title']:
                    report.skipped += 1
                    if len(report.errors) < 200:
                        report.errors.append(f'record {idx + 1}: missing title (200$a)')
                    continue

                source_id = data.get('sourceId') or ''
                book = None
                if source_id:
                    candidate = db.get(Book, source_id)
                    if candidate is not None and candidate.deleted_at is None:
                        same_isbn = (
                            not data.get('isbn') or not candidate.isbn_norm
                            or candidate.isbn_norm == _normalize_isbn(data['isbn'])
                        )
                        if same_isbn:
                            book = candidate
                if book is None and data.get('isbn'):
                    book = db.query(Book).filter(Book.isbn_norm == _normalize_isbn(data['isbn']), Book.deleted_at.is_(None)).first()

                created = book is None
                if created:
                    book_id = source_id if source_id and db.get(Book, source_id) is None else uuid.uuid4().hex
                    book = Book(id=book_id, added_at=now_ms(), updated_at=now_ms(), rev=1)
                    db.add(book)
                    book.title = data['title']
                    book.subtitle = data['subtitle']
                    book.isbn = data['isbn']
                    book.isbn_norm = _normalize_isbn(data['isbn'])
                    book.publisher = data['publisher']
                    book.year = data['year']
                    book.edition = data['edition']
                    book.series = data['series']
                    book.pages = data['pages']
                    book.language = data['language'] or 'ar'
                    book.category = 'adult'
                    book.doc_type = 'book'
                    book.summary = ''
                    book.subjects = data['subjects']
                    book.needs_verify = []
                    book.ddc = data['ddc']
                    book.call_code = ''
                    book.notes = ''
                else:
                    for field, value in (
                        ('title', data['title']), ('subtitle', data['subtitle']),
                        ('publisher', data['publisher']), ('year', data['year']),
                        ('edition', data['edition']), ('series', data['series']),
                        ('pages', data['pages']), ('language', data['language']), ('ddc', data['ddc']),
                    ):
                        if not getattr(book, field) and value:
                            setattr(book, field, value)
                    if not book.isbn and data['isbn']:
                        book.isbn = data['isbn']
                    book.isbn_norm = book.isbn_norm or _normalize_isbn(book.isbn)
                    if not (book.subjects or []) and data['subjects']:
                        book.subjects = data['subjects']
                db.flush()

                if data['authors'] and not db.query(BookAuthor).filter(BookAuthor.book_id == book.id).count():
                    for pos, author in enumerate(data['authors']):
                        db.add(BookAuthor(book_id=book.id, name=author['name'], role=author['role'], position=pos))

                next_no = max([0] + [c.copy_no or 0 for c in db.query(Copy).filter(Copy.book_id == book.id).all()]) + 1
                if data['copies']:
                    for cdata in data['copies']:
                        inv = (cdata.get('invNo') or '').strip()
                        if inv:
                            if inv.lower() in inv_set:
                                if len(report.errors) < 200:
                                    report.errors.append(f"{data['title']}: inventory already exists ({inv})")
                                continue
                            inv_set.add(inv.lower())
                        else:
                            inv = next_inv()
                        loc = cdata.get('location') or {}
                        db.add(_default_copy(book.id, next_no, inv, cdata.get('acquiredAt'), loc.get('room'), cdata.get('notes')))
                        next_no += 1
                        report.copies += 1
                else:
                    db.add(_default_copy(book.id, next_no, next_inv()))
                    report.copies += 1

                book.updated_at = now_ms()
                book.rev = (book.rev or 0) + 1
                db.flush()
                record_change(db, 'books', book.id, 'upsert', book.rev, book_payload(db, book), device_id='unimarc-import')
                if created:
                    report.created += 1
                else:
                    report.merged += 1
        except Exception as exc:
            report.skipped += 1
            if len(report.errors) < 200:
                report.errors.append(f'record {idx + 1}: {str(exc)[:200]}')

    if dry_run:
        db.rollback()
    else:
        if inv_counter > int(_setting(db, 'invCounter', 0) or 0):
            _set_setting(db, 'invCounter', inv_counter)
        db.commit()
    return report


@router.get('/export')
def export_unimarc(
    room: str = Query('', max_length=120),
    shelf: str = Query('', max_length=120),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles('admin', 'librarian')),
):
    books = db.query(Book).filter(Book.deleted_at.is_(None)).order_by(Book.title).all()
    if room or shelf:
        books = [
            b for b in books
            if any(
                c.deleted_at is None
                and (not room or c.location_room == room)
                and (not shelf or c.location_shelf == shelf)
                for c in b.copies
            )
        ]
    payload = build_iso2709([book_to_record(db, b) for b in books])
    filename = f'maktaba-unimarc-{date.today().isoformat()}.mrc'
    return Response(
        content=payload,
        media_type='application/marc',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )
