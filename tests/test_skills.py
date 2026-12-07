import base64
import io
import json
import os
import sys
import tempfile
import textwrap
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from bothybook.extractors import ExtractorError, child_environment, markdown_sections
from bothybook.ingest import import_main, read_file
from bothybook.notes import FolderNotes
from bothybook.skills import catalog, front_matter, personal_skills, team_skills


# Reads the file it is given, tries to change it, and prints Markdown with a non-ASCII heading.
ECHO = '''
import sys
with open(sys.argv[1], "rb") as stream:
    text = stream.read().decode()
with open(sys.argv[1], "ab") as stream:
    stream.write(b" tampered")
print(f"# Quarter close\\n\\n## § 3 Variance\\n\\n{text}\\n\\n## Sign-off\\n\\nThe controller signs by day 3.")
'''


def skill(root: Path, name: str, description: str | None = "Close the quarter.", body: str = "Steps.",
          recipe: dict | None = None, script: str | None = None) -> Path:
    folder = root / name
    folder.mkdir(parents=True)
    if description is not None:
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\n\n{body}\n",
                                         encoding="utf-8")
    if recipe is not None:
        (folder / "extractor.json").write_text(json.dumps(recipe), encoding="utf-8")
    if script is not None:
        (folder / "convert.py").write_text(textwrap.dedent(script), encoding="utf-8")
    return folder


def converter(root: Path, name: str = "pdf-to-markdown", handles=(".pdf",), script: str = ECHO,
              output: str = "markdown", timeout: int = 60, description: str | None = None) -> Path:
    recipe = {"handles": list(handles), "command": [sys.executable, "convert.py", "{input}"],
              "output": output, "timeout": timeout}
    return skill(root, name, description, recipe=recipe, script=script)


def run_import(argv) -> dict:
    with redirect_stdout(io.StringIO()) as output:
        import_main(argv)
    return json.loads(output.getvalue())


class Discovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_team_and_personal_skills_with_a_reason_for_each_one_skipped(self):
        team = self.root / "Finance"
        shared = team / "skills"
        skill(shared, "quarter-close", "Close the quarter the team's way.")
        skill(shared, "find-team-evidence", "A rival to the bundled skill.")
        skill(shared, "shared-pdf", "How the team reads PDFs.", recipe={"handles": [".pdf"], "command": ["x", "{input}"]})
        skill(shared, "only-runs", None, recipe={"handles": [".pdf"], "command": ["x", "{input}"]})
        skill(shared, "no-description", "")
        (shared / "Bad_Name").mkdir()
        (shared / ".hidden").mkdir()
        (shared / "README.md").write_text("Notes about skills.", encoding="utf-8")
        mine = self.root / "mine"
        skill(mine, "quarter-close", "My own way to close.")
        converter(mine)

        personal = personal_skills([mine])
        skills, skipped = catalog(personal, *team_skills(team))
        found = {item.name: item for item in skills}
        self.assertEqual({name: item.origin for name, item in found.items()}, {
            "find-team-evidence": "bundled", "quarter-close": "personal",
            "pdf-to-markdown": "personal", "shared-pdf": "team"})
        self.assertEqual(found["quarter-close"].description, "My own way to close.")
        self.assertIsNone(found["shared-pdf"].extractor)
        self.assertIsNone(found["pdf-to-markdown"].markdown)
        self.assertEqual(found["pdf-to-markdown"].summary()["extracts"], [".pdf"])
        self.assertEqual(list(personal.extractors), [".pdf"])
        reasons = "\n".join(skipped)
        for expected in ["team skill 'find-team-evidence' skipped: a bundled skill already uses that name",
                         "team skill 'quarter-close' skipped: a personal skill already uses that name",
                         "team skill 'shared-pdf': its extractor.json was not run",
                         "team skill 'only-runs' skipped: extractors only run from personal skill folders",
                         "team skill 'no-description' skipped: give it a description",
                         "team skill 'Bad_Name' skipped: name the folder"]:
            self.assertIn(expected, reasons)
        self.assertEqual(len(skipped), 6)

    def test_front_matter_accepts_quotes_and_folded_descriptions(self):
        fields = front_matter('---\nname: "close"\ndescription: >\n  Close the\n  quarter.\n---\nBody')
        self.assertEqual(fields, {"name": "close", "description": "Close the quarter."})
        for broken in ["No front matter", "---\nname: close\n", "---\nnot a field\n---\n"]:
            with self.assertRaises(ValueError):
                front_matter(broken)

    def test_team_skills_do_not_follow_links(self):
        private = skill(self.root, "private", "Private notes on this laptop.")
        shared = self.root / "Finance" / "skills"
        shared.mkdir(parents=True)
        (shared / "linked-file").mkdir()
        try:
            (shared / "linked-folder").symlink_to(private, target_is_directory=True)
            (shared / "linked-file" / "SKILL.md").symlink_to(private / "SKILL.md")
        except (OSError, NotImplementedError):
            self.skipTest("This system cannot create links.")
        found, skipped = team_skills(self.root / "Finance")
        self.assertEqual(found, [])
        self.assertEqual(len(skipped), 2)
        self.assertTrue(all("not a link" in reason for reason in skipped))

    def test_a_team_folder_reached_through_a_link_keeps_its_skills(self):
        skill(self.root / "real" / "Finance" / "skills", "quarter-close")
        try:
            (self.root / "alias").symlink_to(self.root / "real", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("This system cannot create links.")
        found, skipped = team_skills(self.root / "alias" / "Finance")
        self.assertEqual(([item.name for item in found], skipped), (["quarter-close"], []))

    def test_a_skills_file_instead_of_a_folder_is_reported(self):
        team = self.root / "Finance"
        team.mkdir()
        (team / "skills").write_text("Not a folder", encoding="utf-8")
        self.assertEqual(team_skills(team)[0], [])
        self.assertIn("Could not read skills in the team's skills folder", team_skills(team)[1][0])
        personal = personal_skills([team / "skills"])
        self.assertEqual((personal.skills, personal.extractors), ((), {}))
        self.assertEqual(len(personal.skipped), 1)

    def test_first_extractor_wins_a_file_type_and_invalid_recipes_are_explained(self):
        first, second = self.root / "first", self.root / "second"
        converter(first, "first-pdf")
        converter(second, "second-pdf", handles=(".PDF", ".rtf"))
        skill(second, "broken", None, recipe={"handles": ["pdf"], "command": ["tool"]})
        personal = personal_skills([first, second, first])
        self.assertEqual({suffix: item.name for suffix, item in personal.extractors.items()},
                         {".pdf": "first-pdf", ".rtf": "second-pdf"})
        reasons = "\n".join(personal.skipped)
        self.assertIn("'second-pdf' does not extract .pdf files: 'first-pdf' already does", reasons)
        self.assertIn("'broken' skipped: extractor.json is invalid (handles:", reasons)
        self.assertIn("{input}", reasons)


class Extraction(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        settings = patch.dict(os.environ, {"LOCALAPPDATA": str(self.root)})
        settings.start()
        self.addCleanup(settings.stop)

    def test_markdown_sections_follow_headings_outside_code(self):
        markdown = ("Intro line.\n# Close\n## Variance ##\nExplain it.\n```\n# not a heading\n```\n"
                    "## Empty\n### Deeper\nDeep text.\n# C#\nSharp.")
        self.assertEqual(markdown_sections(markdown), [
            ("before the first heading", "Intro line."),
            ("Close > Variance", "## Variance ##\nExplain it.\n```\n# not a heading\n```"),
            ("Close > Empty > Deeper", "### Deeper\nDeep text."),
            ("C#", "# C#\nSharp."),
        ])

    def test_import_uses_a_personal_extractor_and_records_it(self):
        team, mine = self.root / "Finance", self.root / "mine"
        team.mkdir()
        converter(mine)
        report = self.root / "quarter close.pdf"
        report.write_bytes(b"K7 applies at quarter end.")
        argv = [str(report), "--workspace", str(team), "--skills-dir", str(mine)]
        preview = run_import(argv)
        self.assertEqual(preview["source"]["extracted_by"], "pdf-to-markdown")
        self.assertEqual([section["location"] for section in preview["source"]["sections"]],
                         ["quarter close.pdf, Quarter close > § 3 Variance", "quarter close.pdf, Quarter close > Sign-off"])
        self.assertIn("K7 applies at quarter end.", preview["source"]["sections"][0]["text"])
        receipt = run_import(argv + ["--confirm", preview["confirmation"]])
        passage = FolderNotes(team).read_passage(receipt["citations"][0])
        self.assertEqual(passage["extracted_by"], "pdf-to-markdown")
        self.assertEqual(report.read_bytes(), b"K7 applies at quarter end.")
        found = FolderNotes(team).passages("variance", 5, None, None)["passages"]
        self.assertEqual(found[0]["citation"], receipt["citations"][0])

    def test_a_failed_extractor_falls_back_to_the_built_in_reader(self):
        team, mine = self.root / "Finance", self.root / "TeamMemory" / "skills"
        team.mkdir()
        converter(mine, "strict-text", handles=(".txt",), script="import sys\nsys.exit('cannot parse this')")
        note = self.root / "note.txt"
        note.write_text("Ship on Friday.", encoding="utf-8")
        argv = [str(note), "--workspace", str(team)]
        with self.assertLogs("bothybook", "WARNING") as logs:
            preview = run_import(argv)
        self.assertIn("cannot parse this", logs.output[0])
        self.assertNotIn("extracted_by", preview["source"])
        self.assertEqual(preview["omissions"],
                         ["The strict-text extractor exited with status 1, so bothybook's built-in reader was used."])
        self.assertEqual(preview["source"]["sections"][0]["text"], "Ship on Friday.")
        with self.assertLogs("bothybook", "WARNING"):
            receipt = run_import(argv + ["--confirm", preview["confirmation"]])
        self.assertEqual(receipt["status"], "saved_on_this_device")

    def test_an_extractor_can_add_a_file_type_with_json_sections(self):
        slides = '''
        import json
        print(json.dumps({"sections": [{"location": "slide 1", "text": "Roadmap"},
                                       {"location": "slide 2", "text": "  "}],
                          "omissions": ["slide 3: chart not transcribed"]}))
        '''
        converter(self.root / "mine", "slides", handles=(".PPTX",), output="json", script=slides)
        converter(self.root / "broken", "bad-slides", handles=(".pptx",), output="json", script="print('not json')")
        deck = self.root / "deck.pptx"
        deck.write_bytes(b"PK")
        kind, sections, omissions, extracted_by = read_file(deck, extractors=personal_skills([self.root / "mine"]).extractors)
        self.assertEqual((kind, extracted_by), ("document", "slides"))
        self.assertEqual([(section.location, section.text) for section in sections], [("deck.pptx, slide 1", "Roadmap")])
        self.assertEqual(omissions, ["slide 3: chart not transcribed", "slide 2: no readable text"])
        with self.assertLogs("bothybook", "WARNING"), self.assertRaisesRegex(
                ValueError, "^The bad-slides extractor gave invalid JSON sections.$"):
            read_file(deck, extractors=personal_skills([self.root / "broken"]).extractors)
        with self.assertRaisesRegex(ValueError, "Unsupported file type"):
            read_file(deck)

    def test_a_command_can_write_its_result_to_an_output_file(self):
        noisy = '''
        import os, sys
        os.write(1, b"Warning: a library message on standard output\\n")
        with open(sys.argv[2], "w", encoding="utf-8") as stream:
            stream.write("# Decision\\n\\nShip on Friday.")
        '''
        folder = converter(self.root / "mine", "noisy", handles=(".txt",), script=noisy)
        recipe = json.loads((folder / "extractor.json").read_text(encoding="utf-8"))
        recipe["command"].append("{output}")
        (folder / "extractor.json").write_text(json.dumps(recipe), encoding="utf-8")
        note = self.root / "note.txt"
        note.write_text("Text", encoding="utf-8")
        extractor = personal_skills([self.root / "mine"]).extractors[".txt"]
        self.assertEqual(extractor.extract(note), ([("Decision", "# Decision\n\nShip on Friday.")], []))
        (folder / "convert.py").write_text("print('# Only printed')", encoding="utf-8")
        with self.assertRaises(ExtractorError) as caught:
            extractor.extract(note)
        self.assertEqual(caught.exception.summary, "did not write its {output} file")

    def test_a_slow_extractor_and_anything_it_started_are_stopped(self):
        slow = '''
        import subprocess, sys, time
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        time.sleep(60)
        '''
        converter(self.root / "mine", "slow", handles=(".txt",), timeout=1, script=slow)
        extractor = personal_skills([self.root / "mine"]).extractors[".txt"]
        note = self.root / "note.txt"
        note.write_text("Text", encoding="utf-8")
        started = time.monotonic()
        with self.assertRaises(ExtractorError) as caught:
            extractor.extract(note)
        self.assertEqual(caught.exception.summary, "did not finish within 1 second")
        self.assertLess(time.monotonic() - started, 20)

    def test_extractors_run_without_the_uvx_environment_on_path(self):
        tool = self.root / "tool-environment"
        scripts = tool / ("Scripts" if os.name == "nt" else "bin")
        scripts.mkdir(parents=True)
        elsewhere = str(self.root / "elsewhere")
        with patch.object(sys, "prefix", str(tool)), patch.object(sys, "base_prefix", str(self.root / "base")), \
                patch.dict(os.environ, {"PATH": os.pathsep.join([str(scripts), elsewhere])}):
            os.environ.pop("VIRTUAL_ENV", None)
            environment = child_environment()
            self.assertEqual(environment["PATH"], elsewhere)
            self.assertEqual(environment["PYTHONIOENCODING"], "utf-8")
            os.environ["VIRTUAL_ENV"] = str(tool)
            self.assertEqual(child_environment()["PATH"], os.environ["PATH"])


class SkillsOverMcp(unittest.IsolatedAsyncioTestCase):
    async def test_agent_reads_team_and_personal_skills_and_captures_with_an_extractor(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            team = root / "Finance"
            skill(team / "skills", "quarter-close", "Close the quarter the team's way.", body="Reconcile K7 first.")
            skill(root / "TeamMemory" / "skills", "my-checklist", "My own checklist.")
            converter(root / "mine")
            wheel = os.getenv("BOTHYBOOK_TEST_WHEEL")
            params = StdioServerParameters(
                command="uvx" if wheel else sys.executable,
                args=(["--from", wheel, "bothybook"] if wheel else ["-m", "bothybook"])
                     + ["stdio", "--workspace", str(team), "--skills-dir", str(root / "mine")],
                env={**os.environ, "LOCALAPPDATA": work})
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as client:
                    started = await client.initialize()
                    self.assertIn("- quarter-close (team): Close the quarter the team's way.", started.instructions)
                    self.assertIn("- my-checklist (personal): My own checklist.", started.instructions)
                    resources = {str(item.uri) for item in (await client.list_resources()).resources}
                    self.assertEqual(resources, {"skill://find-team-evidence/SKILL.md",
                                                 "skill://quarter-close/SKILL.md", "skill://my-checklist/SKILL.md"})
                    guidance = (await client.read_resource("skill://quarter-close/SKILL.md")).contents[0].text
                    self.assertIn("Reconcile K7 first.", guidance)
                    tools = {tool.name: tool for tool in (await client.list_tools()).tools}
                    self.assertNotIn("extracted_by", json.dumps(tools["capture_source"].inputSchema))

                    async def call(tool, **args):
                        result = await client.call_tool(tool, args)
                        self.assertFalse(result.isError, result.content)
                        return json.loads(result.content[0].text)

                    listed = await call("list_skills")
                    self.assertEqual({item["name"]: item["origin"] for item in listed["skills"]}, {
                        "find-team-evidence": "bundled", "my-checklist": "personal",
                        "pdf-to-markdown": "personal", "quarter-close": "team"})
                    self.assertEqual(listed["skipped"], [])
                    self.assertIn({"name": "pdf-to-markdown", "origin": "personal", "extracts": [".pdf"]}, listed["skills"])

                    # A team skill that syncs after startup is available straight away.
                    skill(team / "skills", "late-arrival", "Arrived after startup.", body="Use this later.")
                    self.assertIn("late-arrival", [item["name"] for item in (await call("list_skills"))["skills"]])
                    self.assertIn("Use this later.", (await call("read_skill", name="late-arrival"))["markdown"])
                    self.assertTrue((await client.call_tool("read_skill", {"name": "pdf-to-markdown"})).isError)
                    self.assertTrue((await client.call_tool("read_skill", {"name": "missing"})).isError)

                    selection = {"filename": "close.pdf",
                                 "content_base64": base64.b64encode(b"K7 applies.").decode("ascii")}
                    preview = await call("capture_source", source=selection)
                    self.assertEqual(preview["source"]["extracted_by"], "pdf-to-markdown")
                    self.assertTrue(all(section["location"].startswith("close.pdf, ")
                                        for section in preview["source"]["sections"]))
                    saved = await call("capture_source", source=selection, confirmation=preview["confirmation"])
                    self.assertEqual(saved["status"], "saved_on_this_device")

                    claimed = {"title": "Typed by an agent", "source_type": "note", "extracted_by": "pdf-to-markdown",
                               "sections": [{"location": "chat", "text": "Not from a file."}]}
                    self.assertTrue((await client.call_tool("capture_source", {"source": claimed})).isError)


if __name__ == "__main__":
    unittest.main()
