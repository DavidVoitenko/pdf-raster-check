import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
    RectangleObject,
)
from reportlab import rl_config
from reportlab.pdfgen import canvas

from pdf_raster_check.verify import verify


class VerifyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.pdf = self.folder / "pages.pdf"
        self.first = self.write_png("first", (13, 17), (11, 92, 176))
        self.second = self.write_png("second", (13, 17), (52, 124, 191))

    def write_png(self, name, size, background):
        path = self.folder / f"{name}.png"
        image = Image.new("RGB", size, background)
        image.putpixel((0, 0), (215, 187, 94))
        image.putpixel((size[0] - 1, size[1] - 1), (64, 87, 72))
        image.save(path)
        return path

    def write_pdf(
        self, originals, before_image=None, after_image=None, use_ascii85=True
    ):
        pdf = canvas.Canvas(str(self.pdf), pageCompression=1)
        previous = rl_config.useA85
        try:
            rl_config.useA85 = use_ascii85
            for path in originals:
                with Image.open(path) as image:
                    width, height = image.size
                page_size = (600, 600 * height / width)
                pdf.setPageSize(page_size)
                if before_image is not None:
                    before_image(pdf, *page_size)
                pdf.drawImage(str(path), 0, 0, *page_size, mask="auto")
                if after_image is not None:
                    after_image(pdf, *page_size)
                pdf.showPage()
            pdf.save()
        finally:
            rl_config.useA85 = previous

    def edit_pdf(self, edit):
        reader = PdfReader(self.pdf)
        writer = PdfWriter()
        writer.append(reader, import_outline=False)
        edit(writer.pages[0], writer)
        writer.write(self.pdf)

    def findings(self, originals):
        result = verify(self.pdf, originals)
        self.assertFalse(result["ok"])
        self.assertTrue(result["findings"])
        json.dumps(result, allow_nan=False)
        return [(item["code"], item["page"]) for item in result["findings"]]

    def test_reportlab_pages_use_the_ordered_originals(self):
        landscape = self.write_png("landscape", (31, 16), (182, 63, 54))
        grayscale = self.folder / "grayscale.png"
        Image.new("L", (19, 16), 143).save(grayscale)
        originals = [self.first, landscape, grayscale]
        for use_ascii85 in (True, False):
            with self.subTest(use_ascii85=use_ascii85):
                self.write_pdf(originals, use_ascii85=use_ascii85)
                self.assertEqual(
                    verify(self.pdf, originals),
                    {
                        "ok": True,
                        "pages": 3,
                        "findings": [],
                    },
                )
        self.assertEqual(
            self.findings([self.first, landscape]), [("page_count_mismatch", None)]
        )

    def test_swapped_pages_fail_on_both_page_numbers(self):
        self.write_pdf([self.first, self.second])
        self.assertEqual(
            self.findings([self.second, self.first]),
            [
                ("pixel_mismatch", 1),
                ("pixel_mismatch", 2),
            ],
        )

    def test_one_changed_pixel_is_detected(self):
        self.write_pdf([self.first, self.second])
        changed = self.folder / "changed.png"
        with Image.open(self.second) as image:
            image.putpixel((3, 5), (53, 124, 191))
            image.save(changed)
        self.assertEqual(self.findings([self.first, changed]), [("pixel_mismatch", 2)])

    def test_multiple_graphics_state_transforms_compose_in_order(self):
        self.write_pdf([self.first])

        def place_in_offset_box(page, writer):
            page.mediabox = RectangleObject((5, 11, 605, 795.6154))
            name = next(iter(page["/Resources"]["/XObject"]))
            stream = DecodedStreamObject()
            stream.set_data(
                b"q 1 0 0 1 42 17 cm Q\n"
                b"1 0 0 1 5 11 cm\n2 0 0 2 0 0 cm\n"
                + f"q 300 0 0 392.3077 0 0 cm {name} Do Q\n".encode("ascii")
            )
            page.replace_contents(stream)

        self.edit_pdf(place_in_offset_box)
        self.assertTrue(verify(self.pdf, [self.first])["ok"])

    def test_out_of_scope_transform_is_detected(self):
        transforms = {
            "shifted": lambda pdf, width, height: pdf.translate(1, 0),
            "shrunk": lambda pdf, width, height: pdf.scale(0.9, 0.9),
            "mirrored": lambda pdf, width, height: pdf.transform(-1, 0, 0, 1, width, 0),
            "skewed": lambda pdf, width, height: pdf.transform(1, 0.01, 0, 1, 0, 0),
        }
        for scenario, transform in transforms.items():
            with self.subTest(scenario=scenario):
                self.write_pdf([self.first], before_image=transform)
                self.assertEqual(
                    self.findings([self.first]), [("geometry_mismatch", 1)]
                )

    def test_wrong_aspect_ratio_is_detected_even_when_image_fills_page(self):
        self.write_pdf([self.first])

        def stretch_page_and_image(page, writer):
            page.mediabox = RectangleObject((0, 0, 600, 600))
            name = next(iter(page["/Resources"]["/XObject"]))
            stream = DecodedStreamObject()
            stream.set_data(f"600 0 0 600 0 0 cm {name} Do\n".encode("ascii"))
            page.replace_contents(stream)

        self.edit_pdf(stretch_page_and_image)
        self.assertEqual(self.findings([self.first]), [("geometry_mismatch", 1)])

    def test_different_image_dimensions_are_detected(self):
        altered = self.write_png("altered", (26, 34), (11, 92, 176))
        self.write_pdf([altered])
        self.assertEqual(self.findings([self.first]), [("pixel_mismatch", 1)])

    def test_crop_and_rotation_are_checked(self):
        self.write_pdf([self.first])
        self.edit_pdf(
            lambda page, writer: setattr(
                page, "cropbox", RectangleObject((1, 0, 600, 784))
            )
        )
        self.assertEqual(self.findings([self.first]), [("geometry_mismatch", 1)])
        self.write_pdf([self.first])
        self.edit_pdf(lambda page, writer: page.rotate(90))
        self.assertEqual(self.findings([self.first]), [("unsupported_geometry", 1)])

    def test_page_boxes_accept_either_pair_of_diagonal_corners(self):
        self.write_pdf([self.first])

        def reverse_corners(page, writer):
            left, bottom, right, top = page.mediabox
            page.mediabox = RectangleObject((right, bottom, left, top))
            page.cropbox = RectangleObject((left, top, right, bottom))

        self.edit_pdf(reverse_corners)
        self.assertTrue(verify(self.pdf, [self.first])["ok"])

    def test_crop_box_enclosing_media_box_has_no_effect(self):
        self.write_pdf([self.first])

        def enlarge_crop_box(page, writer):
            left, bottom, right, top = page.mediabox
            page.cropbox = RectangleObject((left - 6, bottom - 6, right + 6, top + 6))

        self.edit_pdf(enlarge_crop_box)
        self.assertTrue(verify(self.pdf, [self.first])["ok"])

    def test_vector_text_and_second_image_painting_are_rejected(self):
        after = {
            "rectangle": lambda pdf, width, height: pdf.rect(
                0, 0, 8, 8, stroke=0, fill=1
            ),
            "text": lambda pdf, width, height: pdf.drawString(10, 10, "x"),
            "image": lambda pdf, width, height: pdf.drawImage(
                str(self.first), 0, 0, width, height
            ),
        }
        for scenario, draw in after.items():
            with self.subTest(scenario=scenario):
                self.write_pdf([self.first], after_image=draw)
                self.assertEqual(
                    self.findings([self.first]), [("unsupported_content", 1)]
                )

    def test_annotations_are_rejected_even_without_parsing_their_appearance(self):
        self.write_pdf(
            [self.first],
            after_image=lambda pdf, w, h: pdf.linkURL(
                "https://example.invalid/", (0, 0, 50, 50)
            ),
        )
        self.assertEqual(self.findings([self.first]), [("unsupported_annotations", 1)])

    def test_only_the_drawn_xobject_is_compared(self):
        self.write_pdf([self.first], use_ascii85=False)

        def move_correct_image_to_unused_resource(page, writer):
            xobjects = page["/Resources"]["/XObject"]
            used_name = next(iter(xobjects))
            known_image = xobjects[used_name]
            xobjects[NameObject("/Unused")] = known_image.clone(
                writer, force_duplicate=True
            ).indirect_reference
            samples = bytearray(known_image.get_data())
            samples[0] ^= 1
            known_image.set_data(bytes(samples))

        self.edit_pdf(move_correct_image_to_unused_resource)
        self.assertEqual(self.findings([self.first]), [("pixel_mismatch", 1)])

    def test_pdf_mask_is_rejected(self):
        self.write_pdf([self.first])

        def add_color_key_mask(page, writer):
            xobjects = page["/Resources"]["/XObject"]
            image = xobjects[next(iter(xobjects))]
            image[NameObject("/Mask")] = ArrayObject([NumberObject(0)] * 6)

        self.edit_pdf(add_color_key_mask)
        self.assertEqual(self.findings([self.first]), [("unsupported_image", 1)])

    def test_findings_omit_unrecognized_names_from_pdf_data(self):
        marker = "SyntheticPrivateName"

        def append_operator(page, writer):
            stream = DecodedStreamObject()
            stream.set_data(
                page.get_contents().get_data() + b"\n" + marker.encode("ascii")
            )
            page.replace_contents(stream)

        def add_image_attribute(page, writer):
            xobjects = page["/Resources"]["/XObject"]
            image = xobjects[next(iter(xobjects))]
            image[NameObject(f"/{marker}")] = NumberObject(1)

        for edit, code in (
            (append_operator, "unsupported_content"),
            (add_image_attribute, "unsupported_image"),
        ):
            with self.subTest(code=code):
                self.write_pdf([self.first])
                self.edit_pdf(edit)
                report = verify(self.pdf, [self.first])
                self.assertEqual([item["code"] for item in report["findings"]], [code])
                self.assertNotIn(marker, json.dumps(report))

    def test_transparent_original_is_rejected(self):
        transparent = self.folder / "transparent.png"
        Image.new("RGBA", (13, 17), (11, 92, 176, 128)).save(transparent)
        self.write_pdf([self.first])
        self.assertEqual(self.findings([transparent]), [("unsupported_original", 1)])

    def test_jpeg_with_png_filename_is_rejected(self):
        renamed_jpeg = self.folder / "renamed.png"
        Image.new("RGB", (13, 17), (11, 92, 176)).save(renamed_jpeg, format="JPEG")
        self.write_pdf([self.first])
        self.assertEqual(self.findings([renamed_jpeg]), [("invalid_original", 1)])

    def test_unreadable_pdf_and_original_are_reported(self):
        self.pdf.write_bytes(b"not a PDF")
        self.assertEqual(self.findings([self.first]), [("invalid_pdf", None)])
        self.write_pdf([self.first])
        self.assertEqual(
            self.findings([self.folder / "missing.png"]), [("invalid_original", 1)]
        )

    def test_truncated_png_trailer_is_rejected(self):
        self.write_pdf([self.first])
        original_bytes = self.first.read_bytes()
        for missing_bytes in (1, 12):
            with self.subTest(missing_bytes=missing_bytes):
                damaged = self.folder / "damaged.png"
                damaged.write_bytes(original_bytes[:-missing_bytes])
                self.assertEqual(self.findings([damaged]), [("invalid_original", 1)])

    def test_clipping_and_marked_content_are_rejected(self):
        for operators in (b"0 0 50 50 re W n\n", b"/Artifact BMC\nEMC\n"):
            with self.subTest(operators=operators):
                self.write_pdf([self.first])

                def prepend_operators(page, writer):
                    stream = DecodedStreamObject()
                    stream.set_data(operators + page.get_contents().get_data())
                    page.replace_contents(stream)

                self.edit_pdf(prepend_operators)
                self.assertEqual(
                    self.findings([self.first]), [("unsupported_content", 1)]
                )

    def test_default_color_space_override_is_rejected(self):
        self.write_pdf([self.first])

        def change_default_color_space(page, writer):
            page["/Resources"][NameObject("/ColorSpace")] = DictionaryObject(
                {
                    NameObject("/DefaultRGB"): NameObject("/DeviceGray"),
                }
            )

        self.edit_pdf(change_default_color_space)
        self.assertEqual(self.findings([self.first]), [("unsupported_image", 1)])

    def test_flate_png_predictor_matches_original(self):
        with Image.open(self.first) as original:
            width, _ = original.size
            samples = original.tobytes()
        stride = width * 3
        # Predictor 15 permits per-row filters. This fixture uses Sub on each row.
        lines = bytearray()
        for offset in range(0, len(samples), stride):
            row = samples[offset : offset + stride]
            lines += b"\x01" + row[:3]
            lines += bytes((sample - left) % 256 for sample, left in zip(row[3:], row))

        for fixture, columns, scanlines, indirect, expected in (
            ("valid", width, lines, False, None),
            ("indirect parameters", width, lines, True, None),
            ("wrong columns", width - 1, lines, False, ("unsupported_image", 1)),
            ("short final row", width, lines[:-1], False, ("invalid_page", 1)),
        ):
            with self.subTest(fixture=fixture):
                self.write_pdf([self.first], use_ascii85=False)

                def set_predictor(
                    page,
                    writer,
                    columns=columns,
                    scanlines=scanlines,
                    indirect=indirect,
                ):
                    xobjects = page["/Resources"]["/XObject"]
                    image = xobjects[next(iter(xobjects))]
                    image.set_data(bytes(scanlines))
                    params = DictionaryObject()
                    for field, value in (
                        ("/Predictor", 15),
                        ("/Columns", columns),
                        ("/Colors", 3),
                        ("/BitsPerComponent", 8),
                    ):
                        number = NumberObject(value)
                        params[NameObject(field)] = (
                            writer._add_object(number) if indirect else number
                        )
                    image[NameObject("/DecodeParms")] = params

                self.edit_pdf(set_predictor)
                if expected is None:
                    self.assertTrue(verify(self.pdf, [self.first])["ok"])
                else:
                    self.assertEqual(self.findings([self.first]), [expected])
