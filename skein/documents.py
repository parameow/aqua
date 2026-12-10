"""Read the text out of documents people attach: Word, Excel, PowerPoint, OpenDocument
and PDF. Standard library only, so it works everywhere Skein does.

Office and OpenDocument files are zip archives of XML, which read cleanly. PDFs are
harder: this reads the text of ordinary PDFs (made by Word, browsers, printers to PDF),
including fonts that map their glyphs back to letters. Scanned pages are pictures with
no text in them; Claude can still read those when the PDF is sent to it as is.
"""

from __future__ import annotations

import io
import re
import zipfile
import zlib
from xml.etree import ElementTree as ET

MAX_BYTES = 20_000_000
MAX_CHARS = 150_000
MAX_ROWS = 2000  # per spreadsheet sheet
KINDS = {
    ".docx": "Word document", ".xlsx": "spreadsheet", ".xlsm": "spreadsheet", ".pptx": "presentation",
    ".odt": "document", ".ods": "spreadsheet", ".odp": "presentation", ".pdf": "PDF",
}


class DocumentError(ValueError):
    pass


def extension(name: str) -> str:
    m = re.search(r"\.[A-Za-z0-9]+$", name or "")
    return m.group(0).lower() if m else ""


def supported(name: str) -> bool:
    return extension(name) in KINDS


def extract(name: str, data: bytes) -> str:
    """The document's text, trimmed to MAX_CHARS. Raises DocumentError if it can't be read."""
    ext = extension(name)
    if ext not in KINDS:
        raise DocumentError(f"{name} isn't a document Skein can read (Word, Excel, PowerPoint, OpenDocument or PDF)")
    if len(data) > MAX_BYTES:
        raise DocumentError(f"{name} is too big (the limit is {MAX_BYTES // 1_000_000} MB)")
    try:
        if ext == ".pdf":
            text = _pdf(data)
        else:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if ext == ".docx":
                    text = _docx(z)
                elif ext in (".xlsx", ".xlsm"):
                    text = _xlsx(z)
                elif ext == ".pptx":
                    text = _pptx(z)
                else:
                    text = _odf(z)
    except DocumentError:
        raise
    except (zipfile.BadZipFile, ET.ParseError, KeyError, zlib.error, ValueError, IndexError) as e:
        raise DocumentError(f"Couldn't read {name}: it looks damaged or isn't really a {KINDS[ext]} ({e})") from e
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        hint = " It may be scanned pages (pictures of text)." if ext == ".pdf" else ""
        raise DocumentError(f"{name} has no text Skein can read.{hint}")
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + f"\n\n[... the rest of {name} was cut off: it's longer than {MAX_CHARS:,} characters]"
    return text


# -- Office (Office Open XML) ------------------------------------------------------------

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _xml(z: zipfile.ZipFile, path: str) -> ET.Element:
    info = z.getinfo(path)
    if info.file_size > 50_000_000:
        raise DocumentError("A part of this file is far too big to read")
    return ET.fromstring(z.read(info))


def _paragraphs(root: ET.Element, para: str, text: str, tab: str = "tab", br: str = "br") -> list[str]:
    out = []
    for p in root.iter():
        if _local(p.tag) != para:
            continue
        parts = []
        for el in p.iter():
            name = _local(el.tag)
            if name == text and el.text:
                parts.append(el.text)
            elif name == tab:
                parts.append("\t")
            elif name == br:
                parts.append("\n")
        out.append("".join(parts))
    return out


def _docx(z: zipfile.ZipFile) -> str:
    root = _xml(z, "word/document.xml")
    body = next((el for el in root.iter() if _local(el.tag) == "body"), root)
    lines: list[str] = []

    def para(p: ET.Element) -> str:
        return "".join(_paragraphs(p, "p", "t")[:1]) if _local(p.tag) == "p" else ""

    def block(el: ET.Element) -> None:
        name = _local(el.tag)
        if name == "p":
            lines.append(para(el))
        elif name == "tbl":
            for row in (r for r in el if _local(r.tag) == "tr"):
                cells = [" ".join(para(p) for p in c if _local(p.tag) == "p").strip()
                         for c in row if _local(c.tag) == "tc"]
                lines.append(" | ".join(cells))
            lines.append("")
        elif name in ("sdt", "sdtContent", "customXml"):
            for child in el:
                block(child)

    for el in body:
        block(el)
    return "\n".join(lines)


