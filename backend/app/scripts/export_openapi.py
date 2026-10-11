"""Export the OpenAPI document: ``python -m app.scripts.export_openapi [out] [--allow-partial]``.

Default output: ``docs/openapi.json`` in the repository root (the frontend generates
``src/api/schema.d.ts`` from it). Fails (exit code 1) when a router module could not be imported, unless
``--allow-partial`` is given, so an incomplete schema is never published silently. Duplicate operation ids
also fail the export.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any


def build_openapi() -> tuple[dict[str, Any], dict[str, str]]:
    """Create the app and return ``(openapi_dict, router_import_errors)``."""
    from app.main import create_app

    app = create_app()
    return app.openapi(), dict(getattr(app.state, "router_import_errors", {}) or {})


def duplicate_operation_ids(spec: dict[str, Any]) -> list[str]:
    ids = [
        op.get("operationId")
        for path in spec.get("paths", {}).values()
        for method, op in path.items()
        if isinstance(op, dict) and method.lower() in {"get", "put", "post", "delete", "patch", "options", "head"}
    ]
    return sorted(i for i, n in Counter(ids).items() if i and n > 1)


def main(argv: list[str] | None = None) -> int:
    from app.core.config import REPO_DIR

    parser = argparse.ArgumentParser(description="Export the Decor Visualizer OpenAPI schema")
    parser.add_argument("out", nargs="?", default=str(REPO_DIR / "docs" / "openapi.json"), help="output file")
    parser.add_argument("--allow-partial", action="store_true", help="write even if some routers failed to load")
    args = parser.parse_args(argv)

    spec, errors = build_openapi()
    if errors:
        for module, error in sorted(errors.items()):
            print(f"router import failed: {module}: {error}", file=sys.stderr)
        if not args.allow_partial:
            print("refusing to export an incomplete schema (use --allow-partial)", file=sys.stderr)
            return 1
    duplicates = duplicate_operation_ids(spec)
    if duplicates:
        print(f"duplicate operation ids: {', '.join(duplicates)}", file=sys.stderr)
        return 1

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(spec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, out)
    print(f"wrote {out} ({len(spec.get('paths', {}))} paths)")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
