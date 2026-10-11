"""Create or update a user from the command line.

Examples::

    # new user + new organization (user becomes owner)
    python -m app.scripts.create_user --email ayu@example.com --full-name "Ayu" --org-name "Dekorasi Melati"
    # add an existing/new user to an existing organization with a role
    python -m app.scripts.create_user --email budi@example.com --org-id <id> --role designer
    # platform administrator, reset password
    python -m app.scripts.create_user --email admin@example.com --superadmin --reset-password

The password comes from ``--password``, the ``DV_PASSWORD`` environment variable, an interactive prompt
(TTY) or – when none is available – is generated and printed once. In development/test the tables are
created if needed; production databases must be migrated first.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.enums import OrgKind, Role
from app.core.errors import AppError
from app.core.ids import slugify
from app.core.security import generate_password, hash_password, validate_password


def _unique_slug(db: Session, name: str) -> str:
    from app.db.models import Organization

    base = slugify(name, fallback="org")
    candidate, n = base, 2
    while db.scalar(select(Organization.id).where(Organization.slug == candidate)) is not None:
        candidate, n = f"{base}-{n}", n + 1
    return candidate


def _resolve_password(args: argparse.Namespace, *, needed: bool) -> tuple[str | None, bool]:
    """Returns ``(password, generated)``."""
    if not needed:
        return None, False
    if args.password:
        return args.password, False
    env = os.environ.get("DV_PASSWORD")
    if env:
        return env, False
    if sys.stdin.isatty():
        first = getpass.getpass("Password: ")
        second = getpass.getpass("Repeat password: ")
        if first != second:
            raise SystemExit("passwords do not match")
        return first, False
    return generate_password(), True


def run(args: argparse.Namespace) -> int:
    from app.core.config import get_settings
    from app.db.models import Membership, Organization, User, default_org_settings
    from app.db.session import init_db, session_scope

    settings = get_settings()
    if not settings.is_production:
        init_db()
    email = args.email.strip().lower()
    with session_scope() as db:
        user = db.scalar(select(User).where(User.email == email))
        password, generated = _resolve_password(args, needed=user is None or args.reset_password)
        if password is not None:
            try:
                validate_password(password)
            except AppError as exc:
                print(f"error: {exc.message('en')}", file=sys.stderr)
                return 2
        if user is None:
            user = User(
                email=email,
                password_hash=hash_password(password or generate_password()),
                full_name=(args.full_name or email.split("@", 1)[0]).strip(),
                locale=args.locale,
                must_change_password=generated,
            )
            db.add(user)
            print(f"created user {email}")
        else:
            if args.full_name:
                user.full_name = args.full_name.strip()
            if args.reset_password and password:
                user.password_hash = hash_password(password)
                user.must_change_password = generated
                print(f"reset password of {email}")
        if args.superadmin:
            user.is_superadmin = True
        if args.deactivate:
            user.is_active = False
        db.flush()

        org = None
        if args.org_id:
            org = db.get(Organization, args.org_id)
            if org is None:
                print(f"error: organization {args.org_id} not found", file=sys.stderr)
                return 2
        elif args.org_name:
            org = Organization(
                name=args.org_name.strip(),
                slug=_unique_slug(db, args.org_name),
                kind=args.org_kind,
                default_locale=args.locale,
                timezone=settings.DEFAULT_TIMEZONE,
                tax_rate_bp=settings.DEFAULT_TAX_RATE_BP,
                settings=default_org_settings(),
            )
            db.add(org)
            db.flush()
            print(f"created organization {org.name} ({org.slug}, id {org.id})")
        if org is not None:
            role = args.role or (Role.owner.value if args.org_name else Role.designer.value)
            membership = db.scalar(
                select(Membership).where(Membership.org_id == org.id, Membership.user_id == user.id)
            )
            if membership is None:
                db.add(Membership(org_id=org.id, user_id=user.id, role=role))
                print(f"added {email} to {org.name} as {role}")
            elif args.role and membership.role != args.role:
                membership.role = args.role
                print(f"changed role of {email} in {org.name} to {args.role}")
        print(f"user id: {user.id}")
        if generated:
            print(f"generated password (shown once): {password}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create or update a Decor Visualizer user")
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", default=None, help="prefer DV_PASSWORD or the prompt (shell history!)")
    parser.add_argument("--full-name", default=None)
    parser.add_argument("--locale", choices=["id", "en"], default="id")
    parser.add_argument("--org-name", default=None, help="create a new organization")
    parser.add_argument("--org-id", default=None, help="join an existing organization")
    parser.add_argument("--org-kind", choices=[k.value for k in OrgKind], default=OrgKind.decorator.value)
    parser.add_argument("--role", choices=[r.value for r in Role], default=None)
    parser.add_argument("--superadmin", action="store_true")
    parser.add_argument("--reset-password", action="store_true")
    parser.add_argument("--deactivate", action="store_true")
    args = parser.parse_args(argv)
    if args.org_name and args.org_id:
        parser.error("use either --org-name or --org-id")
    return run(args)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
