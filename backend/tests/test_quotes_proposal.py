"""B8 proposal (DV-FR-61): job ``quote.proposal`` — Gemini *lite* text through a fake SDK client (prompt without
prices or quantities, money sentences stripped), bilingual template fallback, the PDF (valid, extractable text,
previews with "before" photos, BOM, totals, terms, disclaimer, page numbers), superseding, failures, roles."""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pytest
from conftest import API
from google.genai import types
from test_quotes_support import (
    create_bom,
    jpeg,
    make_brief,
    make_item,
    make_world,
    pdf_image_count,
    pdf_text,
    place,
    store,
)

from app.core.config import reset_settings
from app.db.models import GeneratedImage, Job, Organization, Quote

# ---------------------------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------------------------


class FakeModels:
    def __init__(self, answers: list[Any]) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, *, model: str, contents: list[Any], config: Any) -> Any:
        self.calls.append({"model": model, "contents": contents, "config": config})
        answer = self.answers.pop(0) if self.answers else None
        if isinstance(answer, BaseException):
            raise answer
        text = json.dumps(answer) if isinstance(answer, dict) else str(answer)
        return types.GenerateContentResponse(candidates=[types.Candidate(
            content=types.Content(role="model", parts=[types.Part.from_text(text=text)]), finish_reason="STOP")])

    def prompt_text(self) -> str:
        out = []
        for call in self.calls:
            for content in call["contents"]:
                for part in getattr(content, "parts", None) or []:
                    if getattr(part, "text", None):
                        out.append(part.text)
            out.append(str(getattr(call["config"], "system_instruction", "")))
        return "\n".join(out)


@pytest.fixture
def fake_gemini(monkeypatch):
    from app.ai.gemini.client import GeminiClient, reset_gemini

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    reset_settings()
    holder: dict[str, FakeModels] = {}

    def install(*answers: Any) -> FakeModels:
        models = FakeModels(list(answers))
        holder["models"] = models
        fake = type("FakeClient", (), {"models": models})()
        reset_gemini(GeminiClient(client_factory=lambda key: fake, sleep=lambda s: None))
        return models

    yield install
    reset_gemini()


@pytest.fixture
def world(client, db, owner):
    """Approved option with a selected preview per area, priced items, org terms and brand colour."""
    org = db.get(Organization, owner.org_id)
    org.settings = {**org.settings, "proposal_terms": {"en": "Payment within 7 days of signing.",
                                                       "id": "Pembayaran dalam 7 hari setelah tanda tangan."}}
    org.brand_colors = ["#B3001B"]
    org.address = "Jl. Melati No. 1, Jakarta"
    w = make_world(db, owner.org_id, guest_count=300, client_name="Ayu Lestari")
    w.event.name = "Pernikahan Ayu & Budi"
    centerpiece = make_item(db, owner.org_id, "Centerpiece Mawar", rule="per_table", price=100_000)
    arch = make_item(db, owner.org_id, "Red Rose Arch", price=2_500_000)
    place(db, w.scene, centerpiece, photo=w.photos["pelaminan"])
    place(db, w.scene, arch, photo=w.photos["aisle"])
    make_brief(db, owner.org_id, w.scene, {
        "title": "Red Romance", "palette": [{"hex": "#B3001B", "role": "primary", "name": "Merah mawar"},
                                            {"hex": "#D4AF37", "role": "metallic"}],
        "flowers": [{"type": "rose", "density": "high"}], "materials": ["velvet"],
        "zones": {"pelaminan": {"elements": [{"element": "backdrop", "params": {}, "catalog_item_ids": []}]}},
    })
    previews = {}
    for index, photo in enumerate(w.photos.values()):
        store(photo.image_key, jpeg((30 * index, 90, 140)))
        image = GeneratedImage(org_id=owner.org_id, photo_id=photo.id, scene_id=w.scene.id, kind="preview",
                               image_key=store(f"orgs/{owner.org_id}/previews/p{index}/labeled.jpg",
                                                jpeg((200, 20 + 60 * index, 40))),
                               clean_key=f"orgs/{owner.org_id}/previews/p{index}/clean.jpg", width=320, height=240,
                               label_applied=True)
        db.add(image)
        db.flush()
        previews[photo.id] = {"image_id": image.id, "set_at": "2026-10-01T00:00:00Z", "set_by": owner.user_id}
    data = dict(w.scene.data)
    data["area_previews"] = previews
    w.scene.data = data
    db.commit()
    w.bom = create_bom(client, owner, w.event.id).json()
    response = client.post(f"{API}/quotes", json={"bom_id": w.bom["id"]}, headers=owner.headers)
    assert response.status_code == 201, response.text
    w.quote = response.json()
    return w


