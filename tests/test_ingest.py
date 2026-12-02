import base64
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from email.message import EmailMessage
from pathlib import Path
from zipfile import ZipFile

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from bothybook.ingest import FileSelection, extract, import_main
from bothybook.notes import FolderNotes


class FileCapture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_import_command_previews_and_saves_timed_transcript(self):
        team = self.root / "Launch"
        team.mkdir()
        transcript = self.root / "meeting.vtt"
        transcript.write_text("WEBVTT\n\n1\n00:01.000 --> 00:04.000\nShip on Friday.\n\nbroken block", encoding="utf-8")
        argv = [str(transcript), "--workspace", str(team)]
        with redirect_stdout(io.StringIO()) as output:
            import_main(argv)
        preview = json.loads(output.getvalue())
        self.assertFalse((team / "sources").exists())
        self.assertTrue(preview["omissions"])
        with redirect_stdout(io.StringIO()) as output:
            import_main(argv + ["--confirm", preview["confirmation"]])
        receipt = json.loads(output.getvalue())
        shared = FolderNotes(team).read_passage(receipt["citations"][0])
        self.assertEqual(shared["section"]["text"], "Ship on Friday.")
        self.assertIn("00:01.000", shared["section"]["location"])
        self.assertEqual(shared["omissions"], preview["omissions"])

    def test_email_text_html_and_skipped_attachment(self):
        mail = EmailMessage()
        mail["Date"] = "Fri, 09 Jan 2026 10:00:00 +0000"
        mail.set_content("<html><head><title>Hidden</title></head><body>Launch &amp; billing</body></html>", subtype="html")
        mail.add_attachment(b"Private attachment", maintype="application", subtype="octet-stream", filename="brief.bin")
        path = self.root / "launch.eml"
        path.write_bytes(mail.as_bytes())
        kind, sections, skipped = extract(path)
        self.assertEqual(kind, "email")
        self.assertEqual(sections[0].text.strip(), "Launch & billing")
        self.assertIn("Jan 2026", sections[0].location)
        self.assertTrue(any("brief.bin" in reason for reason in skipped))

    def test_docx_preserves_paragraph_order_including_tables(self):
        path = self.root / "report.docx"
        ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        document = (f'<w:document xmlns:w="{ns}"><w:body>'
                    '<w:p><w:r><w:t>Decision</w:t></w:r></w:p>'
                    '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>K7</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
                    '</w:body></w:document>')
        with ZipFile(path, "w") as archive:
            archive.writestr("word/document.xml", document)
            archive.writestr("word/media/image1.png", b"")
        _, sections, skipped = extract(path)
        self.assertEqual([section.text for section in sections], ["Decision", "K7"])
        self.assertIn("paragraph 2", sections[1].location)
        self.assertTrue(skipped)

    def test_pdf_extracts_page_text_and_reports_blank_page(self):
        path = self.root / "sample.pdf"
        writer = PdfWriter()
        page = writer.add_blank_page(400, 400)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})
        })
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 14 Tf 50 50 Td (Reporting evidence) Tj ET")
        page.replace_contents(stream)
        writer.add_blank_page(400, 400)
        writer.write(path)
        _, sections, skipped = extract(path)
        self.assertIn("Reporting evidence", sections[0].text)
        self.assertIn("page 1", sections[0].location)
        self.assertTrue(any("page 2" in message for message in skipped))

    def test_client_supplied_file_keeps_its_label_and_rejects_paths(self):
        payload = base64.b64encode(b"Ship on Friday.").decode()
        source = FileSelection(filename="meeting.txt", content_base64=payload).extract_source()
        self.assertEqual(source.sections[0].text, "Ship on Friday.")
        self.assertIn("meeting.txt", source.sections[0].location)
        for filename in ("/private.txt", "../secret.eml", r"C:\Inbox\mail.eml"):
            with self.assertRaises(ValueError):
                FileSelection(filename=filename, content_base64=payload)
        with self.assertRaises(ValueError):
            FileSelection(filename="meeting.txt", content_base64="invalid!").extract_source()

    def test_plain_text_and_unsupported_or_empty_input(self):
        path = self.root / "decision.md"
        path.write_text("# Decision\n\nUse K7.\n", encoding="utf-8")
        _, sections, skipped = extract(path)
        self.assertFalse(skipped)
        self.assertEqual(sections[0].text, path.read_text(encoding="utf-8"))
        path.write_text("", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Nothing could be imported"):
            extract(path)
        with self.assertRaisesRegex(ValueError, "Unsupported file type"):
            extract(path.with_suffix(".bin"))
