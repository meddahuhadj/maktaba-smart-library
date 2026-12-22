import base64
import re
from pathlib import Path

from .config import get_settings

COVER_RE = re.compile(r'^data:image/([a-zA-Z0-9.+-]+);base64,(.+)$', re.S)
COVER_EXT = {'jpeg': 'jpg', 'jpg': 'jpg', 'png': 'png', 'webp': 'webp', 'gif': 'gif'}


def safe_id(value: str) -> str:
    return re.sub(r'[^A-Za-z0-9_-]', '_', str(value))[:80]


def cover_dir() -> Path:
    path = Path(get_settings().cover_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_cover(book_id: str, data_url: str) -> str | None:
    match = COVER_RE.match(str(data_url or ''))
    if not match:
        return None
    filename = f"{safe_id(book_id)}.{COVER_EXT.get(match.group(1).lower(), 'bin')}"
    (cover_dir() / filename).write_bytes(base64.b64decode(match.group(2)))
    return filename


def remove_cover(book_id: str) -> None:
    for path in cover_dir().glob(safe_id(book_id) + '.*'):
        try:
            path.unlink()
        except OSError:
            pass
