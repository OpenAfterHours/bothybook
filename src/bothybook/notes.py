from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Protocol
from uuid import uuid4

from .files import NOTE_ID, write_complete, team_directory
from .search import search_folder

if TYPE_CHECKING:
    from .skills import Skill
    from .sources import Source, SourceType


class NoteStore(Protocol):
    """One already-authorised workspace. IDs and searches are scoped to this store."""

    def publish(self, title: str, body: str) -> dict: ...
    def read(self, note_id: str) -> dict: ...
    def capture(self, source: Source, confirmation: str | None) -> dict: ...
    def passages(self, query: str, limit: int, source_type: SourceType | None, effective_on: date | None) -> dict: ...
    def read_passage(self, citation: str) -> dict: ...
    def search(self, query: str, limit: int) -> dict: ...
    def skills(self) -> tuple[list[Skill], list[str]]:
        """The workspace's team skills, read afresh, and the reasons any were skipped."""
        ...


class FolderNotes:
    def __init__(self, workspace: Path, *, passage_cache: Path | None = None):
        self.workspace = workspace.resolve()
        self.passage_cache = passage_cache

    def directory(self) -> Path:
        return team_directory(self.workspace, "notes")

    def capture(self, source: Source, confirmation: str | None = None) -> dict:
        from .sources import capture
        return capture(self.workspace, source, confirmation)

    def passages(self, query: str, limit: int = 10, source_type: SourceType | None = None,
                 effective_on: date | None = None) -> dict:
        from .passages import search_passages
        return search_passages(self.workspace, query, limit, source_type, effective_on, self.passage_cache)

    def read_passage(self, citation: str) -> dict:
        from .sources import read_passage
        return read_passage(self.workspace, citation)

    def skills(self) -> tuple[list[Skill], list[str]]:
        from .skills import team_skills
        return team_skills(self.workspace)

    def publish(self, title: str, body: str) -> dict:
        directory = self.directory()
        directory.mkdir(exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        note_id = f"team-note-{stamp}-{uuid4().hex}"
        write_complete(directory / f"{note_id}.md", f"# {title}\n\n{body}\n")
        return {"id": note_id, "file": f"notes/{note_id}.md", "status": "saved_on_this_device"}

    def read(self, note_id: str) -> dict:
        if not NOTE_ID.fullmatch(note_id):
            raise ValueError("Unknown note ID.")
        directory = self.directory()
        path = directory / f"{note_id}.md"
        if path.resolve().parent != directory or not path.is_file():
            raise ValueError("Note unavailable in this workspace.")
        return {"id": note_id, "file": f"notes/{path.name}", "markdown": path.read_text(encoding="utf-8")}

    def search(self, query: str, limit: int) -> dict:
        directory = self.directory()
        if not directory.exists():
            return {"notes": [], "unreadable_files_encountered": 0}
        return search_folder(directory, query, limit)
