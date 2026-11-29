import base64
import hashlib
import io
import json
import os
import re
import sqlite3
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.getenv("TUXU_DATA_DIR", ROOT / "data")).expanduser().resolve()
MEDIA = DATA / "media"
FORMATS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
PREFIX = "/api/media/"


class Problem(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def require(condition, message, status=400):
    if not condition:
        raise Problem(message, status)


def uid():
    return str(uuid.uuid4())


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


@contextmanager
def db(write=False):
    con = sqlite3.connect(DATA / "workspace.sqlite3", timeout=20)
    try:
        if write:
            con.execute("BEGIN IMMEDIATE")
        yield con
        con.commit()
    finally:
        con.close()


def init():
    for d in [MEDIA, DATA / "analysis", DATA / "cli-workspace"]:
        d.mkdir(parents=True, exist_ok=True)
    with db() as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS objects(kind TEXT,id TEXT,data TEXT NOT NULL,updated TEXT NOT NULL,PRIMARY KEY(kind,id));
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,request TEXT UNIQUE,status TEXT,data TEXT,updated TEXT);
        CREATE TABLE IF NOT EXISTS cli_turns(seq INTEGER PRIMARY KEY,session TEXT,task TEXT,reply TEXT,created TEXT);
        CREATE INDEX IF NOT EXISTS cli_session ON cli_turns(session,seq);
        CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY,digest TEXT NOT NULL,response TEXT NOT NULL);
        """)
    with db(True) as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cli_events'").fetchone():
            c.execute("""CREATE TABLE cli_events(id INTEGER PRIMARY KEY, session TEXT NOT NULL, at TEXT NOT NULL,
                      task TEXT NOT NULL, run TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL, item TEXT NOT NULL)""")
            c.execute("CREATE INDEX cli_events_session ON cli_events(session,id)")
            c.execute("CREATE TABLE cli_history_pending(session TEXT PRIMARY KEY, cutoff TEXT NOT NULL)")
            c.execute("INSERT INTO cli_history_pending SELECT id,? FROM objects WHERE kind='sessions'",(now(),))


def put(c, kind, item):
    c.execute("INSERT OR REPLACE INTO objects VALUES (?,?,?,?)", (kind, item["id"], dump(item), now()))
    return item


def rows(c, kind):
    return [json.loads(v[0]) for v in c.execute("SELECT data FROM objects WHERE kind=? ORDER BY updated DESC,rowid DESC", (kind,))]


def get(c, kind, key):
    row = c.execute("SELECT data FROM objects WHERE kind=? AND id=?", (kind, key)).fetchone()
    require(row, "找不到指定记录", 404)
    return json.loads(row[0])


def image_path(ref):
    require(isinstance(ref, str) and re.fullmatch(r"/api/media/[0-9a-f]{64}\.(png|jpg|webp)", ref), "无效的媒体引用")
    path = MEDIA / ref.split("/")[-1]
    require(path.is_file(), "媒体不存在", 404)
    return path


def media(raw):
    require(0 < len(raw) <= 32 * 1024**2, "单张图片须在 32 MB 以内")
    try:
        with Image.open(io.BytesIO(raw)) as im:
            ext = FORMATS.get(im.format)
            require(ext and im.width * im.height <= 40_000_000, "支持 4000 万像素以内的 PNG、JPEG、WebP")
            im.load()
    except (OSError, Image.DecompressionBombError, SyntaxError):
        raise Problem("图片无法解码")
    name = hashlib.sha256(raw).hexdigest() + "." + ext
    if not (MEDIA / name).exists():
        with tempfile.NamedTemporaryFile(dir=MEDIA, delete=False) as temp:
            temp.write(raw)
        try:
            os.link(temp.name, MEDIA / name)
        except FileExistsError:
            pass
        finally:
            os.unlink(temp.name)
    return PREFIX + name


def ingest(value):
    if isinstance(value, str) and value.startswith(PREFIX):
        image_path(value)
        return value
    require(isinstance(value, str) and re.match(r"^data:image/(jpeg|png|webp);base64,", value), "请选择 PNG、JPEG 或 WebP 原图")
    return media(base64.b64decode(value.split(",", 1)[1], validate=True))


def png(im):
    stream = io.BytesIO()
    im.save(stream, "PNG")
    return media(stream.getvalue())


def work_image(ref):
    with Image.open(image_path(ref)) as src:
        im = ImageOps.exif_transpose(src).convert("RGB")
    ratio = min(1, 3200 / max(im.size), (6_000_000 / (im.width * im.height))**0.5)
    return im.resize(tuple(max(1, round(v * ratio)) for v in im.size), Image.Resampling.LANCZOS) if ratio < 1 else im
