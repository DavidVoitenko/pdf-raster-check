"""Create two synthetic PNG fixtures and good and reordered PDFs."""

from argparse import ArgumentParser
from pathlib import Path

from PIL import Image, ImageDraw
from reportlab.pdfgen.canvas import Canvas


def generate(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    originals = []
    for number, color in enumerate(((45, 80, 140), (25, 115, 82)), 1):
        name = directory / f"page-{number:02d}.png"
        image = Image.new("RGB", (96, 128), (250, 250, 250))
        draw = ImageDraw.Draw(image)
        draw.rectangle((8, 8, 87, 30), fill=color)
        for index in range(number):
            draw.rectangle((12, 45 + index * 24, 83, 55 + index * 24), fill=color)
        image.save(name)
        originals.append(name)

    for name, pages in (
        ("book.pdf", originals),
        ("reordered.pdf", list(reversed(originals))),
    ):
        writer = Canvas(str(directory / name), pagesize=(96, 128), pageCompression=1)
        for page in pages:
            writer.drawImage(str(page), 0, 0, 96, 128)
            writer.showPage()
        writer.save()
    (directory / "pages.txt").write_text("page-01.png\npage-02.png\n", encoding="utf-8")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    generate(parser.parse_args().directory)
