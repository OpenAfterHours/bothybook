import json
import os
import sys
import tempfile
import unittest
from datetime import date
from importlib.resources import files
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from bothybook.notes import FolderNotes
from bothybook.sources import Section, Source


def share(store, source):
    preview = store.capture(source)
    receipt = store.capture(source, preview["confirmation"])
    return receipt["citations"][0]


class EvidenceWorkflow(unittest.IsolatedAsyncioTestCase):
    async def test_unfamiliar_name_to_meeting_and_runbook_within_three_searches(self):
        with tempfile.TemporaryDirectory() as work:
            team = Path(work) / "new team"
            team.mkdir()
            store = FolderNotes(team)
            name = "Mothglass"
            quote = f"Our work on “invoice sequencing” is called {name}."
            meeting = share(store, Source(title="Tuesday standup", source_type="transcript",
                            sections=[Section(location="09:12", text=quote)]))
            runbook = share(store, Source(title="Operator handbook", source_type="runbook",
                            sections=[Section(location="§4", text="For invoice sequencing, reserve numbers in batches.")]))
            self.assertFalse((team / "vocabulary.json").exists())
            wheel = os.getenv("BOTHYBOOK_TEST_WHEEL")
            params = StdioServerParameters(command="uvx" if wheel else sys.executable,
                args=(["--from", wheel, "bothybook"] if wheel else ["-m", "bothybook"]) + ["stdio", "--workspace", str(team)],
                env={**os.environ, "LOCALAPPDATA": work})
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as client:
                    await client.initialize()
                    resource, = (await client.list_resources()).resources
                    self.assertEqual(str(resource.uri), "skill://find-team-evidence/SKILL.md")
                    skill = (await client.read_resource(resource.uri)).contents[0].text
                    self.assertEqual(skill, files("bothybook").joinpath("skills/find-team-evidence/SKILL.md").read_text(encoding="utf-8"))
                    tools = {t.name: t.description for t in (await client.list_tools()).tools}
                    self.assertIn("follow-up searches", tools["search_passages"])

                    async def call(tool, **args):
                        result = await client.call_tool(tool, args)
                        self.assertFalse(result.isError, result.content)
                        return json.loads(result.content[0].text)

                    searches = []

                    async def search(query, **filters):
                        searches.append(query)
                        return (await call("search_passages", query=query, **filters))["passages"]

                    # Drive the documented client workflow. The second query comes from the
                    # first citation at runtime. Neither the question nor the skill names it.
                    first, = await search(name)
                    self.assertEqual(first["citation"], meeting)
                    definition = (await call("read_passage", citation=first["citation"]))["section"]
                    discovered = definition["text"].split("“")[1].split("”")[0]
                    self.assertNotIn(discovered, skill)
                    second, = await search(discovered, source_type="runbook")
                    procedure = await call("read_passage", citation=second["citation"])
                    self.assertIn("reserve numbers in batches", procedure["section"]["text"])
                    self.assertEqual({first["citation"], second["citation"]}, {meeting, runbook})
                    self.assertLessEqual(len(searches), 3)

                    selection = {"title": name, "source_type": "glossary",
                                 "defines": {"term": name, "meaning": discovered},
                                 "sections": [{**definition, "related": [meeting]}]}
                    preview = await call("capture_source", source=selection)
                    self.assertEqual((await call("search_passages", query=name, source_type="runbook"))["passages"], [])
                    saved = await call("capture_source", source=selection, confirmation=preview["confirmation"])
                    result = await call("search_passages", query=name, source_type="runbook")
                    self.assertEqual(result["passages"][0]["citation"], runbook)
                    ref, = saved["citations"]
                    self.assertEqual(result["matched_definitions"], [{**selection["defines"], "citation": ref}])
                    self.assertEqual((await call("read_passage", citation=ref))["section"]["related"], [meeting])


class WorkspaceVocabulary(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        env = patch.dict(os.environ, LOCALAPPDATA=str(root / "cache"))
        env.start()
        self.addCleanup(env.stop)
        self.store = FolderNotes(root / "one")
        self.other = FolderNotes(root / "two")
        self.store.workspace.mkdir()
        self.other.workspace.mkdir()

    def test_domain_meanings_are_local_dated_and_cited(self):
        for store in [self.store, self.other]:
            store.publish("Balance sheet", "Report on risk-weighted assets.")
            store.publish("Instruments", "Tokenise real-world assets.")
            self.assertEqual(store.passages("RWA")["passages"], [])

        def define(meaning, **dates):
            quote = f"We use RWA to mean {meaning}."
            ref = share(self.store, Source(title="Decision", source_type="decision", **dates,
                        sections=[Section(location="p. 7", text=quote)]))
            source = Source(title="RWA definition", source_type="glossary", defines={"term": "RWA", "meaning": meaning},
                            sections=[Section(location="p. 7", text=quote, related=[ref])])
            with self.assertRaises(ValueError):
                self.other.capture(source)
            return share(self.store, source)

        former = define("risk-weighted assets", effective_until=date(2025, 1, 1))
        current = define("real-world assets", effective_from=date(2025, 1, 1))
        self.assertEqual(self.store.read_passage(former)["effective_until"], "2025-01-01")
        self.assertEqual(self.store.read_passage(current)["effective_from"], "2025-01-01")
        ambiguous = self.store.passages("RWA", source_type="note")
        self.assertCountEqual([row["citation"] for row in ambiguous["matched_definitions"]], [former, current])
        for day, expected in [(date(2024, 12, 31), "Balance sheet"), (date(2025, 1, 1), "Instruments")]:
            hit, = self.store.passages("RWA", source_type="note", effective_on=day)["passages"]
            self.assertEqual(hit["title"], expected)
        self.assertEqual(self.other.passages("RWA")["passages"], [])
        (self.store.workspace / self.store.read_passage(current)["file"]).unlink()
        self.assertEqual(self.store.passages("RWA", source_type="note", effective_on=date(2025, 1, 1))["passages"], [])

    def test_rechecks_definition_on_commit_and_requires_verbatim_evidence(self):
        quote = "We call the page refresh Glasswing."
        note = self.store.publish("Meeting", quote)
        section = {"location": "Meeting", "text": quote, "related": [note["id"] + "#1"]}
        source = Source(title="Glasswing", source_type="glossary", defines={"term": "Glasswing", "meaning": "page refresh"},
                        sections=[section])
        token = self.store.capture(source)["confirmation"]
        (self.store.workspace / note["file"]).write_text("# Correction\nGlasswing and page refresh are separate.", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "verbatim"):
            self.store.capture(source, token)
        self.assertFalse((self.store.workspace / "sources").exists())
        with self.assertRaisesRegex(ValueError, "distinct term"):
            Source(title="Unverified", source_type="glossary", defines={"term": "Glasswing", "meaning": "page"},
                   sections=[{**section, "text": "Glasswings fill the page."}])
