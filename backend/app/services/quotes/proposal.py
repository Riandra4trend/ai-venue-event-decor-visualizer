"""Client proposal (DV-FR-61): text drafted by Gemini *lite* (bilingual template fallback) + PDF.

Text rules (PRD: prices, quantities and availability are computed by code, never by an LLM):

* the prompt only carries words: vendor name, event type, venue, theme, palette colour names, flowers,
  materials, decor elements and catalog item names; **no prices, quantities, dates or client names**;
* the answer is validated: every sentence with money-like content (``Rp``, ``IDR``, rupiah, thousand-
  separated digit groups, "juta", percentages …) or a counted quantity ("300 tamu", "12 meja") is dropped;
  a section left empty falls back to the bilingual template;
* without a Gemini key (or with ``gemini_mode = "off"``, quota errors …) the template is used entirely.

The PDF (see :mod:`app.services.quotes.pdf`) shows the cover, the concept text, per option/area the selected
labeled "AI preview" images next to the original venue photo, the BOM by area, the quote totals, the
organization's proposal terms, the expectation disclaimer and page numbers. It is stored under
``orgs/{org}/quotes/{quote}/`` and ``Quote.proposal`` (§4.16) records ``{status, locale, text, model,
pdf_key, generated_at, job_id, …}``.
"""

from __future__ import annotations

import json
import logging
import re
from collections import OrderedDict
from datetime import date
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.ai.gemini.client import LLMUnavailable, get_gemini
from app.core.config import get_settings
from app.core.enums import ENUM_LABELS, enum_label
from app.core.format import NOT_SET
from app.core.i18n import t
from app.core.ids import new_id
from app.core.timeutil import to_iso, today_in, utcnow
from app.db.models import (
    BillOfMaterials,
    CatalogItem,
    Client,
    Event,
    GeneratedImage,
    Organization,
    Package,
    PlacedItem,
    Quote,
    Scene,
    Theme,
    Venue,
    VenuePhoto,
)
from app.imaging.color import color_name, is_hex
from app.schemas.common import OrgSettings
from app.services.access import photo_access_level
from app.services.quotes import constants as C
from app.services.quotes.bom import bom_lines, load_brief
from app.services.quotes.labels import area_key, area_name, join_names, unit_label
from app.services.quotes.money import format_bp, format_idr, format_number, format_pct
from app.services.quotes.pdf import (
    BomGroup,
    BomRow,
    PdfImage,
    ProposalArea,
    ProposalDoc,
    ProposalOption,
    build_proposal_pdf,
    prepare_image,
)
from app.storage import get_storage, join_key
from app.storage.failures import log_storage_failure

log = logging.getLogger(__name__)

SECTIONS = ("intro", "concept", "closing")
_MONTHS = {
    "en": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"],
    "id": ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober",
           "November", "Desember"],
}

