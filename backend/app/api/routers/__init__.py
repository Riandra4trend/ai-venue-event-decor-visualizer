"""API routers – one module per feature, each exporting ``router`` (an ``APIRouter``).

``create_app`` includes every module of this package automatically (sorted by module name) under the
``/api/v1`` prefix. Declare paths relative to it (``@router.get("/venues")``). A module may set
``API_PREFIX`` to override the prefix (the health check uses ``"/api"``); routers whose paths already
start with ``/api`` are included unchanged.

Conventions (ARCHITECTURE §3): Pydantic ``response_model`` on every endpoint, unique function names
(they become the OpenAPI ``operation_id``), ``tags=[<feature>]``.
"""
