import codecs
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "fileprops.py"


class FilePropsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self._tmp.name)
        (self.workspace / ".dsh").mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name, data):
        path = self.workspace / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def run_cli(self, *args, stdin_text=None):
        cmd = [sys.executable, str(SCRIPT), "--workspace", str(self.workspace), *map(str, args)]
        return subprocess.run(
            cmd,
            cwd=str(self.workspace),
            input=stdin_text,
            text=True,
            capture_output=True,
            encoding="utf-8",
        )

    def records(self):
        store = self.workspace / ".dsh" / "file-property-memory"
        if not store.is_dir():
            return []
        return sorted(store.glob("*.json"))

    def show(self, path):
        result = self.run_cli(path, "--show")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_probe_utf8_bom_crlf(self):
        path = self.write("sample.txt", codecs.BOM_UTF8 + b"one\r\n    two\r\n")
        result = self.run_cli(path)
        self.assertEqual(result.returncode, 0, result.stderr)
        rec = json.loads(result.stdout)
        self.assertEqual(rec["kind"], "text")
        self.assertEqual(rec["encoding"], "utf-8")
        self.assertTrue(rec["bom"])
        self.assertEqual(rec["eol"], "crlf")
        self.assertTrue(rec["final_newline"])
        self.assertEqual(rec["indent"], {"style": "space", "width": 4, "mixed": False})

    def test_probe_utf16le_bom_crlf(self):
        path = self.write("sample.reg", codecs.BOM_UTF16_LE + "one\r\ntwo\r\n".encode("utf-16-le"))
        rec = json.loads(self.run_cli(path).stdout)
        self.assertEqual(rec["kind"], "text")
        self.assertEqual(rec["encoding"], "utf-16-le")
        self.assertTrue(rec["bom"])
        self.assertEqual(rec["eol"], "crlf")

    def test_probe_binary_has_mime_guess(self):
        path = self.write("image.png", b"\x89PNG\r\n\x1a\n\x00\x00")
        rec = json.loads(self.run_cli(path).stdout)
        self.assertEqual(rec["kind"], "binary")
        self.assertEqual(rec.get("mime_guess"), "image/png")

    def test_prepare_records_then_reuses_record(self):
        path = self.write("notes.txt", b"a\nb\n")
        first = self.run_cli(path, "--prepare")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertTrue(first.stdout.startswith("FPM new "))
        self.assertEqual(len(self.records()), 1)

        second = self.run_cli(path, "--prepare")
        self.assertTrue(second.stdout.startswith("FPM known "))

        stale = self.run_cli(path, "--stale", "--via", "edit", "--quiet")
        self.assertEqual(stale.returncode, 0, stale.stderr)
        rec = self.show(path)
        self.assertTrue(rec["stale"])
        self.assertIsNone(rec["sha256"])
        self.assertEqual(rec["events"][-1]["type"], "edit")

    def test_edit_preserves_utf8_bom_and_crlf(self):
        path = self.write("sample.txt", codecs.BOM_UTF8 + b"one\r\ntwo\r\n")
        self.run_cli(path, "--prepare")
        result = self.run_cli(path, "--edit", "--text", "x\ny\n", "--via", "test")
        self.assertEqual(result.returncode, 0, result.stderr)
        raw = path.read_bytes()
        self.assertTrue(raw.startswith(codecs.BOM_UTF8))
        self.assertEqual(raw.count(b"\r\n"), 2)
        self.assertEqual(raw.count(b"\n"), 2)
        rec = self.show(path)
        self.assertEqual(rec["encoding"], "utf-8")
        self.assertTrue(rec["bom"])
        self.assertEqual(rec["eol"], "crlf")
        self.assertTrue(rec["final_newline"])

    def test_edit_preserves_lf_without_final_newline(self):
        path = self.write("sample.json", b"a\nb")
        self.run_cli(path, "--prepare")
        result = self.run_cli(path, "--edit", "--text", "x\ny\n", "--via", "test")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(path.read_bytes(), b"x\ny")

    def test_edit_preserves_utf16le_bom(self):
        path = self.write("sample.reg", codecs.BOM_UTF16_LE + "one\r\n".encode("utf-16-le"))
        self.run_cli(path, "--prepare")
        result = self.run_cli(path, "--edit", "--text", "y\n", "--via", "test")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(path.read_bytes(), codecs.BOM_UTF16_LE + "y\r\n".encode("utf-16-le"))

    def test_merge_marks_tool_observation_inferred(self):
        path = self.write("sample.txt", b"a\n")
        result = self.run_cli(path, "--merge", "eol=crlf", "final_newline=false", "--via", "git diff")
        self.assertEqual(result.returncode, 0, result.stderr)
        rec = self.show(path)
        self.assertEqual(rec["eol"], "crlf")
        self.assertIs(rec["final_newline"], False)
        self.assertEqual(rec["confidence"], "inferred")
        self.assertEqual(rec["events"][-1]["type"], "tool-observation")

    def test_noise_is_skipped_unless_forced(self):
        path = self.write("node_modules/x.js", b"a\n")
        result = self.run_cli(path, "--write")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("skipped noise path", result.stderr)
        self.assertEqual(self.records(), [])

        forced = self.run_cli(path, "--write", "--force", "--quiet")
        self.assertEqual(forced.returncode, 0, forced.stderr)
        self.assertEqual(len(self.records()), 1)

    def test_show_missing_returns_not_found(self):
        result = self.run_cli(self.workspace / "missing.txt", "--show")
        self.assertEqual(result.returncode, 1)
        self.assertIs(json.loads(result.stdout)["found"], False)


if __name__ == "__main__":
    unittest.main()
