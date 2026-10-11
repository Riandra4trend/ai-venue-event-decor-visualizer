"""``GET /files/{key}`` – serves stored objects behind signed, expiring URLs (ARCHITECTURE §2.7).

URL format: ``/files/{key}?exp={unix}&sig={b64url(hmac_sha256(SECRET_KEY, f"{key}|{exp}|{dl or ''}"))}[&dl=name]``.

Checks, in order: key syntax (400 ``files.invalid_key`` – blocks traversal), signature
(403 ``files.bad_signature``), expiry (403 ``files.expired``), existence (404 ``files.not_found``).
Responses carry the correct ``Content-Type``, ``Cache-Control: private, max-age=<remaining>``,
``X-Content-Type-Options: nosniff`` and – when ``dl`` is present – ``Content-Disposition: attachment``.
Local files are streamed with range support (``FileResponse``).

Stored files are served from the API origin, which in production usually is the app's origin. To keep a
stored document from ever running script there, every response except PDFs (browser PDF viewers refuse
sandboxed documents) carries a sandboxing ``Content-Security-Policy``, and active formats (HTML, SVG, XML,
JavaScript) are always sent as attachments.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, Response

from app.core.errors import Forbidden
from app.core.security import verify_file_signature
from app.core.timeutil import unix_now
from app.storage import get_storage, guess_content_type, validate_key

router = APIRouter(tags=["files"])

_UNSAFE_FILENAME = re.compile(r'[\x00-\x1f\x7f"\\/:*?<>|;]+')
#: Opened directly in a tab, a stored file renders as an inert document (no script, no plugins, no forms).
SANDBOX_CSP = (
    "default-src 'none'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'unsafe-inline'; sandbox"
)
#: Formats that can execute script when rendered: always downloaded, never displayed inline.
_ACTIVE_TYPES = frozenset(
    {
        "text/html",
        "application/xhtml+xml",
        "image/svg+xml",
        "text/xml",
        "application/xml",
        "text/javascript",
        "application/javascript",
        "application/ecmascript",
        "text/ecmascript",
    }
)


def _security_headers(headers: dict[str, str], media_type: str, key: str) -> None:
    base = media_type.split(";", 1)[0].strip().lower()
    if base != "application/pdf":
        headers["Content-Security-Policy"] = SANDBOX_CSP
    if base in _ACTIVE_TYPES and "Content-Disposition" not in headers:
        headers["Content-Disposition"] = content_disposition(key.rsplit("/", 1)[-1])


def content_disposition(filename: str, disposition: str = "attachment") -> str:
    """RFC 6266 header value with an ASCII fallback and a UTF-8 ``filename*``."""
    cleaned = _UNSAFE_FILENAME.sub("_", filename).strip(" .") or "download"
    cleaned = cleaned[:150]
    ascii_name = unicodedata.normalize("NFKD", cleaned).encode("ascii", "ignore").decode("ascii")
    ascii_name = re.sub(r"[^A-Za-z0-9 ._\-()\[\]&+,=@!#$'~]+", "_", ascii_name)
    ascii_name = re.sub(r"\s+", " ", ascii_name).strip(" .") or "download"
    return f"{disposition}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(cleaned, safe='')}"


@router.get(
    "/{key:path}",
    response_class=Response,
    responses={
        200: {"description": "File content", "content": {"application/octet-stream": {}}},
        400: {"description": "Invalid key"},
        403: {"description": "Bad signature or expired link"},
        404: {"description": "File not found"},
    },
)
def get_file(
    request: Request,
    key: str,
    exp: Annotated[str | None, Query(max_length=20)] = None,
    sig: Annotated[str | None, Query(max_length=128)] = None,
    dl: Annotated[str | None, Query(max_length=255)] = None,
) -> Response:
    """Serve a stored file referenced by a signed URL."""
    validate_key(key)
    try:
        expires = int(exp) if exp is not None else None
    except ValueError:
        expires = None
    download_name = dl or None
    if expires is None or not verify_file_signature(key, expires, sig, download_name):
        raise Forbidden("files.bad_signature")
    remaining = expires - unix_now()
    if remaining <= 0:
        raise Forbidden("files.expired")

    storage = get_storage()
    headers = {
        "Cache-Control": f"private, max-age={remaining}",
        "X-Content-Type-Options": "nosniff",
    }
    if download_name:
        headers["Content-Disposition"] = content_disposition(download_name)

    content_type_fn = getattr(storage, "content_type", None)
    path = storage.local_path(key)
    if path is not None:
        media_type = content_type_fn(key) if callable(content_type_fn) else guess_content_type(key)
        _security_headers(headers, media_type, key)
        return FileResponse(path, media_type=media_type, headers=headers)
    data = storage.get(key)  # raises NotFound("files.not_found")
    media_type = content_type_fn(key) if callable(content_type_fn) else guess_content_type(key, data[:16])
    _security_headers(headers, media_type, key)
    if request.method == "HEAD":
        headers["Content-Length"] = str(len(data))
        return Response(status_code=200, media_type=media_type, headers=headers)
    return Response(content=data, media_type=media_type, headers=headers)


# HEAD shares the implementation but stays out of the OpenAPI schema (one operation id per route).
router.add_api_route("/{key:path}", get_file, methods=["HEAD"], include_in_schema=False, name="head_file")


__all__ = ["content_disposition", "router"]
