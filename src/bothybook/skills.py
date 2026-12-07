"""Find agent skills: bothybook's own, the user's personal skills on this device, and the team's.

A skill is a folder containing SKILL.md guidance for agents, an extractor.json that converts a file
type on import, or both. Team skills sync with the team folder, so bothybook reads only their
guidance. Extractors run only from personal skill folders that the person starting bothybook chose.
"""
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files
from pathlib import Path

from pydantic import ValidationError

from .extractors import Extractor, ExtractorConfig
from .files import team_directory


NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
GUIDANCE = "SKILL.md"
RECIPE = "extractor.json"
LARGEST_GUIDANCE = 256 * 1024


@dataclass(frozen=True)
class Skill:
    name: str
    origin: str  # bundled, personal or team
    description: str | None = None
    markdown: str | None = None
    extractor: Extractor | None = None

    def summary(self) -> dict:
        entry = {"name": self.name, "origin": self.origin}
        if self.description is not None:
            entry["description"] = self.description
        if self.extractor is not None:
            entry["extracts"] = self.extractor.config.handles
        return entry


@dataclass(frozen=True)
class PersonalSkills:
    """Skills from folders on this device. Only these may provide extractors."""
    skills: tuple[Skill, ...] = ()
    skipped: tuple[str, ...] = ()
    extractors: dict[str, Extractor] = field(default_factory=dict)


def front_matter(markdown: str) -> dict[str, str]:
    """Read the simple `key: value` front matter of a SKILL.md file, including folded values."""
    lines = markdown.removeprefix("﻿").splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("start SKILL.md with front matter giving its name and description")
    fields: dict[str, str] = {}
    key = None
    for line in lines[1:]:
        if line.strip() == "---":
            return fields
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[0] in " \t" and key is not None:
            fields[key] = f"{fields[key]} {line.strip()}".strip()
            continue
        key, separator, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if not separator or not key:
            raise ValueError(f"could not read the front matter line {line.strip()!r}")
        if value in {">", "|", ">-", "|-"}:
            value = ""
        elif len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        fields[key] = value
    raise ValueError("close the front matter with ---")


def guidance(name: str, markdown: str, origin: str, extractor: Extractor | None = None) -> Skill:
    fields = front_matter(markdown)
    if fields.get("name", name) != name:
        raise ValueError(f"its front matter names it {fields['name']!r}; use the folder name")
    description = fields.get("description", "").strip()
    if not description or len(description) > 1024:
        raise ValueError("give it a description of up to 1,024 characters in the front matter")
    return Skill(name, origin, description, markdown, extractor)


@cache
def bundled_skills() -> tuple[Skill, ...]:
    root = files("bothybook").joinpath("skills")
    return tuple(
        guidance(folder.name, folder.joinpath(GUIDANCE).read_text(encoding="utf-8"), "bundled")
        for folder in sorted(root.iterdir(), key=lambda item: item.name)
        if folder.is_dir() and folder.joinpath(GUIDANCE).is_file()
    )


def load_folder(folder: Path, origin: str, notes: list[str]) -> Skill:
    team = origin == "team"
    if team and folder.is_symlink():
        raise ValueError("a team skill must be a folder in the team folder, not a link")
    if len(folder.name) > 64 or not NAME.fullmatch(folder.name):
        raise ValueError("name the folder with up to 64 lowercase letters, digits and hyphens")
    document, recipe = folder / GUIDANCE, folder / RECIPE
    if team and document.is_symlink():
        raise ValueError("SKILL.md must be a file in the team folder, not a link")
    has_guidance, has_recipe = document.is_file(), recipe.exists()
    if team and has_recipe and not has_guidance:
        raise ValueError("extractors only run from personal skill folders on this device")
    extractor = None
    if has_recipe and not team:
        try:
            config = ExtractorConfig.model_validate_json(recipe.read_bytes())
        except ValidationError as error:
            problems = "; ".join(
                f"{'.'.join(map(str, item['loc'])) or 'file'}: {item['msg'].removeprefix('Value error, ')}"
                for item in error.errors())
            raise ValueError(f"extractor.json is invalid ({problems})") from None
        extractor = Extractor(folder.name, folder.resolve(), config)
    if not has_guidance:
        if extractor is None:
            raise ValueError("add a SKILL.md, or an extractor.json in a personal skill folder")
        return Skill(folder.name, origin, extractor=extractor)
    if document.stat().st_size > LARGEST_GUIDANCE:
        raise ValueError("SKILL.md is larger than 256 KB")
    skill = guidance(folder.name, document.read_text(encoding="utf-8"), origin, extractor)
    if team and has_recipe:
        notes.append(f"team skill {folder.name!r}: its extractor.json was not run. "
                     "Extractors only run from personal skill folders on this device")
    return skill


