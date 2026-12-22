"""Poprawki pliku .docx po Pandocu, według szablonu PG.

1. Strona tytułowa (strona 1, bez numeru) odtworzona z title/strona.json i
   logo wyciętego z PDF z Moja PG (title/img0.png), potem pusta strona 2.
   Do oddania i tak drukuje się stronę z Moja PG; ta jest jej kopią roboczą.
2. Osobna sekcja dla stron 1-2 bez stopki; dalej numer strony na dole,
   numeracja ciągła, więc STRESZCZENIE wypada na stronie 3.
3. Tabele: siatka i czcionka 9 pt, wiersz nagłówka pogrubiony i powtarzany na
   każdej stronie, wiersze niedzielone między strony, odstęp za tabelą;
   obrazy wyśrodkowane.
4. Bloki kodu do lewej, bez odstępów między wierszami (wyjustowane, bo Pandoc
   wyprowadza ich styl z Normal, rozstrzeliwały litery krótkich wierszy).

Użycie: python postprocess_docx.py praca.docx katalog_title
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt
from docx.text.paragraph import Paragraph


def add_page_field(paragraph):
    run = paragraph.add_run()
    for kind, text in (("begin", None), (None, " PAGE "), ("end", None)):
        if kind:
            el = OxmlElement("w:fldChar")
            el.set(qn("w:fldCharType"), kind)
        else:
            el = OxmlElement("w:instrText")
            el.set(qn("xml:space"), "preserve")
            el.text = text
        run._r.append(el)
    run.font.size = Pt(10)
    run.font.name = "Arial"


def title_page(doc, title_dir: Path):
    body = doc.element.body
    first = body[0]
    src = title_dir / "strona.json"
    if not src.exists():  # title/ nie jest w repozytorium (dane osobowe)
        src = Path(__file__).with_name("strona.example.json")
    info = json.loads(src.read_text(encoding="utf-8"))
    new = []

    def p(text="", size=10, bold=False, before=0, after=0, indent=1.3):
        para = doc.add_paragraph()
        pf = para.paragraph_format
        pf.space_before, pf.space_after = Pt(before), Pt(after)
        pf.line_spacing = 1.0
        pf.left_indent = Cm(indent)
        pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
        if text:
            r = para.add_run(text)
            r.font.size, r.font.bold, r.font.name = Pt(size), bold, "Arial"
        new.append(para._p)
        return para

    logo = title_dir / "img0.png"
    lp = p(indent=-1.5)
    if logo.exists():
        lp.add_run().add_picture(str(logo), width=Cm(6.0))
    p(before=60)
    for line in info["lines"]:
        p(line, size=10, after=2)
    p(info["type"], size=12, bold=True, before=90)
    p(info["title_pl"], size=10, before=40, after=8)
    p(info["title_en"], size=10)
    p(info["supervisor"], size=10, before=40)
    # koniec sekcji 1 (strona tytułowa); sekcja 2 zaczyna się od strony
    # nieparzystej, więc Word sam wstawia pustą, nienumerowaną stronę 2
    end = p()
    sect = OxmlElement("w:sectPr")
    body_sect = body.find(qn("w:sectPr"))
    for child in body_sect:
        if child.tag in (qn("w:pgSz"), qn("w:pgMar"), qn("w:cols")):
            sect.append(copy.deepcopy(child))
    typ = OxmlElement("w:type")
    typ.set(qn("w:val"), "nextPage")
    sect.insert(0, typ)
    btyp = body_sect.find(qn("w:type"))
    if btyp is None:
        btyp = OxmlElement("w:type")
        body_sect.insert(0, btyp)
    btyp.set(qn("w:val"), "oddPage")
    ppr = end._p.get_or_add_pPr()
    ppr.append(sect)
    for el in new:
        first.addprevious(el)
    return sect


def main(path: str, title_dir: str) -> None:
    doc = Document(path)
    title_sect = title_page(doc, Path(title_dir))
    # stopki: sekcja 1 bez numeru, sekcja 2 z numerem
    secs = doc.sections
    s1, s2 = secs[0], secs[-1]
    s2.footer.is_linked_to_previous = False
    fp = s2.footer.paragraphs[0] if s2.footer.paragraphs else s2.footer.add_paragraph()
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    add_page_field(fp)
    s1.footer.is_linked_to_previous = False
    for para in s1.footer.paragraphs:
        for r in list(para.runs):
            r._r.getparent().remove(r._r)
    # numery rozdziałów z kropką, jak w szablonie: "1.", "2.1.", "2.1.1."
    for r in doc.element.body.iter(qn("w:r")):
        rpr = r.find(qn("w:rPr"))
        if rpr is not None:
            rs = rpr.find(qn("w:rStyle"))
            if rs is not None and rs.get(qn("w:val")) == "SectionNumber":
                t = r.find(qn("w:t"))
                if t is not None and not t.text.endswith("."):
                    t.text += "."
    # tabele: siatka, 9 pt
    for t in doc.tables:
        tblPr = t._tbl.tblPr
        borders = OxmlElement("w:tblBorders")
        for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
            b = OxmlElement(f"w:{side}")
            b.set(qn("w:val"), "single")
            b.set(qn("w:sz"), "4")
            b.set(qn("w:color"), "808080")
            borders.append(b)
        for old in tblPr.findall(qn("w:tblBorders")):
            tblPr.remove(old)
        tblPr.append(borders)
        for i, row in enumerate(t.rows):
            trPr = row._tr.get_or_add_trPr()
            for tag in ("w:cantSplit",) + (("w:tblHeader",) if i == 0 else ()):
                if trPr.find(qn(tag)) is None:
                    trPr.append(OxmlElement(tag))
            for cell in row.cells:
                for para in cell.paragraphs:
                    para.paragraph_format.line_spacing = 1.0
                    para.paragraph_format.space_after = Pt(1)
                    para.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
                    for r in para.runs:
                        r.font.size = Pt(9)
                        if i == 0:
                            r.font.bold = True
        after = t._tbl.getnext()
        if after is not None and after.tag == qn("w:p"):
            nxt = Paragraph(after, t._parent)
            if not nxt.style.name.startswith("Heading"):
                nxt.paragraph_format.space_before = Pt(10)
    # bloki kodu
    for para in doc.paragraphs:
        if para.style.name == "Source Code":
            para.alignment = WD_ALIGN_PARAGRAPH.LEFT
            para.paragraph_format.line_spacing = 1.0
            para.paragraph_format.space_before = Pt(4)
            para.paragraph_format.space_after = Pt(8)
            for r in para.runs:
                r.font.size = Pt(8.5)
    # obrazy wyśrodkowane
    for para in doc.paragraphs:
        if para._p.findall(".//" + qn("w:drawing")) and para.style.name != "Normal":
            para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.save(path)
    print("poprawiono", path)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
