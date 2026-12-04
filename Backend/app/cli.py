"""Admin bootstrap CLI.

Run manually (never on application startup):

    python -m app.cli bootstrap-admin

Credentials are read from ADMIN_EMAIL / ADMIN_PASSWORD (via Pydantic Settings,
including Backend/.env) or prompted interactively. The password is never
printed or logged.
"""
import argparse
import getpass
import sys

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

import app.models  # noqa: F401 - register models
from app.core.auth import hash_password, validate_password_strength
from app.core.config import get_settings
from app.core.database import SessionLocal, init_db
from app.core.exceptions import ValidationError
from app.core.security import EMAIL_RE
from app.models.user import User

ADMIN_ROLE = "ADMIN"


def bootstrap_admin() -> None:
    settings = get_settings()
    email = (settings.admin_email or "").strip().lower()
    password = settings.admin_password or ""

    if not email:
        email = input("Admin email: ").strip().lower()
    if not password:
        password = getpass.getpass("Admin password: ")

    if not email or not EMAIL_RE.match(email):
        print("Error: a valid admin email is required.", file=sys.stderr)
        sys.exit(1)
    try:
        validate_password_strength(password)
    except ValidationError as exc:
        print(f"Error: {exc.message}", file=sys.stderr)
        sys.exit(1)

    # Ensure schema exists (non-destructive). Production should use Alembic.
    init_db()

    db = SessionLocal()
    try:
        existing_admin = db.scalars(
            select(User).where(
                func.lower(User.email) == email, User.role == ADMIN_ROLE
            )
        ).first()
        if existing_admin is not None:
            print(f"An admin account already exists for {email}.")
            return

        existing_user = db.scalars(
            select(User).where(func.lower(User.email) == email)
        ).first()
        if existing_user is not None:
            print(f"Error: email {email} is already registered to a non-admin account.", file=sys.stderr)
            sys.exit(1)

        user = User(
            email=email,
            password_hash=hash_password(password),
            role=ADMIN_ROLE,
            is_active=True,
            patient_id=None,
            dentist_id=None,
        )
        db.add(user)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            print(f"Error: could not create admin account for {email} (duplicate email).", file=sys.stderr)
            sys.exit(1)
        db.refresh(user)
        print(f"Admin account created for {email} (user id {user.id}).")
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("bootstrap-admin", help="Provision the first ADMIN account.")
    args = parser.parse_args()
    if args.command == "bootstrap-admin":
        bootstrap_admin()
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
