import json
import tempfile
import unittest
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.auth.provider import AccessToken

from bothybook.hosted import create_hosted_app
from bothybook.notes import FolderNotes


RESOURCE = "https://memory.example/mcp"


class TestVerifier:
    async def verify_token(self, token: str):
        if token in {"alice", "bob"}:
            return AccessToken(token=token, client_id="test-client", scopes=[], subject=token, resource=RESOURCE)
        return None


class HostedContract(unittest.IsolatedAsyncioTestCase):
    async def test_same_tools_respect_workspace_and_current_subscription(self):
        with tempfile.TemporaryDirectory() as work:
            accounts = {"alice": "north", "bob": "south"}
            active = {"north", "south"}
            for name in active:
                (Path(work) / name).mkdir()

            async def authorize(token, operation):
                workspace = accounts[token.subject]
                if workspace not in active or (token.subject == "bob" and operation == "write"):
                    raise PermissionError("Workspace access denied.")
                return FolderNotes(Path(work) / workspace)

            app = create_hosted_app(resource_url=RESOURCE, issuer_url="https://login.example",
                                    token_verifier=TestVerifier(), authorize_workspace=authorize)
            transport = httpx.ASGITransport(app=app)
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=transport) as http:
                    self.assertEqual((await http.post(RESOURCE)).status_code, 401)
                    metadata = await http.get("https://memory.example/.well-known/oauth-protected-resource/mcp")
                    self.assertEqual(metadata.json()["resource"], RESOURCE)

                async def call(user, name, args):
                    async with httpx.AsyncClient(transport=transport, headers={"Authorization": f"Bearer {user}"}) as http:
                        async with streamable_http_client(RESOURCE, http_client=http) as (read, write, _):
                            async with ClientSession(read, write) as session:
                                await session.initialize()
                                return await session.call_tool(name, args)

                item = await call("alice", "publish_note", {"title": "North handover", "body": "K7"})
                self.assertFalse(item.isError)
                note_id = json.loads(item.content[0].text)["id"]
                result = await call("bob", "search_notes", {"query": "K7"})
                self.assertEqual(json.loads(result.content[0].text)["notes"], [])
                self.assertTrue((await call("bob", "read_note", {"note_id": note_id})).isError)
                self.assertTrue((await call("bob", "publish_note", {"title": "A", "body": "B"})).isError)
                self.assertFalse((await call("alice", "read_note", {"note_id": note_id})).isError)
                active.remove("north")
                self.assertTrue((await call("alice", "read_note", {"note_id": note_id})).isError)
