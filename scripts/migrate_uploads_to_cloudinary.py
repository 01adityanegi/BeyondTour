"""Migrate existing local /static/uploads/ files and DB data: URLs to Cloudinary.

Usage:
  CLOUDINARY_URL=... python scripts/migrate_uploads_to_cloudinary.py --dry-run
  CLOUDINARY_URL=... python scripts/migrate_uploads_to_cloudinary.py
"""
import argparse
import base64
import os
import sys

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from app import create_app
from app.extensions import db
from app.media_storage import upload_to_cloudinary
from app.models import CommunityPost, CultureEntry, Guide, Hotel, LocalBusiness, TaxiDriver, User

TARGET_FIELDS = [
    (User, 'avatar_url', 'beyondtour/avatars', 'image'),
    (Hotel, 'cover_image_url', 'beyondtour/hotels', 'image'),
    (Guide, 'profile_image', 'beyondtour/guides', 'image'),
    (TaxiDriver, 'profile_image', 'beyondtour/taxis', 'image'),
    (TaxiDriver, 'vehicle_image', 'beyondtour/taxis', 'image'),
    (LocalBusiness, 'cover_image_url', 'beyondtour/businesses', 'image'),
    (CommunityPost, 'media_url', 'beyondtour/community', 'auto'),
    (CultureEntry, 'image_url', 'beyondtour/culture', 'image'),
]


def _extract_bytes(value: str) -> tuple[bytes | None, str]:
    if value.startswith('data:'):
        try:
            header, encoded = value.split(',', 1)
            ext = 'png' if 'png' in header else ('webp' if 'webp' in header else 'jpg')
            return base64.b64decode(encoded), f'migrated.{ext}'
        except Exception:
            return None, ''
    if value.startswith('/static/uploads/'):
        local_path = os.path.join(ROOT_DIR, 'app', value.lstrip('/'))
        if os.path.isfile(local_path):
            with open(local_path, 'rb') as f:
                return f.read(), os.path.basename(local_path)
    return None, ''


def migrate(*, dry_run: bool = False) -> int:
    app = create_app()
    migrated = 0
    with app.app_context():
        for model, attr, folder, rtype in TARGET_FIELDS:
            col = getattr(model, attr)
            rows = model.query.filter(
                db.or_(col.like('/static/uploads/%'), col.like('data:%'))
            ).all()
            for row in rows:
                val = getattr(row, attr) or ''
                raw, fname = _extract_bytes(val)
                if not raw:
                    continue
                if dry_run:
                    print(f'[DRY-RUN] Would migrate {model.__tablename__}#{row.id}.{attr} ({len(raw)} bytes)')
                    migrated += 1
                    continue
                url = upload_to_cloudinary(raw, fname, folder=folder, resource_type=rtype)
                if url:
                    setattr(row, attr, url)
                    migrated += 1
        if not dry_run and migrated:
            db.session.commit()
    print(f'Migrated {migrated} media references.')
    return migrated


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Migrate local/data-URL uploads to Cloudinary')
    parser.add_argument('--dry-run', action='store_true', help='Preview without modifying DB or uploading')
    args = parser.parse_args()
    migrate(dry_run=args.dry_run)
