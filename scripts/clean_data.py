"""Clean up all seeded demo and test records, leaving a clean production state (CODE-08)."""

import argparse
import os
import sys
from pathlib import Path

root_dir = Path(__file__).resolve().parent.parent
backend_dir = root_dir / "backend"
for p in [str(backend_dir), str(root_dir), "/app"]:
    if p not in sys.path:
        sys.path.insert(0, p)

from app.auth import hash_password
from app.config import settings
from app.models import (
    ApiUsage,
    AuditLog,
    Brochure,
    Campaign,
    Company,
    CompanyFact,
    Contact,
    Message,
    Outcome,
    Session,
    Suppression,
    Target,
    Template,
    User,
)
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.orm import sessionmaker


def clean_database(db_url: str | None = None) -> None:
    target_url = db_url or os.environ.get("DATABASE_URL") or settings.database_url
    if target_url.startswith("postgres://"):
        target_url = "postgresql+psycopg://" + target_url[len("postgres://") :]
    elif target_url.startswith("postgresql://") and not target_url.startswith("postgresql+psycopg://"):
        target_url = "postgresql+psycopg://" + target_url[len("postgresql://") :]

    engine = create_engine(target_url, pool_pre_ping=True)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db: OrmSession = session_factory()

    try:
        print("Cleaning demo and test records from database...")
        db.execute(delete(Session))
        db.execute(delete(AuditLog))
        db.execute(delete(Outcome))
        db.execute(delete(Message))
        db.execute(delete(Target))
        db.execute(delete(CompanyFact))
        db.execute(delete(Contact))
        db.execute(delete(Company))
        db.execute(delete(Campaign))
        db.execute(delete(Suppression))
        db.execute(delete(Brochure))
        db.execute(delete(Template))
        db.execute(delete(ApiUsage))

        # Remove demo non-admin accounts
        db.execute(delete(User).where(User.role != "admin"))

        # Ensure at least one clean admin exists
        admin = db.scalar(select(User).where(User.role == "admin").limit(1))
        if not admin:
            admin_email = os.environ.get("ADMIN_EMAIL", "admin@sponsy.club").strip().lower()
            admin_pass = os.environ.get("ADMIN_PASSWORD", "ChangeMeNow1234!")
            admin = User(
                email=admin_email,
                name="Admin",
                role="admin",
                password_hash=hash_password(admin_pass),
                is_active=True,
            )
            db.add(admin)
            print(f"Created admin user: {admin_email}")
        else:
            print(f"Preserved admin user: {admin.email}")

        db.commit()
        print("Database successfully cleaned. All seeded data removed.")
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Wipe seeded demo records from database.")
    parser.add_argument("--url", default=None, help="Database connection URL")
    args = parser.parse_args()
    clean_database(args.url)
