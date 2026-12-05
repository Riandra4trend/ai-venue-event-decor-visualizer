"""Create missing tables and run the start-up hooks: ``python -m app.scripts.init_db``.

The API does this automatically in development/test. Production normally runs ``alembic upgrade head``;
this script is the bootstrap path for a fresh database when no migrations exist yet (it never drops or
alters existing tables). It imports the routers first so that every ``@on_startup`` hook is registered.
"""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    from app.core.config import get_settings
    from app.core.hooks import run_startup_hooks
    from app.core.logging import setup_logging
    from app.db.session import init_db
    from app.main import create_app

    settings = get_settings()
    setup_logging(settings.LOG_LEVEL, settings.LOG_FORMAT, env=settings.ENV)
    app = create_app()  # imports routers/services → registers start-up hooks
    errors = getattr(app.state, "router_import_errors", {}) or {}
    for module, error in sorted(errors.items()):
        print(f"warning: router module failed to import: {module}: {error}", file=sys.stderr)
    init_db()
    results = run_startup_hooks()
    failed = {name: result for name, result in results.items() if result != "ok"}
    for name, result in sorted(failed.items()):
        print(f"start-up hook {name}: {result}", file=sys.stderr)
    print(f"database ready ({len(results)} start-up hook(s), {len(failed)} failed)")
    return 1 if failed else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
