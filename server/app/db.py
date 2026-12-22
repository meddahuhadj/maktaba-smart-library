import sqlite3

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    pass


_settings = get_settings()
if _settings.database_url.startswith('sqlite'):
    # Contrôle explicite des transactions SQLite: indispensable pour que
    # begin_nested()/rollback() fonctionnent (sinon RELEASE SAVEPOINT valide).
    engine = create_engine(_settings.database_url, connect_args={'check_same_thread': False})

    @event.listens_for(engine, 'connect')
    def _sqlite_on_connect(dbapi_connection, connection_record):
        if isinstance(dbapi_connection, sqlite3.Connection):
            dbapi_connection.isolation_level = None
            cursor = dbapi_connection.cursor()
            cursor.execute('PRAGMA foreign_keys=ON')
            cursor.close()

    @event.listens_for(engine, 'begin')
    def _sqlite_begin(conn):
        conn.exec_driver_sql('BEGIN')
else:
    engine = create_engine(_settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