def _generate(client: Any, actor: Any, quote_id: str, **body: Any) -> Any:
    return client.post(f"{API}/quotes/{quote_id}/proposal", json=body or None, headers=actor.headers)


def _pdf(client: Any, url: str) -> bytes:
    response = client.get(url)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/pdf")
    return response.content


# ---------------------------------------------------------------------------------------------
# template fallback (no Gemini key)
# ---------------------------------------------------------------------------------------------
def test_template_proposal_pdf_in_indonesian(client, db, owner, world):
    response = _generate(client, owner, world.quote["id"], locale="id", share_with_client=True)
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["job"]["type"] == "quote.proposal" and body["job"]["status"] == "succeeded"
    assert body["proposal"]["status"] == "ready" and body["proposal"]["job_id"] == body["job"]["id"]

    proposal = client.get(f"{API}/quotes/{world.quote['id']}/proposal", headers=owner.headers).json()
    assert proposal["status"] == "ready" and proposal["locale"] == "id" and proposal["source"] == "template"
    assert proposal["model"] == "template" and proposal["share_with_client"] is True
    assert proposal["scene_ids"] == [world.scene.id] and proposal["generated_at"]
    text = proposal["text"]
    assert "Dekorasi Melati" in text["intro"] and "Ballroom Melati" in text["intro"]
    assert "Red Romance" in text["concept"] and "merah mawar" in text["concept"].lower()
    assert "Red Rose Arch" in text["concept"] and text["closing"]
    assert proposal["pdf_url"].startswith("/files/") and "dl=" in proposal["pdf_download_url"]

    pdf = _pdf(client, proposal["pdf_url"])
    assert pdf.startswith(b"%PDF")
    content = pdf_text(pdf)
    for expected in (
        "Proposal dekorasi", "Pernikahan Ayu & Budi", world.quote["number"], "Dekorasi Melati", "Konsep kami",
        "Pratinjau desain", "Pratinjau AI", "Sebelum (foto venue)", "Centerpiece Mawar", "Red Rose Arch",
        "Rp 3.000.000", "Rp 2.500.000", "Subtotal", "PPN 11%", "Rp 605.000", "Rp 6.105.000", "Uang muka (30%)",
        "Berlaku hingga", "Pembayaran dalam 7 hari setelah tanda tangan.", "Halaman 1 dari",
        "Ayu Lestari", "Jl. Melati No. 1, Jakarta",
    ):
        assert expected in content, expected
    assert "Pratinjau AI adalah ilustrasi; dekorasi akhir dapat berbeda." in content
    assert pdf_image_count(pdf) >= 4  # 2 areas × (preview + before)

    from app.services.quotes.proposal import public_proposal

    shared = public_proposal(db, world.event.id)
    assert shared["quote_id"] == world.quote["id"] and shared["pdf_url"].startswith("/files/")
    db.expire_all()
    quote = db.get(Quote, world.quote["id"])
    assert quote.share_with_client and quote.proposal["pdf_key"].startswith(f"orgs/{owner.org_id}/quotes/{quote.id}/")
    assert "pdf_key" not in json.dumps(proposal)  # storage keys never leave the API