def scan(directory: Path, origin: str) -> tuple[list[Skill], list[str]]:
    where = "team skill" if origin == "team" else f"personal skill in {directory},"
    try:
        folders = sorted(directory.iterdir())
    except FileNotFoundError:
        return [], []
    except OSError as error:
        place = "the team's skills folder" if origin == "team" else str(directory)
        return [], [f"Could not read skills in {place}: {error.strerror or error}"]
    found, skipped = [], []
    for folder in folders:
        if folder.name.startswith((".", "_")) or not (folder.is_dir() or folder.is_symlink()):
            continue
        try:
            found.append(load_folder(folder, origin, skipped))
        except (OSError, UnicodeDecodeError, ValueError) as error:
            skipped.append(f"{where} {folder.name!r} skipped: {error}")
    return found, skipped


def combine(*groups: Iterable[Skill]) -> tuple[list[Skill], list[str]]:
    """Keep the first skill with each name: bothybook's own, then personal, then the team's."""
    chosen: dict[str, Skill] = {}
    skipped = []
    for group in groups:
        for skill in group:
            if skill.name in chosen:
                skipped.append(f"{skill.origin} skill {skill.name!r} skipped: "
                               f"a {chosen[skill.name].origin} skill already uses that name")
            else:
                chosen[skill.name] = skill
    return list(chosen.values()), skipped


def personal_skills(directories: Iterable[Path]) -> PersonalSkills:
    """Load skill folders in order. An earlier folder wins a name or a file extension."""
    groups, skipped, seen = [], [], set()
    for directory in directories:
        if directory.resolve() in seen:
            continue
        seen.add(directory.resolve())
        found, problems = scan(directory, "personal")
        groups.append(found)
        skipped += problems
    chosen, duplicates = combine(bundled_skills(), *groups)
    skills = [skill for skill in chosen if skill.origin == "personal"]
    extractors: dict[str, Extractor] = {}
    for skill in skills:
        for suffix in skill.extractor.config.handles if skill.extractor else ():
            if suffix in extractors:
                skipped.append(f"personal skill {skill.name!r} does not extract {suffix} files: "
                               f"{extractors[suffix].name!r} already does")
            else:
                extractors[suffix] = skill.extractor
    return PersonalSkills(tuple(skills), tuple(skipped + duplicates), extractors)


def team_skills(workspace: Path) -> tuple[list[Skill], list[str]]:
    try:
        # Resolve first, as FolderNotes does: a link or short name in the path to the team folder is fine.
        directory = team_directory(workspace.resolve(), "skills")
    except ValueError as error:
        return [], [f"Team skills unavailable: {error}"]
    return scan(directory, "team")


def catalog(personal: PersonalSkills, team: Sequence[Skill] = (),
            team_skipped: Sequence[str] = ()) -> tuple[list[Skill], list[str]]:
    skills, duplicates = combine(bundled_skills(), personal.skills, team)
    return skills, [*personal.skipped, *team_skipped, *duplicates]


def instructions(skills: Sequence[Skill]) -> str:
    lines = ["bothybook holds this team's shared notes and captured sources. Skills describe how to do "
             "particular tasks with it. When a request matches a skill below, read it with read_skill "
             "first. list_skills shows the current set, including team skills that arrive later."]
    lines += [f"- {skill.name} ({skill.origin}): {skill.description}" for skill in skills if skill.description]
    return "\n".join(lines)


def describe(skills: Sequence[Skill], skipped: Sequence[str]) -> str:
    """A startup summary for the terminal or the agent's server log."""
    names = ", ".join(
        skill.name + (f" (extracts {' '.join(skill.extractor.config.handles)})" if skill.extractor else "")
        for skill in skills
    )
    return "\n".join([f"bothybook skills: {names or 'none'}", *(f"  {reason}" for reason in skipped)])
