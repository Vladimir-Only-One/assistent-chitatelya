"""Create original, fictional books for manual library acceptance."""

import io
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject


def epub_sample():
    files = {
        "META-INF/container.xml": '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0"><rootfiles><rootfile full-path="Book/package.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
        "Book/package.opf": '''<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">
          <metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">fictional-sample</dc:identifier>
          <dc:title>Маяк на облаке</dc:title><dc:creator>Тестовый автор</dc:creator><dc:language>ru</dc:language>
          <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta></metadata>
          <manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
          <item id="one" href="one.xhtml" media-type="application/xhtml+xml"/>
          <item id="two" href="two.xhtml" media-type="application/xhtml+xml"/></manifest>
          <spine><itemref idref="one"/><itemref idref="two"/></spine></package>''',
        "Book/nav.xhtml": '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><body><nav epub:type="toc"><ol><li><a href="one.xhtml">Прибытие</a></li><li><a href="two.xhtml">Свет</a></li></ol></nav></body></html>',
        "Book/one.xhtml": '<html xmlns="http://www.w3.org/1999/xhtml"><body><h1>Прибытие</h1><p>На облаке стоял маленький маяк.</p></body></html>',
        "Book/two.xhtml": '<html xmlns="http://www.w3.org/1999/xhtml"><body><h1>Свет</h1><p>Его фонарь зажёгся на рассвете.</p></body></html>',
    }
    output = io.BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip", compress_type=ZIP_STORED)
        for name, content in files.items():
            archive.writestr(name, content, compress_type=ZIP_DEFLATED)
    return output.getvalue()


def pdf_sample(with_text):
    writer = PdfWriter()
    for text in ("A lighthouse on a cloud.", "The lantern shines at dawn."):
        page = writer.add_blank_page(width=300, height=300)
        if with_text:
            font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                     NameObject("/BaseFont"): NameObject("/Helvetica")})
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 20 250 Td ({text}) Tj ET".encode())
            page[NameObject("/Contents")] = writer._add_object(stream)
        else:
            glyphs = {
                "T": ["11111", "00100", "00100", "00100", "00100", "00100", "00100"],
                "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
                "S": ["11111", "10000", "10000", "11111", "00001", "00001", "11111"],
            }
            rows = ["0".join(glyphs[letter][row] for letter in "TEST") for row in range(7)]
            image = DecodedStreamObject()
            image.set_data(bytes(0 if pixel == "1" else 255 for row in rows for pixel in row))
            image.update({NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Image"),
                          NameObject("/Width"): NumberObject(len(rows[0])),
                          NameObject("/Height"): NumberObject(len(rows)),
                          NameObject("/ColorSpace"): NameObject("/DeviceGray"),
                          NameObject("/BitsPerComponent"): NumberObject(8)})
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/XObject"): DictionaryObject({NameObject("/Im0"): writer._add_object(image)})})
            stream = DecodedStreamObject()
            stream.set_data(b"q 240 0 0 80 20 160 cm /Im0 Do Q")
            page[NameObject("/Contents")] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def main():
    directory = Path(__file__).resolve().parents[1] / ".local" / "library-samples"
    directory.mkdir(parents=True, exist_ok=True)
    samples = {
        "lighthouse.txt": "На облаке стоял маленький маяк.\nЕго фонарь зажёгся на рассвете.".encode("utf-8-sig"),
        "lighthouse.epub": epub_sample(),
        "lighthouse.pdf": pdf_sample(True),
        "scan.pdf": pdf_sample(False),
    }
    for name, content in samples.items():
        try:
            with (directory / name).open("xb") as file:
                file.write(content)
        except FileExistsError:
            print(f"Already exists: {name}")
    print(f"Samples: {directory}")


if __name__ == "__main__":
    main()
