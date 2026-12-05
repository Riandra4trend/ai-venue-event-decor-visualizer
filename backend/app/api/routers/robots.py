from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

API_PREFIX = ""
ROBOTS_TXT = "User-agent: *\nDisallow: /\n"

router = APIRouter(tags=["meta"], include_in_schema=False)


@router.get("/robots.txt", response_class=PlainTextResponse)
def robots_txt() -> PlainTextResponse:
    return PlainTextResponse(ROBOTS_TXT)
