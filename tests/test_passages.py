import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from importlib.resources import files
from unittest.mock import patch

from bothybook.evaluation import Evidence, Question, Suite, evaluate, run_suite
from bothybook.notes import FolderNotes
from bothybook.sources import Section, Source


class TeamSources(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        env = patch.dict(os.environ, LOCALAPPDATA=str(self.root / "cache"))
        env.start()
        self.addCleanup(env.stop)
        self.team = self.root / "Finance"
        self.team.mkdir()
        self.store = FolderNotes(self.team)
        self.source = Source(title="Decision", source_type="transcript", sections=[
            Section(location="00:08:17", text="  Use the approved ledger for risk-weighted assets.\n",
                    decision="Reconcile every close.", procedure="Run check K7.")
        ])

    def save(self, source):
        return self.store.capture(source, self.store.capture(source)["confirmation"])

    def test_preview_commit_retry_and_destination(self):
        preview = self.store.capture(self.source)
        self.assertEqual(preview["workspace"], "Finance")
        self.assertEqual(preview["source"]["sections"][0]["text"], self.source.sections[0].text)
        self.assertFalse((self.team / "sources").exists())
        other = self.root / "Marketing"
        other.mkdir()
        with self.assertRaises(ValueError):
            FolderNotes(other).capture(self.source, preview["confirmation"])
        revised = self.source.model_copy(update={"title": "Changed"})
        with self.assertRaises(ValueError):
            self.store.capture(revised, preview["confirmation"])
        with ThreadPoolExecutor(max_workers=2) as pool:
            receipts = list(pool.map(lambda _: self.store.capture(self.source, preview["confirmation"]), range(2)))
        self.assertEqual(receipts[0], receipts[1])
        self.assertEqual(len(list((self.team / "sources").iterdir())), 1)
        ref, = receipts[0]["citations"]
        self.assertEqual(self.store.read_passage(ref)["section"], self.source.sections[0].model_dump())
        with self.assertRaises(ValueError):
            FolderNotes(other).read_passage(ref)
        self.assertEqual(FolderNotes(other).passages("RWA")["passages"], [])
        self.assertFalse(list(self.team.rglob("*.sqlite")))

    def test_concurrent_windows_replace_reuses_completed_snapshot(self):
        from bothybook.files import write_complete

        def concurrent_writer(path, content):
            write_complete(path, content)
            locked = PermissionError("The simultaneous replace lost the race")
            locked.winerror = 5
            raise locked

        with patch("bothybook.sources.write_complete", side_effect=concurrent_writer) as write:
            receipt = self.save(self.source)
            self.assertEqual(self.save(self.source), receipt)
            write.assert_called_once()
        self.assertEqual(self.store.read_passage(receipt["citations"][0])["title"], "Decision")

    def test_follows_decision_to_guidance_and_legacy_runbook(self):
        runbook = self.store.publish("Runbook", "Variance check K7.")["id"] + "#1"
        guidance = Source(title="Circular", source_type="guidance", sections=[
            Section(location="§4(b)", text="Risk-weighted assets require a variance explanation.")
        ])
        rule, = self.save(guidance)["citations"]
        self.source.sections[0].related = [rule, runbook]
        decision, = self.save(self.source)["citations"]
        hit, = self.store.passages("Reconcile", source_type="transcript")["passages"]
        self.assertEqual((hit["citation"], hit["related"]), (decision, [rule, runbook]))
        self.assertEqual(hit["procedure"], "Run check K7.")
        self.assertEqual(self.store.read_passage(hit["related"][0])["section"]["location"], "§4(b)")
        self.assertIn("Variance check K7", self.store.read_passage(hit["related"][1])["section"]["text"])
        self.assertEqual(self.store.passages("K7", source_type="note")["passages"][0]["citation"], runbook)

    def test_vocabulary_scope_dates_codes_and_context(self):
        body = "Approved. " * 130 + "Exception: use counterparty control CCR8. " + "Retain output. " * 100
        source = Source(title="Close manual", source_type="runbook", effective_from=date(2025, 1, 1),
                        effective_until=date(2026, 1, 1), sections=[Section(location="p. 7", text=body)])
        self.save(source)
        (self.team / "vocabulary.json").write_text('[["CCR8", "delta review"]]', encoding="utf-8")
        hit = self.store.passages("How do we do the delta review?", effective_on=date(2025, 1, 1))["passages"][0]
        self.assertIn("CCR8", hit["text"])
        self.assertEqual(hit["text"], body[hit["start"]:hit["end"]])
        self.assertTrue(hit["preceding"] and hit["following"])
        self.assertEqual(self.store.passages("CCR8", effective_on=date(2026, 1, 1))["passages"], [])
        self.assertEqual(self.store.passages('CCR80 OR "quoted"')["passages"], [])
        self.assertEqual(self.store.passages("What is it?")["passages"], [])

    def test_cross_boundary_alias_and_compound_control_identifiers(self):
        content = "x " * 445 + "risk-weighted assets. Use CRR-42. "
        self.save(Source(title="Close", source_type="document",
                         sections=[Section(location="§1", text=content)]))
        self.store.publish("Other close", "Use CRR-24 for the other ledger.")
        (self.team / "vocabulary.json").write_text('[["RWA", "risk-weighted assets"]]', encoding="utf-8")
        self.assertIn("risk-weighted assets", self.store.passages("RWA")["passages"][0]["text"])
        hits = self.store.passages("Which ledger uses CRR-42?")["passages"]
        self.assertTrue(hits)
        self.assertTrue(all("CRR-42" in hit["text"] for hit in hits))
        self.assertEqual(self.store.passages("Which ledger uses CRR-43?")["passages"], [])

    def test_refresh_reuses_cache_and_drops_deleted_or_unreadable_data(self):
        receipt = self.save(self.source)
        path = self.team / receipt["file"]
        self.assertTrue(self.store.passages("ledger")["passages"])
        with patch("bothybook.passages.load_source", side_effect=AssertionError("reloaded an unchanged source")):
            self.assertTrue(self.store.passages("ledger")["passages"])
        original = path.read_bytes()
        path.write_bytes(original.replace(b"approved", b"unreviewed"))
        self.assertEqual(self.store.passages("ledger"), {"passages": [], "unreadable_files": [receipt["file"]]})
        path.write_bytes(original)
        self.assertTrue(self.store.passages("ledger")["passages"])
        path.unlink()
        self.assertEqual(self.store.passages("ledger"), {"passages": [], "unreadable_files": []})
        note = self.store.publish("Morning", "Original rate")
        self.assertTrue(self.store.passages("Original")["passages"])
        (self.team / note["file"]).write_text("# Revised\nReplacement term", encoding="utf-8")
        self.assertEqual(self.store.passages("Original")["passages"], [])
        self.assertTrue(self.store.passages("Replacement")["passages"])

    def test_readonly_cache_and_concurrent_search(self):
        ref, = self.save(self.source)["citations"]
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(self.store.passages, ["ledger"] * 3))
        self.assertTrue(all(result["passages"][0]["citation"] == ref for result in results))
        with patch("bothybook.passages.index_path", side_effect=PermissionError("read-only cache")):
            with self.assertLogs("bothybook.passages", level="WARNING"):
                self.assertEqual(self.store.passages("ledger")["passages"][0]["citation"], ref)

    def test_evaluation_detects_missing_passage_wrong_quote_and_unanswerable_hit(self):
        ref, = self.save(self.source)["citations"]
        questions = [
            Question(query="ledger", required=[Evidence(citation=ref, contains="Missing clause")]),
            Question(query="ledger", required=[Evidence(citation=ref), Evidence(citation=ref + "2")]),
            Question(query="ledger", required=[]),
            Question(query="ledger", required=[Evidence(citation=ref)], forbidden=[Evidence(citation=ref)]),
        ]
        report = evaluate(self.store, questions, 1, {})
        self.assertEqual(report["passed"], 0)
        self.assertAlmostEqual(report["all_evidence_at_k"], 1 / 3)
        self.assertTrue(report["questions"][3]["forbidden_found"])

    def test_sample_questions_retrieve_all_required_evidence_at_three(self):
        path = files("bothybook").joinpath("examples/retrieval.json")
        report = run_suite(Suite.model_validate_json(path.read_bytes()), None, 3)
        self.assertEqual(report["passed"], report["total"], report)
        self.assertEqual(report["all_evidence_at_k"], 1)
