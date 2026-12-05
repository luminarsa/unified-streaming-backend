"""One-time local bootstrap for the first Lumina Super Admin.

Run from the repository root:
    python -m scripts.create_admin

The email and password are entered interactively and are never stored in source.
Do not expose this script as an API endpoint.
"""

import getpass
import re
import secrets
import sys
from pathlib import Path

from sqlalchemy import func, select

# Ensure imports work when invoked as a module from the repository root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.administration import AdminAccount
from app.utils.auth import hash_password, JWT_SECRET_KEY


def main() -> None:
    if not settings.admin_jwt_secret or len(settings.admin_jwt_secret) < 32:
        raise SystemExit(
            "ADMIN_JWT_SECRET must be configured (at least 32 characters) before bootstrap."
        )

    if JWT_SECRET_KEY and secrets.compare_digest(settings.admin_jwt_secret, JWT_SECRET_KEY):
        raise SystemExit("ADMIN_JWT_SECRET must be different from JWT_SECRET_KEY.")

    email = input("First Super Admin email: ").strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise SystemExit("Please enter a valid email address.")

    full_name = input("Administrator full name: ").strip()
    if not full_name or len(full_name) > 120:
        raise SystemExit("Full name is required (maximum 120 characters).")

    password = getpass.getpass("New administrator password (minimum 14 characters): ")
    confirmation = getpass.getpass("Confirm password: ")
    if len(password) < 14 or len(password) > 256:
        raise SystemExit("Password must be between 14 and 256 characters.")
    if password != confirmation:
        raise SystemExit("Passwords do not match.")

    db = SessionLocal()
    try:
        existing_super_admins = db.scalar(
            select(func.count(AdminAccount.id)).where(
                AdminAccount.role == "super_admin"
            )
        ) or 0
        if existing_super_admins:
            raise SystemExit(
                "A Super Admin already exists. This one-time bootstrap is disabled."
            )

        existing_email = db.scalar(
            select(AdminAccount.id).where(AdminAccount.email == email)
        )
        if existing_email:
            raise SystemExit("An administrator already uses that email address.")

        admin = AdminAccount(
            email=email,
            full_name=full_name,
            password_hash=hash_password(password),
            role="super_admin",
            status="active",
        )
        db.add(admin)
        db.commit()
        print(f"Super Admin created successfully: {email}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
