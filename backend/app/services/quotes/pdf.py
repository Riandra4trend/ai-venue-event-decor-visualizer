"""PDF documents of the quotes package (reportlab platypus): the client proposal and the crew setup guide.

The documents are built from plain dataclasses (:class:`ProposalDoc`, :class:`SetupDoc`) that hold already
localized strings and already loaded images, so this module never touches the database or storage.
Fonts: the Bitstream Vera TTFs bundled with reportlab (Unicode text such as "m²", "—", "é"); ASCII text
stays readable in the content streams. Every page carries "Page X of Y" / "Halaman X dari Y".
"""

from __future__ import annotations

import io
import logging
import os
import threading
from dataclasses import dataclass, field
from typing import Any
from xml.sax.saxutils import escape

import numpy as np
import reportlab
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import (
    CondPageBreak,
    Flowable,
    Image,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.core.i18n import t
from app.imaging.io import decode_image, encode_jpeg, make_thumbnail

log = logging.getLogger(__name__)

FONT = "DVSans"
FONT_BOLD = "DVSans-Bold"
FONT_ITALIC = "DVSans-Italic"
FONT_BOLD_ITALIC = "DVSans-BoldItalic"
_FONT_FILES = {FONT: "Vera.ttf", FONT_BOLD: "VeraBd.ttf", FONT_ITALIC: "VeraIt.ttf", FONT_BOLD_ITALIC: "VeraBI.ttf"}
_font_lock = threading.Lock()
_fonts_ready = False

DEFAULT_ACCENT = "#7A1F3D"
_GREY = colors.HexColor("#5F6368")
_LIGHT = colors.HexColor("#F3F1EE")
_RULE = colors.HexColor("#D9D4CE")

PAGE_W, PAGE_H = A4
MARGIN = 18 * mm
CONTENT_W = PAGE_W - 2 * MARGIN


def ensure_fonts() -> None:
    """Register the bundled Vera fonts once (thread-safe)."""
    global _fonts_ready
    if _fonts_ready:
        return
    with _font_lock:
        if _fonts_ready:
            return
        folder = os.path.join(os.path.dirname(reportlab.__file__), "fonts")
        for name, filename in _FONT_FILES.items():
            pdfmetrics.registerFont(TTFont(name, os.path.join(folder, filename)))
        pdfmetrics.registerFontFamily(FONT, normal=FONT, bold=FONT_BOLD, italic=FONT_ITALIC, boldItalic=FONT_BOLD_ITALIC)
        _fonts_ready = True


# ---------------------------------------------------------------------------------------------
# images
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class PdfImage:
    """A JPEG ready to embed (already downscaled)."""

    data: bytes
    width: int
    height: int


def prepare_image(data: bytes | None, max_side: int) -> PdfImage | None:
    """Decode any stored image (JPEG/PNG/WebP), downscale to *max_side* and re-encode as JPEG."""
    if not data:
        return None
    try:
        rgb = decode_image(data)
        small = make_thumbnail(np.ascontiguousarray(rgb), max_side)
        return PdfImage(encode_jpeg(small, 85), int(small.shape[1]), int(small.shape[0]))
    except Exception:  # noqa: BLE001 - an unreadable image is skipped, never fatal
        log.warning("cannot embed an image in a PDF", exc_info=True)
        return None


def _image_flowable(img: PdfImage, max_w: float, max_h: float) -> Image:
    scale = min(max_w / img.width, max_h / img.height)
    return Image(io.BytesIO(img.data), width=img.width * scale, height=img.height * scale)


# ---------------------------------------------------------------------------------------------
# styles
# ---------------------------------------------------------------------------------------------
@dataclass
class _Styles:
    accent: colors.Color
    body: ParagraphStyle
    small: ParagraphStyle
    caption: ParagraphStyle
    h1: ParagraphStyle
    h2: ParagraphStyle
    h3: ParagraphStyle
    cover_title: ParagraphStyle
    cover_event: ParagraphStyle
    cell: ParagraphStyle
    cell_bold: ParagraphStyle
    cell_right: ParagraphStyle
    cell_right_bold: ParagraphStyle
    note: ParagraphStyle


def _styles(accent_hex: str | None) -> _Styles:
    ensure_fonts()
    try:
        accent = colors.HexColor(accent_hex or DEFAULT_ACCENT)
    except (ValueError, TypeError):
        accent = colors.HexColor(DEFAULT_ACCENT)
    body = ParagraphStyle("dv-body", fontName=FONT, fontSize=10, leading=14.5, spaceAfter=6)
    return _Styles(
        accent=accent,
        body=body,
        small=ParagraphStyle("dv-small", parent=body, fontSize=8.5, leading=11.5, textColor=_GREY, spaceAfter=2),
        caption=ParagraphStyle("dv-caption", parent=body, fontSize=8, leading=10, textColor=_GREY, alignment=TA_CENTER,
                               spaceBefore=2, spaceAfter=0),
        h1=ParagraphStyle("dv-h1", parent=body, fontName=FONT_BOLD, fontSize=17, leading=22, textColor=accent,
                          spaceBefore=4, spaceAfter=8),
        h2=ParagraphStyle("dv-h2", parent=body, fontName=FONT_BOLD, fontSize=13, leading=17, textColor=accent,
                          spaceBefore=10, spaceAfter=6),
        h3=ParagraphStyle("dv-h3", parent=body, fontName=FONT_BOLD, fontSize=11, leading=14, spaceBefore=8,
                          spaceAfter=4),
        cover_title=ParagraphStyle("dv-cover-title", parent=body, fontName=FONT_BOLD, fontSize=28, leading=34,
                                   textColor=accent, spaceAfter=10),
        cover_event=ParagraphStyle("dv-cover-event", parent=body, fontName=FONT_BOLD, fontSize=18, leading=23,
                                   spaceAfter=14),
        cell=ParagraphStyle("dv-cell", parent=body, fontSize=8.8, leading=11, spaceAfter=0),
        cell_bold=ParagraphStyle("dv-cell-b", parent=body, fontName=FONT_BOLD, fontSize=8.8, leading=11, spaceAfter=0),
        cell_right=ParagraphStyle("dv-cell-r", parent=body, fontSize=8.8, leading=11, alignment=TA_RIGHT, spaceAfter=0),
        cell_right_bold=ParagraphStyle("dv-cell-rb", parent=body, fontName=FONT_BOLD, fontSize=8.8, leading=11,
                                       alignment=TA_RIGHT, spaceAfter=0),
        note=ParagraphStyle("dv-note", parent=body, fontName=FONT_ITALIC, fontSize=9, leading=12.5, textColor=_GREY),
    )


def _p(text: Any, style: ParagraphStyle) -> Paragraph:
    """Paragraph from plain text (escaped; newlines kept)."""
    return Paragraph(escape(str(text or "")).replace("\n", "<br/>"), style)


def _paragraphs(text: str, style: ParagraphStyle) -> list[Flowable]:
    blocks = [b.strip() for b in str(text or "").split("\n\n") if b.strip()]
    return [_p(b, style) for b in blocks]


# ---------------------------------------------------------------------------------------------
# page decoration ("Page X of Y")
# ---------------------------------------------------------------------------------------------
def _numbered_canvas(locale: str, footer_left: str, accent: colors.Color) -> type[rl_canvas.Canvas]:
    class NumberedCanvas(rl_canvas.Canvas):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._pages: list[dict[str, Any]] = []

        def showPage(self) -> None:  # noqa: N802 - reportlab API
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self) -> None:
            total = len(self._pages)
            for state in self._pages:
                self.__dict__.update(state)
                self._footer(total)
                super().showPage()
            super().save()

        def _footer(self, total: int) -> None:
            self.saveState()
            self.setStrokeColor(_RULE)
            self.setLineWidth(0.5)
            self.line(MARGIN, 13 * mm, PAGE_W - MARGIN, 13 * mm)
            self.setFont(FONT, 8)
            self.setFillColor(_GREY)
            self.drawString(MARGIN, 9 * mm, footer_left[:110])
            self.drawRightString(PAGE_W - MARGIN, 9 * mm, t("pdf.page", locale, page=self._pageNumber, total=total))
            self.setFillColor(accent)
            self.rect(0, PAGE_H - 4 * mm, PAGE_W, 4 * mm, stroke=0, fill=1)
            self.restoreState()

    return NumberedCanvas


