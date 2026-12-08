import hashlib
import json
import os
import sqlite3
import shutil
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

ACTIVE = ("queued", "running", "rerolling")


def encoded(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()


def digest(value) -> str:
    data = value.encode() if isinstance(value, str) else value if isinstance(value, bytes) else encoded(value)
    return hashlib.sha256(data).hexdigest()


def file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def matches(path: Path, fingerprint: str | None) -> bool:
    return bool(fingerprint and path.is_file() and file_hash(path) == fingerprint)


def replace(source: Path, target: Path):
    for attempt in range(8):
        try:
            os.replace(source, target)
            return
        except OSError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == 7:
                raise
            time.sleep(min(0.025 * 2**attempt, 0.5))


def atomic(target: Path, chunks) -> str:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".write-", dir=target.parent)
    temporary = Path(name)
    sha = hashlib.sha256()
    try:
        with os.fdopen(fd, "wb") as stream:
            for block in (chunks,) if isinstance(chunks, bytes) else chunks:
                stream.write(block)
                sha.update(block)
            stream.flush()
            os.fsync(stream.fileno())
        replace(temporary, target)
        if os.name != "nt":
            directory = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        return sha.hexdigest()
    finally:
        temporary.unlink(missing_ok=True)


def save(path: Path, value):
    return atomic(path, encoded(value))


def read(path: Path, fallback=None):
    try:
        return json.loads(path.read_bytes())
    except (FileNotFoundError, ValueError):
        return fallback


@contextmanager
def process_lock(path: Path, timeout: float = 0):
    """Lock byte zero for the lifetime of a runner or a credential refresh."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if not stream.tell():
            stream.write(b"\0")
            stream.flush()
        deadline = time.monotonic() + timeout
        while True:
            stream.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"Could not acquire {path.name}.")
                time.sleep(0.05)
        yield  # Closing the handle releases the OS lock, including after a crash.


def remove_folder(root: Path, target: Path):
    """Remove only a known child directory beneath the intended data root."""
    parent = root.resolve()
    if target.is_symlink() or target.resolve().parent != parent:
        raise ValueError("Refusing to remove a directory outside Deck's session storage.")
    if target.is_dir():
        shutil.rmtree(target)


class Store:
    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, status TEXT NOT NULL, data TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS frames (
                    session_id TEXT REFERENCES sessions ON DELETE CASCADE, idx INTEGER,
                    prompt_hash TEXT NOT NULL, file_sha256 TEXT NOT NULL, PRIMARY KEY(session_id, idx)
                );
                CREATE TABLE IF NOT EXISTS events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT REFERENCES sessions ON DELETE CASCADE,
                    kind TEXT NOT NULL, data TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS event_session ON events(session_id, seq);
                CREATE TABLE IF NOT EXISTS youtube_jobs (
                    slug TEXT, name TEXT, source_hash TEXT, session_id TEXT REFERENCES sessions ON DELETE CASCADE,
                    delivered_hash TEXT, error TEXT, PRIMARY KEY(slug, name)
                );
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.root / "deck.sqlite3", timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    def folder(self, sid: str):
        return self.root / "sessions" / sid

    def insert(self, sid, data, job=None):
        with self.connect() as db:
            db.execute("INSERT INTO sessions VALUES (?, 'queued', ?)", (sid, encoded(data)))
            if job:
                db.execute("""INSERT INTO youtube_jobs VALUES (?, ?, ?, ?, NULL, NULL)
                              ON CONFLICT(slug, name) DO UPDATE SET source_hash=excluded.source_hash,
                              session_id=excluded.session_id, delivered_hash=NULL, error=NULL""", (*job, sid))

    @staticmethod
    def session(row):
        return {"id": row["id"], "status": row["status"], **json.loads(row["data"])}

    def get(self, sid):
        with self.connect() as db:
            row = db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        return self.session(row) if row else None

    def sessions(self):
        with self.connect() as db:
            return [self.session(row) for row in db.execute("SELECT * FROM sessions ORDER BY rowid DESC")]

    def update(self, sid, status=None, event=None, **changes):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status, data FROM sessions WHERE id=?", (sid,)).fetchone()
            data = json.loads(row["data"])
            data.update(changes, updated_at=time.time())
            db.execute("UPDATE sessions SET status=?, data=? WHERE id=?", (status or row["status"], encoded(data), sid))
            if event:
                self._event(db, sid, *event)

    def delete(self, sid):
        with self.connect() as db:
            db.execute("DELETE FROM sessions WHERE id=?", (sid,))

    @staticmethod
    def _event(db, sid, kind, payload):
        db.execute("INSERT INTO events(session_id, kind, data) VALUES(?,?,?)", (sid, kind, encoded(payload)))

    def emit(self, sid, kind, **data):
        with self.connect() as db:
            self._event(db, sid, kind, data)

    def events(self, sid, after):
        with self.connect() as db:
            return [(r["seq"], r["kind"], json.loads(r["data"])) for r in db.execute(
                "SELECT seq, kind, data FROM events WHERE session_id=? AND seq>? ORDER BY seq LIMIT 200", (sid, after))]

    def frames(self, sid):
        with self.connect() as db:
            return {r["idx"]: dict(r) for r in db.execute(
                "SELECT idx, prompt_hash, file_sha256 FROM frames WHERE session_id=?", (sid,))}

    def frame(self, sid, index, prompt_hash, file_sha256):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO frames VALUES (?,?,?,?)", (sid, index, prompt_hash, file_sha256))
            self._event(db, sid, "frame_ready", {"index": index, "sha256": file_sha256})


    def cover(self, sid):
        with self.connect() as db:
            row = db.execute("SELECT file_sha256 FROM frames WHERE session_id=? AND idx=1", (sid,)).fetchone()
            return row[0] if row else None

    def active_count(self):
        with self.connect() as db:
            return db.execute("SELECT COUNT(*) FROM sessions WHERE status IN (?,?,?)", ACTIVE).fetchone()[0]

    def event_cursor(self, sid):
        with self.connect() as db:
            return db.execute("SELECT COALESCE(MAX(seq), 0) FROM events WHERE session_id=?", (sid,)).fetchone()[0]
