from __future__ import annotations

import base64
import io
import zipfile
import zlib

import pytest

from skein import documents

from .test_web import web  # noqa: F401 - the running app fixture

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def zipped(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def docx() -> bytes:
    return zipped({"word/document.xml": f"""<w:document {W}><w:body>
      <w:p><w:r><w:t>Lease agreement</w:t></w:r></w:p>
      <w:p><w:r><w:t xml:space="preserve">The rent is </w:t></w:r><w:r><w:t>£1,250</w:t></w:r><w:r><w:tab/><w:t>a month.</w:t></w:r></w:p>
      <w:tbl><w:tr><w:tc><w:p><w:r><w:t>Item</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Cost</w:t></w:r></w:p></w:tc></w:tr>
             <w:tr><w:tc><w:p><w:r><w:t>Bills</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>180</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
      <w:p><w:r><w:t>After the table.</w:t></w:r></w:p></w:body></w:document>"""})


def xlsx() -> bytes:
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    r = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    return zipped({
        "xl/workbook.xml": f'<workbook {ns} {r}><sheets><sheet name="Budget" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                      '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/sharedStrings.xml": f"<sst {ns}><si><t>Month</t></si><si><t>Spent</t></si><si><r><t>Janu</t></r><r><t>ary</t></r></si></sst>",
        "xl/worksheets/sheet1.xml": f"""<worksheet {ns}><sheetData>
          <row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>
          <row r="2"><c r="A2" t="s"><v>2</v></c><c r="C2"><v>980.5</v></c><c r="D2" t="b"><v>1</v></c></row>
          <row r="3"><c r="B3" t="inlineStr"><is><t>typed in</t></is></c></row></sheetData></worksheet>""",
    })


def pptx() -> bytes:
    a = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    slide = lambda *lines: f"<p:sld {a} xmlns:p=\"p\"><a:txBody>" + "".join(
        f"<a:p><a:r><a:t>{t}</a:t></a:r></a:p>" for t in lines) + "</a:txBody></p:sld>"
    return zipped({"ppt/slides/slide10.xml": slide("Thanks"), "ppt/slides/slide2.xml": slide("Plan", "Ship it"),
                   "ppt/notesSlides/notesSlide2.xml": slide("Say this slowly", "2")})


def odt() -> bytes:
    t = 'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"'
    tb = 'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"'
    return zipped({"content.xml": f"""<office:document-content xmlns:office="o" {t} {tb}><office:body><office:text>
      <text:h>Notes</text:h><text:p>Hello <text:span>there</text:span></text:p>
      <table:table table:name="Costs"><table:table-row><table:table-cell><text:p>Rent</text:p></table:table-cell>
        <table:table-cell table:number-columns-repeated="2"><text:p>1250</text:p></table:table-cell>
        <table:table-cell table:number-columns-repeated="1000"/></table:table-row></table:table>
      <text:p>The end</text:p></office:text></office:body></office:document-content>"""})


def pdf() -> bytes:
    """A two-page PDF: page 1 in a plain font, page 2 in a font whose glyphs map back to
    letters only through its /ToUnicode table (as browsers and Word write them)."""
    page1 = b"BT /F1 12 Tf 72 720 Td (Hello \\(PDF\\) world) Tj 0 -14 Td [(Sec) 20 (ond) -300 (line)] TJ ET"
    page2 = b"BT /F2 12 Tf 1 0 0 1 72 720 Tm <00010002> Tj 1 0 0 1 72 700 Tm <0003> Tj ET"
    cmap = (b"/CIDInit /ProcSet findresource begin begincmap 2 beginbfchar <0001> <0043> <0002> <00E9> endbfchar "
            b"1 beginbfrange <0003> <0003> <00660069> endbfrange endcmap end")
    objs = []

    def add(body: bytes) -> int:
        objs.append(body)
        return len(objs)

    def stream(data: bytes, compress: bool = True) -> bytes:
        raw = zlib.compress(data) if compress else data
        return (b"<< /Length %d%s >>\nstream\n" % (len(raw), b" /Filter /FlateDecode" if compress else b"")) + raw + b"\nendstream"

    f1 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    tu = add(stream(cmap))
    f2 = add(b"<< /Type /Font /Subtype /Type0 /BaseFont /X /Encoding /Identity-H /ToUnicode %d 0 R >>" % tu)
    c1, c2 = add(stream(page1, compress=False)), add(stream(page2))
    pages_num = len(objs) + 4
    p1 = add(b"<< /Type /Page /Parent %d 0 R /Resources << /Font << /F1 %d 0 R >> >> /Contents %d 0 R >>" % (pages_num, f1, c1))
    p2 = add(b"<< /Type /Page /Parent %d 0 R /Resources << /Font << /F2 %d 0 R >> >> /Contents [%d 0 R] >>" % (pages_num, f2, c2))
    cat = add(b"<< /Type /Catalog /Pages %d 0 R >>" % pages_num)
    assert add(b"<< /Type /Pages /Kids [%d 0 R %d 0 R] /Count 2 >>" % (p1, p2)) == pages_num
    out = b"%PDF-1.7\n" + b"".join(b"%d 0 obj\n%s\nendobj\n" % (i, o) for i, o in enumerate(objs, 1))
    return out + b"trailer\n<< /Root %d 0 R >>\n%%%%EOF\n" % cat


def test_word():
    text = documents.extract("Lease.docx", docx())
    assert text == "Lease agreement\nThe rent is £1,250\ta month.\nItem | Cost\nBills | 180\n\nAfter the table."


def test_excel():
    text = documents.extract("budget.XLSX", xlsx())
    assert text.splitlines() == ["## Sheet: Budget", "Month\tSpent", "January\t\t980.5\tTRUE", "\ttyped in"]


def test_powerpoint_slides_in_order_with_notes():
    assert documents.extract("deck.pptx", pptx()) == "## Slide 1\nPlan\nShip it\nNotes: Say this slowly\n\n## Slide 2\nThanks"


def test_opendocument():
    text = documents.extract("notes.odt", odt())
    assert text.splitlines() == ["Notes", "Hello there", "## Costs", "Rent\t1250\t1250", "", "The end"]


def test_pdf_pages_spaces_and_font_maps():
    text = documents.extract("report.pdf", pdf())
    assert text == "## Page 1\nHello (PDF) world\nSecond line\n\n## Page 2\nCé\nfi"


def test_unreadable_documents():
    with pytest.raises(documents.DocumentError, match="isn't a document"):
        documents.extract("song.mp3", b"ID3")
    with pytest.raises(documents.DocumentError, match="damaged"):
        documents.extract("broken.docx", b"PK not really")
    with pytest.raises(documents.DocumentError, match="no text"):
        documents.extract("scan.pdf", b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF")
    with pytest.raises(documents.DocumentError, match="encrypted"):
        documents.extract("secret.pdf", b"%PDF-1.4\ntrailer << /Encrypt 5 0 R >>")
    with pytest.raises(documents.DocumentError, match="too big"):
        documents.extract("huge.pdf", b"%PDF" + b"0" * documents.MAX_BYTES)


def test_long_documents_are_cut(monkeypatch):
    monkeypatch.setattr(documents, "MAX_CHARS", 20)
    text = documents.extract("Lease.docx", docx())
    assert text.startswith("Lease agreement\nThe") and text.endswith("[... the rest of Lease.docx was cut off: it's longer than 20 characters]")


def test_extract_endpoint(web):
    client, _, _ = web
    status, r = client.json("POST", "/api/extract", {"name": "Lease.docx", "data": base64.b64encode(docx()).decode()})
    assert status == 200 and r["kind"] == "Word document" and r["text"].startswith("Lease agreement")
    status, r = client.json("POST", "/api/extract", {"name": "x.pdf", "data": "not base64!"})
    assert status == 400 and "one piece" in r["error"]
    assert client.json("POST", "/api/extract", {"name": "x.exe", "data": ""})[0] == 400
