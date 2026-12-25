import io
import posixpath
import re
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile, ZipFile

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from pypdf import PdfReader

from .errors import Problem

MAX_EXPANDED = 80 * 1024 * 1024
MAX_ENTRY = 16 * 1024 * 1024
MAX_ENTRIES = 4000
MAX_TEXT = 10_000_000
MAX_PAGES = 2000


def local_name(tag):
    return tag.rsplit("}", 1)[-1]


def archive_path(base, reference):
    parsed = urlsplit(reference)
    path = unquote(parsed.path)
    if parsed.scheme or parsed.netloc or path.startswith("/") or "\\" in path or "\x00" in path:
        raise Problem("book_archive")
    resolved = posixpath.normpath(posixpath.join(base, path))
    if resolved in (".", "..") or resolved.startswith("../") or ":" in resolved:
        raise Problem("book_archive")
    return resolved


class ReadingText(HTMLParser):
    blocks = {"p", "div", "section", "article", "li", "br", "h1", "h2", "h3", "h4", "blockquote", "tr"}
    hidden = {"script", "style", "head", "svg", "iframe", "object"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.heading = []
        self.in_heading = False
        self.hidden_depth = 0
        self.anchors = {}

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden:
            self.hidden_depth += 1
        if not self.hidden_depth:
            attributes = dict(attrs)
            anchor = attributes.get("id") or attributes.get("xml:id")
            if anchor:
                self.anchors.setdefault(anchor, len(self.parts))
            if tag in self.blocks:
                self.parts.append("\n")
            if tag in {"h1", "h2", "h3"} and not self.heading:
                self.in_heading = True

    def handle_endtag(self, tag):
        if tag in self.hidden and self.hidden_depth:
            self.hidden_depth -= 1
            return
        if not self.hidden_depth:
            if tag in self.blocks:
                self.parts.append("\n")
            if tag in {"h1", "h2", "h3"}:
                self.in_heading = False

    def handle_data(self, data):
        if not self.hidden_depth:
            self.parts.append(data)
            if self.in_heading:
                self.heading.append(data)

    def result(self, parts=None):
        lines = [" ".join(line.split()) for line in "".join(self.parts if parts is None else parts).splitlines()]
        return "\n".join(line for line in lines if line), " ".join(self.heading).strip()[:300] or None


def extract_epub(data):
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_ENTRIES or sum(entry.file_size for entry in entries) > MAX_EXPANDED:
                raise Problem("book_archive")
            names = set()
            for entry in entries:
                name = entry.filename.rstrip("/")
                if not name or archive_path("", name) != name or name in names:
                    raise Problem("book_archive")
                names.add(name)
                if entry.flag_bits & 1:
                    raise Problem("book_protected")
                if entry.file_size > MAX_ENTRY or entry.file_size > max(1, entry.compress_size) * 200:
                    raise Problem("book_archive")
            if "META-INF/encryption.xml" in names or "META-INF/rights.xml" in names:
                raise Problem("book_protected")
            if archive.read("mimetype").strip() != b"application/epub+zip":
                raise Problem("book_damaged")
            container = ElementTree.fromstring(archive.read("META-INF/container.xml"))
            root = next(node for node in container.iter() if local_name(node.tag) == "rootfile")
            package_path = archive_path("", root.attrib["full-path"])
            package = ElementTree.fromstring(archive.read(package_path))
            base = posixpath.dirname(package_path)
            manifest = {}
            nav_paths = []
            metadata = {}
            for node in package.iter():
                tag = local_name(node.tag)
                if tag in {"title", "creator", "language", "date"} and node.text:
                    metadata.setdefault(tag, node.text.strip()[:300])
                if tag == "item":
                    path = archive_path(base, node.attrib["href"])
                    manifest[node.attrib["id"]] = path
                    if "nav" in node.attrib.get("properties", "").split():
                        nav_paths.append(path)
            titles = {}

            def add_title(base_path, href, label):
                target = archive_path(posixpath.dirname(base_path), href) if urlsplit(href).path else base_path
                fragment = unquote(urlsplit(href).fragment)
                titles.setdefault(target, {}).setdefault(fragment, label[:300])

            for node in package.iter():
                if local_name(node.tag) != "item" or node.attrib.get("media-type") != "application/x-dtbncx+xml":
                    continue
                ncx_path = manifest[node.attrib["id"]]
                ncx = ElementTree.fromstring(archive.read(ncx_path))
                for point in ncx.iter():
                    if local_name(point.tag) != "navPoint":
                        continue
                    label = next((child for child in point if local_name(child.tag) == "navLabel"), None)
                    target = next((child for child in point if local_name(child.tag) == "content"), None)
                    if label is not None and target is not None and target.attrib.get("src"):
                        add_title(ncx_path, target.attrib["src"], "".join(label.itertext()).strip())
            for path in nav_paths:
                nav = ElementTree.fromstring(archive.read(path))
                for node in nav.iter():
                    if local_name(node.tag) == "a" and node.attrib.get("href"):
                        href = node.attrib["href"]
                        if urlsplit(href).scheme or urlsplit(href).netloc:
                            continue
                        add_title(path, href, "".join(node.itertext()).strip())
            sections = []
            total = 0
            for node in package.iter():
                if local_name(node.tag) != "itemref" or node.attrib.get("linear") == "no":
                    continue
                path = manifest[node.attrib["idref"]]
                parser = ReadingText()
                parser.feed(archive.read(path).decode("utf-8-sig"))
                labels = titles.get(path, {})
                boundaries = sorted((parser.anchors[anchor], label) for anchor, label in labels.items()
                                    if anchor and anchor in parser.anchors)
                starts = [(0, labels.get(""))]
                for position, label in boundaries:
                    if position == starts[-1][0]:
                        starts[-1] = (position, label)
                    else:
                        starts.append((position, label))
                for index, (position, label) in enumerate(starts):
                    end = starts[index + 1][0] if index + 1 < len(starts) else len(parser.parts)
                    content, heading = parser.result(parser.parts[position:end])
                    total += len(content)
                    if total > MAX_TEXT:
                        raise Problem("book_damaged")
                    if content:
                        sections.append(dict(heading=label or heading, page_number=None, content=content))
            if not sections:
                raise Problem("book_no_text")
            return sections, metadata
    except Problem:
        raise
    except (BadZipFile, KeyError, ValueError, UnicodeError, StopIteration, OSError, DefusedXmlException, ElementTree.ParseError):
        raise Problem("book_damaged") from None


def extract_pdf(data):
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise Problem("book_protected")
        if len(reader.pages) > MAX_PAGES:
            raise Problem("book_damaged")
        sections = []
        total = 0
        for page_number, page in enumerate(reader.pages, 1):
            content = (page.extract_text() or "").replace("\x00", "").strip()
            total += len(content)
            if total > MAX_TEXT:
                raise Problem("book_damaged")
            sections.append(dict(heading=None, page_number=page_number, content=content))
        if not any(section["content"] for section in sections):
            raise Problem("book_no_text")
        info = reader.metadata or {}
        metadata = {key: str(value)[:300] for key, value in
                    (("title", info.get("/Title")), ("creator", info.get("/Author"))) if value}
        return sections, metadata
    except Problem:
        raise
    except Exception:
        raise Problem("book_damaged") from None


def extract_book(format, data):
    if format == "epub":
        return extract_epub(data)
    if format == "pdf":
        return extract_pdf(data)
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Problem("book_encoding") from None
    if "\x00" in content or len(content) > MAX_TEXT:
        raise Problem("book_damaged")
    if not content.strip():
        raise Problem("book_no_text")
    return [dict(heading=None, page_number=None, content=content)], {}
