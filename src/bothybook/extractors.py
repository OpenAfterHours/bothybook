"""Run a personal extractor: a command that turns one file into Markdown or JSON sections.

Extractors come only from skill folders on this device. Nothing in a synced team folder runs.
"""
import os
import re
import shutil
import signal
import subprocess
import sys
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


SUFFIX = re.compile(r"\.[0-9a-z]{1,16}")
HEADING = re.compile(r" {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*")
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")


class ExtractorError(Exception):
    """The summary is the same each time a file fails in the same way, so a preview that mentions
    it can still be confirmed. The detail, such as the command's error output, is only logged."""

    def __init__(self, summary: str, detail: str = ""):
        super().__init__(summary)
        self.summary = summary
        self.detail = detail


class ExtractorConfig(BaseModel):
    """The extractor.json file in a personal skill folder."""
    model_config = ConfigDict(extra="forbid")
    handles: list[str] = Field(min_length=1, description='File extensions such as ".pdf"')
    command: list[str] = Field(min_length=1, description=(
        "Program and arguments, with {input} for the file and optionally {output} for the result. "
        "Without {output}, the command prints the result"))
    output: Literal["markdown", "json"] = "markdown"
    timeout: int = Field(default=120, ge=1, le=3600, description="Seconds before the command is stopped")

    @field_validator("handles")
    @classmethod
    def file_extensions(cls, value: list[str]) -> list[str]:
        folded = [suffix.casefold() for suffix in value]
        if not all(SUFFIX.fullmatch(suffix) for suffix in folded):
            raise ValueError('List file extensions such as ".pdf".')
        return folded

    @field_validator("command")
    @classmethod
    def passes_input(cls, value: list[str]) -> list[str]:
        if not all(argument.strip() and "\0" not in argument for argument in value):
            raise ValueError("Use non-empty command arguments.")
        if not any("{input}" in argument for argument in value[1:]):
            raise ValueError("Pass the file to the command with an {input} argument.")
        return value


class ExtractedSection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    location: str
    text: str

    @field_validator("location", "text")
    @classmethod
    def readable(cls, value: str, info) -> str:
        if "\0" in value or (info.field_name == "location" and not value.strip()):
            raise ValueError("Supply a location and readable text.")
        return value


class ExtractedFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sections: list[ExtractedSection]
    omissions: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class Extractor:
    name: str
    folder: Path
    config: ExtractorConfig

    def extract(self, path: Path) -> tuple[list[tuple[str, str]], list[str]]:
        """Return (location, text) pairs and omissions for the file, or raise ExtractorError."""
        output = self.run(path)
        if self.config.output == "markdown":
            parts, omissions = markdown_sections(output), []
        else:
            try:
                extracted = ExtractedFile.model_validate_json(output)
            except ValidationError as error:
                raise ExtractorError("gave invalid JSON sections", str(error)) from error
            parts = [(section.location, section.text) for section in extracted.sections]
            omissions = extracted.omissions
        if not any(text.strip() for _, text in parts):
            raise ExtractorError("gave no text")
        return parts, omissions

    def run(self, path: Path) -> str:
        """Run the command on the file. Return what it writes to {output}, or else what it prints."""
        with TemporaryDirectory() as scratch:
            # Libraries can print warnings to standard output, so a command may write its result to a file.
            output = Path(scratch) / ("output.json" if self.config.output == "json" else "output.md")
            printed = self.execute(path, output)
            if not any("{output}" in argument for argument in self.config.command):
                return decode(printed)
            try:
                return decode(output.read_bytes())
            except FileNotFoundError:
                raise ExtractorError("did not write its {output} file") from None

    def execute(self, path: Path, output: Path) -> bytes:
        environment = child_environment()
        program, *arguments = self.config.command
        if program.startswith(".") or "/" in program or "\\" in program:
            program = str(self.folder / program)
        executable = shutil.which(program, path=environment.get("PATH"))
        if executable is None:
            raise ExtractorError("could not start", f"{program} was not found")
        command = [executable, *(argument.replace("{input}", str(path)).replace("{output}", str(output))
                                 for argument in arguments)]
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
        try:
            process = subprocess.Popen(command, cwd=self.folder, env=environment, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options)
        except OSError as error:
            raise ExtractorError("could not start", str(error)) from error
        try:
            stdout, stderr = process.communicate(timeout=self.config.timeout)
        except subprocess.TimeoutExpired:
            stop(process)
            seconds = self.config.timeout
            raise ExtractorError(f"did not finish within {seconds} second{'' if seconds == 1 else 's'}") from None
        if process.returncode:
            raise ExtractorError(f"exited with status {process.returncode}", last_line(stderr))
        return stdout


def decode(output: bytes) -> str:
    try:
        return output.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ExtractorError("gave text that is not UTF-8") from error


def child_environment() -> dict[str, str]:
    """Run extractors in the user's own environment rather than bothybook's.

    uvx runs bothybook from a throwaway environment and puts that environment's scripts folder
    first on PATH without activating it. Leave the folder out, so that `python` and other
    commands in an extractor mean what they mean in the user's terminal.
    """
    environment = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    if sys.prefix != sys.base_prefix and not os.environ.get("VIRTUAL_ENV"):
        def key(entry):
            return os.path.normcase(os.path.realpath(entry))
        own = key(os.path.join(sys.prefix, "Scripts" if os.name == "nt" else "bin"))
        entries = environment.get("PATH", "").split(os.pathsep)
        environment["PATH"] = os.pathsep.join(entry for entry in entries if not entry or key(entry) != own)
    return environment


def stop(process: subprocess.Popen) -> None:
    """End the command and anything it started. A surviving child could hold its output open."""
    if os.name == "nt":
        with suppress(OSError):
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        with suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)
    process.kill()
    with suppress(subprocess.TimeoutExpired):
        process.communicate(timeout=5)


def last_line(output: bytes) -> str:
    lines = [line.strip() for line in output.decode("utf-8", "replace").splitlines() if line.strip()]
    return lines[-1][:500] if lines else ""


def markdown_sections(markdown: str) -> list[tuple[str, str]]:
    """Split Markdown at its # headings. Each section's location is its trail of headings."""
    sections: list[tuple[str, str]] = []
    trail: list[tuple[int, str]] = []
    lines: list[str] = []
    has_body = False
    fence = None

    def finish():
        if has_body:
            location = " > ".join(title for _, title in trail) or "before the first heading"
            sections.append((location, "\n".join(lines).strip()))

    for line in markdown.replace("\0", "").splitlines():
        if fence is None:
            heading = HEADING.fullmatch(line)
            if heading and heading[2]:
                finish()
                level = len(heading[1])
                trail = [item for item in trail if item[0] < level] + [(level, heading[2])]
                lines, has_body = [line], False
                continue
            opening = FENCE.match(line)
            if opening:
                fence = opening[1]
        elif re.fullmatch(rf" {{0,3}}{re.escape(fence[0])}{{{len(fence)},}}[ \t]*", line):
            fence = None
        lines.append(line)
        has_body = has_body or bool(line.strip())
    finish()
    return sections
