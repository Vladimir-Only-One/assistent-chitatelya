"""Create two original fictional EPUBs for stage 06 acceptance."""
from pathlib import Path
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

SAMPLES = {
    "ru": [
        ("Берег", "На берегу стоял маяк. Хранитель зажёг фонарь перед бурей. Капитан увидел свет с моря."),
        ("Возвращение", "После шторма корабль вернулся к берегу. Команда поблагодарила хранителя маяка."),
    ],
    "en": [
        ("The shore", "A lighthouse stood on the shore. Its keeper lit the lantern before the storm."),
        ("Return", "The ship returned after the storm. The captain thanked the lighthouse keeper."),
    ],
}


def create(directory):
    directory.mkdir(parents=True, exist_ok=True)
    for language, sections in SAMPLES.items():
        target = directory / f"work-lighthouse-{language}.epub"
        if target.exists():
            continue
        with ZipFile(target, "x") as archive:
            archive.writestr("mimetype", "application/epub+zip", compress_type=ZIP_STORED)
            archive.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="Book/package.opf"/></rootfiles></container>', compress_type=ZIP_DEFLATED)
            manifest = "".join(f'<item id="s{i}" href="s{i}.xhtml" media-type="application/xhtml+xml"/>' for i in range(len(sections)))
            spine = "".join(f'<itemref idref="s{i}"/>' for i in range(len(sections)))
            archive.writestr("Book/package.opf", f'<package xmlns="http://www.idpf.org/2007/opf" version="3.0"><manifest>{manifest}</manifest><spine>{spine}</spine></package>', compress_type=ZIP_DEFLATED)
            for i, (heading, content) in enumerate(sections):
                archive.writestr(f"Book/s{i}.xhtml", f"<html><body><h1>{escape(heading)}</h1><p>{escape(content)}</p></body></html>", compress_type=ZIP_DEFLATED)
    print(directory)


if __name__ == "__main__":
    create(Path(__file__).resolve().parents[1] / ".local" / "work-samples")
