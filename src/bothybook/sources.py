"""Portable shared selections and citations. Only the supplied text is captured."""
import hashlib
import json
import os
import re
import time
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

from .files import NOTE_ID, write_complete, team_directory
from .vocabulary import contains_phrase, words


FileSourceType = Literal["message", "email", "transcript", "document", "regulation", "guidance", "decision", "runbook", "note"]
SourceType = Literal[FileSourceType, "glossary"]
SOURCE_ID = re.compile(r"source-[0-9a-f]{64}")
CITATION = rf"(?:{SOURCE_ID.pattern}|{NOTE_ID.pattern})#[1-9][0-9]{{0,8}}"
Reference = Annotated[str, Field(pattern=rf"^{CITATION}$")]


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid")
    location: str = Field(min_length=1, max_length=500)
    text: str = Field(min_length=1)
    decision: str | None = None
    procedure: str | None = None
    related: list[Reference] = Field(default_factory=list)

    @field_validator("location", "text")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip() or "\0" in value:
            raise ValueError("Supply readable text.")
        return value


class Definition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    term: str = Field(min_length=1, max_length=200)
    meaning: str = Field(min_length=1, max_length=200)


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    source_type: SourceType
    sections: list[Section] = Field(min_length=1)
    effective_from: date | None = None
    effective_until: date | None = None
    omissions: list[str] = Field(default_factory=list)
    defines: Definition | None = Field(default=None, description=(
        "For a glossary capture, supply the term and its meaning, one verbatim section "
        "containing both, and that section's supporting citation in related."
    ))
    # Set by bothybook when one of the user's extractors read the file. Hidden from the tool schema.
    extracted_by: SkipJsonSchema[str | None] = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def check_fields(self):
        if (self.source_type == "glossary") != (self.defines is not None):
            raise ValueError("A glossary capture requires a term and meaning in defines.")
        if self.defines is not None:
            if len(self.sections) != 1 or len(self.sections[0].related) != 1:
                raise ValueError("Supply one quoted section with its one supporting citation.")
            term, meaning = words(self.defines.term), words(self.defines.meaning)
            quote = words(self.sections[0].text)
            if term == meaning or not (contains_phrase(quote, term) and contains_phrase(quote, meaning)):
                raise ValueError("The quote must include both the distinct term and its meaning.")
        if not self.title.strip():
            raise ValueError("Supply a title.")
        if self.effective_from and self.effective_until and self.effective_from >= self.effective_until:
            raise ValueError("effective_until must be later than effective_from.")
        return self


def save_snapshot(path: Path, content: str) -> None:
    # Another agent or the sync client may briefly hold the destination on Windows.
    for delay in (0.02, 0.05, 0.1, 0.2, 0.4, None):
        try:
            if path.is_symlink():
                raise ValueError("A capture must be a regular file in this workspace.")
            if path.is_file() and path.read_text(encoding="utf-8") == content:
                return
            write_complete(path, content)
            return
        except PermissionError as error:
            if delay is None or getattr(error, "winerror", None) not in {5, 32, 33}:
                raise
            time.sleep(delay)


def capture(workspace: Path, source: Source, confirmation: str | None) -> dict:
    directory = team_directory(workspace, "sources")
    if source.defines is not None:
        section = source.sections[0]
        evidence = read_passage(workspace, section.related[0])
        if section.text not in evidence["section"]["text"]:
            raise ValueError("Use a verbatim definition from the cited section in this workspace.")
        # Derive the location and validity from the evidence on both preview and commit.
        for key in ("effective_from", "effective_until"):
            requested = getattr(source, key)
            if requested is not None and requested.isoformat() != evidence.get(key):
                raise ValueError("A glossary entry inherits the effective dates of its evidence.")
        source = source.model_copy(update={
            "sections": [section.model_copy(update={"location": evidence["section"]["location"]})],
            "effective_from": date.fromisoformat(evidence["effective_from"]) if evidence.get("effective_from") else None,
            "effective_until": date.fromisoformat(evidence["effective_until"]) if evidence.get("effective_until") else None,
        })
    data = source.model_dump(mode="json", exclude_none=True)
    encoded = json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    source_id = "source-" + hashlib.sha256(encoded.encode()).hexdigest()
    token = hashlib.sha256(os.fsencode(workspace) + b"\0" + source_id.encode()).hexdigest()
    receipt = {"workspace": workspace.name, "id": source_id, "file": f"sources/{source_id}.json",
               "sections": len(source.sections), "omissions": source.omissions}
    if confirmation is None:
        return {**receipt, "status": "preview", "source": data, "confirmation": token}
    if confirmation != token:
        raise ValueError("The selection or destination changed. Preview this capture again.")
    directory.mkdir(exist_ok=True)
    save_snapshot(directory / f"{source_id}.json", encoded)
    return {**receipt, "status": "saved_on_this_device", "citations": [
        f"{source_id}#{number}" for number in range(1, len(source.sections) + 1)
    ]}


def load_source(path: Path) -> Source:
    if SOURCE_ID.fullmatch(path.stem):
        content = path.read_text(encoding="utf-8")
        if "source-" + hashlib.sha256(content.encode()).hexdigest() != path.stem:
            raise ValueError("This capture changed on disk. Import the revised selection as a new source.")
        return Source.model_validate_json(content)
    markdown = path.read_text(encoding="utf-8")
    heading, _, body = markdown.partition("\n")
    title = heading.removeprefix("# ") or path.stem
    return Source(title=title[:200], source_type="note",
                  sections=[Section(location=path.name, text=body if body.strip() else title)])


def read_passage(workspace: Path, citation: str) -> dict:
    if not re.fullmatch(CITATION, citation):
        raise ValueError("Use the citation returned by search_passages or capture_source.")
    source_id, number = citation.split("#")
    directory, suffix = ("notes", ".md") if NOTE_ID.fullmatch(source_id) else ("sources", ".json")
    parent = team_directory(workspace, directory)
    path = parent / (source_id + suffix)
    if path.is_symlink() or not path.is_file():
        raise ValueError("Source unavailable in this workspace.")
    source = load_source(path)
    index = int(number) - 1
    if index >= len(source.sections):
        raise ValueError("Unknown source section.")
    return {**source.model_dump(mode="json", exclude={"sections"}, exclude_none=True),
            "citation": citation, "file": f"{directory}/{path.name}",
            "section": source.sections[index].model_dump(exclude_none=True)}
