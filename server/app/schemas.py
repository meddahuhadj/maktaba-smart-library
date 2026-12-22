from typing import Literal, Optional

from pydantic import BaseModel, Field

Role = Literal['admin', 'librarian', 'assistant', 'reader']


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


class UserOut(BaseModel):
    model_config = {'from_attributes': True}

    id: str
    username: str
    role: str
    member_id: Optional[str] = None
    active: bool


class UserCreate(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=6, max_length=200)
    role: Role = 'reader'
    member_id: Optional[str] = None


class UserUpdate(BaseModel):
    password: Optional[str] = Field(default=None, min_length=6, max_length=200)
    role: Optional[Role] = None
    member_id: Optional[str] = None
    active: Optional[bool] = None


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=6, max_length=200)


class SyncChangeIn(BaseModel):
    table: str = Field(max_length=40)
    id: str = Field(min_length=1, max_length=64)
    op: Literal['upsert', 'delete'] = 'upsert'
    base_rev: int = 0
    change_id: str = Field(default='', max_length=120)
    data: Optional[dict] = None


class SyncPushIn(BaseModel):
    device_id: str = Field(default='', max_length=64)
    changes: list[SyncChangeIn] = Field(default_factory=list)


class SyncResultOut(BaseModel):
    table: str
    id: str
    status: str
    rev: int = 0
    server: Optional[dict] = None
    error: Optional[str] = None


class SyncPushOut(BaseModel):
    results: list[SyncResultOut]
    cursor: int = 0


class SyncPullOut(BaseModel):
    changes: list[dict]
    cursor: int
    has_more: bool


class PortalReserveIn(BaseModel):
    book_id: str = Field(min_length=1, max_length=64)


class UnimarcReport(BaseModel):
    records: int = 0
    created: int = 0
    merged: int = 0
    copies: int = 0
    skipped: int = 0
    dry_run: bool = True
    errors: list[str] = Field(default_factory=list)


class MigrationReport(BaseModel):
    books_created: int = 0
    books_updated: int = 0
    copies: int = 0
    members: int = 0
    loans: int = 0
    reservations: int = 0
    covers: int = 0
    settings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
