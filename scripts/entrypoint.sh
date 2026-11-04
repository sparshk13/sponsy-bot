#!/bin/sh
set -e

echo "==> Running database migrations..."
alembic upgrade head

if [ "${CLEAN_DATABASE}" = "true" ] || [ "${CLEAN_DATABASE}" = "1" ]; then
    echo "==> CLEAN_DATABASE requested. Wiping demo data..."
    python scripts/clean_data.py
fi

echo "==> Verifying initial admin account exists..."
python -c "
import os
import sys
sys.path.insert(0, '/app')
sys.path.insert(0, '.')
from app.db import SessionLocal
from app.models import User
from app.auth import hash_password
from sqlalchemy import select

admin_email = os.environ.get('ADMIN_EMAIL', 'admin@sponsy.club').strip().lower()
admin_name = os.environ.get('ADMIN_NAME', 'Admin').strip()
admin_pass = os.environ.get('ADMIN_PASSWORD', 'ChangeMeNow1234!')

db = SessionLocal()
try:
    has_admin = db.scalar(select(User).where(User.role == 'admin').limit(1)) is not None
    if not has_admin:
        admin = User(
            email=admin_email,
            name=admin_name,
            role='admin',
            password_hash=hash_password(admin_pass),
            is_active=True,
        )
        db.add(admin)
        db.commit()
        print(f'==> Initial admin user {admin_email} created.')
    else:
        print('==> Admin user already exists.')
finally:
    db.close()
"

echo "==> Starting Sponsy Bot server..."
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips="*"
