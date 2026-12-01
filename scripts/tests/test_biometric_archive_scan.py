"""Verify artifact scans fail closed without publishing member names or content."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from scripts.scan_biometric_artifacts import scan_archive


class BiometricArchiveScanTest(unittest.TestCase):
    def test_clean_and_sensitive_archives(self):
        with TemporaryDirectory() as tmp:
            archive = Path(tmp) / "fixture.apk"
            with ZipFile(archive, "w") as contents:
                contents.writestr("assets/app_config.json", '{"name": "Frs"}')
                contents.writestr("res/drawable/logo.png", b"icon")
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(scan_archive(archive), 0)
            self.assertIn("candidates: 0", output.getvalue())

            with ZipFile(archive, "a") as contents:
                contents.writestr("assets/profile.json", '{"embedding": [0.25, -0.25]}')
                contents.writestr("assets/storage/portraits/demo-subject.jpg", b"synthetic placeholder")
                contents.writestr("assets/unexpected.sqlite3", b"synthetic placeholder")
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(scan_archive(archive), 1)
            self.assertIn("candidates: 3", output.getvalue())
            for private_value in ("profile.json", "demo-subject.jpg", "unexpected.sqlite3", "0.25"):
                self.assertNotIn(private_value, output.getvalue())

    def test_invalid_archive_is_a_failed_check(self):
        with TemporaryDirectory() as tmp:
            archive = Path(tmp) / "broken-fixture.apk"
            archive.write_bytes(b"invalid archive")
            output = StringIO()
            with redirect_stderr(output):
                self.assertEqual(scan_archive(archive), 1)
            self.assertNotIn(archive.name, output.getvalue())
