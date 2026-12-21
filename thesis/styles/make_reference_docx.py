"""Buduje styles/reference.docx: style Pandoc ustawione według szablonu PG.

Szablon (Przykładowy szablon pracy dyplomowej, ZR 22/2018, zał. 3): A4,
marginesy górny/dolny/prawy 2,5 cm, lewy 3,5 cm; Arial 10 pt, interlinia
1,5 wiersza, odstęp 6 pt po akapicie, tekst wyjustowany; nagłówek 1 Arial
12 pt pogrubiony wersalikami, nagłówek 2 Arial 10 pt pogrubiony, nagłówek 3
Arial 10 pt. Uruchomienie: python make_reference_docx.py <pandoc.exe>
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

HERE = Path(__file__).resolve().parent
OUT = HERE / "reference.docx"


def font(style, size, bold=None, caps=None, italic=None):
    f = style.font
    f.name = "Arial"
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(rfonts)
    for a in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        rfonts.set(qn(a), "Arial")
    for a in ("w:asciiTheme", "w:hAnsiTheme", "w:cstheme", "w:eastAsiaTheme"):
        if rfonts.get(qn(a)) is not None:
            del rfonts.attrib[qn(a)]
    f.size = Pt(size)
    f.color.rgb = RGBColor(0, 0, 0)
    if bold is not None:
        f.bold = bold
    if caps is not None:
        f.all_caps = caps
    if italic is not None:
        f.italic = italic


def para(style, align=None, before=0, after=6, spacing=1.5, keep=False):
    pf = style.paragraph_format
    if align is not None:
        pf.alignment = align
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    pf.line_spacing_rule = WD_LINE_SPACING.MULTIPLE
    pf.line_spacing = spacing
    if keep:
        pf.keep_with_next = True


def main(pandoc: str) -> None:
    subprocess.run([pandoc, "-o", str(OUT), "--print-default-data-file", "reference.docx"], check=True)
    doc = Document(str(OUT))
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
    sec.top_margin = sec.bottom_margin = sec.right_margin = Cm(2.5)
    sec.left_margin = Cm(3.5)
    st = doc.styles
    J = WD_ALIGN_PARAGRAPH.JUSTIFY
    for name in ("Normal", "Body Text", "First Paragraph", "Compact"):
        if name in [s.name for s in st]:
            font(st[name], 10)
            para(st[name], J if name != "Compact" else None, after=6 if name != "Compact" else 0)
    font(st["Heading 1"], 12, bold=True, caps=True)
    para(st["Heading 1"], WD_ALIGN_PARAGRAPH.LEFT, before=18, after=12, keep=True)
    st["Heading 1"].paragraph_format.page_break_before = True
    font(st["Heading 2"], 10, bold=True, caps=False)
    para(st["Heading 2"], WD_ALIGN_PARAGRAPH.LEFT, before=12, after=6, keep=True)
    font(st["Heading 3"], 10, bold=False, caps=False, italic=False)
    para(st["Heading 3"], WD_ALIGN_PARAGRAPH.LEFT, before=6, after=6, keep=True)
    for name in ("Heading 4", "Title", "Subtitle", "Bibliography", "Block Text",
                 "Footnote Text", "Caption", "Table Caption", "Image Caption", "Figure",
                 "Captioned Figure", "TOC Heading", "Source Code", "Abstract"):
        if name in [s.name for s in st]:
            s = st[name]
            if name in ("Source Code",):
                continue
            font(s, 12 if name == "TOC Heading" else (9 if "Caption" in name else 10),
                 bold=True if name == "TOC Heading" else None)
            para(s, WD_ALIGN_PARAGRAPH.CENTER if ("Caption" in name or "Figure" in name)
                 else (J if name in ("Bibliography", "Block Text") else None),
                 before=6 if "Caption" in name else 0, after=6,
                 spacing=1.0 if "Caption" in name else 1.5)
    if "Bibliography" in [s.name for s in st]:
        b = st["Bibliography"].paragraph_format
        b.left_indent = Cm(0.9)
        b.first_line_indent = Cm(-0.9)
        b.space_after = Pt(0)
    for name in ("Image Caption", "Table Caption", "Caption"):
        if name in [s.name for s in st]:
            st[name].font.italic = False
    if "Hyperlink" in [s.name for s in st]:
        st["Hyperlink"].font.color.rgb = RGBColor(0, 0, 0)
    if "Source Code" in [s.name for s in st]:
        st["Source Code"].font.size = Pt(8)
    # Wzór z numerem (filtr eqnum.lua): tabulator środkowy dla wzoru, prawy dla numeru
    from docx.enum.style import WD_STYLE_TYPE
    from docx.enum.text import WD_TAB_ALIGNMENT
    if "Wzor" not in [s.name for s in st]:
        w = st.add_style("Wzor", WD_STYLE_TYPE.PARAGRAPH)
        w.base_style = st["Normal"]
        width = sec.page_width - sec.left_margin - sec.right_margin
        w.paragraph_format.tab_stops.add_tab_stop(int(width / 2), WD_TAB_ALIGNMENT.CENTER)
        w.paragraph_format.tab_stops.add_tab_stop(width, WD_TAB_ALIGNMENT.RIGHT)
        w.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
        w.paragraph_format.space_before = Pt(6)
        w.paragraph_format.space_after = Pt(6)
    doc.save(str(OUT))
    print("zapisano", OUT)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "pandoc")