def _build(story: list[Flowable], *, locale: str, title: str, author: str, footer_left: str,
           accent: colors.Color) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN,
        bottomMargin=20 * mm,
        title=title,
        author=author,
        subject=title,
        creator="Decor Visualizer",
        lang=locale,
    )
    doc.build(story, canvasmaker=_numbered_canvas(locale, footer_left, accent))
    return buf.getvalue()


def _kv_table(rows: list[tuple[str, str]], st: _Styles, label_w: float = 42 * mm) -> Flowable:
    data = [[_p(label, st.cell_bold), _p(value, st.cell)] for label, value in rows if value]
    if not data:
        return Spacer(1, 1)
    table = Table(data, colWidths=[label_w, CONTENT_W - label_w], hAlign="LEFT")
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, _RULE),
    ]))
    return table


def _image_pair(left: tuple[PdfImage | None, str], right: tuple[PdfImage | None, str], st: _Styles,
                missing: str, max_h: float = 72 * mm) -> Table:
    col_w = (CONTENT_W - 6 * mm) / 2
    cells = []
    for img, caption in (left, right):
        if img is not None:
            cells.append([_image_flowable(img, col_w, max_h), _p(caption, st.caption)])
        else:
            cells.append([_p(missing, st.caption), _p(caption, st.caption)])
    table = Table([cells], colWidths=[col_w, col_w], hAlign="CENTER", spaceBefore=2, spaceAfter=6)
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("LEFTPADDING", (0, 0), (-1, -1), 2),
        ("RIGHTPADDING", (0, 0), (-1, -1), 2),
    ]))
    return table


