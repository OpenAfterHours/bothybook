from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from .files import NOTE_ID, write_complete
from .search import search_folder


class NoteStore(Protocol):
    """One already-authorised workspace. IDs and searches are scoped to this store."""

    def publish(self, title: str, body: str) -> dict: ...
    def read(self, note_id: str) -> dict: ...
    def search(self, query: str, limit: int) -> dict: ...


class FolderNotes:
    def __init__(self, workspace: Path):
        self.workspace = workspace.resolve()

    def directory(self) -> Path:
        if not self.workspace.is_dir():
            raise ValueError("The team folder is unavailable.")
        directory = self.workspace / "notes"
        if directory.resolve() != directory:
            raise ValueError("The notes directory must be inside the selected team folder.")
        return directory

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
