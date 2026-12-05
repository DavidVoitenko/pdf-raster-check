"""Verify sample equality and full-page placement for a narrow PDF profile."""

from collections.abc import Sequence
from copy import copy
from io import SEEK_END
from math import isclose, isfinite, ulp
from pathlib import Path
from typing import LiteralString, TypedDict
from zlib import error as ZlibError

from PIL import Image
from pypdf import PdfReader
from pypdf.errors import PyPdfError
from pypdf.generic import (
    ArrayObject,
    BooleanObject,
    ContentStream,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
    StreamObject,
)


class Finding(TypedDict):
    code: str
    page: int | None
    message: str


class VerificationReport(TypedDict):
    ok: bool
    pages: int
    findings: list[Finding]


class Unsupported(ValueError):
    def __init__(self, code: str, message: LiteralString) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


Matrix = tuple[float, float, float, float, float, float]
IDENTITY: Matrix = (1, 0, 0, 1, 0, 0)
RATIO_TOLERANCE = 0.00001
MAX_EDGE_TOLERANCE = 0.001  # PDF points
PNG_IEND = b"\x00\x00\x00\x00IEND\xae\x42\x60\x82"  # Empty chunk and its CRC.
LOSSLESS_FILTERS = ((), ("/FlateDecode",), ("/ASCII85Decode", "/FlateDecode"))
IMAGE_KEYS = {
    "/Type",
    "/Subtype",
    "/Width",
    "/Height",
    "/ColorSpace",
    "/BitsPerComponent",
    "/Filter",
    "/DecodeParms",
    "/Length",
    "/Decode",
    "/Interpolate",
    "/ImageMask",
}
PDF_READ_ERRORS = (
    PyPdfError,
    OSError,
    ValueError,
    TypeError,
    KeyError,
    IndexError,
    OverflowError,
    RecursionError,
    AssertionError,
    NotImplementedError,
    ZlibError,
)


def _entry(dictionary, key):
    value = dictionary.get(key)
    return value.get_object() if value is not None else None


def _number(value) -> float:
    value = value.get_object() if value is not None else None
    if not isinstance(value, (NumberObject, FloatObject)):
        raise ValueError("Expected a PDF number.")
    number = float(value)
    if not isfinite(number):
        raise ValueError("Expected a finite PDF number.")
    return number


def _box(value) -> tuple[float, float, float, float]:
    if not isinstance(value, ArrayObject) or len(value) != 4:
        raise ValueError("Expected a four-number PDF page box.")
    x1, y1, x2, y2 = map(_number, value)
    left, right = sorted((x1, x2))
    bottom, top = sorted((y1, y2))
    if right == left or top == bottom:
        raise ValueError("Expected a positive PDF page box.")
    return left, bottom, right, top


def _page_bounds(page) -> tuple[float, float, float, float]:
    if "/Rotate" in page:
        rotation = _entry(page, "/Rotate")
        if not isinstance(rotation, NumberObject) or int(rotation) % 360:
            raise Unsupported(
                "unsupported_geometry", "The page must have zero effective rotation."
            )
    if "/UserUnit" in page and _number(_entry(page, "/UserUnit")) != 1:
        raise Unsupported(
            "unsupported_geometry", "The page must use the default PDF point size."
        )
    media = _box(_entry(page, "/MediaBox"))
    if "/CropBox" in page:
        left, bottom, right, top = media
        crop_left, crop_bottom, crop_right, crop_top = _box(_entry(page, "/CropBox"))
        # A CropBox that extends beyond the MediaBox is clipped to its bounds.
        if (
            crop_left > left
            or crop_bottom > bottom
            or crop_right < right
            or crop_top < top
        ):
            raise Unsupported("geometry_mismatch", "The CropBox clips the MediaBox.")
    return media


