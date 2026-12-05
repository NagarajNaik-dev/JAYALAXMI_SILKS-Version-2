# This standalone command creates missing complimentary-gift tier drafts.
# The README documents how to run it; no application route calls it.
# If you only remember one thing: seeded gift tiers start inactive.
"""
Seed script for Jayalaxmi Silks Complimentary Gift Tiers.
Inserts the 4 complimentary gift tiers as INACTIVE drafts so the admin
can review and activate them in /admin/gifts.
"""
import sys
import os

# Ensure project root is in python path
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from app import app
from models import db, GiftTier, GiftTierItem

DEFAULT_GIFT_TIERS = [
    {
        "name": "Silver Gift Tier (₹15,000 – ₹19,999)",
        "min_amount": 15000,
        "max_amount": 19999,
        "sort_order": 1,
        "items": [
            {"name": "Handkerchief set", "quantity": 1, "choice_group": None, "stock": None},
        ],
    },
    {
        "name": "Gold Gift Tier (₹20,000 – ₹29,999)",
        "min_amount": 20000,
        "max_amount": 29999,
        "sort_order": 2,
        "items": [
            {"name": "Handkerchief set", "quantity": 1, "choice_group": None, "stock": None},
            {"name": "Bag", "quantity": 1, "choice_group": "bag_or_towel", "stock": None},
            {"name": "Towel", "quantity": 1, "choice_group": "bag_or_towel", "stock": None},
        ],
    },
    {
        "name": "Platinum Gift Tier (₹30,000 – ₹49,999)",
        "min_amount": 30000,
        "max_amount": 49999,
        "sort_order": 3,
        "items": [
            {"name": "Handkerchief set", "quantity": 1, "choice_group": None, "stock": None},
            {"name": "Bag", "quantity": 1, "choice_group": "bag_or_towel", "stock": None},
            {"name": "Towel", "quantity": 1, "choice_group": "bag_or_towel", "stock": None},
            {"name": "Tote bag", "quantity": 1, "choice_group": None, "stock": None},
        ],
    },
    {
        "name": "Royal Gift Tier (₹50,000 & above)",
        "min_amount": 50000,
        "max_amount": None,
        "sort_order": 4,
        "items": [
            {"name": "Handkerchief set", "quantity": 1, "choice_group": None, "stock": None},
            {"name": "Bag", "quantity": 1, "choice_group": "bag_or_towel", "stock": None},
            {"name": "Towel", "quantity": 1, "choice_group": "bag_or_towel", "stock": None},
            {"name": "Tote bag", "quantity": 1, "choice_group": None, "stock": None},
            {"name": "Big bag", "quantity": 1, "choice_group": None, "stock": None},
        ],
    },
]


# Add any missing tiers and their gift choices from DEFAULT_GIFT_TIERS.
# It uses the Flask app context, writes through SQLAlchemy, and returns nothing.
# Called by the script entry point when an operator runs this file.
def seed_gift_tiers():
    with app.app_context():
        db.create_all()
        created_count = 0
        existing_count = 0

        for tier_def in DEFAULT_GIFT_TIERS:
            existing = GiftTier.query.filter_by(min_amount=tier_def["min_amount"]).first()
            if existing:
                existing_count += 1
                print(f"[ALREADY EXISTS] {existing.name} (id={existing.id}, active={existing.is_active})")
                continue

            tier = GiftTier(
                name=tier_def["name"],
                min_amount=tier_def["min_amount"],
                max_amount=tier_def["max_amount"],
                is_active=False,
                sort_order=tier_def["sort_order"],
            )
            db.session.add(tier)
            db.session.flush()

            for item_def in tier_def["items"]:
                db.session.add(GiftTierItem(
                    tier_id=tier.id,
                    name=item_def["name"],
                    quantity=item_def["quantity"],
                    choice_group=item_def["choice_group"],
                    stock=item_def["stock"],
                ))
            created_count += 1
            print(f"[CREATED DRAFT] {tier.name} (active={tier.is_active}, items={len(tier_def['items'])})")

        db.session.commit()
        print(f"\nDone. Seeded {created_count} inactive gift tiers ({existing_count} already existed).")


if __name__ == "__main__":
    seed_gift_tiers()
