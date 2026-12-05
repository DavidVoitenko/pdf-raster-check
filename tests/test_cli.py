import io
import json
import runpy
import tempfile
import unittest
from contextlib import redirect_stdout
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
