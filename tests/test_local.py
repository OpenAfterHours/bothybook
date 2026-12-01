import asyncio
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from bothybook.notes import FolderNotes


class LocalContract(unittest.IsolatedAsyncioTestCase):
    async def test_default_command_starts_authenticated_loopback_http(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            settings = root / "TeamMemory"
            settings.mkdir()
            (settings / "folder.txt").write_text(str(root), encoding="utf-8")
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            url = f"http://127.0.0.1:{port}/mcp"
            with (root / "server.log").open("w+", encoding="utf-8") as log:
                process = subprocess.Popen(
                    [sys.executable, "-m", "bothybook", "--port", str(port)],
                    env={**os.environ, "LOCALAPPDATA": str(root)}, stderr=log, stdout=log,
                )
                try:
                    async with httpx.AsyncClient(trust_env=False) as http:
                        for _ in range(150):
                            if process.poll() is not None:
                                log.seek(0)
                                self.fail(log.read())
                            try:
                                response = await http.get(url)
                            except httpx.ConnectError:
                                await asyncio.sleep(0.1)
                                continue
                            self.assertEqual(response.status_code, 401)
                            break
                        else:
                            self.fail("Local HTTP server did not start.")
                        with closing(sqlite3.connect(settings / "connection.sqlite")) as db:
                            token = db.execute("SELECT token FROM connection WHERE id=1").fetchone()[0]
                        http.headers["Authorization"] = f"Bearer {token}"
                        async with streamable_http_client(url, http_client=http) as (read, write, _):
                            async with ClientSession(read, write) as session:
                                self.assertEqual((await session.initialize()).serverInfo.name, "bothybook")
                                saved = await session.call_tool("publish_note", {"title": "HTTP", "body": "Ready."})
                                self.assertFalse(saved.isError)
                finally:
                    process.terminate()
                    process.wait(timeout=10)

    async def test_agent_can_find_pilot_notes_and_publish_a_compatible_note(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            settings = root / "TeamMemory"
            settings.mkdir()
            workspace = root / "synced folder"
            notes = workspace / "notes"
            notes.mkdir(parents=True)
            (settings / "folder.txt").write_text(str(workspace), encoding="utf-8")
            pilot_id = "team-note-20261130T110000Z-" + "a" * 32
            (notes / f"{pilot_id}.md").write_text("# Before the rename\n\nChecklist K7.", encoding="utf-8")
            wheel = os.getenv("BOTHYBOOK_TEST_WHEEL")
            params = StdioServerParameters(
                command="uvx" if wheel else sys.executable,
                args=["--from", wheel, "bothybook", "stdio"] if wheel else ["-m", "bothybook", "stdio"],
                env={**os.environ, "LOCALAPPDATA": str(root)},
            )
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    self.assertEqual((await session.initialize()).serverInfo.name, "bothybook")
                    names = {tool.name for tool in (await session.list_tools()).tools}
                    self.assertEqual(names, {"publish_note", "read_note", "search_notes"})
                    found = await session.call_tool("search_notes", {"query": "k7"})
                    self.assertEqual(json.loads(found.content[0].text)["notes"][0]["id"], pilot_id)
                    result = await session.call_tool("publish_note", {"title": "Handover", "body": "Ready."})
                    self.assertFalse(result.isError)
                    note_id = json.loads(result.content[0].text)["id"]
                    self.assertEqual(FolderNotes(workspace).read(note_id)["markdown"], "# Handover\n\nReady.\n")
