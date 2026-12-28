"""Render tailored CVs and cover letters to PDF (ATS-friendly, single column,
real selectable text) and DOCX."""
from __future__ import annotations

import os
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import HRFlowable, ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer

FONT_CANDIDATES = [
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("/Library/Fonts/Arial.ttf", "/Library/Fonts/Arial Bold.ttf"),
    ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
     "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
]
_FONTS: tuple[str, str] | None = None


def fonts() -> tuple[str, str]:
    global _FONTS
    if _FONTS:
        return _FONTS
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    for reg, bold in FONT_CANDIDATES:
        if os.path.exists(reg) and os.path.exists(bold):
            try:
                pdfmetrics.registerFont(TTFont("CVSans", reg))
                pdfmetrics.registerFont(TTFont("CVSans-Bold", bold))
                pdfmetrics.registerFontFamily("CVSans", normal="CVSans", bold="CVSans-Bold",
                                              italic="CVSans", boldItalic="CVSans-Bold")
                _FONTS = ("CVSans", "CVSans-Bold")
                return _FONTS
            except Exception:
                continue
    _FONTS = ("Helvetica", "Helvetica-Bold")
    return _FONTS


def _t(s) -> str:
    s = escape(str(s or ""))
    if fonts()[0] == "Helvetica":  # core fonts are cp1252 only
        s = s.encode("cp1252", "replace").decode("cp1252")
    return s


def _styles():
    reg, bold = fonts()
    accent = colors.HexColor("#1F3A5F")
    return {
        "name": ParagraphStyle("name", fontName=bold, fontSize=20, leading=24, textColor=accent),
        "headline": ParagraphStyle("headline", fontName=reg, fontSize=11, leading=14, textColor=colors.HexColor("#333333")),
        "contact": ParagraphStyle("contact", fontName=reg, fontSize=9, leading=12, textColor=colors.HexColor("#444444")),
        "h": ParagraphStyle("h", fontName=bold, fontSize=11, leading=14, spaceBefore=8, spaceAfter=2, textColor=accent),
        "role": ParagraphStyle("role", fontName=bold, fontSize=10, leading=13, spaceBefore=4),
        "meta": ParagraphStyle("meta", fontName=reg, fontSize=9, leading=12, textColor=colors.HexColor("#555555")),
        "body": ParagraphStyle("body", fontName=reg, fontSize=9.5, leading=13, alignment=TA_LEFT),
        "bullet": ParagraphStyle("bullet", fontName=reg, fontSize=9.5, leading=12.5),
    }


def _dates(e: dict) -> str:
    s, en = e.get("start", ""), e.get("end", "")
    return f"{s} – {en or 'Present'}" if s else (en or "")


def _pair(a, b) -> str:
    return " — ".join(str(x) for x in (a, b) if x)


def _contact_line(b: dict) -> str:
    bits = [b.get("location"), b.get("email"), b.get("phone")]
    bits += [l.get("url") for l in b.get("links", []) or []]
    return "  |  ".join(_t(x) for x in bits if x)


def _bullet_list(items, st):
    return ListFlowable([ListItem(Paragraph(_t(b), st["bullet"]), leftIndent=10) for b in items],
                        bulletType="bullet", start="•", leftIndent=10, bulletFontSize=8)