def _col_index(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]*", ref).group(0):
        n = n * 26 + ord(ch) - 64
    return max(n - 1, 0)


def _xlsx(z: zipfile.ZipFile) -> str:
    names = z.namelist()
    shared: list[str] = []
    if "xl/sharedStrings.xml" in names:
        for si in _xml(z, "xl/sharedStrings.xml"):
            shared.append("".join(t.text or "" for t in si.iter() if _local(t.tag) == "t"))
    book = _xml(z, "xl/workbook.xml")
    rels = {}
    if "xl/_rels/workbook.xml.rels" in names:
        for r in _xml(z, "xl/_rels/workbook.xml.rels"):
            rels[r.get("Id")] = r.get("Target", "")
    out = []
    for sheet in (s for s in book.iter() if _local(s.tag) == "sheet"):
        rid = next((v for k, v in sheet.attrib.items() if _local(k) == "id"), "")
        target = rels.get(rid, "")
        path = target.lstrip("/") if target.startswith("/") else f"xl/{target}"
        if path not in names:
            continue
        out.append(f"## Sheet: {sheet.get('name', '')}")
        rows = 0
        for row in (r for r in _xml(z, path).iter() if _local(r.tag) == "row"):
            cells: dict[int, str] = {}
            for c in row:
                if _local(c.tag) != "c":
                    continue
                kind, value = c.get("t"), None
                for child in c:
                    if _local(child.tag) == "v":
                        value = child.text or ""
                    elif _local(child.tag) == "is":
                        value = "".join(t.text or "" for t in child.iter() if _local(t.tag) == "t")
                if value is None:
                    continue
                if kind == "s":
                    value = shared[int(value)] if value.isdigit() and int(value) < len(shared) else value
                elif kind == "b":
                    value = "TRUE" if value == "1" else "FALSE"
                cells[_col_index(c.get("r", "A"))] = value.replace("\t", " ").replace("\n", " ")
            if cells:
                out.append("\t".join(cells.get(i, "") for i in range(max(cells) + 1)))
                rows += 1
                if rows >= MAX_ROWS:
                    out.append(f"[... more rows not shown: only the first {MAX_ROWS} are included]")
                    break
        out.append("")
    return "\n".join(out)


def _pptx(z: zipfile.ZipFile) -> str:
    slides = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                    key=lambda n: int(re.search(r"\d+", n.rsplit("/", 1)[1]).group(0)))
    out = []
    for i, path in enumerate(slides, 1):
        lines = [p for p in _paragraphs(_xml(z, path), "p", "t") if p.strip()]
        out.append(f"## Slide {i}")
        out.extend(lines)
        notes = _notes_for(z, path)
        if notes:
            said = [p for p in _paragraphs(_xml(z, notes), "p", "t") if p.strip() and not p.strip().isdigit()]
            if said:
                out.append("Notes: " + " ".join(said))
        out.append("")
    return "\n".join(out)


def _notes_for(z: zipfile.ZipFile, slide: str) -> str:
    """The speaker notes page a slide links to (its own number, if it has no links file)."""
    folder, name = slide.rsplit("/", 1)
    rels = f"{folder}/_rels/{name}.rels"
    names = set(z.namelist())
    if rels in names:
        for r in _xml(z, rels):
            target = r.get("Target", "")
            if "notesSlide" in target:
                path = target.lstrip("/") if target.startswith("/") else \
                    "ppt/" + target.replace("../", "") if target.startswith("../") else f"{folder}/{target}"
                return path if path in names else ""
        return ""
    guess = f"ppt/notesSlides/{name.replace('slide', 'notesSlide')}"
    return guess if guess in names else ""


TABLE_NS = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"


