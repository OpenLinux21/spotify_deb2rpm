import ast
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from spotify_deb2rpm import builder
from spotify_deb2rpm.cli import options
from spotify_deb2rpm.common import ROOT, Failure, _, language
from spotify_deb2rpm.repository import parse_index
from tests.test_repository import RECORD


class BuilderTest(unittest.TestCase):
    def test_spec_contains_bound_source_and_rpm_date(self) -> None:
        pkg = parse_index(RECORD)
        spec = builder.render_spec(pkg)
        self.assertIn(pkg.sha256, spec)
        self.assertIn(pkg.version, spec)
        self.assertNotRegex(spec, "@[A-Z]+@")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "spotify.spec"
            path.write_text(spec, encoding="utf-8")
            result = subprocess.run(
                ["rpmspec", "-q", str(path)], text=True, capture_output=True, check=True
            )
            self.assertNotIn("error:", result.stderr)
            self.assertIn("spotify-client-1.2.3.ga0b", result.stdout)

    def test_unknown_dependency_blocks_packaging(self) -> None:
        with self.assertRaisesRegex(Failure, "dependencies"):
            builder.check_control(RECORD, parse_index(RECORD))

    def test_mismatched_deb_is_rejected(self) -> None:
        with self.assertRaisesRegex(Failure, "control"):
            builder.check_control(RECORD.replace("amd64", "arm64"), parse_index(RECORD))

    def test_dnf_cancellation_is_distinct_from_resolution_failure(self) -> None:
        for output in ("Transaction Summary:\nOperation aborted by the user.", "Missing lib"):
            result = subprocess.CompletedProcess(["dnf"], 1, output, "")
            with patch.object(subprocess, "run", return_value=result):
                if output.startswith("Transaction"):
                    builder.transaction(Path("test.rpm"))
                else:
                    with self.assertRaises(Failure):
                        builder.transaction(Path("test.rpm"))

    def test_tampered_rpm_fails_before_dnf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for arch in ("x86_64", "src"):
                (folder / f"spotify-client-1.{arch}.rpm").write_bytes(b"rpm")
            (folder / "SHA256SUMS").write_text(builder.checksums(folder), encoding="utf-8")
            (folder / "spotify-client-1.x86_64.rpm").write_bytes(b"bad")
            with self.assertRaisesRegex(Failure, "checksum"):
                builder.verify(folder, dnf=True)


class LanguageTest(unittest.TestCase):
    def tearDown(self) -> None:
        language("en")

    def test_english_default_even_after_chinese(self) -> None:
        options(["inspect", "--lang", "zh_CN"])
        self.assertIn("构建完成", _("Ready: %s"))
        self.assertEqual(options([]).command, "build")
        self.assertEqual(_("Ready: %s"), "Ready: %s")

    def test_chinese_catalog_covers_every_message(self) -> None:
        language("zh_CN")
        for path in (ROOT / "spotify_deb2rpm").glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "_"
                ):
                    match node.args[0]:
                        case ast.Constant(value=str() as message):
                            self.assertNotEqual(_(message), message)
                        case _:
                            self.fail(f"Expected a literal translation key in {path}")
