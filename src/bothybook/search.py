"""Device-local search over a synced Markdown folder."""
import hashlib
import logging
import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path

from .files import NOTE_ID


logger = logging.getLogger(__name__)


def index_path(directory: Path, version: str = "search-v1") -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    cache = Path(base) / "bothybook" / version
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = hashlib.sha256(os.fsencode(os.path.normcase(directory))).hexdigest()
    return cache / f"{key}.sqlite"


def file_signature(path: Path) -> str | None:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        return None
    return f"{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}"


def _refresh(db: sqlite3.Connection, directory: Path) -> int:
    # Keep metadata separate so checking unchanged files never loads their text.
    rows = db.execute("SELECT note_id, rowid, signature FROM files")
    cached = {note_id: (rowid, signature) for note_id, rowid, signature in rows}
    skipped = 0
    with os.scandir(directory) as entries:
        for entry in entries:
            note_id, suffix = os.path.splitext(entry.name)
            if suffix != ".md" or not NOTE_ID.fullmatch(note_id):
                continue
            try:
                path = Path(entry.path)
                if entry.is_symlink():
                    path = path.resolve(strict=True)
                    if path.parent != directory:
                        continue
                signature = file_signature(path)
                if signature is None:
                    continue
                previous = cached.get(note_id)
                if previous and previous[1] == signature:
                    del cached[note_id]
                    continue
                source = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError, RuntimeError):
                skipped += 1
                continue

            title = source.partition("\n")[0].removeprefix("# ")
            if previous:
                rowid = previous[0]
                del cached[note_id]
                db.execute("UPDATE files SET signature = ? WHERE rowid = ?", (signature, rowid))
            else:
                rowid = db.execute("INSERT INTO files(note_id, signature) VALUES (?, ?)",
                                   (note_id, signature)).lastrowid
            db.execute("INSERT OR REPLACE INTO note_text(rowid, title, markdown, source) VALUES (?, ?, ?, ?)",
                       (rowid, title.casefold(), source.casefold(), source))

    # Deleted, moved and newly unreadable notes must disappear from both tables.
    for rowid, _ in cached.values():
        db.execute("DELETE FROM note_text WHERE rowid = ?", (rowid,))
        db.execute("DELETE FROM files WHERE rowid = ?", (rowid,))
    return skipped


def _matches(db: sqlite3.Connection, needle: str, limit: int):
    if not needle:
        return db.execute("""
            SELECT note_id, source FROM files JOIN note_text ON note_text.rowid = files.rowid
            ORDER BY note_id DESC LIMIT ?
        """, (limit,))
    if len(needle) < 3 or "\x00" in needle:
        # A trigram contains three characters. Short codes still match inside words.
        return db.execute("""
            SELECT note_id, source FROM note_text JOIN files ON files.rowid = note_text.rowid
            WHERE instr(markdown, ?) > 0
            ORDER BY (instr(title, ?) > 0) DESC, note_id DESC LIMIT ?
        """, (needle, needle, limit))
    phrase = '"' + needle.replace('"', '""') + '"'
    return db.execute("""
        SELECT note_id, source FROM note_text JOIN files ON files.rowid = note_text.rowid
        WHERE note_text MATCH ?
        ORDER BY bm25(note_text, 8.0, 1.0, 0.0), note_id DESC LIMIT ?
    """, (phrase, limit))


def _result(note_id: str, source: str, needle: str) -> dict:
    lines = source.splitlines()
    excerpt = next((line for line in lines[1:] if line.strip() and needle in line.casefold()), "")
    return {
        "id": note_id,
        "file": f"notes/{note_id}.md",
        "title": lines[0].removeprefix("# ") if lines else "",
        "excerpt": excerpt[:240],
    }


def _indexed_search(path: Path, directory: Path, needle: str, limit: int) -> dict:
    with closing(sqlite3.connect(path, timeout=30)) as db, db:
        # Desktop and MCP processes can refresh the same workspace concurrently.
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS files(
                          rowid INTEGER PRIMARY KEY, note_id TEXT UNIQUE NOT NULL, signature TEXT NOT NULL
                      )""")
        db.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS note_text USING
                      fts5(title, markdown, source UNINDEXED, tokenize='trigram')""")
        skipped = _refresh(db, directory)
        notes = [_result(note_id, source, needle) for note_id, source in _matches(db, needle, limit)]
    return {"notes": notes, "unreadable_files_encountered": skipped}


def _scan(directory: Path, needle: str, limit: int) -> dict:
    """Keep the original file search available if the local index cannot be used."""
    notes = []
    skipped = 0
    for path in sorted(directory.iterdir(), reverse=True):
        if path.suffix != ".md" or not NOTE_ID.fullmatch(path.stem):
            continue
        try:
            target = path.resolve(strict=True)
            if target.parent != directory or not target.is_file():
                continue
            source = target.read_text(encoding="utf-8")
        except (OSError, UnicodeError, RuntimeError):
            skipped += 1
            continue
        if needle in source.casefold():
            notes.append(_result(path.stem, source, needle))
            if len(notes) == limit:
                break
    return {"notes": notes, "unreadable_files_encountered": skipped}


def search_folder(directory: Path, query: str, limit: int) -> dict:
    needle = query.strip().casefold()
    try:
        return _indexed_search(index_path(directory), directory, needle, limit)
    except (OSError, sqlite3.DatabaseError) as error:
        logger.warning("Search index unavailable, using file search: %s", error)
        return _scan(directory, needle, limit)
