import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from bothybook.notes import FolderNotes


class FolderSearch(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.cache = root / "local"
        environment = patch.dict(os.environ, LOCALAPPDATA=str(self.cache))
        environment.start()
        self.addCleanup(environment.stop)
        self.store = FolderNotes(root / "team")
        self.directory = self.store.workspace / "notes"
        self.directory.mkdir(parents=True)

    def note(self, number, source):
        path = self.directory / f"team-note-20261130T110000Z-{number:032x}.md"
        path.write_text(source, encoding="utf-8")
        return path

    def ids(self, query, limit=10):
        return [note["id"] for note in self.store.search(query, limit)["notes"]]

    def test_title_ranking_substrings_and_literal_queries(self):
        title = self.note(1, '# Checklists\n\nUse "K7" at Straße HQ.')
        body = self.note(2, "# Today\n\nChecklists are ready.")
        self.assertEqual(self.ids("ecklist", 1), [title.stem])
        self.assertEqual(self.ids("  "), [body.stem, title.stem])
        for query in ('"K7"', "k7", "7", "STRASSE HQ", '"', "HQ."):
            with self.subTest(query=query):
                result, = self.store.search(query, 10)["notes"]
                self.assertEqual(result, {"id": title.stem, "title": "Checklists",
                                          "file": f"notes/{title.name}", "excerpt": 'Use "K7" at Straße HQ.'})
        self.assertEqual(self.ids("K7 OR Today"), [])

    def test_reuses_index_and_reconciles_synced_files(self):
        updated = self.note(1, "# Original\n\nBefore")
        removed = self.note(2, "# Original\n\nDeleted later")
        broken = self.note(3, "# Original\n\nBecomes unreadable")
        self.assertEqual(len(self.ids("original")), 3)
        self.store = FolderNotes(self.store.workspace)
        with patch.object(Path, "read_text", side_effect=AssertionError("reopened an unchanged note")):
            self.assertEqual(len(self.ids("original")), 3)
            self.assertEqual(self.ids("no such phrase"), [])

        updated.write_text("# Revised\n\nAfter", encoding="utf-8")
        removed.unlink()
        broken.write_bytes(b"\xff")
        saved = self.store.publish("Revised", "A new note")
        self.assertEqual(self.store.search("original", 10), {"notes": [], "unreadable_files_encountered": 1})
        self.assertCountEqual(self.ids("revised"), [updated.stem, saved["id"]])
        broken.write_text("# Recovered", encoding="utf-8")
        self.assertEqual(self.ids("recovered"), [broken.stem])

    def test_cache_is_local_rebuildable_and_scoped_to_workspace(self):
        path = self.note(1, "# Local handover")
        self.assertEqual(self.ids("handover"), [path.stem])
        index, = self.cache.rglob("*.sqlite")
        self.assertEqual(list(self.store.workspace.rglob("*.sqlite")), [])
        other = FolderNotes(self.store.workspace.parent / "other")
        (other.workspace / "notes").mkdir(parents=True)
        (other.workspace / "notes" / path.name).write_text("# Another workspace", encoding="utf-8")
        self.assertEqual(other.search("handover", 10)["notes"], [])
        self.assertEqual(len(list(self.cache.rglob("*.sqlite"))), 2)
        index.unlink()
        self.assertEqual(self.ids("handover"), [path.stem])
        self.assertTrue(index.is_file())

    def test_synced_replacement_with_preserved_mtime_and_size(self):
        path = self.note(1, "# Alpha")
        self.assertEqual(self.ids("alpha"), [path.stem])
        before = path.stat()
        replacement = path.with_suffix(".tmp")
        replacement.write_text("# Bravo", encoding="utf-8")
        os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
        replacement.replace(path)
        self.assertEqual(self.ids("alpha"), [])
        self.assertEqual(self.ids("bravo"), [path.stem])

    def test_ignores_outside_links_and_non_note_files(self):
        inside = self.note(1, "# Handover")
        self.assertEqual(self.ids("handover"), [inside.stem])
        other_file = self.store.workspace / "private.md"
        other_file.write_text("# Private", encoding="utf-8")
        inside.unlink()
        try:
            inside.symlink_to(other_file)
        except OSError:
            self.skipTest("Creating symlinks requires permission on this system")
        (self.directory / "unrelated.md").write_text("# Private", encoding="utf-8")
        self.assertEqual(self.ids("private"), [])
        self.assertEqual(self.ids("handover"), [])

    def test_simultaneous_first_searches_use_one_consistent_index(self):
        paths = [self.note(i, "# Runbook") for i in range(8)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(self.ids, ["runbook"] * 4))
        self.assertEqual(results, [[p.stem for p in reversed(paths)]] * 4)
        self.assertEqual(len(list(self.cache.rglob("*.sqlite"))), 1)

    def test_search_available_without_index(self):
        path = self.note(1, "# Before the index\n\nChecklist K7.")
        with patch("bothybook.search.sqlite3.connect", side_effect=sqlite3.OperationalError("FTS5 unavailable")):
            with self.assertLogs("bothybook.search", level="WARNING"):
                self.assertEqual(self.ids("k7"), [path.stem])
