# This standalone check covers foundational time, pricing, and model behavior.
# It imports app.py and models.py and uses an in-memory SQLite database.
# If you only remember one thing: it does not need the Supabase database.
"""
Verification script for Part 1 (Foundations).
Tests now_ist, round_half_up, effective_price, order line snapshot, and model fields.
"""
import sys
import os

# Ensure project root is in python path and use isolated in-memory SQLite
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
os.environ['USE_SUPABASE'] = 'false'
os.environ['DATABASE_URL'] = 'sqlite:///:memory:'

from app import app, now_ist, to_ist, round_half_up, effective_price, get_order_item_snapshot
from models import db, Product, Order
import datetime

app.config['TERMS_GATE_ENABLED'] = False

with app.app_context():
    print("--- 1. Testing now_ist() ---")
    current_ist = now_ist()
    print(f"now_ist(): {current_ist} (tzinfo={current_ist.tzinfo})")
    assert current_ist.tzinfo is not None, "now_ist must be timezone-aware"
    assert current_ist.utcoffset() == datetime.timedelta(hours=5, minutes=30), "Offset must be +05:30"
    print("PASS: now_ist is fixed UTC+05:30")

    print("\n--- 2. Testing round_half_up() ---")
    assert round_half_up(100.4) == 100, f"Expected 100, got {round_half_up(100.4)}"
    assert round_half_up(100.5) == 101, f"Expected 101, got {round_half_up(100.5)}"
    assert round_half_up(100.6) == 101, f"Expected 101, got {round_half_up(100.6)}"
    assert round_half_up(99.0) == 99, f"Expected 99, got {round_half_up(99.0)}"
    print("PASS: round_half_up correctly rounds half up to whole rupees")

    print("\n--- 3. Testing Product.is_premium model attribute ---")
    sample_prod = Product(name="Test Kanchipuram Silk", category="Womenswear", brand="Sarees", price=4999.0, img="test.jpg", is_premium=True)
    assert sample_prod.is_premium is True
    assert sample_prod.to_dict()["is_premium"] is True
    regular_prod = Product(name="Casual Shirt", category="Menswear", brand="Linen", price=1299.0, img="test2.jpg")
    assert regular_prod.is_premium is False
    print("PASS: Product.is_premium defaults to False and can be set to True")

    print("\n--- 4. Testing effective_price() ---")
    eff = effective_price(sample_prod)
    print(f"effective_price result: final={eff.final_price}, orig={eff.original_price}, discount={eff.discount_percent}%, event={eff.event}")
    assert eff.final_price == 4999
    assert eff.original_price == 4999.0
    assert eff.discount_percent == 0
    assert eff.event is None
    print("PASS: effective_price returns (final_price, original_price, discount_percent, event)")

    print("\n--- 5. Testing get_order_item_snapshot() ---")
    # Old order item without snapshot
    old_item = {"id": 1, "name": "Old Silk Saree", "price": 3500.0, "qty": 1}
    snap_old = get_order_item_snapshot(old_item)
    print(f"Legacy item snapshot: {snap_old}")
    assert snap_old["unit_price_paid"] == 3500.0
    assert snap_old["original_price"] == 3500.0
    assert snap_old["discount_percent"] == 0.0
    assert snap_old["event_id"] is None

    # New order item with snapshot
    new_item = {
        "id": 2,
        "name": "Festive Kurta",
        "price": 1800,
        "unit_price_paid": 1800,
        "original_price": 2000.0,
        "discount_percent": 10.0,
        "event_id": 5,
        "qty": 2
    }
    snap_new = get_order_item_snapshot(new_item)
    print(f"New item snapshot: {snap_new}")
    assert snap_new["unit_price_paid"] == 1800.0
    assert snap_new["original_price"] == 2000.0
    assert snap_new["discount_percent"] == 10.0
    assert snap_new["event_id"] == 5
    print("PASS: get_order_item_snapshot works for both legacy and new snapshots")

    print("\n--- 6. Testing Order.delivered_at ---")
    assert hasattr(Order, 'delivered_at')
    print("PASS: Order.delivered_at column exists on model")

    print("\nALL PART 1 FOUNDATION TESTS PASSED SUCCESSFULLY!")

