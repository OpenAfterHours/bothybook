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
                source = {"title": "Private to north", "source_type": "email",
                          "sections": [{"location": "2026-01-19", "text": "Deferred launch."}]}
                preview = await call("alice", "capture_source", {"source": source})
                token = json.loads(preview.content[0].text)["confirmation"]
                saved = await call("alice", "capture_source", {"source": source, "confirmation": token})
                citation, = json.loads(saved.content[0].text)["citations"]
                self.assertTrue((await call("bob", "capture_source", {"source": source, "confirmation": token})).isError)
                self.assertTrue((await call("bob", "read_passage", {"citation": citation})).isError)
                result = await call("bob", "search_passages", {"query": "launch"})
                self.assertEqual(json.loads(result.content[0].text)["passages"], [])
                guide = Path(work) / "north" / "skills" / "north-close"
                guide.mkdir(parents=True)
                (guide / "SKILL.md").write_text("---\nname: north-close\ndescription: Close the north books.\n---\nSteps.",
                                                encoding="utf-8")

                def skill_names(result):
                    return [item["name"] for item in json.loads(result.content[0].text)["skills"]]

                self.assertIn("north-close", skill_names(await call("alice", "list_skills", {})))
                self.assertNotIn("north-close", skill_names(await call("bob", "list_skills", {})))
                self.assertTrue((await call("bob", "read_skill", {"name": "north-close"})).isError)
                active.remove("north")
                self.assertTrue((await call("alice", "list_skills", {})).isError)
                self.assertTrue((await call("alice", "read_note", {"note_id": note_id})).isError)
                self.assertTrue((await call("alice", "search_passages", {"query": "launch"})).isError)
                self.assertTrue((await call("alice", "read_passage", {"citation": citation})).isError)
                self.assertTrue((await call("alice", "capture_source", {"source": source, "confirmation": token})).isError)