def _odf(z: zipfile.ZipFile) -> str:
    root = _xml(z, "content.xml")
    out: list[str] = []

    def cell_text(c: ET.Element) -> str:
        return " ".join("".join(p.itertext()) for p in c if _local(p.tag) in ("p", "h"))

    def walk(el: ET.Element) -> None:
        for child in el:
            name = _local(child.tag)
            if name == "table":
                out.append(f"## {child.get(TABLE_NS + 'name', 'Table')}")
                rows = 0
                for row in (r for r in child.iter() if _local(r.tag) == "table-row"):
                    cells: list[str] = []
                    for c in row:
                        if _local(c.tag) not in ("table-cell", "covered-table-cell"):
                            continue
                        text = cell_text(c)
                        repeat = c.get(TABLE_NS + "number-columns-repeated", "1")
                        cells.extend([text] * (min(int(repeat), 50) if repeat.isdigit() and text else 1))
                    while cells and not cells[-1]:
                        cells.pop()
                    if cells:
                        out.append("\t".join(cells))
                        rows += 1
                        if rows >= MAX_ROWS:
                            break
                out.append("")
            elif name in ("p", "h"):
                out.append("".join(child.itertext()))
            else:
                walk(child)

    walk(root)
    return "\n".join(out)


# -- PDF ---------------------------------------------------------------------------------

_OBJ = re.compile(rb"(\d+)\s+(\d+)\s+obj\b(.*?)\bendobj", re.S)
_STREAM = re.compile(rb"stream\r?\n(.*?)\r?\n?endstream", re.S)


def _pdf(data: bytes) -> str:
    if not data.startswith(b"%PDF"):
        raise DocumentError("This isn't a PDF")
    if b"/Encrypt" in data[-4096:] or re.search(rb"/Encrypt\s+\d+\s+\d+\s+R", data):
        raise DocumentError("This PDF is password-protected or encrypted, so its text can't be read")
    objects: dict[int, bytes] = {}
    for m in _OBJ.finditer(data):
        objects[int(m.group(1))] = m.group(3)
    # Object streams (PDF 1.5+) pack many objects into one compressed stream.
    for body in list(objects.values()):
        if b"/ObjStm" in body:
            raw = _stream(body)
            if raw is None:
                continue
            first = int(re.search(rb"/First\s+(\d+)", body).group(1))
            nums = [int(x) for x in raw[:first].split()]
            pairs = list(zip(nums[0::2], nums[1::2]))
            for i, (num, off) in enumerate(pairs):
                end = pairs[i + 1][1] if i + 1 < len(pairs) else len(raw) - first
                objects.setdefault(num, raw[first + off:first + end])

    def resolve(ref: bytes) -> bytes:
        m = re.match(rb"\s*(\d+)\s+\d+\s+R", ref)
        return objects.get(int(m.group(1)), b"") if m else ref

    # Pages in order, following the page tree from the catalogue.
    pages: list[bytes] = []
    root_ref = re.search(rb"/Root\s+(\d+\s+\d+\s+R)", data)
    catalogue = resolve(root_ref.group(1)) if root_ref else b""
    if not catalogue:
        catalogue = next((b for b in objects.values() if re.search(rb"/Type\s*/Catalog\b", b)), b"")
    tree = re.search(rb"/Pages\s+(\d+\s+\d+\s+R)", catalogue)
    seen: set[int] = set()

    def walk(ref: bytes) -> None:
        m = re.match(rb"\s*(\d+)", ref)
        if not m or int(m.group(1)) in seen or len(pages) > 5000:
            return
        seen.add(int(m.group(1)))
        node = resolve(ref)
        kids = re.search(rb"/Kids\s*\[(.*?)\]", node, re.S)
        if kids and re.search(rb"/Type\s*/Pages\b", node):
            for k in re.findall(rb"\d+\s+\d+\s+R", kids.group(1)):
                walk(k)
        else:
            pages.append(node)

    if tree:
        walk(tree.group(1))
    if not pages:
        pages = [b for b in objects.values() if re.search(rb"/Type\s*/Page\b", b)]

    out = []
    for n, page in enumerate(pages, 1):
        fonts = _page_fonts(page, resolve)
        contents = re.search(rb"/Contents\s*(\[.*?\]|\d+\s+\d+\s+R)", page, re.S)
        raw = b""
        if contents:
            for ref in re.findall(rb"\d+\s+\d+\s+R", contents.group(1)):
                raw += (_stream(resolve(ref)) or b"") + b"\n"
        text = _content_text(raw, fonts)
        if text.strip():
            out.append(f"## Page {n}\n{text.strip()}")
    return "\n\n".join(out)