def _check_stream_encoding(
    stream: StreamObject, code: str, scanline_layout: tuple[int, int] | None = None
) -> None:
    if {"/F", "/FFilter", "/FDecodeParms"}.intersection(stream):
        raise Unsupported(code, "External stream data is unsupported.")
    filters = stream.get("/Filter")
    if filters is None:
        names = ()
    elif isinstance(filters, NameObject):
        names = (filters,)
    elif isinstance(filters, ArrayObject):
        names = tuple(filters)
    else:
        raise Unsupported(code, "The stream uses an unsupported filter.")
    if (
        not all(isinstance(name, NameObject) for name in names)
        or names not in LOSSLESS_FILTERS
    ):
        raise Unsupported(code, "The stream uses an unsupported filter.")
    if "/DecodeParms" not in stream:
        return
    params = stream["/DecodeParms"]
    if (
        scanline_layout is None
        or names != ("/FlateDecode",)
        or not isinstance(params, DictionaryObject)
        or isinstance(params, StreamObject)
    ):
        raise Unsupported(code, "The stream uses unsupported filter parameters.")
    width, channels = scanline_layout
    expected = {
        "/Predictor": (15, 1),
        "/Columns": (width, 1),
        "/Colors": (channels, 1),
        "/BitsPerComponent": (8, 8),
    }
    if params.keys() - expected.keys():
        raise Unsupported(code, "The PNG predictor uses unsupported parameters.")
    for key, (required, default) in expected.items():
        value = _entry(params, key) if key in params else NumberObject(default)
        if not isinstance(value, NumberObject) or value != required:
            raise Unsupported(
                code, "The PNG predictor does not match the image layout."
            )


def _concatenate(current: Matrix, new: Matrix) -> Matrix:
    a, b, c, d, x, y = current
    na, nb, nc, nd, nx, ny = new
    result = (
        a * na + c * nb,
        b * na + d * nb,
        a * nc + c * nd,
        b * nc + d * nd,
        a * nx + c * ny + x,
        b * nx + d * ny + y,
    )
    if not all(map(isfinite, result)):
        raise Unsupported(
            "unsupported_geometry", "The image transform is outside the numeric range."
        )
    return result


def _drawn_image(page, reader: PdfReader) -> tuple[NameObject, Matrix]:
    contents = _entry(page, "/Contents")
    if isinstance(contents, ArrayObject):
        streams = [part.get_object() for part in contents]
    else:
        streams = [contents]
    for stream in streams:
        if not isinstance(stream, StreamObject):
            raise Unsupported(
                "unsupported_content", "The page must have valid content streams."
            )
        _check_stream_encoding(stream, "unsupported_content")

    image = None
    in_text = False
    ctm = IDENTITY
    stack = []
    for args, op in ContentStream(contents, reader).operations:
        if op == b"BT" and not args and not in_text:
            in_text = True
        elif op == b"ET" and not args and in_text:
            in_text = False
        elif in_text:
            if op == b"Tf" and len(args) == 2 and isinstance(args[0], NameObject):
                _number(args[1])
            elif op == b"TL" and len(args) == 1:
                _number(args[0])
            else:
                raise Unsupported(
                    "unsupported_content", "The page contains unsupported text content."
                )
        elif op == b"q" and not args:
            stack.append(ctm)
        elif op == b"Q" and not args and stack:
            ctm = stack.pop()
        elif op == b"cm" and len(args) == 6:
            a, b, c, d, x, y = map(_number, args)
            ctm = _concatenate(ctm, (a, b, c, d, x, y))
        elif (
            op == b"Do"
            and len(args) == 1
            and isinstance(args[0], NameObject)
            and image is None
        ):
            image = args[0], ctm
        else:
            raise Unsupported(
                "unsupported_content", "The page uses an unsupported content operator."
            )

    if stack or in_text or image is None:
        raise Unsupported(
            "unsupported_content", "Expected one image draw and balanced page content."
        )
    return image


