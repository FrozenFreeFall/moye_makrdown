import codecs
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from storage import Document, ExternalChangeError, read_draft, write_draft


class StorageTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.path = self.root / "我的 笔记.md"
        self.draft = self.root / "草稿" / "恢复.json"

    def test_original_encoding_and_newlines_roundtrip(self):
        for encoding, prefix, newline in [
            ("utf-8", b"", "\n"),
            ("utf-8-sig", b"", "\r\n"),
            ("utf-16-le", codecs.BOM_UTF16_LE, "\r"),
            ("utf-16-be", codecs.BOM_UTF16_BE, "\r\n"),
            ("utf-32-le", codecs.BOM_UTF32_LE, "\n"),
            ("gb18030", b"", "\r\n"),
        ]:
            with self.subTest(encoding=encoding):
                raw = "# 清晨" + newline + "风起" + newline
                self.path.write_bytes(prefix + raw.encode(encoding))
                doc = Document.load(self.path)
                self.assertEqual((doc.encoding, doc.newline), (encoding, newline))
                self.assertEqual(doc.text, "# 清晨\n风起\n")
                doc.save(self.path, doc.text + "新")
                self.assertEqual(self.path.read_bytes(), prefix + (raw + "新").encode(encoding))
                self.assertEqual(Document.load(self.path), doc)

    def test_empty_and_unedited_mixed_newlines(self):
        doc = Document()
        doc.save(self.path, "")
        self.assertEqual(Document.load(self.path), doc)
        raw = b"abc\r\ndef\nghi\r\n"
        self.path.write_bytes(raw)
        doc = Document.load(self.path)
        self.assertEqual(doc.newline, "\r\n")
        self.assertEqual(doc.text, "abc\ndef\nghi\n")
        doc.save(self.path, doc.text)
        self.assertEqual(self.path.read_bytes(), raw)

    def test_save_as_utf8(self):
        self.path.write_bytes("一".encode("gb18030"))
        doc = Document.load(self.path)
        new = self.root / "另一份.md"
        doc.save(new, "二")
        self.assertEqual(doc.path, new)
        self.assertEqual(doc.encoding, "utf-8")
        self.assertEqual(new.read_bytes(), "二".encode("utf-8"))
        self.assertEqual(self.path.read_bytes(), "一".encode("gb18030"))

    def test_external_change_and_deletion(self):
        doc = Document()
        doc.save(self.path, "原文")
        self.path.write_bytes("新文".encode())
        with self.assertRaises(ExternalChangeError):
            doc.save(self.path, "编辑")
        self.assertEqual(Document.load(self.path).text, "新文")
        self.assertEqual(doc.text, "原文")
        doc.save(self.path, "编辑", force=True)
        self.assertEqual(Document.load(self.path).text, "编辑")
        self.path.unlink()
        with self.assertRaises(ExternalChangeError):
            doc.save(self.path, "编辑")
        doc.save(self.path, "编辑", force=True)
        self.assertEqual(Document.load(self.path), doc)

    def test_failed_replace_leaves_baseline_and_disk_unchanged(self):
        doc = Document()
        doc.save(self.path, "原文")
        with patch("storage.os.replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                doc.save(self.path, "编辑")
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.assertEqual(doc.text, "原文")
        self.assertEqual(Document.load(self.path), doc)

    def test_recover_untitled_and_changed_document(self):
        write_draft(self.draft, Document(), "草稿\n🌙")
        self.assertEqual(read_draft(self.draft), (Document(), "草稿\n🌙"))
        self.path.write_bytes("一\r\n".encode("utf-8-sig"))
        original = Document.load(self.path)
        write_draft(self.draft, original, "二")
        self.path.write_bytes(b"external change")
        recovered, text = read_draft(self.draft)
        self.assertEqual((recovered, text), (original, "二"))
        with self.assertRaises(ExternalChangeError):
            recovered.save(self.path, text)
        self.assertEqual(self.path.read_bytes(), b"external change")

    def test_reject_binary_and_corrupted_draft(self):
        self.path.write_bytes(b"MZ\0\0\x01\x02\x03")
        with self.assertRaises(ValueError):
            Document.load(self.path)
        for raw in (b"{", b"[]", b'{"version":1}'):
            self.path.write_bytes(raw)
            with self.assertRaises(ValueError):
                read_draft(self.path)


if __name__ == "__main__":
    unittest.main()
