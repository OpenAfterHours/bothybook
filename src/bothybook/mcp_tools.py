from collections.abc import Awaitable, Callable
from typing import Literal

from anyio import to_thread
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .notes import NoteStore


Operation = Literal["read", "write"]
ResolveStore = Callable[[Operation], Awaitable[NoteStore]]


def register_tools(server: FastMCP, resolve: ResolveStore) -> None:
    """Resolve the caller's store afresh on every operation, including reads."""
    read_only = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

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