def test_english_proposal_and_regeneration_replaces_the_pdf(client, db, owner, world):
    org = db.get(Organization, owner.org_id)
    org.logo_key = store(f"orgs/{owner.org_id}/logo.png", jpeg((10, 200, 10), (200, 80)))
    db.commit()
    first = _generate(client, owner, world.quote["id"], locale="en").json()["proposal"]
    db.expire_all()
    first_key = db.get(Quote, world.quote["id"]).proposal["pdf_key"]
    first_pdf = _pdf(client, first["pdf_url"])
    assert pdf_image_count(first_pdf) >= 5  # logo + 2 areas × (preview + before)
    content = pdf_text(first_pdf)
    for expected in ("Decor proposal", "Our concept", "AI preview", "Before (venue photo)", "VAT (PPN 11%)",
                     "Payment within 7 days of signing.", "Page 1 of",
                     "AI previews are illustrations; the final decor may vary."):
        assert expected in content, expected
    assert "Thank you for considering Dekorasi Melati" in first["text"]["intro"]

    second = _generate(client, owner, world.quote["id"]).json()["proposal"]  # request locale (id)
    assert second["locale"] == "id" and second["status"] == "ready"
    from app.storage import get_storage

    db.expire_all()
    new_key = db.get(Quote, world.quote["id"]).proposal["pdf_key"]
    assert new_key != first_key and get_storage().exists(new_key) and not get_storage().exists(first_key)


def test_without_previews_the_pdf_still_renders(client, db, owner):
    w = make_world(db, owner.org_id)
    item = make_item(db, owner.org_id, "Gerbang", price=1_000_000)
    place(db, w.scene, item, photo=w.photos["aisle"])
    db.commit()
    bom = create_bom(client, owner, w.event.id).json()
    quote = client.post(f"{API}/quotes", json={"bom_id": bom["id"]}, headers=owner.headers).json()
    proposal = _generate(client, owner, quote["id"], locale="en").json()["proposal"]
    content = pdf_text(_pdf(client, proposal["pdf_url"]))
    assert "No previews have been selected for this option yet." in content and "Gerbang" in content


# ---------------------------------------------------------------------------------------------
# Gemini (fake SDK client)
# ---------------------------------------------------------------------------------------------
def test_gemini_text_is_validated_and_the_prompt_has_no_prices(client, db, owner, world, fake_gemini):
    models = fake_gemini({
        "intro": "Terima kasih atas kepercayaan Anda. Paket ini hanya Rp 50.000.000 untuk Anda!",
        "concept": "Konsep merah elegan dengan mawar dan beludru. Kami menyiapkan 300 kursi untuk tamu. "
                   "Nikmati diskon 10% bulan ini.\n\nAisle dihiasi lengkungan mawar merah.",
        "closing": "Kami menantikan kabar baik dari Anda.",
    })
    proposal = _generate(client, owner, world.quote["id"], locale="id").json()["proposal"]
    assert proposal["source"] == "gemini" and proposal["model"] == "gemini-3.5-flash-lite"
    assert proposal["text"] == {
        "intro": "Terima kasih atas kepercayaan Anda.",
        "concept": "Konsep merah elegan dengan mawar dan beludru.\n\nAisle dihiasi lengkungan mawar merah.",
        "closing": "Kami menantikan kabar baik dari Anda.",
    }
    assert models.calls[0]["model"] == "gemini-3.5-flash-lite"
    prompt = models.prompt_text()
    assert "Red Rose Arch" in prompt and "Merah mawar" in prompt and "Ballroom Melati" in prompt
    for forbidden in ("Rp", "IDR", "2500000", "2.500.000", "100000", "300", "Ayu", "Budi", "2027"):
        assert forbidden not in prompt, forbidden
    content = pdf_text(_pdf(client, proposal["pdf_url"]))
    assert "Terima kasih atas kepercayaan Anda." in content and "50.000.000" not in content


def test_gemini_sections_with_only_money_fall_back_to_the_template(client, owner, world, fake_gemini):
    fake_gemini({"intro": "Total biaya Rp 6.105.000 sudah termasuk PPN.", "concept": "Konsep merah yang hangat.",
                 "closing": "Harga: 6.105.000 rupiah."})
    proposal = _generate(client, owner, world.quote["id"], locale="id").json()["proposal"]
    assert proposal["source"] == "mixed"
    assert proposal["text"]["concept"] == "Konsep merah yang hangat."
    assert "Dekorasi Melati" in proposal["text"]["intro"]  # template intro
    assert "6.105.000" not in json.dumps(proposal["text"])


def test_gemini_errors_fall_back_to_the_template(client, owner, world, fake_gemini):
    from google.genai import errors as genai_errors

    fake_gemini(genai_errors.ClientError(400, {"error": {"code": 400, "message": "bad", "status": "X"}}))
    proposal = _generate(client, owner, world.quote["id"], locale="en").json()["proposal"]
    assert proposal["status"] == "ready" and proposal["source"] == "template"


