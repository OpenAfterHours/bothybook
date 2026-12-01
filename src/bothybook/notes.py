import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from .files import write_complete


NOTE_ID = re.compile(r"team-note-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{32}")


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
        needle = query.strip().casefold()
        matches = []
        skipped = 0
        if not directory.exists():
            return {"notes": matches, "unreadable_files_encountered": skipped}
        for path in sorted(directory.iterdir(), reverse=True):
            if path.suffix != ".md" or not NOTE_ID.fullmatch(path.stem):
                continue
            try:
                if path.resolve().parent != directory or not path.is_file():
                    continue
                content = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                skipped += 1
                continue
            if needle not in content.casefold():
                continue
            lines = content.splitlines()
            excerpt = next((line for line in lines[1:] if line.strip() and needle in line.casefold()), "")
            matches.append({
                "id": path.stem,
                "title": lines[0].removeprefix("# ") if lines else "",
                "file": f"notes/{path.name}",
                "excerpt": excerpt[:240],
            })
            if len(matches) == limit:
                break
        return {"notes": matches, "unreadable_files_encountered": skipped}
