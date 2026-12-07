"""Read one explicitly selected local file into reviewable sections."""
import argparse
import base64
import json
import logging
import re
import shutil
import sys
from collections.abc import Mapping
from datetime import date
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from typing import get_args
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .extractors import Extractor, ExtractorError
from .sources import FileSourceType, Section, Source


log = logging.getLogger("bothybook")
BUILT_IN = frozenset({".pdf", ".docx", ".eml", ".vtt", ".srt", ".txt", ".md"})
KINDS = {".eml": "email", ".vtt": "transcript", ".srt": "transcript"}


class EmailText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = set()

    def handle_starttag(self, tag, attrs):
        if tag in {"head", "style", "script"}:
            self.hidden.add(tag)
        if tag in {"br", "p", "div", "tr", "li"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        self.hidden.discard(tag)
        if tag in {"p", "div", "td", "li"}:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def extract(path: Path, filename: str | None = None) -> tuple[str, list[Section], list[str]]:
    suffix = path.suffix.casefold()
    omissions = []
    sections = []
    kind = KINDS.get(suffix, "document")

    def add(location, text):
        if text.strip():
            sections.append(Section(location=f"{filename or path.name}, {location}", text=text))
        else:
            omissions.append(f"{location}: no readable text")

    if suffix == ".pdf":
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError
        try:
            with path.open("rb") as stream:
                reader = PdfReader(stream)
                for number, page in enumerate(reader.pages, 1):
                    try:
                        add(f"page {number}", page.extract_text() or "")
                        if page.images:
                            omissions.append(f"page {number}: embedded images were not transcribed")
                    except (PyPdfError, ValueError, KeyError) as error:
                        omissions.append(f"page {number}: {error}")
        except PyPdfError as error:
            raise ValueError(f"Could not read the PDF: {error}") from error
    elif suffix == ".docx":
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        with ZipFile(path) as archive:
            root = ElementTree.fromstring(archive.read("word/document.xml"))
            for number, paragraph in enumerate(root.iter(ns + "p"), 1):
                parts = []
                for item in paragraph.iter():
                    if item.tag == ns + "t":
                        parts.append(item.text or "")
                    elif item.tag in {ns + "tab", ns + "br"}:
                        parts.append("\t" if item.tag == ns + "tab" else "\n")
                if "".join(parts).strip():
                    add(f"paragraph {number}", "".join(parts))
            for name in archive.namelist():
                if name.startswith(("word/media/", "word/header", "word/footer", "word/footnotes",
                                    "word/endnotes", "word/comments")):
                    omissions.append(f"{name}: outside the document body text")
    elif suffix == ".eml":
        message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
        part = message.get_body(preferencelist=("plain", "html"))
        if part is not None:
            text = part.get_content()
            if part.get_content_type() == "text/html":
                html = EmailText()
                html.feed(text)
                html.close()
                text = "".join(html.parts)
            add(str(message.get("Date") or "message body"), text)
        else:
            omissions.append("No readable message body. Supply a selected excerpt from the email.")
        for attachment in message.iter_attachments():
            omissions.append(f"{attachment.get_filename() or attachment.get_content_type()}: attachment skipped")
    elif suffix in {".vtt", ".srt"}:
        content = path.read_text(encoding="utf-8-sig")
        for number, block in enumerate(re.split(r"\n[ \t]*\n", content.strip()), 1):
            lines = block.splitlines()
            timing = next((i for i, line in enumerate(lines) if "-->" in line), None)
            if timing is not None:
                add(lines[timing], "\n".join(lines[timing + 1:]))
            elif block.strip() != "WEBVTT":
                omissions.append(f"block {number}: no timed cue")
    elif suffix in {".txt", ".md"}:
        content = path.read_text(encoding="utf-8-sig")
        add(f"lines 1–{max(1, len(content.splitlines()))}", content)
    else:
        raise ValueError(f"Unsupported file type {suffix!r}. Supply selected text through capture_source.")
    if not sections:
        raise ValueError("Nothing could be imported. " + " / ".join(omissions))
    return kind, sections, omissions


def read_file(path: Path, filename: str | None = None, extractors: Mapping[str, Extractor] | None = None):
    """Read with the user's extractor for this file type, if any, or else the built-in reader.
    Returns the kind, sections and omissions, and the name of the extractor that was used."""
    suffix = path.suffix.casefold()
    extractor = (extractors or {}).get(suffix)
    if extractor is None:
        return (*extract(path, filename), None)
    label = filename or path.name
    try:
        with TemporaryDirectory() as temporary:
            # The extractor reads a copy, so it cannot change the original file.
            copy = Path(temporary) / ("input" + suffix)
            shutil.copyfile(path, copy)
            parts, omissions = extractor.extract(copy)
    except ExtractorError as error:
        log.warning("The %s extractor %s for %s. %s", extractor.name, error.summary, label, error.detail)
        if suffix not in BUILT_IN:
            raise ValueError(f"The {extractor.name} extractor {error.summary}.") from error
        kind, sections, omissions = extract(path, filename)
        # Keep this note free of paths and error output, so that the confirmed import matches the preview.
        return kind, sections, [f"The {extractor.name} extractor {error.summary}, "
                                "so bothybook's built-in reader was used.", *omissions], None
    sections = []
    for location, text in parts:
        where = f"{label}, {location}"
        if len(where) > 500:
            where = where[:499] + "…"
        if text.strip():
            sections.append(Section(location=where, text=text))
        else:
            omissions.append(f"{location}: no readable text")
    return KINDS.get(suffix, "document"), sections, omissions, extractor.name


class FileSelection(BaseModel):
    """One user-selected file supplied by the client as bytes. Use sections for excerpts."""
    model_config = ConfigDict(extra="forbid")
    filename: str = Field(min_length=1, max_length=255)
    content_base64: str = Field(min_length=1, description="Standard base64 of the selected file")
    title: str | None = None
    source_type: FileSourceType | None = None
    effective_from: date | None = None
    effective_until: date | None = None

    @field_validator("filename")
    @classmethod
    def basename_only(cls, value: str) -> str:
        if PureWindowsPath(value).name != value or value in {".", ".."} or "\0" in value:
            raise ValueError("Supply the filename without a directory.")
        return value

    def extract_source(self, extractors: Mapping[str, Extractor] | None = None):
        with TemporaryDirectory() as temporary:
            # Only the extension selects a parser. Never open a client-supplied path.
            path = Path(temporary) / ("selection" + Path(self.filename).suffix)
            path.write_bytes(base64.b64decode(self.content_base64, validate=True))
            return source_from_file(path, self.title, self.source_type, self.effective_from,
                                    self.effective_until, self.filename, extractors)


def source_from_file(path, title, source_type, effective_from, effective_until, filename=None, extractors=None):
    kind, sections, omissions, extracted_by = read_file(path, filename, extractors)
    return Source(title=title or filename or path.name, source_type=source_type or kind, sections=sections,
                  omissions=omissions, effective_from=effective_from, effective_until=effective_until,
                  extracted_by=extracted_by)


def import_main(argv):
    from .notes import FolderNotes
    from .settings import remembered_folder, settings_dir
    from .skills import personal_skills

    parser = argparse.ArgumentParser(prog="bothybook import", description="Preview a selected local file, then save the reviewed text.")
    parser.add_argument("file", type=Path)
    parser.add_argument("--workspace", type=Path, help="Team folder (defaults to the configured folder)")
    parser.add_argument("--title")
    parser.add_argument("--type", choices=get_args(FileSourceType))
    parser.add_argument("--effective-from")
    parser.add_argument("--effective-until", help="First date this source no longer applies")
    parser.add_argument("--confirm", help="Confirmation returned by the preview")
    parser.add_argument("--skills-dir", type=Path, action="append", default=[], metavar="PATH",
                        help="Also use extractors from personal skills in this folder (repeatable)")
    args = parser.parse_args(argv)
    workspace = args.workspace or remembered_folder()
    if workspace is None:
        parser.error("Choose a team folder with --workspace.")
    if not all(folder.is_dir() for folder in args.skills_dir):
        parser.error("--skills-dir must be an existing folder.")
    personal = personal_skills([settings_dir() / "skills", *args.skills_dir])
    for reason in personal.skipped:
        print(f"bothybook: {reason}", file=sys.stderr)
    try:
        source = source_from_file(args.file, args.title, args.type, args.effective_from, args.effective_until,
                                  extractors=personal.extractors)
        result = FolderNotes(workspace).capture(source, args.confirm)
    except (OSError, ValueError, LookupError, BadZipFile, ElementTree.ParseError) as error:
        parser.exit(1, f"Could not import {args.file.name}: {error}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False))
