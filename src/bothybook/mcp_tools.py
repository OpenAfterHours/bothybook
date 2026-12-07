from collections.abc import Awaitable, Callable, Sequence
from typing import Literal
from datetime import date

from anyio import to_thread
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .ingest import FileSelection
from .notes import NoteStore
from .skills import PersonalSkills, Skill, catalog
from .sources import Source, SourceType


Operation = Literal["read", "write"]
ResolveStore = Callable[[Operation], Awaitable[NoteStore]]


def register_tools(server: FastMCP, resolve: ResolveStore, personal: PersonalSkills = PersonalSkills(),
                   team_at_startup: Sequence[Skill] = ()) -> None:
    """Resolve the caller's store afresh on every operation, including reads.

    Personal skills, and the extractors they provide, come from folders on the device running the
    server. Team skills come from the caller's store on every call. Skills found at startup are
    also offered as skill:// resources.
    """
    read_only = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

    async def current_skills() -> tuple[list[Skill], list[str]]:
        store = await resolve("read")
        team, skipped = await to_thread.run_sync(store.skills)
        return catalog(personal, team, skipped)

    async def skill_guidance(name: str) -> Skill:
        skills, _ = await current_skills()
        skill = next((item for item in skills if item.name == name), None)
        if skill is None:
            raise ValueError(f"No skill is named {name!r} in this workspace. Use list_skills.")
        if skill.markdown is None:
            raise ValueError(f"The {name} skill only converts files when they are captured. It has no guidance.")
        return skill

    def offer(skill: Skill) -> None:
        async def read() -> str:
            return (await skill_guidance(skill.name)).markdown

        server.resource(f"skill://{skill.name}/SKILL.md", name=skill.name, description=skill.description,
                        mime_type="text/markdown")(read)

    for skill in catalog(personal, team_at_startup)[0]:
        if skill.markdown is not None:
            offer(skill)

    @server.tool(annotations=read_only)
    async def list_skills() -> dict:
        """List the skills for this workspace: guidance from bothybook, the user and the team. Read a
        skill with read_skill when its description fits the request. skipped explains skills that
        could not be used."""
        skills, skipped = await current_skills()
        return {"skills": [skill.summary() for skill in skills], "skipped": skipped}

    @server.tool(annotations=read_only)
    async def read_skill(name: str) -> dict:
        """Read a skill's guidance, using a name from list_skills."""
        skill = await skill_guidance(name)
        return {"name": skill.name, "origin": skill.origin, "markdown": skill.markdown}

    @server.tool(annotations=read_only)
    async def search_notes(query: str, limit: int = 10) -> dict:
        """Find team notes by title or body. An empty query lists recent notes."""
        store = await resolve("read")
        if not 1 <= limit <= 50:
            raise ValueError("Choose a limit between 1 and 50.")
        return await to_thread.run_sync(store.search, query, limit)

    @server.tool(annotations=read_only)
    async def read_note(note_id: str) -> dict:
        """Read Markdown by the exact workspace note ID returned by search_notes or publish_note."""
        store = await resolve("read")
        return await to_thread.run_sync(store.read, note_id)

    @server.tool(annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
    ))
    async def publish_note(title: str, body: str) -> dict:
        """Save a new shared Markdown note when the user asks to share it with the team."""
        store = await resolve("write")
        title, body = title.strip(), body.strip()
        if not title or len(title) > 200 or len(title.splitlines()) != 1:
            raise ValueError("Use a single-line title of 1 to 200 characters.")
        if not body or len(body) > 50000:
            raise ValueError("Supply a note of 1 to 50,000 characters.")
        return await to_thread.run_sync(store.publish, title, body)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True))
    async def capture_source(source: Source | FileSelection, confirmation: str | None = None) -> dict:
        """Share selected text with the team. First omit confirmation to preview the exact selection,
        omissions and destination. Show the preview to the user. To save their selection, repeat with
        its confirmation. Supply either located text sections with their decisions, procedures and related
        citations, or the filename and base64 content of a selected document. For a confirmed team alias use
        source_type="glossary", defines={term, meaning}, and one verbatim section with its citation in related."""
        store = await resolve("write")
        if isinstance(source, FileSelection):
            source = await to_thread.run_sync(source.extract_source, personal.extractors)
        elif source.extracted_by is not None:
            raise ValueError("bothybook sets extracted_by itself when one of your extractors reads a file.")
        return await to_thread.run_sync(store.capture, source, confirmation)

    @server.tool(annotations=read_only)
    async def search_passages(query: str, limit: int = 10, source_type: SourceType | None = None,
                              effective_on: date | None = None) -> dict:
        """Start with the user's wording. Keep exact identifiers and effective_on dates. Read the
        strongest passages and related citations with read_passage. If evidence is missing, try one
        or two follow-up searches using terms found in the team's sources. Verify guessed expansions
        with citations. If competing meanings affect the answer, ask which applies. Cite the evidence
        and report gaps. For an explicit definition, offer to save a cited glossary capture."""
        store = await resolve("read")
        return await to_thread.run_sync(store.passages, query, limit, source_type, effective_on)

    @server.tool(annotations=read_only)
    async def read_passage(citation: str) -> dict:
        """Read a full shared section, its source location, attached interpretation and related citations."""
        store = await resolve("read")
        return await to_thread.run_sync(store.read_passage, citation)