def cv_pdf(cv: dict, path: Path) -> Path:
    st = _styles()
    b = cv.get("basics", {})
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
                            topMargin=14 * mm, bottomMargin=14 * mm,
                            title=f"{b.get('name', '')} CV", author=b.get("name", ""))
    f = [Paragraph(_t(b.get("name")), st["name"])]
    if cv.get("headline"):
        f.append(Paragraph(_t(cv["headline"]), st["headline"]))
    f += [Spacer(1, 2), Paragraph(_contact_line(b), st["contact"]),
          HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#1F3A5F"), spaceBefore=6, spaceAfter=2)]

    def section(title):
        f.append(Paragraph(_t(title.upper()), st["h"]))

    if cv.get("summary"):
        section("Profile")
        f.append(Paragraph(_t(cv["summary"]), st["body"]))
    if cv.get("skills"):
        section("Skills")
        for cat, items in cv["skills"].items():
            f.append(Paragraph(f"<b>{_t(cat)}:</b> {_t(', '.join(items))}", st["body"]))
    if cv.get("experience"):
        section("Experience")
        for e in cv["experience"]:
            f.append(Paragraph(_t(_pair(e.get('title'), e.get('company'))), st["role"]))
            meta = "  |  ".join(x for x in [_dates(e), e.get("location", "")] if x)
            if meta:
                f.append(Paragraph(_t(meta), st["meta"]))
            if e.get("bullets"):
                f.append(_bullet_list(e["bullets"], st))
    if cv.get("projects"):
        section("Projects")
        for p in cv["projects"]:
            tech = f" ({', '.join(p.get('tech', []))})" if p.get("tech") else ""
            f.append(Paragraph(_t(p.get("name", "") + tech), st["role"]))
            if p.get("bullets"):
                f.append(_bullet_list(p["bullets"], st))
    if cv.get("education"):
        section("Education")
        for ed in cv["education"]:
            f.append(Paragraph(_t(_pair(ed.get('degree'), ed.get('institution'))), st["role"]))
            meta = "  |  ".join(x for x in [_dates(ed), ed.get("notes", "")] if x)
            if meta:
                f.append(Paragraph(_t(meta), st["meta"]))
    if cv.get("certifications"):
        section("Certifications")
        f.append(_bullet_list([c if isinstance(c, str) else f"{c.get('name', '')} {c.get('date', '')}".strip()
                               for c in cv["certifications"]], st))
    doc.build(f)
    return path


def letter_pdf(letter: str, basics: dict, path: Path) -> Path:
    st = _styles()
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=22 * mm, rightMargin=22 * mm,
                            topMargin=20 * mm, bottomMargin=20 * mm, title="Cover letter",
                            author=basics.get("name", ""))
    f = [Paragraph(_t(basics.get("name")), st["name"]), Paragraph(_contact_line(basics), st["contact"]),
         Spacer(1, 14)]
    body = ParagraphStyle("lb", parent=st["body"], fontSize=10.5, leading=15, spaceAfter=8)
    for para in [p.strip() for p in letter.split("\n\n") if p.strip()]:
        f.append(Paragraph(_t(para).replace("\n", "<br/>"), body))
    doc.build(f)
    return path


def cv_docx(cv: dict, path: Path) -> Path:
    from docx import Document
    from docx.shared import Pt

    d = Document()
    style = d.styles["Normal"]
    style.font.name = "Arial"
    style.font.size = Pt(10)
    b = cv.get("basics", {})
    d.add_heading(b.get("name", ""), level=0)
    if cv.get("headline"):
        d.add_paragraph(cv["headline"])
    bits = [b.get("location"), b.get("email"), b.get("phone")] + [l.get("url") for l in b.get("links", []) or []]
    d.add_paragraph("  |  ".join(x for x in bits if x))
    if cv.get("summary"):
        d.add_heading("Profile", level=1)
        d.add_paragraph(cv["summary"])
    if cv.get("skills"):
        d.add_heading("Skills", level=1)
        for cat, items in cv["skills"].items():
            p = d.add_paragraph()
            p.add_run(f"{cat}: ").bold = True
            p.add_run(", ".join(items))
    if cv.get("experience"):
        d.add_heading("Experience", level=1)
        for e in cv["experience"]:
            p = d.add_paragraph()
            p.add_run(_pair(e.get('title'), e.get('company'))).bold = True
            meta = "  |  ".join(x for x in [_dates(e), e.get("location", "")] if x)
            if meta:
                d.add_paragraph(meta)
            for bl in e.get("bullets", []):
                d.add_paragraph(bl, style="List Bullet")
    if cv.get("projects"):
        d.add_heading("Projects", level=1)
        for pj in cv["projects"]:
            p = d.add_paragraph()
            p.add_run(pj.get("name", "")).bold = True
            for bl in pj.get("bullets", []):
                d.add_paragraph(bl, style="List Bullet")
    if cv.get("education"):
        d.add_heading("Education", level=1)
        for ed in cv["education"]:
            p = d.add_paragraph()
            p.add_run(_pair(ed.get('degree'), ed.get('institution'))).bold = True
            meta = "  |  ".join(x for x in [_dates(ed), ed.get("notes", "")] if x)
            if meta:
                d.add_paragraph(meta)
    if cv.get("certifications"):
        d.add_heading("Certifications", level=1)
        for c in cv["certifications"]:
            d.add_paragraph(c if isinstance(c, str) else c.get("name", ""), style="List Bullet")
    d.save(str(path))
    return path


def file_stem(name: str) -> str:
    return "_".join(w for w in "".join(c if c.isalnum() or c == " " else " " for c in name).split()) or "Candidate"