def _image_stream(page, name: NameObject) -> tuple[StreamObject, tuple[int, int], str]:
    resources = _entry(page, "/Resources")
    if not isinstance(resources, DictionaryObject):
        raise Unsupported(
            "unsupported_image", "The page has no valid resource dictionary."
        )
    colorspaces = _entry(resources, "/ColorSpace")
    if colorspaces is not None and (
        not isinstance(colorspaces, DictionaryObject)
        or {"/DefaultRGB", "/DefaultGray"}.intersection(colorspaces)
    ):
        raise Unsupported(
            "unsupported_image", "The page overrides the default image color space."
        )
    xobjects = _entry(resources, "/XObject")
    stream = _entry(xobjects, name) if isinstance(xobjects, DictionaryObject) else None
    if not isinstance(stream, StreamObject):
        raise Unsupported(
            "unsupported_image", "The drawn object must be an image XObject."
        )
    subtype = _entry(stream, "/Subtype")
    kind = _entry(stream, "/Type")
    if (
        not isinstance(subtype, NameObject)
        or subtype != "/Image"
        or (
            kind is not None
            and (not isinstance(kind, NameObject) or kind != "/XObject")
        )
    ):
        raise Unsupported(
            "unsupported_image", "The drawn object must be an image XObject."
        )

    if stream.keys() - IMAGE_KEYS:
        raise Unsupported("unsupported_image", "The image uses unsupported attributes.")
    image_mask = _entry(stream, "/ImageMask")
    if image_mask is not None and not (
        isinstance(image_mask, BooleanObject) and image_mask.value is False
    ):
        raise Unsupported("unsupported_image", "Image masks are unsupported.")
    interpolate = _entry(stream, "/Interpolate")
    if interpolate is not None and not isinstance(interpolate, BooleanObject):
        raise Unsupported("unsupported_image", "Invalid image interpolation attribute.")
    color = _entry(stream, "/ColorSpace")
    bits = _entry(stream, "/BitsPerComponent")
    if (
        not isinstance(color, NameObject)
        or color not in ("/DeviceRGB", "/DeviceGray")
        or not isinstance(bits, NumberObject)
        or bits != 8
    ):
        raise Unsupported(
            "unsupported_image", "Expected an 8-bit DeviceRGB or DeviceGray image."
        )
    mode = "RGB" if color == "/DeviceRGB" else "L"
    decode = _entry(stream, "/Decode")
    expected_decode = (0, 1) * len(mode)
    if decode is not None and (
        not isinstance(decode, ArrayObject)
        or tuple(map(_number, decode)) != expected_decode
    ):
        raise Unsupported(
            "unsupported_image", "The image uses a non-default Decode mapping."
        )
    width = _entry(stream, "/Width")
    height = _entry(stream, "/Height")
    if not isinstance(width, NumberObject) or not isinstance(height, NumberObject):
        raise ValueError("Expected integer image dimensions.")
    if width <= 0 or height <= 0:
        raise ValueError("Expected positive image dimensions.")
    _check_stream_encoding(stream, "unsupported_image", (int(width), len(mode)))
    return stream, (int(width), int(height)), mode


def _read_image_samples(
    stream: StreamObject, size: tuple[int, int], mode: str
) -> bytes:
    if "/DecodeParms" not in stream:
        return stream.get_data()

    without_predictor = copy(stream)
    del without_predictor["/DecodeParms"]
    stride = size[0] * len(mode) + 1
    # pypdf can pad incomplete predictor rows. Check their length before decoding.
    if len(without_predictor.get_data()) != stride * size[1]:
        raise ValueError("The PNG predictor data has an unexpected byte count.")
    with_predictor = copy(stream)
    params = stream["/DecodeParms"]
    # Pass direct values to pypdf after validation has resolved the references.
    with_predictor[NameObject("/DecodeParms")] = DictionaryObject(
        {key: params[key] for key in params}
    )
    return with_predictor.get_data()


def _read_original(original: Path) -> tuple[tuple[int, int], bytes]:
    with original.open("rb") as source:
        with Image.open(source, formats=("PNG",)) as image:
            if getattr(image, "n_frames", 1) != 1:
                raise Unsupported(
                    "unsupported_original", "Expected a single-frame PNG original."
                )
            source.seek(24)  # The PNG IHDR chunk stores its sample depth at this byte.
            if source.read(1) not in (b"\x01", b"\x02", b"\x04", b"\x08"):
                raise Unsupported(
                    "unsupported_original",
                    "Expected a PNG with at most 8 bits per sample.",
                )
            image.verify()
        # Pillow verifies the checksums up to the IEND header, skipping its CRC.
        source.seek(-len(PNG_IEND), SEEK_END)
        if source.read(len(PNG_IEND)) != PNG_IEND:
            raise ValueError("The PNG original has an invalid IEND trailer.")
        with Image.open(source, formats=("PNG",)) as image:
            has_alpha = "A" in image.getbands() or "transparency" in image.info
            if has_alpha and image.convert("RGBA").getchannel("A").getextrema() != (
                255,
                255,
            ):
                raise Unsupported(
                    "unsupported_original", "The PNG original must be opaque."
                )
            return image.size, image.convert("RGB").tobytes()


def _has_full_placement(
    bounds: tuple[float, float, float, float], ctm: Matrix, size: tuple[int, int]
) -> bool:
    left, bottom, right, top = bounds
    width, height = right - left, top - bottom
    a, b, c, d, x, y = ctm
    if (
        not isfinite(width)
        or not isfinite(height)
        or a <= 0
        or d <= 0
        or b != 0
        or c != 0
    ):
        return False
    x_tolerance = min(MAX_EDGE_TOLERANCE, width * RATIO_TOLERANCE)
    y_tolerance = min(MAX_EDGE_TOLERANCE, height * RATIO_TOLERANCE)
    if (
        max(map(ulp, (left, right, a, x))) > x_tolerance
        or max(map(ulp, (bottom, top, d, y))) > y_tolerance
    ):
        raise Unsupported(
            "unsupported_geometry", "The page bounds exceed the available precision."
        )
    scale = max(width, height)
    return (
        isclose(
            width / scale * size[1], height / scale * size[0], rel_tol=RATIO_TOLERANCE
        )
        and abs(x - left) <= x_tolerance
        and abs(a - width) <= x_tolerance
        and abs((x - left) + (a - width)) <= x_tolerance
        and abs(y - bottom) <= y_tolerance
        and abs(d - height) <= y_tolerance
        and abs((y - bottom) + (d - height)) <= y_tolerance
    )


