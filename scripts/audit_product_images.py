# This standalone command checks catalog image references against stored files.
# It imports app.py helpers and models.py; no web route runs the audit itself.
# If you only remember one thing: repairs are saved only with the --apply flag.
"""
One-time audit and safe-repair script for Product and PendingProduct images.
Dry-run by default; pass --apply to repair provably safe path/prefix/case mismatches.
"""
import argparse
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from app import app, db, normalize_product_image_ref, resolve_product_image_disk_path
from models import Product, PendingProduct


# Check one set of image fields and return failures plus safe path repairs.
# Inputs are a Flask test client, records, field name, and report label.
# main() calls this for products and proposals; it reads files but does not update rows.
def audit_records(client, records, attr_name, kind_label):
    failures = []
    repairs = []

    for rec in records:
        raw = getattr(rec, attr_name)
        ref = normalize_product_image_ref(raw)
        if not ref:
            failures.append((kind_label, rec.id, getattr(rec, 'name', ''), raw, 'empty or invalid path'))
            continue

        if ref[0] == 'url':
            failures.append((kind_label, rec.id, getattr(rec, 'name', ''), raw, 'external URL (unverified offline)'))
            continue

        disk_path, resolved_rel = resolve_product_image_disk_path(raw)
        if not disk_path:
            failures.append((kind_label, rec.id, getattr(rec, 'name', ''), raw, 'missing file or zero bytes on disk'))
            continue

        url_path = f'/static/images/{resolved_rel}'
        resp = client.get(url_path)
        ctype = resp.content_type or ''
        if resp.status_code != 200 or not ctype.startswith('image/'):
            failures.append((kind_label, rec.id, getattr(rec, 'name', ''), raw, f'HTTP {resp.status_code} ({ctype})'))
            continue

        if str(raw) != resolved_rel:
            repairs.append((kind_label, rec, attr_name, raw, resolved_rel))

    return failures, repairs


# Parse --apply, audit both catalog models, and print the findings.
# It takes command-line arguments, returns nothing, and writes/commits only when asked.
# Called by the script entry point.
def main():
    parser = argparse.ArgumentParser(description='Audit and safely repair product image paths.')
    parser.add_argument('--apply', action='store_true', help='Apply safe path/case repairs after backing up rows.')
    args = parser.parse_args()

    with app.app_context():
        client = app.test_client()
        products = Product.query.order_by(Product.id.asc()).all()
        pending = PendingProduct.query.order_by(PendingProduct.id.asc()).all()

        p_fail, p_rep = audit_records(client, products, 'img', 'Product')
        pp_fail, pp_rep = audit_records(client, pending, 'image_filename', 'PendingProduct')

        all_failures = p_fail + pp_fail
        all_repairs = p_rep + pp_rep

        print(f'Audited {len(products)} Products and {len(pending)} PendingProducts.')
        print(f'Safe repairs available: {len(all_repairs)}')
        for kind, rec, _, old_val, new_val in all_repairs:
            print(f'  [REPAIR] {kind} #{rec.id}: {old_val!r} -> {new_val!r}')

        print(f'Failures requiring re-upload or manual review: {len(all_failures)}')
        for kind, rec_id, name, raw, reason in all_failures:
            print(f'  [FAIL] {kind} #{rec_id} ({name!r}): raw={raw!r} -> {reason}')

        if args.apply and all_repairs:
            os.makedirs('instance', exist_ok=True)
            backup_path = os.path.join(
                'instance',
                f"image_audit_backup_{datetime.datetime.utcnow().strftime('%Y%m%d%H%M%S')}.json"
            )
            backup_rows = [
                {'model': kind, 'id': rec.id, 'field': attr, 'old_value': old_val, 'new_value': new_val}
                for kind, rec, attr, old_val, new_val in all_repairs
            ]
            with open(backup_path, 'w', encoding='utf-8') as f:
                json.dump(backup_rows, f, indent=2)
            for _, rec, attr, _, new_val in all_repairs:
                setattr(rec, attr, new_val)
            db.session.commit()
            print(f'Applied {len(all_repairs)} safe repair(s). Backup written to {backup_path}.')


if __name__ == '__main__':
    main()