# ---------------------------------------------------------------------------------------------
# proposal
# ---------------------------------------------------------------------------------------------
@dataclass
class ProposalArea:
    name: str
    preview: PdfImage | None
    before: PdfImage | None


@dataclass
class ProposalOption:
    title: str
    areas: list[ProposalArea] = field(default_factory=list)


@dataclass
class BomRow:
    description: str
    quantity: str
    unit: str
    unit_price: str
    total: str


@dataclass
class BomGroup:
    area_name: str
    rows: list[BomRow]
    subtotal: str


@dataclass
class ProposalDoc:
    locale: str
    vendor_name: str
    vendor_lines: list[str]
    logo: PdfImage | None
    accent: str | None
    event_name: str
    cover_rows: list[tuple[str, str]]
    quote_number: str
    intro: str
    concept: str
    closing: str
    options: list[ProposalOption]
    bom_groups: list[BomGroup]
    totals: list[tuple[str, str, bool]]
    notes: str | None
    terms: str
    disclaimer: str


def build_proposal_pdf(doc: ProposalDoc) -> bytes:
    """Cover, concept, per option/area previews with 'before' photos, BOM by area, totals, terms, disclaimer."""
    loc = doc.locale
    st = _styles(doc.accent)
    story: list[Flowable] = []

    # cover
    if doc.logo is not None:
        story.append(_image_flowable(doc.logo, 60 * mm, 28 * mm))
        story.append(Spacer(1, 6 * mm))
    story.append(_p(doc.vendor_name, st.h3))
    for line in doc.vendor_lines:
        story.append(_p(line, st.small))
    story.append(Spacer(1, 28 * mm))
    story.append(_p(t("pdf.proposal.title", loc), st.cover_title))
    story.append(_p(doc.event_name, st.cover_event))
    story.append(_kv_table(doc.cover_rows, st))
    story.append(Spacer(1, 10 * mm))
    story.append(_p(doc.disclaimer, st.note))
    story.append(PageBreak())

    # concept
    story.append(_p(t("pdf.proposal.concept", loc), st.h1))
    story.extend(_paragraphs(doc.intro, st.body))
    story.extend(_paragraphs(doc.concept, st.body))

    # previews
    if doc.options:
        story.append(CondPageBreak(90 * mm))
        story.append(_p(t("pdf.proposal.previews", loc), st.h1))
        for option in doc.options:
            story.append(_p(option.title, st.h2))
            if not option.areas:
                story.append(_p(t("pdf.proposal.no_previews", loc), st.note))
                continue
            for area in option.areas:
                story.append(KeepTogether([
                    _p(area.name, st.h3),
                    _image_pair(
                        (area.preview, t("pdf.proposal.preview", loc)),
                        (area.before, t("pdf.proposal.before", loc)),
                        st,
                        t("pdf.proposal.image_missing", loc),
                    ),
                ]))
        story.append(_p(doc.disclaimer, st.note))

    # bill of materials
    story.append(CondPageBreak(60 * mm))
    story.append(_p(t("pdf.proposal.items", loc), st.h1))
    head_left = ParagraphStyle("dv-head-l", parent=st.cell_bold, textColor=colors.white)
    head_right = ParagraphStyle("dv-head-r", parent=st.cell_right_bold, textColor=colors.white)
    header = [_p(t(k, loc), head_left if k.endswith(("item", "unit")) else head_right) for k in (
        "pdf.proposal.col_item", "pdf.proposal.col_qty", "pdf.proposal.col_unit", "pdf.proposal.col_price",
        "pdf.proposal.col_total")]
    widths = [CONTENT_W * f for f in (0.43, 0.10, 0.11, 0.18, 0.18)]
    data: list[list[Any]] = [header]
    style_cmds: list[tuple[Any, ...]] = [
        ("BACKGROUND", (0, 0), (-1, 0), st.accent),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.3, _RULE),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    for group in doc.bom_groups:
        row_index = len(data)
        data.append([_p(group.area_name, st.cell_bold), "", "", "", ""])
        style_cmds += [("SPAN", (0, row_index), (-1, row_index)), ("BACKGROUND", (0, row_index), (-1, row_index), _LIGHT)]
        for row in group.rows:
            data.append([_p(row.description, st.cell), _p(row.quantity, st.cell_right), _p(row.unit, st.cell),
                         _p(row.unit_price, st.cell_right), _p(row.total, st.cell_right)])
        data.append([_p(t("pdf.proposal.area_subtotal", loc, area=group.area_name), st.cell_right_bold), "", "", "",
                     _p(group.subtotal, st.cell_right_bold)])
        sub_index = len(data) - 1
        style_cmds.append(("SPAN", (0, sub_index), (3, sub_index)))
    table = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
    table.setStyle(TableStyle(style_cmds))
    story.append(table)

    # totals
    story.append(Spacer(1, 6 * mm))
    story.append(_p(t("pdf.proposal.summary", loc), st.h2))
    totals_data = []
    totals_style: list[tuple[Any, ...]] = [
        ("LINEBELOW", (0, 0), (-1, -1), 0.3, _RULE),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    for index, (label, amount, strong) in enumerate(doc.totals):
        totals_data.append([_p(label, st.cell_bold if strong else st.cell),
                            _p(amount, st.cell_right_bold if strong else st.cell_right)])
        if strong:
            totals_style.append(("BACKGROUND", (0, index), (-1, index), _LIGHT))
    totals_table = Table(totals_data, colWidths=[CONTENT_W * 0.6, CONTENT_W * 0.4], hAlign="LEFT")
    totals_table.setStyle(TableStyle(totals_style))
    story.append(totals_table)

    if doc.notes:
        story.append(_p(t("pdf.proposal.notes", loc), st.h3))
        story.extend(_paragraphs(doc.notes, st.body))

    # closing, terms, disclaimer
    story.append(_p(t("pdf.proposal.closing_title", loc), st.h2))
    story.extend(_paragraphs(doc.closing, st.body))
    if doc.terms.strip():
        story.append(_p(t("pdf.proposal.terms", loc), st.h3))
        story.extend(_paragraphs(doc.terms, st.small))
    story.append(Spacer(1, 4 * mm))
    story.append(_p(doc.disclaimer, st.note))

    title = f"{t('pdf.proposal.title', loc)} — {doc.event_name}"
    footer = f"{doc.vendor_name} · {doc.quote_number}"
    return _build(story, locale=loc, title=title, author=doc.vendor_name, footer_left=footer, accent=st.accent)


# ---------------------------------------------------------------------------------------------
# setup guide
# ---------------------------------------------------------------------------------------------
@dataclass
class SetupItemRow:
    check: str
    name: str
    quantity: str
    position: str


@dataclass
class SetupMaterialRow:
    check: str
    description: str
    quantity: str
    actual: str
    notes: str


@dataclass
class SetupDocArea:
    name: str
    preview: PdfImage | None
    photo: PdfImage | None
    items: list[SetupItemRow]
    materials: list[SetupMaterialRow]


@dataclass
class SetupDoc:
    locale: str
    vendor_name: str
    accent: str | None
    event_name: str
    header_rows: list[tuple[str, str]]
    origin_text: str
    progress_text: str
    areas: list[SetupDocArea]


def _check_table(header: list[str], rows: list[list[str]], fractions: tuple[float, ...], st: _Styles) -> Table:
    data = [[_p(h, st.cell_bold) for h in header]]
    for row in rows:
        data.append([_p(c, st.cell) for c in row])
    table = Table(data, colWidths=[CONTENT_W * f for f in fractions], repeatRows=1, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), _LIGHT),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.3, _RULE),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    return table