def _verify_page(page, reader: PdfReader, original: Path, number: int) -> list[Finding]:
    try:
        size, expected = _read_original(original)
    except Unsupported as error:
        return [{"code": error.code, "page": number, "message": error.message}]
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return [
            {
                "code": "invalid_original",
                "page": number,
                "message": "The PNG original could not be opened or decoded.",
            }
        ]

    try:
        annotations = _entry(page, "/Annots")
        if annotations is not None and not (
            isinstance(annotations, ArrayObject) and not annotations
        ):
            raise Unsupported(
                "unsupported_annotations", "Page annotations are unsupported."
            )
        transition = _entry(page, "/Trans")
        if transition is not None and not (
            isinstance(transition, DictionaryObject) and not transition
        ):
            raise Unsupported("unsupported_content", "The page has a transition.")
        if {"/Group", "/AA", "/PresSteps"}.intersection(page):
            raise Unsupported(
                "unsupported_content", "The page has a group, transition, or action."
            )
        bounds = _page_bounds(page)
        name, ctm = _drawn_image(page, reader)
        image, dimensions, mode = _image_stream(page, name)
        findings: list[Finding] = []
        if not _has_full_placement(bounds, ctm, size):
            findings.append(
                {
                    "code": "geometry_mismatch",
                    "page": number,
                    "message": "The unrotated image must fill the page at the original aspect ratio.",
                }
            )
        if dimensions != size:
            findings.append(
                {
                    "code": "pixel_mismatch",
                    "page": number,
                    "message": "The embedded image dimensions differ from the PNG original.",
                }
            )
        else:
            samples = _read_image_samples(image, size, mode)
            if len(samples) != size[0] * size[1] * len(mode):
                raise ValueError("The decoded image has an unexpected byte count.")
            if mode == "L":
                samples = Image.frombytes(mode, size, samples).convert("RGB").tobytes()
            if samples != expected:
                findings.append(
                    {
                        "code": "pixel_mismatch",
                        "page": number,
                        "message": "The embedded RGB samples differ from the PNG original.",
                    }
                )
        return findings
    except Unsupported as error:
        return [{"code": error.code, "page": number, "message": error.message}]
    except PDF_READ_ERRORS:
        return [
            {
                "code": "invalid_page",
                "page": number,
                "message": "The PDF page data could not be read or decoded.",
            }
        ]


def verify(pdf: Path, originals: Sequence[Path]) -> VerificationReport:
    """Compare PDF pages with ordered PNG paths and return JSON-compatible findings."""
    findings: list[Finding] = []
    pages = 0
    try:
        with pdf.open("rb") as source:
            reader = PdfReader(source, strict=True)
            if reader.is_encrypted:
                raise Unsupported(
                    "unsupported_document", "Encrypted PDFs are unsupported."
                )
            pages = len(reader.pages)
            catalog = reader.root_object
            if {"/AcroForm", "/OCProperties", "/AA", "/OpenAction"}.intersection(
                catalog
            ):
                raise Unsupported(
                    "unsupported_document",
                    "Interactive or layered PDFs are unsupported.",
                )
            if pages != len(originals):
                findings.append(
                    {
                        "code": "page_count_mismatch",
                        "page": None,
                        "message": f"Expected {len(originals)} PDF pages, found {pages}.",
                    }
                )
            elif not pages:
                raise Unsupported(
                    "empty_document", "Expected at least one PDF page and PNG original."
                )
            for index in range(min(pages, len(originals))):
                findings.extend(
                    _verify_page(
                        reader.pages[index], reader, originals[index], index + 1
                    )
                )
    except Unsupported as error:
        findings.append({"code": error.code, "page": None, "message": error.message})
    except PDF_READ_ERRORS:
        findings.append(
            {
                "code": "invalid_pdf",
                "page": None,
                "message": "The PDF could not be opened or parsed.",
            }
        )
    return {"ok": not findings, "pages": pages, "findings": findings}