def test_gemini_disabled_by_the_organization_uses_the_template(client, db, owner, world, fake_gemini):
    models = fake_gemini({"intro": "x", "concept": "y", "closing": "z"})
    org = db.get(Organization, owner.org_id)
    org.settings = {**org.settings, "gemini_mode": "off"}
    db.commit()
    proposal = _generate(client, owner, world.quote["id"]).json()["proposal"]
    assert proposal["source"] == "template" and models.calls == []


# ---------------------------------------------------------------------------------------------
# text validation units
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("sentence", [
    "Paketnya Rp 25 juta saja.", "Harga IDR 1,500,000 per meja.", "Biaya total 12.500.000.", "Only 5 million rupiah.",
    "Diskon 15% untuk Anda.", "We prepare 300 chairs.", "Ada 30 meja tamu.", "Sebanyak 1.260 tangkai mawar.",
    "It costs $2,000.", "Harga: 5000", "Uses 120 stems of roses.", "Anggaran 10 jt sudah cukup.",
])
def test_money_and_quantity_sentences_are_detected(sentence):
    from app.services.quotes.proposal import has_money_or_quantity

    assert has_money_or_quantity(sentence)


@pytest.mark.parametrize("sentence", [
    "Konsep merah elegan dengan mawar.", "The aisle is framed by two rose arches.", "Tema Jawa modern yang hangat.",
    "Your 2027 celebration will glow.", "Lighting in warm amber tones.",
])
def test_clean_sentences_are_kept(sentence):
    from app.services.quotes.proposal import clean_section, has_money_or_quantity

    assert not has_money_or_quantity(sentence)
    assert clean_section(sentence, 500) == sentence


def test_clean_section_strips_markdown_and_limits_length():
    from app.services.quotes.proposal import clean_section

    text = "**Konsep** merah. Harga Rp 5.000.000.\n\n- Mawar segar di pelaminan. Kedua.\n\n" + "Kalimat panjang. " * 100
    cleaned = clean_section(text, 120)
    assert cleaned.startswith("Konsep merah.\n\nMawar segar di pelaminan. Kedua.")
    assert len(cleaned) <= 120 and "Rp" not in cleaned and "**" not in cleaned
    assert clean_section(None, 100) == "" and clean_section("Rp 1.000", 100) == ""


def test_template_text_in_both_languages():
    from app.services.quotes.proposal import template_text

    facts = {"vendor": "Dekorasi Melati", "event_type": "wedding", "venue": {"name": "Hotel Mulia"},
             "options": [{"theme": "Red Romance", "palette": ["red", "gold"],
                          "elements": [{"area": "Pelaminan", "elements": ["backdrop"]}], "items": ["Arch"]}]}
    en = template_text(facts, "en")
    assert en["intro"].startswith("Thank you for considering Dekorasi Melati for your wedding at Hotel Mulia.")
    assert en["concept"] == ("The concept \"Red Romance\" brings together red and gold. The design dresses backdrop "
                             "(Pelaminan). Key pieces include Arch.")
    facts["event_type"] = "pernikahan"
    assert "merah" not in template_text(facts, "id")["concept"] and "Konsep \"Red Romance\"" in template_text(facts, "id")["concept"]
    empty = template_text({"options": []}, "id")
    assert empty["concept"].startswith("Konsep \"Dekorasi khas\" memadukan palet warna yang serasi.")


# ---------------------------------------------------------------------------------------------
# job semantics
# ---------------------------------------------------------------------------------------------
def test_only_the_latest_request_writes_its_result(client, db, owner, world):
    from app.services.quotes.proposal import mark_requested, run_proposal_job

    quote = db.get(Quote, world.quote["id"])
    mark_requested(quote, request_id="r-old", locale="id", scene_ids=[world.scene.id], user_id=owner.user_id)
    db.commit()
    mark_requested(quote, request_id="r-new", locale="en", scene_ids=[world.scene.id], user_id=owner.user_id)
    db.commit()
    assert run_proposal_job(db, quote_id=quote.id, request_id="r-old", job_id="j1") == {
        "quote_id": quote.id, "superseded": True}
    result = run_proposal_job(db, quote_id=quote.id, request_id="r-new", job_id="j2")
    db.commit()
    assert result["status"] == "ready" and quote.proposal["locale"] == "en" and quote.proposal["job_id"] == "j2"