# ---------------------------------------------------------------------------------------------
# money / quantity filter
# ---------------------------------------------------------------------------------------------
_MONEY_RE = re.compile(
    r"""(?ix)
    \b(?:rp|idr|rupiah|usd|sgd|eur|dollars?)\b
    | [$€£¥]
    | \b\d{1,3}(?:[.,]\d{3})+(?:[.,]\d+)?\b             # 12.500.000 / 12,500,000 / 1.000
    | \b\d+(?:[.,]\d+)?\s*(?:jt|juta|rb|ribu|k|m|miliar|milyar|million|thousand|billion|mn|bn)\b
    | \d+(?:[.,]\d+)?\s*(?:%|persen\b|percent\b)
    | \b(?:harga|biaya|tarif|diskon|potongan|price|cost|costs|fee|fees|discount|budget|anggaran)\b\s*:?\s*\d
    """
)
_QUANTITY_RE = re.compile(
    r"""(?ix)
    \b\d+(?:[.,]\d+)?\s*(?:x\s*)?
    (?:guests?|tamu|undangan|tables?|meja|chairs?|kursi|pcs|pieces?|buah|stems?|tangkai|arrangements?|rangkaian|
       units?|unit|sets?|set|meters?|metres?|meter|m2|m²|sqm|orang|people|pax|persons?|items?|lembar|roll|rol)\b
    """
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_MARKDOWN = re.compile(r"(\*\*|__|`|^[ \t]*#+[ \t]*|^[ \t]*[-*•][ \t]+)", re.MULTILINE)


def has_money_or_quantity(sentence: str) -> bool:
    """True for sentences mentioning money, percentages or counted quantities."""
    return bool(_MONEY_RE.search(sentence) or _QUANTITY_RE.search(sentence))


def clean_section(text: Any, limit: int) -> str:
    """Strip markdown, drop money/quantity sentences, collapse whitespace, cut at *limit* chars (sentence-wise)."""
    if not isinstance(text, str):
        return ""
    text = _MARKDOWN.sub("", text.replace("\r\n", "\n"))
    paragraphs = []
    for block in re.split(r"\n\s*\n", text):
        block = " ".join(block.split())
        if not block:
            continue
        kept = [s for s in _SENTENCE_SPLIT.split(block) if s.strip() and not has_money_or_quantity(s)]
        if kept:
            paragraphs.append(" ".join(kept))
    out: list[str] = []
    length = 0
    for paragraph in paragraphs:
        sentences = _SENTENCE_SPLIT.split(paragraph)
        kept_sentences: list[str] = []
        for sentence in sentences:
            separator = (1 if kept_sentences else 2 if out else 0)
            if length + separator + len(sentence) > limit:
                break
            kept_sentences.append(sentence)
            length += separator + len(sentence)
        if kept_sentences:
            out.append(" ".join(kept_sentences))
        if len(kept_sentences) < len(sentences):
            break
    return "\n\n".join(out).strip()


# ---------------------------------------------------------------------------------------------
# facts (words only) and text generation
# ---------------------------------------------------------------------------------------------
class ProposalTextModel(BaseModel):
    intro: str = Field(default="", max_length=4000)
    concept: str = Field(default="", max_length=6000)
    closing: str = Field(default="", max_length=4000)


def _scrub(text: Any) -> str:
    """Remove money-like and quantity-like fragments from a fact (names such as "Paket 5 juta", "Kursi 300 pcs")."""
    value = " ".join(str(text or "").split())
    value = _QUANTITY_RE.sub("", _MONEY_RE.sub("", value))
    return " ".join(value.split())[:120]


def _theme_name(theme: Theme | None, structured: dict[str, Any], locale: str) -> str:
    if theme is not None and isinstance(theme.name, dict):
        name = theme.name.get(locale) or theme.name.get("en") or theme.name.get("id")
        if name:
            return str(name)
    return str(structured.get("title") or "")


def proposal_facts(
    db: Session, org: Organization, event: Event, scenes: list[Scene], locale: str
) -> dict[str, Any]:
    """Words describing the design (no prices, no quantities, no dates, no client names).

    Option names and the names of private-home venues are left out: they often carry the client's name
    (personal data under UU PDP must not reach the free tier)."""
    venue = db.get(Venue, event.venue_id)
    private_home = venue is not None and venue.venue_type == "home"
    facts: dict[str, Any] = {
        "vendor": _scrub(org.name),
        "event_type": enum_label("EventType", event.event_type, locale).lower(),
        "venue": {
            "name": _scrub(venue.name) if venue is not None and not private_home else "",
            "type": enum_label("VenueType", venue.venue_type, locale) if venue is not None else "",
            "city": _scrub(venue.city) if venue is not None and venue.city else "",
        },
        "options": [],
    }
    for scene in scenes:
        brief, structured = load_brief(db, org.id, scene)
        theme = db.get(Theme, scene.theme_id) if scene.theme_id else None
        if theme is not None and theme.org_id not in (None, org.id):
            theme = None
        data = scene.data if isinstance(scene.data, dict) else {}
        palette_hex = [c for c in (data.get("palette") or []) if isinstance(c, str) and is_hex(c)]
        palette_names: list[str] = []
        for entry in structured.get("palette") or []:
            if isinstance(entry, dict) and entry.get("name"):
                palette_names.append(_scrub(entry["name"]))
            elif isinstance(entry, dict) and is_hex(str(entry.get("hex") or "")):
                palette_names.append(color_name(entry["hex"], locale))
        if not palette_names:
            palette_names = [color_name(h, locale) for h in palette_hex]
        flowers = []
        for flower in structured.get("flowers") or []:
            if isinstance(flower, dict) and flower.get("type") in ENUM_LABELS["FlowerType"]:
                flowers.append(enum_label("FlowerType", flower["type"], locale).lower())
        elements: OrderedDict[str, list[str]] = OrderedDict()
        sources = [data.get("elements"), {k: (v.get("elements") if isinstance(v, dict) else v)
                                          for k, v in (structured.get("zones") or {}).items()}
                   if isinstance(structured.get("zones"), dict) else {}]
        for source in sources:
            if not isinstance(source, dict):
                continue
            for zone, items in source.items():
                if not isinstance(items, list):
                    continue
                for element in items:
                    if isinstance(element, dict) and element.get("element") in ENUM_LABELS["ElementType"]:
                        names = elements.setdefault(area_name(str(zone), locale), [])
                        label = enum_label("ElementType", element["element"], locale).lower()
                        if label not in names:
                            names.append(label)
        placed_ids = [p.catalog_item_id for p in db.scalars(select(PlacedItem).where(PlacedItem.scene_id == scene.id))]
        item_names = []
        if placed_ids:
            for item in db.scalars(select(CatalogItem).where(CatalogItem.id.in_(set(placed_ids)))):
                if item.org_id == org.id and not item.is_concept and item.deleted_at is None:
                    item_names.append(_scrub(item.name))
        facts["options"].append({
            "label": scene.label,
            "theme": _scrub(_theme_name(theme, structured, locale)),
            "mood": structured.get("mood") or (theme.mood if theme is not None else None),
            "style_tags": [_scrub(s) for s in (structured.get("style_tags") or []) if isinstance(s, str)][:8],
            "adat": structured.get("adat") if isinstance(structured.get("adat"), str) else None,
            "palette": list(dict.fromkeys(n for n in palette_names if n))[:7],
            "flowers": list(dict.fromkeys(flowers))[:8],
            "materials": [_scrub(m) for m in (structured.get("materials") or []) if isinstance(m, str)][:8],
            "elements": [{"area": area, "elements": names} for area, names in elements.items()][:10],
            "items": sorted(set(n for n in item_names if n))[:20],
        })
    return facts


def template_text(facts: dict[str, Any], locale: str) -> dict[str, str]:
    """Bilingual fallback text (intro, concept, closing) built from the facts."""
    venue = facts.get("venue") or {}
    venue_name = venue.get("name") or venue.get("type") or ""
    option = (facts.get("options") or [{}])[0]
    palette = join_names(option.get("palette") or [], locale) or t("proposal.template.palette_default", locale)
    theme = option.get("theme") or t("proposal.template.theme_default", locale)
    element_names: list[str] = []
    for entry in option.get("elements") or []:
        for name in entry.get("elements") or []:
            element_names.append(f"{name} ({entry.get('area')})" if entry.get("area") else name)
    elements = join_names(element_names, locale, limit=5)
    items = join_names(option.get("items") or [], locale, limit=6)
    return {
        "intro": t("proposal.template.intro", locale, vendor=facts.get("vendor") or "",
                   event_type=facts.get("event_type") or t("proposal.template.event_default", locale),
                   venue=venue_name),
        "concept": t(
            "proposal.template.concept",
            locale,
            theme=theme,
            palette=palette,
            elements=t("proposal.template.concept_elements", locale, elements=elements) if elements else "",
            items=t("proposal.template.concept_items", locale, items=items) if items else "",
        ),
        "closing": t("proposal.template.closing", locale),
    }


_SYSTEM = (
    "You are the copywriter of an Indonesian wedding and event decorator. You write warm, concise, professional "
    "proposal texts for the decorator's clients. You never mention prices, costs, money, discounts, quantities, "
    "numbers, dates or people's names, and you never invent decor that is not in the facts."
)


def _prompt(facts: dict[str, Any], locale: str) -> str:
    language = "Indonesian (Bahasa Indonesia)" if locale == "id" else "English"
    return (
        f"Write the text of a decor proposal in {language}. Return JSON with exactly these keys:\n"
        "- intro: 2-3 sentences thanking the client and introducing the proposal;\n"
        "- concept: 1-2 short paragraphs describing the design concept (theme, mood, colours, flowers, materials, "
        "decor elements per area and the key decor pieces listed in the facts);\n"
        "- closing: 1-2 sentences inviting the client to confirm or refine the chosen option.\n"
        "Rules: do not mention prices, money, discounts, quantities, numbers, dates or names of people; only use "
        "the decor listed in the facts.\n"
        f"Facts: {json.dumps(facts, ensure_ascii=False)}"
    )


def generate_text(db: Session, org: Organization, event: Event, scenes: list[Scene], locale: str) -> dict[str, Any]:
    """``{"text": {intro, concept, closing}, "source": gemini|template|mixed, "model": str}``."""
    facts = proposal_facts(db, org, event, scenes, locale)
    fallback = template_text(facts, locale)
    generated: dict[str, str] = {}
    model_id = None
    try:
        answer = get_gemini().generate_json(
            model="lite", system=_SYSTEM, prompt=_prompt(facts, locale), schema=ProposalTextModel, org=org,
            temperature=0.6,
        )
        model_id = get_settings().GEMINI_MODEL_LITE
        for section in SECTIONS:
            generated[section] = clean_section(getattr(answer, section, ""), C.PROPOSAL_SECTION_LIMITS[section])
    except LLMUnavailable as exc:
        log.info("proposal text: Gemini unavailable (%s); using the template", exc.reason)
    except Exception:  # noqa: BLE001 - any client failure falls back to the template
        log.warning("proposal text: Gemini call failed; using the template", exc_info=True)
    text = {s: generated.get(s) or fallback[s] for s in SECTIONS}
    from_gemini = [s for s in SECTIONS if generated.get(s)]
    if len(from_gemini) == len(SECTIONS):
        source = "gemini"
    elif from_gemini:
        source = "mixed"
    else:
        source = "template"
    return {"text": text, "source": source, "model": model_id if from_gemini else "template"}


# ---------------------------------------------------------------------------------------------
# document assembly
# ---------------------------------------------------------------------------------------------
def format_date(value: date | None, locale: str) -> str:
    if value is None:
        return ""
    return f"{value.day} {_MONTHS['id' if locale == 'id' else 'en'][value.month - 1]} {value.year}"


def _storage_bytes(key: str | None) -> bytes | None:
    if not key:
        return None
    try:
        return get_storage().get(key)
    except Exception as exc:  # noqa: BLE001 - missing files only drop the image
        log_storage_failure("read", exc)
        return None


def selected_previews(db: Session, org_id: str, scene: Scene) -> OrderedDict[str, GeneratedImage]:
    """photo_id → the area's selected preview (``scene.data.area_previews``), else its latest image."""
    out: OrderedDict[str, GeneratedImage] = OrderedDict()
    data = scene.data if isinstance(scene.data, dict) else {}
    selections = data.get("area_previews") if isinstance(data.get("area_previews"), dict) else {}
    for photo_id, entry in selections.items():
        image_id = entry.get("image_id") if isinstance(entry, dict) else None
        image = db.get(GeneratedImage, image_id) if isinstance(image_id, str) else None
        if image is not None and image.org_id == org_id and image.deleted_at is None and image.photo_id == photo_id:
            out[photo_id] = image
    if out:
        return out
    images = db.scalars(
        select(GeneratedImage)
        .where(GeneratedImage.scene_id == scene.id, GeneratedImage.org_id == org_id, GeneratedImage.deleted_at.is_(None))
        .order_by(GeneratedImage.created_at.desc(), GeneratedImage.id)
    ).all()
    for image in images:
        out.setdefault(image.photo_id, image)
    return out


def _photo_for(db: Session, org_id: str, photo_id: str) -> VenuePhoto | None:
    photo = db.get(VenuePhoto, photo_id)
    if photo is None or photo.deleted_at is not None or photo_access_level(db, org_id, photo) is None:
        return None
    return photo


def _option_areas(db: Session, org_id: str, scene: Scene, locale: str) -> list[ProposalArea]:
    areas = []
    previews = selected_previews(db, org_id, scene)
    photos = {pid: _photo_for(db, org_id, pid) for pid in previews}
    ordered = sorted(previews.items(), key=lambda kv: (photos[kv[0]].sort_order if photos[kv[0]] else 0,
                                                       photos[kv[0]].created_at.isoformat() if photos[kv[0]] else ""))
    for photo_id, image in ordered:
        photo = photos.get(photo_id)
        if photo is None:
            continue
        label = (photo.area_label or "").strip() or photo.shot_type
        preview = prepare_image(_storage_bytes(image.image_key), C.PDF_IMAGE_MAX_SIDE)  # labeled "AI preview"
        before = prepare_image(_storage_bytes(photo.thumb_key or photo.image_key), C.PDF_THUMB_MAX_SIDE)
        areas.append(ProposalArea(name=area_name(label, locale), preview=preview, before=before))
    return areas


def _bom_groups(db: Session, bom: BillOfMaterials, locale: str) -> list[BomGroup]:
    groups: OrderedDict[str, BomGroup] = OrderedDict()
    subtotals: dict[str, int] = {}
    for line in bom_lines(db, bom):
        if line.quantity <= 0:  # a line zeroed by an override is not shown to the client
            continue
        key = area_key(line.area_label)
        group = groups.get(key)
        if group is None:
            group = groups[key] = BomGroup(area_name=area_name(line.area_label, locale), rows=[], subtotal="")
            subtotals[key] = 0
        group.rows.append(BomRow(
            description=line.description,
            quantity=format_number(line.quantity, locale),
            unit=unit_label(line.unit, locale),
            unit_price=format_idr(line.unit_price),
            total=format_idr(line.line_total),
        ))
        subtotals[key] += int(line.line_total)
    for key, group in groups.items():
        group.subtotal = format_idr(subtotals[key])
    return list(groups.values())


def _totals(quote: Quote, package: Package | None, locale: str) -> list[tuple[str, str, bool]]:
    rows: list[tuple[str, str, bool]] = [(t("pdf.proposal.subtotal", locale), format_idr(quote.subtotal), False)]
    if quote.package_discount:
        rows.append((t("pdf.proposal.package_discount", locale, name=package.name if package else NOT_SET),
                     format_idr(-quote.package_discount), False))
    for d in quote.discounts or []:
        if isinstance(d, dict) and int(d.get("amount") or 0):
            label = str(d.get("label") or "")
            if d.get("type") == "pct":
                label = f"{label} ({format_pct(d.get('value') or 0, locale)})"
            rows.append((t("pdf.proposal.discount", locale, label=label), format_idr(-int(d["amount"])), False))
    for f in quote.fees or []:
        if isinstance(f, dict):
            rows.append((t("pdf.proposal.fee", locale, label=str(f.get("label") or "")),
                         format_idr(int(f.get("amount") or 0)), False))
    if quote.tax_rate_bp:
        rows.append((t("pdf.proposal.tax", locale, rate=format_bp(quote.tax_rate_bp, locale)),
                     format_idr(quote.tax_amount), False))
    else:
        rows.append((t("pdf.proposal.no_tax", locale), format_idr(0), False))
    rows.append((t("pdf.proposal.total", locale), format_idr(quote.total), True))
    rows.append((t("pdf.proposal.deposit", locale, pct=format_pct(quote.deposit_pct, locale)),
                 format_idr(quote.deposit_amount), False))
    rows.append((t("pdf.proposal.valid_until", locale), format_date(quote.valid_until, locale), False))
    return rows


def build_document(
    db: Session,
    quote: Quote,
    org: Organization,
    event: Event,
    scenes: list[Scene],
    text: dict[str, str],
    locale: str,
) -> ProposalDoc:
    venue = db.get(Venue, event.venue_id)
    client = db.get(Client, event.client_id)
    bom = db.get(BillOfMaterials, quote.bom_id)
    package = db.get(Package, quote.package_id) if quote.package_id else None
    settings = OrgSettings.from_stored(org.settings)
    logo: PdfImage | None = prepare_image(_storage_bytes(org.logo_key), 600) if org.logo_key else None
    accent = next((c for c in (org.brand_colors or []) if isinstance(c, str) and is_hex(c)), None)
    client_name = ""
    if client is not None and client.erased_at is None and client.deleted_at is None:
        client_name = " & ".join(n for n in (client.name, client.partner_name) if n)
    venue_text = ""
    if venue is not None:
        venue_text = ", ".join(x for x in (venue.name, venue.city) if x)
    cover_rows = [
        (t("pdf.proposal.prepared_for", locale), client_name),
        (t("pdf.proposal.event_type", locale), enum_label("EventType", event.event_type, locale)),
        (t("pdf.proposal.date", locale), format_date(event.event_date, locale)),
        (t("pdf.proposal.venue", locale), venue_text),
        (t("pdf.proposal.guests", locale), format_number(event.guest_count, locale) if event.guest_count else ""),
        (t("pdf.proposal.quote_number", locale), quote.number),
        (t("pdf.proposal.issued", locale), format_date(today_in(org.timezone), locale)),
        (t("pdf.proposal.valid_until", locale), format_date(quote.valid_until, locale)),
    ]
    options = [
        ProposalOption(title=t("pdf.proposal.option", locale, label=s.label, name=s.name or s.label),
                       areas=_option_areas(db, org.id, s, locale))
        for s in scenes
    ]
    vendor_lines = [x for x in (org.address, org.phone, org.email) if x]
    return ProposalDoc(
        locale=locale,
        vendor_name=org.name,
        vendor_lines=vendor_lines,
        logo=logo,
        accent=accent,
        event_name=event.name,
        cover_rows=cover_rows,
        quote_number=quote.number,
        intro=text["intro"],
        concept=text["concept"],
        closing=text["closing"],
        options=options,
        bom_groups=_bom_groups(db, bom, locale) if bom is not None else [],
        totals=_totals(quote, package, locale),
        notes=quote.notes,
        terms=settings.proposal_terms.get(locale) or "",
        disclaimer=t("pdf.proposal.disclaimer", locale),
    )


# ---------------------------------------------------------------------------------------------
# request & job
# ---------------------------------------------------------------------------------------------
def default_scene_ids(db: Session, event: Event, bom: BillOfMaterials | None) -> list[str]:
    if event.approved_scene_id:
        scene = db.get(Scene, event.approved_scene_id)
        if scene is not None and scene.event_id == event.id and scene.deleted_at is None:
            return [scene.id]
    return [bom.scene_id] if bom is not None else []


def lock_quote(db: Session, quote: Quote) -> None:
    """Take the quote's write lock (row lock on PostgreSQL, write lock on SQLite) and reload it, so that a
    read-modify-write of ``Quote.proposal`` cannot overwrite a concurrent one."""
    db.execute(
        update(Quote)
        .where(Quote.id == quote.id)
        .values(share_with_client=Quote.share_with_client)
        .execution_options(synchronize_session=False)
    )
    db.refresh(quote)


def mark_requested(quote: Quote, *, request_id: str, locale: str, scene_ids: list[str], user_id: str) -> None:
    """Set ``Quote.proposal`` to ``queued`` (keeps the previous PDF/text until the new one is ready)."""
    previous = dict(quote.proposal or {})
    quote.proposal = {
        **{k: previous[k] for k in ("text", "model", "source", "pdf_key", "generated_at", "pdf_locale") if k in previous},
        "status": "queued",
        "locale": locale,
        "request_id": request_id,
        "scene_ids": list(scene_ids),
        "requested_at": to_iso(utcnow()),
        "requested_by": user_id,
        "job_id": None,
        "error": None,
    }


def run_proposal_job(db: Session, *, quote_id: str, request_id: str, job_id: str) -> dict[str, Any]:
    """Generate text + PDF for the latest request of *quote_id* (handler body; the caller commits).

    Returns the job result; ``{"superseded": True}`` when a newer request replaced this one.
    Raises ``NotFound`` when the quote or its event disappeared.
    """
    from app.core.errors import NotFound

    quote = db.get(Quote, quote_id)
    if quote is None:
        raise NotFound("quote.not_found")
    if (quote.proposal or {}).get("request_id") != request_id:
        return {"quote_id": quote_id, "superseded": True}
    event = db.get(Event, quote.event_id)
    org = db.get(Organization, quote.org_id)
    if event is None or event.deleted_at is not None or org is None:
        raise NotFound("event.not_found")
    proposal = dict(quote.proposal or {})
    locale = proposal.get("locale") if proposal.get("locale") in ("id", "en") else org.default_locale
    scene_ids = [s for s in (proposal.get("scene_ids") or []) if isinstance(s, str)]
    scenes = [s for s in (db.get(Scene, sid) for sid in scene_ids)
              if s is not None and s.event_id == event.id and s.deleted_at is None]
    result = generate_text(db, org, event, scenes, locale)
    pdf = build_proposal_pdf(build_document(db, quote, org, event, scenes, result["text"], locale))
    stamp = utcnow().strftime("%Y%m%d%H%M%S")
    key = join_key("orgs", org.id, "quotes", quote.id, f"proposal-{locale}-{stamp}-{new_id()[:8]}.pdf")
    storage = get_storage()
    storage.put(key, pdf, "application/pdf")
    lock_quote(db, quote)
    current = dict(quote.proposal or {})
    if current.get("request_id") != request_id:  # superseded while we were rendering
        storage.delete(key)
        return {"quote_id": quote_id, "superseded": True}
    quote.proposal = {
        "status": "ready",
        "locale": locale,
        "pdf_locale": locale,
        "text": result["text"],
        "source": result["source"],
        "model": result["model"],
        "pdf_key": key,
        "generated_at": to_iso(utcnow()),
        "job_id": job_id,
        "request_id": request_id,
        "scene_ids": [s.id for s in scenes],
        "requested_at": current.get("requested_at"),
        "requested_by": current.get("requested_by"),
        "error": None,
        "previous_pdf_key": current.get("pdf_key") if current.get("pdf_key") != key else None,
    }
    return {"quote_id": quote_id, "status": "ready", "source": result["source"], "model": result["model"],
            "pdf_bytes": len(pdf)}


def mark_failed(db: Session, *, quote_id: str, request_id: str, job_id: str, code: str) -> None:
    quote = db.get(Quote, quote_id)
    if quote is None:
        return
    lock_quote(db, quote)
    if (quote.proposal or {}).get("request_id") != request_id:
        return
    quote.proposal = {**dict(quote.proposal or {}), "status": "failed", "job_id": job_id,
                      "error": {"code": code, "at": to_iso(utcnow())}}


def cleanup_previous_pdf(db: Session, quote_id: str) -> None:
    """Delete the PDF replaced by the latest generation (after the new state was committed)."""
    quote = db.get(Quote, quote_id)
    if quote is None:
        return
    lock_quote(db, quote)
    proposal = dict(quote.proposal or {})
    old = proposal.get("previous_pdf_key")
    if old and old != proposal.get("pdf_key"):
        try:
            get_storage().delete(old)
        except Exception:  # noqa: BLE001 - best effort
            log.warning("could not delete the previous proposal PDF of quote %s", quote_id)
        proposal.pop("previous_pdf_key", None)
        quote.proposal = proposal


def public_proposal(db: Session, event_id: str, locale: str | None = None) -> dict[str, Any] | None:
    """Latest ready proposal of *event_id* shared with the client (for the share page, B7):
    ``{quote_id, number, locale, text, pdf_url, generated_at}`` or ``None``. URLs are signed."""
    quotes = db.scalars(
        select(Quote)
        .where(Quote.event_id == event_id, Quote.share_with_client.is_(True))
        .order_by(Quote.updated_at.desc(), Quote.id)
    ).all()
    for quote in quotes:
        proposal = quote.proposal or {}
        if proposal.get("status") == "ready" and proposal.get("pdf_key"):
            return {
                "quote_id": quote.id,
                "number": quote.number,
                "locale": proposal.get("locale"),
                "text": proposal.get("text"),
                "pdf_url": get_storage().url(proposal["pdf_key"]),
                "generated_at": proposal.get("generated_at"),
            }
    return None


__all__ = [
    "ProposalTextModel",
    "build_document",
    "clean_section",
    "cleanup_previous_pdf",
    "default_scene_ids",
    "format_date",
    "generate_text",
    "has_money_or_quantity",
    "lock_quote",
    "mark_failed",
    "mark_requested",
    "proposal_facts",
    "public_proposal",
    "run_proposal_job",
    "selected_previews",
    "template_text",
]
