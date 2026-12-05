"""Command line for verifying image-only PDFs against original PNG pages."""

from __future__ import annotations

import argparse
import json
import sys
from importlib.resources import files
from pathlib import Path

from . import __version__
from .verify import verify

_LANGUAGES = tuple("en ru uk es pt de fr it pl nl sv tr hi fil id".split())
_MAX_MANIFEST_BYTES = 1_000_000


def _pages_from(manifest: Path) -> list[Path]:
    with manifest.open("rb") as handle:
        raw = handle.read(_MAX_MANIFEST_BYTES + 1)
    if len(raw) > _MAX_MANIFEST_BYTES:
        raise ValueError("page manifest exceeds 1 MB")
    paths = raw.decode("utf-8-sig")
    if "\0" in paths:
        raise ValueError("page manifest contains a NUL in a path")
    lines = paths.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    pages = [manifest.parent / line for line in lines if line.strip()]
    if not pages:
        raise ValueError("page manifest has no paths")
    return pages


def _stdout(text: str) -> None:
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is not None and not sys.stdout.isatty():
        sys.stdout.flush()
        buffer.write(text.encode("utf-8"))
        buffer.flush()
    else:
        sys.stdout.write(text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pdf-raster-check",
        description="Verify an image-only PDF against original PNG pages.",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    parser.add_argument(
        "--guide", choices=_LANGUAGES, help="show a localized quick start"
    )
    parser.add_argument("pdf", nargs="?", type=Path, help="delivered PDF")
    parser.add_argument(
        "images", nargs="*", type=Path, help="original PNG pages in order"
    )
    parser.add_argument(
        "--pages-from",
        type=Path,
        help="UTF-8 manifest with an original PNG path per line",
    )
    parser.add_argument(
        "--json", action="store_true", help="print a JSON verification report"
    )
    arguments = sys.argv[1:] if argv is None else argv
    # Treat arguments after -- as literal paths, even when they start with a dash.
    separator = arguments.index("--") if "--" in arguments else len(arguments)
    args = parser.parse_intermixed_args(arguments[:separator])
    literal_paths = iter(map(Path, arguments[separator + 1 :]))
    if args.pdf is None:
        args.pdf = next(literal_paths, None)
    args.images.extend(literal_paths)
    try:
        if args.guide:
            guide = files("pdf_raster_check.guides").joinpath(f"{args.guide}.txt")
            _stdout(guide.read_text(encoding="utf-8"))
            return 0
        if args.pdf is None or bool(args.images) == bool(args.pages_from):
            parser.error(
                "supply a PDF and exactly one of ordered PNG paths or --pages-from"
            )
        images = _pages_from(args.pages_from) if args.pages_from else args.images
        report = verify(args.pdf, images)
        if args.json:
            _stdout(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        elif report["ok"]:
            print(
                f"Verified {report['pages']} PDF page(s) against their original PNGs."
            )
        else:
            for finding in report["findings"]:
                where = (
                    f"page {finding['page']}"
                    if finding["page"] is not None
                    else "document"
                )
                _stdout(f"{where}: {finding['code']}: {finding['message']}\n")
        return 0 if report["ok"] else 1
    except (OSError, ValueError, RecursionError, OverflowError) as exc:
        print(
            f"pdf-raster-check: {str(exc).encode('ascii', 'backslashreplace').decode('ascii')}",
            file=sys.stderr,
        )
        return 2