def test_failed_generation_is_recorded(client, db, owner, world):
    from app.core.timeutil import utcnow
    from app.jobs import enqueue
    from app.services.quotes.proposal import mark_requested

    quote = db.get(Quote, world.quote["id"])
    mark_requested(quote, request_id="r1", locale="id", scene_ids=[], user_id=owner.user_id)
    world.event.deleted_at = utcnow()
    db.commit()
    job = enqueue(db, "quote.proposal", {"quote_id": quote.id, "request_id": "r1"}, org_id=owner.org_id,
                  entity=("quote", quote.id))
    assert job.status == "failed" and job.error["code"] == "event.not_found"
    db.expire_all()
    stored = db.get(Quote, quote.id).proposal
    assert stored["status"] == "failed" and stored["error"]["code"] == "event.not_found" and stored["job_id"] == job.id
    bad = enqueue(db, "quote.proposal", {"quote_id": quote.id}, org_id=owner.org_id)
    assert bad.status == "failed" and bad.error["code"] == "quote.not_found"


def test_proposal_status_before_generation(client, owner, world):
    body = client.get(f"{API}/quotes/{world.quote['id']}/proposal", headers=owner.headers).json()
    assert body["status"] == "none" and body["pdf_url"] is None and body["text"] is None and body["job_id"] is None


def test_scene_selection_validation(client, db, owner, other_org, world):
    from conftest import orm_scene

    option_b = orm_scene(db, world.event, label="B", name="Opsi B")
    other_scene = make_world(db, owner.org_id).scene
    foreign = make_world(db, other_org.org_id).scene
    db.commit()
    url = f"{API}/quotes/{world.quote['id']}/proposal"
    body = client.post(url, json={"scene_ids": [option_b.id, world.scene.id, option_b.id]}, headers=owner.headers).json()
    assert body["proposal"]["scene_ids"] == [option_b.id, world.scene.id]
    response = client.post(url, json={"scene_ids": [other_scene.id]}, headers=owner.headers)
    assert response.status_code == 422 and response.json()["error"]["code"] == "bom.scene_not_in_event"
    response = client.post(url, json={"scene_ids": [foreign.id]}, headers=owner.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "scene.not_found"
    assert client.post(url, json={"locale": "fr"}, headers=owner.headers).status_code == 422


@pytest.mark.parametrize(("role", "post", "get"), [("designer", 403, 200), ("sales", 202, 200), ("crew", 403, 403)])
def test_roles(client, owner, make_member, world, role, post, get):
    member = make_member(role)
    assert _generate(client, member, world.quote["id"]).status_code == post
    assert client.get(f"{API}/quotes/{world.quote['id']}/proposal", headers=member.headers).status_code == get


def test_cross_org_is_404(client, other_org, world):
    response = _generate(client, other_org, world.quote["id"])
    assert response.status_code == 404 and response.json()["error"]["code"] == "quote.not_found"
    response = client.get(f"{API}/quotes/{world.quote['id']}/proposal", headers=other_org.headers)
    assert response.status_code == 404


def test_job_is_linked_to_the_quote(client, db, owner, world):
    job_id = _generate(client, owner, world.quote["id"]).json()["job"]["id"]
    job = db.get(Job, job_id)
    assert job.entity_type == "quote" and job.entity_id == world.quote["id"] and job.org_id == owner.org_id
    assert job.result["status"] == "ready" and job.result["source"] == "template"


def test_pdf_images_are_downscaled(client, db, owner, world):
    from app.services.quotes.pdf import prepare_image

    big = np.zeros((3000, 4000, 3), np.uint8)
    from app.imaging.io import encode_png

    img = prepare_image(encode_png(big), 1400)
    assert img is not None and max(img.width, img.height) == 1400 and img.data[:3] == b"\xff\xd8\xff"
    assert prepare_image(b"not an image", 100) is None and prepare_image(None, 100) is None
