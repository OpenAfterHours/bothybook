"""Incremental, workspace-scoped full-text retrieval with section citations."""
import json
import logging
import re
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

from .files import NOTE_ID, team_directory
from .search import index_path, file_signature
from .sources import SOURCE_ID, SourceType, load_source


_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_STOP = set("a an and are as at be before by can do does for from how i in is it of on or our should that the their this to we what when where which who why with".split())
_DEFAULT_ALIASES = [["RWA", "risk-weighted assets"], ["reconcile", "reconciliation"]]


def vocabulary(workspace: Path) -> list[list[str]]:
    path = workspace / "vocabulary.json"
    if path.is_symlink():
        raise ValueError("vocabulary.json must be a team file.")
    try:
        extra = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _DEFAULT_ALIASES
    if not isinstance(extra, list) or not all(
        isinstance(group, list) and len(group) >= 2 and
        all(isinstance(alias, str) and _WORD.search(alias) for alias in group) for group in extra
    ):
        raise ValueError("Use a list of synonym groups in vocabulary.json.")
    return _DEFAULT_ALIASES + extra


def query_expression(query: str, aliases: list[list[str]]) -> str:
    folded = query.casefold()
    words = tuple(_WORD.findall(folded))
    phrases = {(word,) for word in words if word not in _STOP}
    # A query naming K7 or CRR-42 should never substitute a different control.
    identifiers = {
        tuple(_WORD.findall(token)) for token in re.findall(r"[^\W_]+(?:[-./_][^\W_]+)*", folded)
        if any(char.isalpha() for char in token) and any(char.isdigit() for char in token)
    }
    for group in aliases:
        variants = [tuple(_WORD.findall(alias.casefold())) for alias in group]
        if any(variant == words[i:i + len(variant)] for variant in variants for i in range(len(words))):
            phrases.update(variants)
            if identifiers.intersection(variants):
                identifiers.update(variants)

    def disjunction(terms):
        return " OR ".join('"' + " ".join(term) + '"' for term in sorted(terms))

    expression = disjunction(phrases)
    if identifiers:
        return f"({disjunction(identifiers)}) AND ({expression})"
    return expression


def chunks(text: str):
    """Split at paragraph/word boundaries, preserving offsets into the shared section."""
    start = 0
    while start < len(text):
        end = min(start + 900, len(text))
        if end < len(text):
            split = text.rfind("\n", start + 450, end)
            if split < 0:
                split = text.rfind(" ", start + 450, end)
            if split >= 0:
                end = split + 1
        yield start, end
        if end == len(text):
            break
        # Overlap protects terms and short phrases that straddle the split.
        boundary = text.find(" ", end - 120, end - 60)
        start = boundary + 1 if boundary >= 0 else end - 100


def index_source(db, path: Path, signature: str):
    source = load_source(path)
    source_id = path.stem
    db.execute("INSERT INTO documents VALUES (?, ?, ?, ?, ?)",
               (source_id, signature, source.source_type,
                source.effective_from and source.effective_from.isoformat(),
                source.effective_until and source.effective_until.isoformat()))
    for number, section in enumerate(source.sections, 1):
        related = json.dumps(section.related)
        for start, end in chunks(section.text):
            # Nearby text lets the reader see qualifications across a chunk boundary.
            row = db.execute(
                "INSERT INTO passages VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (source.title, section.text[start:end], section.decision if start == 0 else None,
                 section.procedure if start == 0 else None, source_id, number, section.location,
                 start, end, section.text[max(start - 200, 0):start], section.text[end:end + 200], related),
            )
            db.execute("INSERT INTO members(rowid, id) VALUES (?, ?)", (row.lastrowid, source_id))


def refresh(db, workspace: Path):
    cached = dict(db.execute("SELECT id, signature FROM documents"))
    skipped = []
    for folder, suffix, pattern in (("sources", ".json", SOURCE_ID), ("notes", ".md", NOTE_ID)):
        directory = team_directory(workspace, folder)
        if not directory.exists():
            continue
        for path in directory.iterdir():
            if path.suffix != suffix or not pattern.fullmatch(path.stem):
                continue
            try:
                if path.is_symlink():
                    skipped.append(f"{folder}/{path.name}")
                    continue
                signature = file_signature(path)
                if signature is None:
                    continue
                if signature == cached.get(path.stem):
                    del cached[path.stem]
                    continue
                if path.stem in cached:
                    remove_document(db, path.stem)
                    del cached[path.stem]
                index_source(db, path, signature)
            except (OSError, ValueError):
                skipped.append(f"{folder}/{path.name}")
    for source_id in cached:
        remove_document(db, source_id)
    return skipped


def remove_document(db, source_id: str):
    # FTS rows share rowids with the membership table, avoiding full FTS scans on deletion.
    db.execute("DELETE FROM passages WHERE rowid IN (SELECT rowid FROM members WHERE id=?)", (source_id,))
    db.execute("DELETE FROM members WHERE id=?", (source_id,))
    db.execute("DELETE FROM documents WHERE id=?", (source_id,))


def search_passages(workspace: Path, query: str, limit: int, source_type: SourceType | None,
                    effective_on: date | None, cache: Path | None = None) -> dict:
    if not 1 <= limit <= 50 or len(query) > 2000:
        raise ValueError("Use a limit from 1 to 50 and a query of at most 2,000 characters.")
    expression = query_expression(query, vocabulary(workspace))
    try:
        index = cache or index_path(workspace, "passages-v1")
        return search_index(index, workspace, expression, limit, source_type, effective_on)
    except (OSError, sqlite3.DatabaseError) as error:
        logging.getLogger(__name__).warning("Passage cache unavailable, using an in-memory index: %s", error)
        return search_index(":memory:", workspace, expression, limit, source_type, effective_on)


def search_index(index: Path | str, workspace: Path, expression: str, limit: int,
                 source_type: SourceType | None, effective_on: date | None) -> dict:
    with closing(sqlite3.connect(index, timeout=30)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS documents(
            id TEXT PRIMARY KEY, signature TEXT, kind TEXT, date_from TEXT, date_until TEXT)""")
        db.execute("CREATE TABLE IF NOT EXISTS members(rowid INTEGER PRIMARY KEY, id TEXT)")
        db.execute("CREATE INDEX IF NOT EXISTS by_document ON members(id)")
        db.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS passages USING fts5(
            title, text, decision, procedure, source_id UNINDEXED, section UNINDEXED, location,
            start UNINDEXED, end UNINDEXED, preceding UNINDEXED, following UNINDEXED, related UNINDEXED,
            tokenize='porter unicode61')""")
        skipped = refresh(db, workspace)
        hits = []
        if expression:
            day = effective_on and effective_on.isoformat()
            rows = db.execute("""
                SELECT p.*, d.kind AS source_type, d.date_from AS effective_from,
                       d.date_until AS effective_until FROM passages p
                JOIN documents d ON d.id=p.source_id
                WHERE passages MATCH ? AND (? IS NULL OR d.kind=?)
                  AND (? IS NULL OR ((d.date_from IS NULL OR d.date_from<=?)
                                AND (d.date_until IS NULL OR d.date_until>?)))
                ORDER BY bm25(passages, 2, 5, 3, 3), d.id, p.section, p.start LIMIT ?
            """, (expression, source_type, source_type, day, day, day, limit))
            for row in rows:
                hit = dict(row)
                hit["citation"] = f"{hit.pop('source_id')}#{hit.pop('section')}"
                hit["related"] = json.loads(hit["related"])
                hits.append(hit)
    return {"passages": hits, "unreadable_files": skipped}
