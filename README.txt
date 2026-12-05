PDF RASTER CHECK
================

Download the wheel or source archive from the latest release.
  https://github.com/DavidVoitenko/pdf-raster-check/releases/latest

Read the full guides in 15 languages.
  https://github.com/DavidVoitenko/pdf-raster-check/tree/main/src/pdf_raster_check/guides

Check the PDF you received against your original PNG pages. The report tells
you which page fails and why. It compares decoded image pixels and verifies
the placement and order of straightforward image-only pages.

Install and try
---------------
Requires Python 3.11 or later. Run inside a Python virtual environment.
To install a downloaded wheel, use `python -m pip install ./FILE.whl`.
Replace FILE.whl with the downloaded filename.
The repository and source archive contain the example files.

  git clone https://github.com/DavidVoitenko/pdf-raster-check.git
  cd pdf-raster-check
  python -m pip install ".[demo]"
  python examples/make_demo.py demo
  pdf-raster-check demo/book.pdf demo/page-01.png demo/page-02.png
  pdf-raster-check --json --pages-from demo/pages.txt demo/reordered.pdf

The matching PDF verification exits 0. The reordered PDF check exits 1 and fails
on both pages. Normal users can install with python -m pip install . and use
their own PDF and PNG files. The demo extra is for generating fixtures and
running the tests. Normal verification uses pypdf and Pillow.

Page profiles and reports
-------------------------
Pass the original PNGs in expected order. For a longer list, use --pages-from
with one UTF-8 path per line (up to 1 MB). Relative paths start at the manifest
directory. Spaces in path names are kept.

The supported profile is one opaque, full-page 8-bit RGB or grayscale image
per PDF page, with no rotation, clipping, or painted overlays. PNG originals
must be opaque with at most eight bits per sample. Accepted image streams are
unfiltered or Flate-compressed, optionally with ASCII85 before Flate or a
matching PNG predictor 15 with Flate. The tool checks the PDF paint operators
and image placement, then compares the decoded RGB samples. Color-managed
appearance, JPEG image streams, masks, and arbitrary PDF graphics are outside
the supported profile.

Use --json for automation. A report contains ok, pages and findings. Each
finding has a code, a page number when applicable, and a message. The exit
status is 0 for a match, 1 for a failed verification (including an unsupported
or unreadable PDF or PNG), and 2 for an invalid command or manifest.

JSON findings omit input filenames and local paths. Verification is read-only.
PDF author metadata stays embedded in the source PDF after verification.

Run pdf-raster-check --guide ru for a localized guide. The 15 quick starts
cover en, ru, uk, es, pt, de, fr, it, pl, nl, sv, tr, hi, fil, and id.
Run python -m unittest discover -s tests with the demo extra for tests.

Adapted from the author's image-only book packaging checks.
MIT license. Published by Davyd Voitenko.

The GitHub Actions python-source artifact is the distribution tarball. Its
filesystem ownership and timestamps are normalized before upload.
