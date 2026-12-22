import os
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix='maktaba-test-'))
os.environ['DATABASE_URL'] = 'sqlite:///' + str(_tmp / 'test.db').replace('\\', '/')
os.environ['COVER_DIR'] = str(_tmp / 'covers')
os.environ['ADMIN_USERNAME'] = 'admin'
os.environ['ADMIN_PASSWORD'] = 'adminpass123'
os.environ['SESSION_COOKIE'] = 'maktaba_test_session'
os.environ['COOKIE_SECURE'] = 'false'

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope='session', autouse=True)
def _db():
    from app import models  # noqa: F401
    from app.db import Base, engine

    Base.metadata.create_all(engine)
    yield


@pytest.fixture()
def client():
    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture(scope='session')
def tmp_root():
    return _tmp
