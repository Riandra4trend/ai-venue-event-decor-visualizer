"""Shared helpers for the B1 venue tests (no tests here).

* :func:`analysis_stub` temporarily replaces the ``photo.analyze`` handler (owned by B2) with a recorder so that
  the venue tests are fast and independent of the space-understanding package – the real handler (if any) is
  restored afterwards.
* :func:`record_rights` / :func:`grant` set photo rights (reuse allowed) and share a venue.
"""

from __future__ import annotations

import io
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import numpy as np
from PIL import Image

API = "/api/v1"


@contextmanager
def analysis_stub() -> Iterator[list[dict[str, Any]]]:
    from app.jobs import registry

    registry.autodiscover()
    original = registry.get_handler("photo.analyze")
    calls: list[dict[str, Any]] = []

    def stub(ctx: Any) -> dict[str, Any]:
        calls.append(
            {
                "payload": dict(ctx.payload),
                "job_id": ctx.job_id,
                "org_id": ctx.org_id,
                "entity": (ctx.entity_type, ctx.entity_id),
            }
        )
        return {"stub": True}

    registry.unregister_handler("photo.analyze")
    registry.register_handler("photo.analyze", stub)
    try:
        yield calls
    finally:
        registry.unregister_handler("photo.analyze")
        if original is not None:
            registry.register_handler("photo.analyze", original)


def record_rights(client: Any, actor: Any, venue_id: str, **fields: Any) -> dict[str, Any]:
    body = {"owner_name": "Hotel Melati", "owner_type": "venue", "license": "permission", "reuse_allowed": True}
    body.update(fields)
    response = client.patch(f"{API}/venues/{venue_id}/rights", json=body, headers=actor.headers)
    assert response.status_code == 200, response.text
    return response.json()


def grant(client: Any, owner: Any, venue_id: str, grantee: Any, permission: str = "view") -> dict[str, Any]:
    """Record reuse rights (if needed) and share *venue_id* with *grantee*'s organization."""
    venue = client.get(f"{API}/venues/{venue_id}", headers=owner.headers).json()
    if not venue["photo_rights"]["reuse_allowed"]:
        record_rights(client, owner, venue_id)
    response = client.post(
        f"{API}/venues/{venue_id}/shares",
        json={"org_id": grantee.org_id, "permission": permission},
        headers=owner.headers,
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def image_bytes(rgb: np.ndarray, fmt: str = "JPEG", **save: Any) -> bytes:
    buffer = io.BytesIO()
    Image.fromarray(rgb).save(buffer, format=fmt, **save)
    return buffer.getvalue()


def decode(data: bytes) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(data)).convert("RGB"))
