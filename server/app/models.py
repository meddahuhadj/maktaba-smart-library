import time

from sqlalchemy import BigInteger, Boolean, Column, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import relationship

from .db import Base


def now_ms() -> int:
    return int(time.time() * 1000)


class User(Base):
    __tablename__ = 'users'

    id = Column(String(64), primary_key=True)
    username = Column(String(80), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(20), nullable=False, default='reader')
    member_id = Column(String(64), ForeignKey('members.id', ondelete='SET NULL'), nullable=True)
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(BigInteger, nullable=False, default=now_ms)
    updated_at = Column(BigInteger, nullable=False, default=now_ms)

    member = relationship('Member')
    sessions = relationship('UserSession', back_populates='user', cascade='all, delete-orphan')


class UserSession(Base):
    __tablename__ = 'user_sessions'

    id = Column(String(64), primary_key=True)  # SHA-256 du jeton, jamais le jeton
    user_id = Column(String(64), ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    created_at = Column(BigInteger, nullable=False, default=now_ms)
    expires_at = Column(BigInteger, nullable=False)
    user_agent = Column(String(255), default='')

    user = relationship('User', back_populates='sessions')


class Member(Base):
    __tablename__ = 'members'

    id = Column(String(64), primary_key=True)
    member_no = Column(String(64), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    contact = Column(String(255), default='')
    card_code = Column(String(64), index=True)
    max_loans = Column(Integer, nullable=False, default=3)
    notes = Column(Text, default='')
    created_at = Column(BigInteger, nullable=False, default=now_ms)
    updated_at = Column(BigInteger, nullable=False, default=now_ms)
    rev = Column(Integer, nullable=False, default=0)
    deleted_at = Column(BigInteger, nullable=True)


class Book(Base):
    __tablename__ = 'books'

    id = Column(String(64), primary_key=True)
    title = Column(String(500), nullable=False)
    subtitle = Column(String(500), default='')
    isbn = Column(String(40), default='')
    isbn_norm = Column(String(20), index=True, default='')
    publisher = Column(String(255), default='')
    year = Column(String(20), default='')
    edition = Column(String(120), default='')
    series = Column(String(255), default='')
    pages = Column(String(20), default='')
    language = Column(String(12), default='')
    category = Column(String(20), default='')
    doc_type = Column(String(20), default='book')
    summary = Column(Text, default='')
    subjects = Column(JSON, nullable=False, default=list)
    needs_verify = Column(JSON, nullable=False, default=list)
    ddc = Column(String(40), default='')
    call_code = Column(String(12), default='')
    notes = Column(Text, default='')
    cover_path = Column(String(500), default='')
    added_at = Column(BigInteger, nullable=False, default=now_ms)
    updated_at = Column(BigInteger, nullable=False, default=now_ms)
    rev = Column(Integer, nullable=False, default=0)
    deleted_at = Column(BigInteger, nullable=True)

    authors = relationship('BookAuthor', back_populates='book', cascade='all, delete-orphan', order_by='BookAuthor.position')
    copies = relationship('Copy', back_populates='book')


class BookAuthor(Base):
    __tablename__ = 'book_authors'

    id = Column(Integer, primary_key=True, autoincrement=True)
    book_id = Column(String(64), ForeignKey('books.id', ondelete='CASCADE'), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    role = Column(String(20), default='author')
    position = Column(Integer, nullable=False, default=0)

    book = relationship('Book', back_populates='authors')


class Copy(Base):
    __tablename__ = 'copies'

    id = Column(String(64), primary_key=True)
    book_id = Column(String(64), ForeignKey('books.id', ondelete='CASCADE'), nullable=False, index=True)
    copy_no = Column(Integer, nullable=False, default=1)
    inv_no = Column(String(64), index=True, default='')
    availability = Column(String(20), nullable=False, default='available')
    condition = Column(String(20), default='good')
    acquired_at = Column(String(10), default='')
    acquisition = Column(String(20), default='purchase')
    location_room = Column(String(120), default='')
    location_shelf = Column(String(120), default='')
    location_level = Column(String(120), default='')
    notes = Column(Text, default='')
    created_at = Column(BigInteger, nullable=False, default=now_ms)
    updated_at = Column(BigInteger, nullable=False, default=now_ms)
    rev = Column(Integer, nullable=False, default=0)
    deleted_at = Column(BigInteger, nullable=True)

    book = relationship('Book', back_populates='copies')


class Loan(Base):
    __tablename__ = 'loans'

    id = Column(String(64), primary_key=True)
    book_id = Column(String(64), ForeignKey('books.id'), nullable=False, index=True)
    copy_id = Column(String(64), ForeignKey('copies.id'), nullable=False, index=True)
    member_id = Column(String(64), ForeignKey('members.id'), nullable=True, index=True)
    inv_no = Column(String(64), default='')
    book_title = Column(String(500), default='')
    borrower = Column(String(255), default='')
    contact = Column(String(255), default='')
    loaned_at = Column(String(10), index=True)
    due_at = Column(String(10), index=True)
    returned_at = Column(String(10), nullable=True)
    renewed = Column(Integer, nullable=False, default=0)
    created_at = Column(BigInteger, nullable=False, default=now_ms)
    updated_at = Column(BigInteger, nullable=False, default=now_ms)
    rev = Column(Integer, nullable=False, default=0)
    deleted_at = Column(BigInteger, nullable=True)


class Reservation(Base):
    __tablename__ = 'reservations'

    id = Column(String(64), primary_key=True)
    book_id = Column(String(64), ForeignKey('books.id'), nullable=False, index=True)
    member_id = Column(String(64), ForeignKey('members.id'), nullable=True, index=True)
    book_title = Column(String(500), default='')
    member_name = Column(String(255), default='')
    status = Column(String(20), nullable=False, default='pending', index=True)
    notes = Column(Text, default='')
    created_at = Column(BigInteger, nullable=False, default=now_ms)
    ready_at = Column(BigInteger, nullable=True)
    fulfilled_at = Column(BigInteger, nullable=True)
    cancelled_at = Column(BigInteger, nullable=True)
    updated_at = Column(BigInteger, nullable=False, default=now_ms)
    rev = Column(Integer, nullable=False, default=0)
    deleted_at = Column(BigInteger, nullable=True)


class Setting(Base):
    __tablename__ = 'settings'

    key = Column(String(80), primary_key=True)
    value = Column(JSON)
    updated_at = Column(BigInteger, nullable=False, default=now_ms)


class SyncChange(Base):
    __tablename__ = 'sync_changes'

    seq = Column(Integer, primary_key=True, autoincrement=True)
    device_id = Column(String(64), index=True, default='')
    table_name = Column(String(40), nullable=False)
    record_id = Column(String(64), nullable=False)
    op = Column(String(10), nullable=False)
    rev = Column(Integer, nullable=False, default=0)
    client_change_id = Column(String(120), nullable=True, index=True)
    payload = Column(JSON)
    created_at = Column(BigInteger, nullable=False, default=now_ms)


class AuditLog(Base):
    __tablename__ = 'audit_log'

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(64), nullable=True)
    action = Column(String(80), nullable=False)
    entity = Column(String(40), default='')
    entity_id = Column(String(64), default='')
    ip = Column(String(64), default='')
    created_at = Column(BigInteger, nullable=False, default=now_ms)