def _stream(body: bytes) -> bytes | None:
    m = _STREAM.search(body)
    if not m:
        return None
    raw = m.group(1)
    if b"/FlateDecode" in body[: m.start()] or b"/Fl " in body[: m.start()]:
        try:
            return zlib.decompress(raw)
        except zlib.error:
            try:
                return zlib.decompressobj().decompress(raw)
            except zlib.error:
                return None
    if re.search(rb"/Filter", body[: m.start()]):
        return None  # pictures (DCT, JBIG2...) and rare text filters
    return raw


def _page_fonts(page: bytes, resolve) -> dict[bytes, dict[int, str]]:
    """Font name -> its glyph-to-text map (from /ToUnicode), for fonts that have one."""
    res = re.search(rb"/Resources\s*(<<.*>>|\d+\s+\d+\s+R)", page, re.S)
    resources = resolve(res.group(1)) if res else b""
    font_dict = re.search(rb"/Font\s*(<<.*?>>|\d+\s+\d+\s+R)", resources, re.S)
    if not font_dict:
        return {}
    entries = resolve(font_dict.group(1))
    fonts = {}
    for name, ref in re.findall(rb"/([\w.+-]+)\s+(\d+\s+\d+\s+R)", entries):
        font = resolve(ref)
        tu = re.search(rb"/ToUnicode\s+(\d+\s+\d+\s+R)", font)
        if tu:
            cmap = _stream(resolve(tu.group(1)))
            if cmap:
                fonts[name] = _cmap(cmap)
    return fonts


def _hex_text(h: bytes) -> str:
    h = re.sub(rb"\s", b"", h)
    try:
        b = bytes.fromhex(h.decode("ascii"))
    except ValueError:
        return ""
    return b.decode("utf-16-be", "replace") if len(b) % 2 == 0 else b.decode("latin-1")


def _cmap(data: bytes) -> dict[int, str]:
    out: dict[int, str] = {}
    for block in re.findall(rb"beginbfchar(.*?)endbfchar", data, re.S):
        for src, dst in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]*)>", block):
            out[int(src, 16)] = _hex_text(dst)
    for block in re.findall(rb"beginbfrange(.*?)endbfrange", data, re.S):
        for lo, hi, dst in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]*>|\[.*?\])", block, re.S):
            lo_i, hi_i = int(lo, 16), int(hi, 16)
            if hi_i - lo_i > 65535:
                continue
            if dst.startswith(b"["):
                for i, d in enumerate(re.findall(rb"<([0-9A-Fa-f]*)>", dst)):
                    out[lo_i + i] = _hex_text(d)
            else:
                base = _hex_text(dst[1:-1])
                if not base:
                    continue
                for i in range(hi_i - lo_i + 1):
                    out[lo_i + i] = base[:-1] + chr(ord(base[-1]) + i)
    return out


_TOKENS = re.compile(rb"\((?:\\.|[^\\)])*\)|<[0-9A-Fa-f\s]*>|\[|\]|/[^\s/\[\]()<>]+|[-+]?\d*\.\d+|[-+]?\d+|[A-Za-z'\"*]+", re.S)
_ESC = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f", b"(": b"(", b")": b")", b"\\": b"\\"}


def _literal(tok: bytes) -> bytes:
    s, out, i = tok[1:-1], bytearray(), 0
    while i < len(s):
        c = s[i:i + 1]
        if c == b"\\" and i + 1 < len(s):
            n = s[i + 1:i + 2]
            if n in _ESC:
                out += _ESC[n]
                i += 2
                continue
            m = re.match(rb"[0-7]{1,3}", s[i + 1:i + 4])
            if m:
                out.append(int(m.group(0), 8) & 0xFF)
                i += 1 + len(m.group(0))
                continue
            i += 2 if n in (b"\n", b"\r") else 1
            continue
        out += c
        i += 1
    return bytes(out)


