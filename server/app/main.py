import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import SQLAlchemyError

from .config import get_settings
from .db import SessionLocal
from .models import User, now_ms
from .routers import auth, migration, portal, sync, unimarc, users
from .security import hash_password

logger = logging.getLogger('maktaba')


def bootstrap_admin() -> None:
    settings = get_settings()
    if not settings.admin_username or not settings.admin_password:
        return
    db = SessionLocal()
    try:
        if db.query(User).count() == 0:
            db.add(User(
                id=uuid.uuid4().hex,
                username=settings.admin_username.strip(),
                password_hash=hash_password(settings.admin_password),
                role='admin',
                active=True,
                created_at=now_ms(),
                updated_at=now_ms(),
            ))
            db.commit()
            logger.info('bootstrap admin created: %s', settings.admin_username)
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning('database not ready (%s) — run "alembic upgrade head"', exc)
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    bootstrap_admin()
    yield


app = FastAPI(title='Maktaba API', version='3.0.0', lifespan=lifespan)

_settings = get_settings()
if _settings.cors_origin_list:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=['*'],
        allow_headers=['*'],
    )

app.include_router(auth.router, prefix='/api/v1')
app.include_router(users.router, prefix='/api/v1')
app.include_router(migration.router, prefix='/api/v1')
app.include_router(sync.router, prefix='/api/v1')
app.include_router(portal.router, prefix='/api/v1')
app.include_router(unimarc.router, prefix='/api/v1')

_PORTAL_DIR = Path(__file__).resolve().parent / 'portal'
if _PORTAL_DIR.exists():
    app.mount('/portal', StaticFiles(directory=str(_PORTAL_DIR), html=True), name='portal')


def _resolve_pwa_dir() -> Path | None:
    if _settings.pwa_dir:
        candidate = Path(_settings.pwa_dir).resolve()
        return candidate if (candidate / 'index.html').exists() else None
    candidate = Path(__file__).resolve().parents[2]
    if (candidate / 'index.html').exists() and (candidate / 'sw.js').exists():
        return candidate
    return None


_PWA_DIR = _resolve_pwa_dir()
_PWA_FILES = {'index.html', 'sw.js', 'manifest.json', 'icon-192.png', 'icon-512.png', 'icon-maskable-512.png'}


@app.get('/app', include_in_schema=False)
def pwa_root_redirect():
    return RedirectResponse('/app/')


@app.get('/app/', include_in_schema=False)
@app.get('/app/{filename}', include_in_schema=False)
def pwa_files(filename: str = 'index.html'):
    if _PWA_DIR is None or filename not in _PWA_FILES:
        raise HTTPException(status_code=404)
    return FileResponse(_PWA_DIR / filename)


@app.get('/', include_in_schema=False)
def root():
    return RedirectResponse('/portal/')


@app.get('/api/v1/health')
def health():
    return {'status': 'ok', 'app': _settings.app_name}
