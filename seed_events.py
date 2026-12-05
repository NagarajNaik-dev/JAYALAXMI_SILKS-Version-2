# This standalone command creates missing festive-event draft rows.
# The README documents how to run it; no application route calls it.
# If you only remember one thing: seeded events remain inactive.
"""
Seed script for Jayalaxmi Silks Festive Events.
Inserts INACTIVE draft events with names only.
Does NOT invent dates. Events cannot be displayed until dates are verified and activated by admin.
"""
import sys
import os

# Ensure project root is in python path
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from app import app
from models import db, Event

DRAFT_EVENTS = [
    {
        "name": "Deepavali",
        "event_type": "festival",
        "theme": "diwali",
        "headline": "Deepavali Festive Silk Celebration",
        "subtext": "Illuminate your festivities with authentic silk sarees and traditional festive wear.",
        "repeat_yearly": False,
        "priority": 100,
        "web_discount_percent": 0.0,
        "store_offer_text": "Visit our Udupi store for special festive gift hampers on silk collections!"
    },
    {
        "name": "Dasara/Navaratri",
        "event_type": "festival",
        "theme": "dasara",
        "headline": "Grand Dasara & Navaratri Festivities",
        "subtext": "Royal silks, traditional dhotis, and festive attire crafted for nine days of celebration.",
        "repeat_yearly": False,
        "priority": 90,
        "web_discount_percent": 0.0,
        "store_offer_text": "Special in-store festive offers across all family departments."
    },
    {
        "name": "Ganesh Chaturthi",
        "event_type": "festival",
        "theme": "generic",
        "headline": "Ganesh Chaturthi Traditional Splendour",
        "subtext": "Celebrate auspicious beginnings with handpicked silk and ethnic garments.",
        "repeat_yearly": False,
        "priority": 80,
        "web_discount_percent": 0.0,
        "store_offer_text": "Exclusive festive discounts available in-store at Bannanje, Udupi."
    },
    {
        "name": "Ugadi",
        "event_type": "festival",
        "theme": "generic",
        "headline": "Ugadi New Year Collection",
        "subtext": "Embrace the Kannada New Year with new beginnings and radiant silks.",
        "repeat_yearly": False,
        "priority": 70,
        "web_discount_percent": 0.0,
        "store_offer_text": "Welcome the New Year with store-wide festive discounts!"
    },
    {
        "name": "Makar Sankranti",
        "event_type": "festival",
        "theme": "generic",
        "headline": "Makar Sankranti Harvest Celebration",
        "subtext": "Traditional festive wear celebrating the festival of harvest and prosperity.",
        "repeat_yearly": False,
        "priority": 60,
        "web_discount_percent": 0.0,
        "store_offer_text": "Special harvest festival offers when you visit our store."
    },
    {
        "name": "Christmas",
        "event_type": "festival",
        "theme": "generic",
        "headline": "Christmas & Year-End Joy",
        "subtext": "Spread warmth and elegance with curated family fashion collections.",
        "repeat_yearly": False,
        "priority": 50,
        "web_discount_percent": 0.0,
        "store_offer_text": "Year-end celebratory deals on selected in-store arrivals."
    },
    {
        "name": "Monsoon season",
        "event_type": "season",
        "theme": "monsoon",
        "headline": "Monsoon Festive Splendour",
        "subtext": "Comfortable cotton-silks, daily-wear collections, and breezy ethnic attire.",
        "repeat_yearly": True,
        "priority": 40,
        "web_discount_percent": 0.0,
        "store_offer_text": "Monsoon season specials at Jayalaxmi Silks, Bannanje, Udupi."
    }
]

# Add any missing names from DRAFT_EVENTS without activating or dating them.
# It uses the Flask app context, writes through SQLAlchemy, and returns nothing.
# Called by the script entry point when an operator runs this file.
def seed_events():
    with app.app_context():
        # Ensure tables exist
        db.create_all()
        created_count = 0
        existing_count = 0

        for item in DRAFT_EVENTS:
            existing = Event.query.filter_by(name=item["name"]).first()
            if not existing:
                ev = Event(
                    name=item["name"],
                    event_type=item["event_type"],
                    theme=item["theme"],
                    headline=item["headline"],
                    subtext=item["subtext"],
                    starts_on=None,          # Strictly None - dates must be entered by admin
                    ends_on=None,            # Strictly None
                    festival_date=None,
                    repeat_yearly=item["repeat_yearly"],
                    priority=item["priority"],
                    web_discount_percent=item["web_discount_percent"],
                    store_offer_text=item["store_offer_text"],
                    is_active=False          # Strictly Inactive
                )
                db.session.add(ev)
                created_count += 1
                print(f"[CREATED DRAFT] {ev.name} (theme: {ev.theme}, active: {ev.is_active}, dates: None)")
            else:
                existing_count += 1
                print(f"[ALREADY EXISTS] {existing.name} (id: {existing.id}, active: {existing.is_active})")

        db.session.commit()
        print(f"\nDone. Seeded {created_count} inactive draft events ({existing_count} already existed).")

if __name__ == "__main__":
    seed_events()