def build_setup_pdf(doc: SetupDoc) -> bytes:
    """Printable crew guide: per area the approved preview + venue photo, items with positions, materials."""
    loc = doc.locale
    st = _styles(doc.accent)
    story: list[Flowable] = [
        _p(t("pdf.setup.title", loc), st.h1),
        _p(doc.event_name, st.cover_event),
        _kv_table(doc.header_rows, st),
        Spacer(1, 3 * mm),
        _p(doc.origin_text, st.small),
        _p(doc.progress_text, st.small),
    ]
    for index, area in enumerate(doc.areas):
        if index:
            story.append(CondPageBreak(110 * mm))
        story.append(_p(area.name, st.h2))
        if area.preview is not None or area.photo is not None:
            story.append(_image_pair((area.preview, t("pdf.setup.preview", loc)), (area.photo, t("pdf.setup.photo", loc)),
                                     st, t("pdf.proposal.image_missing", loc), max_h=60 * mm))
        if area.items:
            story.append(_p(t("pdf.setup.items", loc), st.h3))
            story.append(_check_table(
                [t("pdf.setup.col_check", loc), t("pdf.setup.col_item", loc), t("pdf.setup.col_qty", loc),
                 t("pdf.setup.col_position", loc)],
                [[r.check, r.name, r.quantity, r.position] for r in area.items],
                (0.08, 0.32, 0.08, 0.52), st,
            ))
        if area.materials:
            story.append(_p(t("pdf.setup.materials", loc), st.h3))
            story.append(_check_table(
                [t("pdf.setup.col_check", loc), t("pdf.setup.col_item", loc), t("pdf.setup.col_qty", loc),
                 t("pdf.setup.col_actual", loc), t("pdf.setup.col_notes", loc)],
                [[r.check, r.description, r.quantity, r.actual, r.notes] for r in area.materials],
                (0.08, 0.40, 0.14, 0.12, 0.26), st,
            ))
        if not area.items and not area.materials:
            story.append(_p(t("pdf.setup.no_items", loc), st.note))
    title = f"{t('pdf.setup.title', loc)} — {doc.event_name}"
    return _build(story, locale=loc, title=title, author=doc.vendor_name, footer_left=f"{doc.vendor_name} · {title}",
                  accent=st.accent)


__all__ = [
    "BomGroup",
    "BomRow",
    "PdfImage",
    "ProposalArea",
    "ProposalDoc",
    "ProposalOption",
    "SetupDoc",
    "SetupDocArea",
    "SetupItemRow",
    "SetupMaterialRow",
    "build_proposal_pdf",
    "build_setup_pdf",
    "ensure_fonts",
    "prepare_image",
]
