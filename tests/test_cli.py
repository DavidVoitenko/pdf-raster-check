import io
import json
import runpy
import tempfile
import unittest
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path

from pdf_raster_check.cli import main

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "make_demo.py"
LANGUAGES = "en ru uk es pt de fr it pl nl sv tr hi fil id".split()


class CliTests(unittest.TestCase):
    def test_demo_accepts_relative_manifest_and_rejects_reordered_book(self):
        with tempfile.TemporaryDirectory(prefix="pdf-raster-check-") as directory:
            root = Path(directory)
            runpy.run_path(str(SAMPLE))["generate"](root)
            args = ["--json", "--pages-from", str(root / "pages.txt")]
            for name, result in (("book.pdf", 0), ("reordered.pdf", 1)):
                with self.subTest(name=name), redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(main([*args, str(root / name)]), result)
                    report = json.loads(output.getvalue())
                    self.assertIs(report["ok"], result == 0)
                    self.assertEqual(report["pages"], 2)

    def test_json_findings_omit_paths_of_missing_inputs(self):
        marker = "synthetic-private-name"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / marker
            runpy.run_path(str(SAMPLE))["generate"](root)
            for pdf, png, code, page in (
                (f"{marker}.pdf", "page-01.png", "invalid_pdf", None),
                ("book.pdf", f"{marker}.png", "invalid_original", 1),
            ):
                args = [
                    "--json",
                    str(root / pdf),
                    str(root / png),
                    str(root / "page-02.png"),
                ]
                with self.subTest(code=code), redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(main(args), 1)
                    report = json.loads(output.getvalue())
                    self.assertFalse(report["ok"])
                    self.assertEqual(
                        [(item["code"], item["page"]) for item in report["findings"]],
                        [(code, page)],
                    )
                    self.assertNotIn(marker, output.getvalue())

    def test_guides_are_installed_and_match_the_cli(self):
        for language in LANGUAGES:
            with (
                self.subTest(language=language),
                redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(main(["--guide", language]), 0)
                self.assertIn(
                    "pdf-raster-check demo/book.pdf demo/page-01.png demo/page-02.png",
                    output.getvalue(),
                )

    def test_json_option_can_follow_the_pdf_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runpy.run_path(str(SAMPLE))["generate"](root)
            args = [
                str(root / "book.pdf"),
                "--json",
                str(root / "page-01.png"),
                str(root / "page-02.png"),
            ]
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(args), 0)
                self.assertTrue(json.loads(output.getvalue())["ok"])

    def test_explicit_option_separator_preserves_paths_starting_with_a_dash(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runpy.run_path(str(SAMPLE))["generate"](root)
            (root / "book.pdf").rename(root / "-book.pdf")
            (root / "page-01.png").rename(root / "-page-01.png")
            for args in (
                ["--json", "--", "-book.pdf", "-page-01.png", "page-02.png"],
                ["./-book.pdf", "--json", "--", "-page-01.png", "page-02.png"],
            ):
                with chdir(root), redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(main(args), 0)
                    self.assertTrue(json.loads(output.getvalue())["ok"])

    def test_manifest_keeps_unicode_line_separator_inside_a_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runpy.run_path(str(SAMPLE))["generate"](root)
            renamed = "page\u2028one.png"
            (root / "page-01.png").rename(root / renamed)
            manifest = root / "pages.txt"
            manifest.write_bytes(f"{renamed}\r\npage-02.png\r\n".encode("utf-8-sig"))
            args = ["--json", "--pages-from", str(manifest), str(root / "book.pdf")]
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(args), 0)
                self.assertTrue(json.loads(output.getvalue())["ok"])

    def test_manifest_rejects_a_nul_in_a_path_as_a_usage_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runpy.run_path(str(SAMPLE))["generate"](root)
            manifest = root / "pages.txt"
            manifest.write_bytes(b"page\x00-01.png\npage-02.png\n")
            args = ["--json", "--pages-from", str(manifest), str(root / "book.pdf")]
            with (
                redirect_stderr(io.StringIO()) as output,
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(main(args), 2)
                self.assertIn("NUL", output.getvalue())
