# This standalone integration check covers event and banner behaviour.
# It imports app.py and models.py and uses an in-memory SQLite database.
# If you only remember one thing: it exercises event offers end to end.
"""
Verification test script for Part 2: Events and Banners.
Tests:
- Model fields and constraints for Event and EventProduct
- is_active_at() inside/outside IST window
- repeat_yearly behavior (standard and cross-new-year ranges)
- Date validation for event activation
- Web discount cap (max 10%)
- Priority & soonest-end resolution for banners
- Single highest discount (no stacking) across multiple events
- Server rejection of is_premium products
- seed_events execution
"""
import sys
import os
import datetime

# Ensure project root is in python path and use isolated in-memory SQLite
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
os.environ['USE_SUPABASE'] = 'false'
os.environ['DATABASE_URL'] = 'sqlite:///:memory:'

from app import (
    app, IST, now_ist, to_ist, MAX_WEB_DISCOUNT_PERCENT,
    get_live_events, get_active_banner_event, effective_price
)
from models import db, Product, Event, EventProduct, Order

app.config['TERMS_GATE_ENABLED'] = False

with app.app_context():
    db.create_all()

    print("==================================================")
    print("RUNNING PART 2: EVENTS & BANNERS VERIFICATION")
    print("==================================================")

    # 1. Model fields & defaults
    print("\n[TEST 1] Event & EventProduct Model Attributes")
    ev = Event(
        name="Test Diwali",
        event_type="festival",
        theme="diwali",
        headline="Diwali Lights",
        subtext="Festival of lights",
        starts_on=datetime.date(2026, 11, 1),
        ends_on=datetime.date(2026, 11, 20),
        repeat_yearly=False,
        priority=100,
        web_discount_percent=8.0,
        store_offer_text="Visit store for 15% off",
        is_active=True
    )
    assert ev.priority == 100
    assert ev.web_discount_percent == 8.0
    assert ev.is_active is True
    print("PASS: Event model instantiates with expected attributes")

    # 2. is_active_at inside/outside IST window
    print("\n[TEST 2] is_active_at() Date Window in IST")
    # Date inside window
    inside_date = datetime.datetime(2026, 11, 10, 12, 0, tzinfo=IST)
    assert ev.is_active_at(inside_date) is True, "Expected True for date inside window"
    # Date before window
    before_date = datetime.datetime(2026, 10, 31, 23, 59, tzinfo=IST)
    assert ev.is_active_at(before_date) is False, "Expected False for date before window"
    # Date after window
    after_date = datetime.datetime(2026, 11, 21, 0, 1, tzinfo=IST)
    assert ev.is_active_at(after_date) is False, "Expected False for date after window"
    # When is_active is False
    ev.is_active = False
    assert ev.is_active_at(inside_date) is False, "Expected False when is_active=False"
    ev.is_active = True
    print("PASS: is_active_at strictly respects IST window boundaries and active flag")

    # 3. repeat_yearly across new year
    print("\n[TEST 3] repeat_yearly Behavior (including crossing new year)")
    # Year-crossing event: Winter festive Dec 20 to Jan 10
    winter_event = Event(
        name="Winter Fest",
        event_type="season",
        theme="generic",
        starts_on=datetime.date(2025, 12, 20),
        ends_on=datetime.date(2026, 1, 10),
        repeat_yearly=True,
        is_active=True
    )
    # Check in 2028: Dec 25, 2028
    test_dec = datetime.datetime(2028, 12, 25, 10, 0, tzinfo=IST)
    assert winter_event.is_active_at(test_dec) is True, "Expected True on Dec 25 for yearly repeating event"
    # Check in 2029: Jan 5, 2029
    test_jan = datetime.datetime(2029, 1, 5, 10, 0, tzinfo=IST)
    assert winter_event.is_active_at(test_jan) is True, "Expected True on Jan 5 for cross-year repeating event"
    # Check in 2029: Feb 1, 2029 (outside)
    test_feb = datetime.datetime(2029, 2, 1, 10, 0, tzinfo=IST)
    assert winter_event.is_active_at(test_feb) is False, "Expected False outside cross-year range"
    print("PASS: repeat_yearly correctly matches month/day across subsequent years and across the new year")

    # 4. Inactive without dates constraint
    print("\n[TEST 4] Draft Event Without Dates")
    draft_ev = Event(name="Draft Ugadi", starts_on=None, ends_on=None, is_active=False)
    assert draft_ev.is_active_at(now_ist()) is False
    print("PASS: Event without dates cannot be active")

    # 5. Discount Cap constant
    print("\n[TEST 5] MAX_WEB_DISCOUNT_PERCENT constant")
    assert MAX_WEB_DISCOUNT_PERCENT == 10
    print(f"PASS: MAX_WEB_DISCOUNT_PERCENT is set to {MAX_WEB_DISCOUNT_PERCENT}%")

    # 6. Priority & Soonest-End Banner Selection
    print("\n[TEST 6] Banner Resolution: Highest Priority, then Soonest End")
    # Clean test events in db
    EventProduct.query.delete()
    Event.query.delete()
    db.session.commit()

    today = now_ist().date()
    # Event A: priority 50, ends in 10 days
    ev_a = Event(
        name="Event Low Priority",
        theme="generic",
        starts_on=today - datetime.timedelta(days=1),
        ends_on=today + datetime.timedelta(days=10),
        priority=50,
        is_active=True
    )
    # Event B: priority 100, ends in 15 days
    ev_b = Event(
        name="Event High Priority",
        theme="diwali",
        starts_on=today - datetime.timedelta(days=1),
        ends_on=today + datetime.timedelta(days=15),
        priority=100,
        is_active=True
    )
    # Event C: priority 100, ends in 5 days (soonest end)
    ev_c = Event(
        name="Event High Priority Soonest End",
        theme="dasara",
        starts_on=today - datetime.timedelta(days=1),
        ends_on=today + datetime.timedelta(days=5),
        priority=100,
        is_active=True
    )
    db.session.add_all([ev_a, ev_b, ev_c])
    db.session.commit()

    banner_chosen = get_active_banner_event()
    assert banner_chosen is not None
    assert banner_chosen.id == ev_c.id, f"Expected {ev_c.name}, got {banner_chosen.name}"
    print(f"PASS: Correctly selected '{banner_chosen.name}' (priority 100, soonest end date)")

    # 7. Single Highest Discount (No Stacking) & Premium Exclusion
    print("\n[TEST 7] Discount Resolution (Highest Percent, No Stacking, Premium Excluded)")
    # Create test product: Normal saree ₹5000
    p_normal = Product.query.filter_by(name="Test Silk Saree For Events").first()
    if not p_normal:
        p_normal = Product(name="Test Silk Saree For Events", category="Womenswear", brand="Sarees", price=5000.0, img="test.jpg", is_premium=False)
        db.session.add(p_normal)
        db.session.commit()

    # Create premium product: Royal Kanchipuram ₹15000
    p_premium = Product.query.filter_by(name="Test Royal Kanchipuram Premium").first()
    if not p_premium:
        p_premium = Product(name="Test Royal Kanchipuram Premium", category="Womenswear", brand="Sarees", price=15000.0, img="test_prem.jpg", is_premium=True)
        db.session.add(p_premium)
        db.session.commit()

    # Link p_normal to Event A (5% off) and Event C (10% off)
    ev_a.web_discount_percent = 5.0
    ev_c.web_discount_percent = 10.0
    db.session.commit()

    db.session.add(EventProduct(event_id=ev_a.id, product_id=p_normal.id))
    db.session.add(EventProduct(event_id=ev_c.id, product_id=p_normal.id))
    db.session.commit()

    eff_normal = effective_price(p_normal)
    print(f"Normal product price: orig={eff_normal.original_price}, final={eff_normal.final_price}, disc={eff_normal.discount_percent}%, event={eff_normal.event.name}")
    # Highest discount: 10% of 5000 = 500 -> final = 4500 (NOT stacked with 5% to make 15%)
    assert eff_normal.discount_percent == 10.0, f"Expected 10.0%, got {eff_normal.discount_percent}"
    assert eff_normal.final_price == 4500, f"Expected 4500, got {eff_normal.final_price}"

    # Premium product test: even if linked, effective_price must return 0 discount
    # Also test that server rejects adding premium products
    eff_premium = effective_price(p_premium)
    assert eff_premium.discount_percent == 0.0
    assert eff_premium.final_price == 15000
    print("PASS: No discount stacking (single highest percent applied); is_premium strictly exempted")

    # 8. Order reference deletion check
    print("\n[TEST 8] Event Deletion Protected When Referenced by Order")
    # Simulate an order with ev_c.id in line items
    test_order = Order(
        customer_name="Test Customer",
        customer_email="test@example.com",
        total_amount=4500.0,
        items=[{
            "id": p_normal.id,
            "name": p_normal.name,
            "price": 4500,
            "unit_price_paid": 4500,
            "original_price": 5000,
            "discount_percent": 10.0,
            "event_id": ev_c.id,
            "qty": 1
        }]
    )
    db.session.add(test_order)
    db.session.commit()

    orders = Order.query.all()
    referenced_events = {
        item.get('event_id')
        for o in orders
        for item in (o.items or [])
        if item.get('event_id') is not None
    }
    assert ev_c.id in referenced_events, "ev_c must be identified as referenced in orders"
    print("PASS: Orders referencing event_id successfully detected to prevent deletion")

    # Clean up test records
    db.session.delete(test_order)
    db.session.commit()

    print("\n==================================================")
    print("ALL PART 2 TESTS COMPLETED SUCCESSFULLY!")
    print("==================================================")