def _decode(raw: bytes, cmap: dict[int, str] | None) -> str:
    if cmap:
        two = len(raw) % 2 == 0 and any(k > 255 for k in cmap)
        codes = [int.from_bytes(raw[i:i + 2], "big") for i in range(0, len(raw), 2)] if two else list(raw)
        return "".join(cmap.get(c, "") for c in codes)
    return raw.decode("cp1252", "replace")


_NARROW, _WIDE = set("il.,;:'|!tfjrI()[] "), set("mwMW@%")


def _width(text: str) -> float:
    """A rough width in ems (PDF fonts' real widths aren't read)."""
    return sum(0.28 if c in _NARROW else 0.8 if c in _WIDE else 0.65 if c.isupper() else
               0.55 if c.isdigit() else 0.5 for c in text)


def _content_text(content: bytes, fonts: dict[bytes, dict[int, str]]) -> str:
    """The text a page's drawing commands show, in the order drawn, with line breaks where
    the text moves up or down and spaces where it jumps along a line."""
    out: list[str] = []
    line: list[str] = []
    stack: list[bytes] = []
    font: dict[int, str] | None = None
    size = 12.0
    x = y = 0.0                       # where the next text goes
    lx = ly = 0.0                     # the start of the current line (what Td moves from)
    last_y: float | None = None       # the line the last text was on
    last_end: float | None = None     # roughly where it ended (glyph widths aren't read)
    in_array, array_parts = False, []

    def end_line() -> None:
        nonlocal last_y, last_end
        if line:
            out.append("".join(line))
            line.clear()
        last_y = last_end = None

    def show(parts: list) -> None:
        nonlocal x, last_y, last_end
        text = "".join(" " if p is None else _decode(p, font) for p in parts)
        if not text:
            return
        if last_y is not None and abs(y - last_y) > max(1.0, size * 0.3):
            end_line()
        elif last_end is not None and x > last_end + size * 0.2 and line and not line[-1].endswith(" ") \
                and not text.startswith(" "):
            line.append(" ")
        line.append(text)
        x += _width(text) * size
        last_y, last_end = y, x

    def num(tok: bytes) -> float:
        try:
            return float(tok)
        except ValueError:
            return 0.0

    def hexbytes(tok: bytes) -> bytes:
        h = re.sub(rb"\s", b"", tok[1:-1])
        return bytes.fromhex((h + (b"0" if len(h) % 2 else b"")).decode("ascii"))

    for m in _TOKENS.finditer(content):
        tok = m.group(0)
        if tok == b"[":
            in_array, array_parts = True, []
            continue
        if tok == b"]":
            in_array = False
            continue
        if in_array:
            if tok.startswith(b"("):
                array_parts.append(_literal(tok))
            elif tok.startswith(b"<"):
                array_parts.append(hexbytes(tok))
            elif num(tok) < -250:  # a wide gap inside a line is a space
                array_parts.append(None)
            continue
        if tok[:1] in (b"(", b"<", b"/") or re.fullmatch(rb"[-+]?\d*\.?\d+", tok):
            stack.append(tok)
            continue
        op = tok
        if op == b"BT":
            x = y = lx = ly = 0.0
        elif op == b"Tf" and len(stack) >= 2:
            font = fonts.get(stack[-2].lstrip(b"/"))
            size = abs(num(stack[-1])) or size
        elif op in (b"Td", b"TD") and len(stack) >= 2:
            lx, ly = lx + num(stack[-2]), ly + num(stack[-1])
            x, y = lx, ly
        elif op == b"Tm" and len(stack) >= 6:
            x, y = lx, ly = num(stack[-2]), num(stack[-1])
        elif op == b"T*":
            end_line()
        elif op in (b"Tj", b"'", b'"') and stack:
            if op != b"Tj":
                end_line()
            arg = stack[-1]
            if arg.startswith(b"("):
                show([_literal(arg)])
            elif arg.startswith(b"<"):
                show([hexbytes(arg)])
        elif op == b"TJ":
            show(array_parts)
            array_parts = []
        stack.clear()
    end_line()
    return "\n".join(re.sub(r" {2,}", " ", s).rstrip() for s in out)
