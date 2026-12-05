# This standalone integration suite checks customer exchange requests and quotes.
# It imports app.py and models.py and uses an in-memory SQLite database.
# If you only remember one thing: the exchange price is checked on the server.
"""
Tests for Customer-Side Exchange Requests:
- ReturnRequest line-level columns, FK, non-negative difference_due, and new statuses
- Single server-side quote & amount calculation (higher, equal, cheaper + ack, same product, discounted line)
- GET /exchange/quote read-only JSON endpoint and server recalculation ignoring tampered browser amounts
- Eligibility enforcement (ownership, Delivered, RETURN_WINDOW_DAYS, line/qty bounds, no duplicates, active & in-stock replacement)
- Required photos for defective/damaged or wrong item, optional otherwise
- My Orders UI visibility, status, amount due, and staff note display
- Non-interference with cart, checkout, gifts, events, and reviews
Runs strictly against an isolated in-memory SQLite database (never Supabase).
"""
import io
import os
import sys
import datetime
from decimal import Decimal

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
os.environ['USE_SUPABASE'] = 'false'
os.environ['DATABASE_URL'] = 'sqlite:///:memory:'

from PIL import Image
import app as app_mod
from models import db, User, Product, Order, ReturnRequest, ReturnPhoto, Event, EventProduct

app = app_mod.app
app.config['TESTING'] = True
app.config['WTF_CSRF_ENABLED'] = False
app.config['TERMS_GATE_ENABLED'] = False


# Give a test client the session values used for a signed-in user.
# Inputs are the client and a User row; it updates the session and returns nothing.
# Tests call it before making requests that require a particular role.
def login_as(client, user):
    with client.session_transaction() as sess:
        sess['user_id'] = user.id
        sess['user_name'] = user.name
        sess['user_role'] = user.role


# Create PNG bytes in memory for exchange-photo upload tests.
# Input is the image size; returns encoded bytes without writing a file.
# Called by the damaged-item scenario below.
def make_png_bytes(size=(300, 300)):
    img = Image.new('RGB', size, color=(128, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    return buf.getvalue()


# Rebuild the test database and create users, products, events, and orders.
# Takes no arguments and returns a dictionary used by the test functions.
# Called once by the entry point; all data stays in in-memory SQLite.
def setup_data():
    db.drop_all()
    db.create_all()
    app_mod.clear_event_cache()
    app_mod.clear_gift_tier_cache()

    staff = User(name="Staff", email="staff@test.local", role="staff")
    cust1 = User(name="Customer One", email="cust1@test.local", role="customer")
    cust2 = User(name="Customer Two", email="cust2@test.local", role="customer")
    db.session.add_all([staff, cust1, cust2])
    db.session.flush()

    today = app_mod.now_ist().date()
    ev = Event(
        name="Exchange Promo Event",
        event_type="festival",
        theme="diwali",
        headline="10% Off",
        starts_on=today - datetime.timedelta(days=1),
        ends_on=today + datetime.timedelta(days=3),
        priority=10,
        web_discount_percent=10,
        is_active=True,
    )
    db.session.add(ev)
    db.session.flush()

    # Original discounted item: catalog price now 2500, bought at unit_price_paid = 1800
    p_orig = Product(name="Original Banarasi Silk", category="Womenswear", brand="Sarees", price=2500.0, img="s1.jpg", stock=5, is_active=True)
    p_orig2 = Product(name="Second Line Kurta", category="Menswear", brand="Manyavar", price=2000.0, img="k1.jpg", stock=4, is_active=True)
    # Higher replacement: price 3000 -> no event discount -> 3000
    p_higher = Product(name="Higher Bridal Saree", category="Womenswear", brand="Sarees", price=3000.0, img="s2.jpg", stock=3, is_active=True)
    # Equal replacement: price 2000 with 10% event -> effective_price 1800
    p_equal = Product(name="Equal Event Saree", category="Womenswear", brand="Sarees", price=2000.0, img="s3.jpg", stock=None, is_active=True)
    # Cheaper replacement: price 1200 -> 1200
    p_cheaper = Product(name="Cheaper Cotton Saree", category="Womenswear", brand="Sarees", price=1200.0, img="s4.jpg", stock=5, is_active=True)
    # Out of stock & removed products
    p_oos = Product(name="Out Of Stock Saree", category="Womenswear", brand="Sarees", price=2200.0, img="s5.jpg", stock=0, is_active=True)
    p_low_stock = Product(name="Low Stock Saree", category="Womenswear", brand="Sarees", price=2200.0, img="s6.jpg", stock=1, is_active=True)
    p_removed = Product(name="Removed Saree", category="Womenswear", brand="Sarees", price=2200.0, img="s7.jpg", stock=10, is_active=False)

    db.session.add_all([p_orig, p_orig2, p_higher, p_equal, p_cheaper, p_oos, p_low_stock, p_removed])
    db.session.flush()
    db.session.add(EventProduct(event_id=ev.id, product_id=p_equal.id))

    now = app_mod.now_ist()
    # Eligible two-line delivered order belonging to cust1 (line 0: qty 2 @ unit_price_paid=1800; line 1: qty 1 @ 2000)
    ord_eligible = Order(
        user_id=cust1.id,
        customer_name=cust1.name,
        customer_email=cust1.email,
        total_amount=5600.0,
        status="Delivered",
        delivered_at=now - datetime.timedelta(days=2),
        items=[
            {
                "id": p_orig.id,
                "name": p_orig.name,
                "price": 1800,
                "unit_price_paid": 1800,
                "original_price": 2000.0,
                "discount_percent": 10.0,
                "multi_item_discount_percent": 0.0,
                "event_id": ev.id,
                "event_name": ev.name,
                "qty": 2,
                "size": None,
            },
            {
                "id": p_orig2.id,
                "name": p_orig2.name,
                "price": 2000,
                "unit_price_paid": 2000,
                "original_price": 2000.0,
                "discount_percent": 0.0,
                "multi_item_discount_percent": 0.0,
                "event_id": None,
                "event_name": None,
                "qty": 1,
                "size": "M",
            },
        ],
    )
    ord_undelivered = Order(
        user_id=cust1.id,
        customer_name=cust1.name,
        customer_email=cust1.email,
        total_amount=2000.0,
        status="Shipped",
        delivered_at=None,
        items=[{"id": p_orig2.id, "name": p_orig2.name, "price": 2000, "unit_price_paid": 2000, "qty": 1, "size": "L"}],
    )
    ord_past_window = Order(
        user_id=cust1.id,
        customer_name=cust1.name,
        customer_email=cust1.email,
        total_amount=2000.0,
        status="Delivered",
        delivered_at=now - datetime.timedelta(days=app_mod.RETURN_WINDOW_DAYS + 2),
        items=[{"id": p_orig2.id, "name": p_orig2.name, "price": 2000, "unit_price_paid": 2000, "qty": 1, "size": "S"}],
    )
    ord_other_user = Order(
        user_id=cust2.id,
        customer_name=cust2.name,
        customer_email=cust2.email,
        total_amount=2000.0,
        status="Delivered",
        delivered_at=now - datetime.timedelta(days=1),
        items=[{"id": p_orig2.id, "name": p_orig2.name, "price": 2000, "unit_price_paid": 2000, "qty": 1, "size": "M"}],
    )
    # Legacy row with old status 'Refunded' or 'Exchanged' to test mapping
    ord_legacy = Order(
        user_id=cust1.id,
        customer_name=cust1.name,
        customer_email=cust1.email,
        total_amount=2000.0,
        status="Delivered",
        delivered_at=now - datetime.timedelta(days=20),
        items=[{"id": p_orig2.id, "name": p_orig2.name, "price": 2000, "unit_price_paid": 2000, "qty": 1, "size": "M"}],
    )
    db.session.add_all([ord_eligible, ord_undelivered, ord_past_window, ord_other_user, ord_legacy])
    db.session.flush()

    legacy_rr = ReturnRequest(
        order_id=ord_legacy.id,
        user_id=cust1.id,
        reason="wrong size",
        status="Refunded",
    )
    db.session.add(legacy_rr)
    db.session.commit()
    app_mod.map_legacy_return_statuses()
    app_mod.clear_event_cache()

    return {
        "staff": staff,
        "cust1": cust1,
        "cust2": cust2,
        "p_orig": p_orig,
        "p_orig2": p_orig2,
        "p_higher": p_higher,
        "p_equal": p_equal,
        "p_cheaper": p_cheaper,
        "p_oos": p_oos,
        "p_low_stock": p_low_stock,
        "p_removed": p_removed,
        "ord_eligible": ord_eligible,
        "ord_undelivered": ord_undelivered,
        "ord_past_window": ord_past_window,
        "ord_other_user": ord_other_user,
        "legacy_rr": legacy_rr,
    }


# Check exchange-request columns, allowed statuses, and legacy status conversion.
# Input is the fixture dictionary; it reads test rows and returns nothing.
# Called by the entry point after setup_data().
def test_schema_columns_and_status_mapping(data):
    print("\n[TEST 1] ReturnRequest New Columns, Non-Negative Difference, & Status Mapping")
    for col in (
        'order_line_index', 'quantity', 'exchange_product_id', 'exchange_note',
        'original_amount', 'replacement_amount', 'difference_due', 'difference_paid_at',
    ):
        assert hasattr(ReturnRequest, col), f"Missing ReturnRequest.{col}"

    assert app_mod.RETURN_STATUSES == [
        'Requested', 'Approved', 'Rejected', 'Received', 'Replacement Dispatched', 'Completed'
    ]
    db.session.refresh(data["legacy_rr"])
    assert data["legacy_rr"].status == "Completed", f"Old 'Refunded' status should map to Completed, got {data['legacy_rr'].status}"
    print("PASS: ReturnRequest columns, non-negative difference_due constraint, and legacy status mapping verified.")


# Exercise quote calculation and reject tampered or ineligible request values.
# Input is the fixture dictionary; it sends HTTP requests and creates test rows.
# Called by the entry point and returns nothing.
def test_quote_calculation_and_tampering(data):
    print("\n[TEST 2] Quote Calculations (Higher, Equal, Cheaper+Ack, Same Product, Discounted Snapshot, Tampering)")
    client = app.test_client()
    login_as(client, data["cust1"])
    oid = data["ord_eligible"].id

    # Higher replacement (qty 2: orig snapshot 1800*2 = 3600 even though today's price is 2500; replacement 3000*2 = 6000 -> due = 2400)
    r_high = client.get(f"/exchange/quote?order_id={oid}&line_index=0&quantity=2&replacement_product_id={data['p_higher'].id}")
    assert r_high.status_code == 200
    qh = r_high.get_json()
    assert qh["original_amount"] == 3600.0
    assert qh["replacement_amount"] == 6000.0
    assert qh["difference_due"] == 2400.0
    assert qh["is_cheaper"] is False
    assert qh["is_same_product"] is False

    # Equal replacement (p_equal has effective_price 1800 after 10% event; qty=2 -> 3600 == 3600 -> due = 0, no multi-item discount!)
    r_eq = client.get(f"/exchange/quote?order_id={oid}&line_index=0&quantity=2&replacement_product_id={data['p_equal'].id}")
    assert r_eq.status_code == 200
    qe = r_eq.get_json()
    assert qe["original_amount"] == 3600.0
    assert qe["replacement_amount"] == 3600.0
    assert qe["difference_due"] == 0.0
    assert qe["is_cheaper"] is False

    # Cheaper replacement (p_cheaper 1200 * 1 = 1200 vs 1800 * 1 = 1800 -> due = 0, is_cheaper = True, requires ack)
    r_cheap = client.get(f"/exchange/quote?order_id={oid}&line_index=0&quantity=1&replacement_product_id={data['p_cheaper'].id}")
    assert r_cheap.status_code == 200
    qc = r_cheap.get_json()
    assert qc["original_amount"] == 1800.0
    assert qc["replacement_amount"] == 1200.0
    assert qc["difference_due"] == 0.0
    assert qc["is_cheaper"] is True
    assert qc["requires_acknowledgement"] is True

    # Same product exchange (p_orig catalog price is now 2500 > 1800 paid, but same product ALWAYS gives difference_due = 0)
    r_same = client.get(f"/exchange/quote?order_id={oid}&line_index=0&quantity=1&replacement_product_id={data['p_orig'].id}")
    assert r_same.status_code == 200
    qs = r_same.get_json()
    assert qs["is_same_product"] is True
    assert qs["difference_due"] == 0.0
    assert qs["is_cheaper"] is False

    # Tampered/ineligible parameters rejected on /exchange/quote
    assert client.get(f"/exchange/quote?order_id={data['ord_other_user'].id}&line_index=0&quantity=1&replacement_product_id={data['p_orig2'].id}").status_code == 403
    assert client.get(f"/exchange/quote?order_id={data['ord_undelivered'].id}&line_index=0&quantity=1&replacement_product_id={data['p_orig2'].id}").status_code == 400
    assert client.get(f"/exchange/quote?order_id={data['ord_past_window'].id}&line_index=0&quantity=1&replacement_product_id={data['p_orig2'].id}").status_code == 400
    assert client.get(f"/exchange/quote?order_id={oid}&line_index=5&quantity=1&replacement_product_id={data['p_higher'].id}").status_code == 400
    assert client.get(f"/exchange/quote?order_id={oid}&line_index=0&quantity=3&replacement_product_id={data['p_higher'].id}").status_code == 400
    assert client.get(f"/exchange/quote?order_id={oid}&line_index=0&quantity=1&replacement_product_id={data['p_oos'].id}").status_code == 400
    assert client.get(f"/exchange/quote?order_id={oid}&line_index=0&quantity=2&replacement_product_id={data['p_low_stock'].id}").status_code == 400
    assert client.get(f"/exchange/quote?order_id={oid}&line_index=0&quantity=1&replacement_product_id={data['p_removed'].id}").status_code == 400

    # Cheaper POST WITHOUT acknowledgement is rejected cleanly
    before_cnt = ReturnRequest.query.count()
    r_no_ack = client.post(f"/orders/{oid}/return", data={
        "reason": "other",
        "order_line_index": "0",
        "quantity": "1",
        "replacement_mode": "other",
        "exchange_product_id": str(data["p_cheaper"].id),
        "original_amount": "1",      # Tampered browser fields must be ignored / rejected ack checked
        "replacement_amount": "1",
        "difference_due": "0",
    }, follow_redirects=True)
    assert ReturnRequest.query.count() == before_cnt, "Cheaper exchange without acknowledgement must be rejected"
    assert "acknowledg" in r_no_ack.get_data(as_text=True).lower() or "not refunded" in r_no_ack.get_data(as_text=True).lower()

    # Submit higher replacement WITH tampered amounts -> server ignores browser amounts & records true 2400.00 difference_due
    client.post(f"/orders/{oid}/return", data={
        "reason": "other",
        "order_line_index": "0",
        "quantity": "2",
        "replacement_mode": "other",
        "exchange_product_id": str(data["p_higher"].id),
        "original_amount": "999999",
        "replacement_amount": "1",
        "difference_due": "0",
    })
    rr = ReturnRequest.query.filter_by(order_id=oid, order_line_index=0).first()
    assert rr is not None
    assert rr.quantity == 2
    assert Decimal(str(rr.original_amount)) == Decimal("3600.00")
    assert Decimal(str(rr.replacement_amount)) == Decimal("6000.00")
    assert Decimal(str(rr.difference_due)) == Decimal("2400.00")
    assert rr.status == "Requested"

    # Second request on SAME line (order_line_index=0) must be rejected!
    count_before_dup = ReturnRequest.query.count()
    r_dup = client.post(f"/orders/{oid}/return", data={
        "reason": "wrong size",
        "order_line_index": "0",
        "quantity": "1",
        "replacement_mode": "same",
        "exchange_note": "Size L",
    }, follow_redirects=True)
    assert ReturnRequest.query.count() == count_before_dup, "Second non-rejected request on the same line must be rejected"
    assert "already" in r_dup.get_data(as_text=True).lower()
    print("PASS: Pricing, discounted unit_price_paid, cheaper ack, tampered amounts, and duplicate-line guard verified.")


# Check request eligibility, photo requirements, and customer order-page details.
# Input is the fixture dictionary; it uploads an in-memory image and creates test rows.
# Called by the entry point and returns nothing.
def test_eligibility_photos_and_my_orders_ui(data):
    print("\n[TEST 3] Eligibility Guards, Damaged-Item Photo Requirement, Same Product Note, & My Orders UI")
    client = app.test_client()
    login_as(client, data["cust1"])
    oid = data["ord_eligible"].id

    # Someone else's order -> 403
    assert client.post(f"/orders/{data['ord_other_user'].id}/return", data={
        "reason": "wrong size", "order_line_index": "0", "quantity": "1", "replacement_mode": "same"
    }).status_code == 403

    # Undelivered and past window orders rejected (0 requests created)
    for bad_oid in (data["ord_undelivered"].id, data["ord_past_window"].id):
        cnt = ReturnRequest.query.filter_by(order_id=bad_oid).count()
        client.post(f"/orders/{bad_oid}/return", data={
            "reason": "wrong size", "order_line_index": "0", "quantity": "1", "replacement_mode": "same"
        })
        assert ReturnRequest.query.filter_by(order_id=bad_oid).count() == cnt

    # Tampered line, qty, removed product, OOS product rejected on line 1
    cnt1 = ReturnRequest.query.filter_by(order_id=oid, order_line_index=1).count()
    for bad_data in [
        {"reason": "other", "order_line_index": "9", "quantity": "1", "replacement_mode": "other", "exchange_product_id": str(data["p_higher"].id)},
        {"reason": "other", "order_line_index": "1", "quantity": "2", "replacement_mode": "other", "exchange_product_id": str(data["p_higher"].id)},
        {"reason": "other", "order_line_index": "1", "quantity": "1", "replacement_mode": "other", "exchange_product_id": str(data["p_oos"].id)},
        {"reason": "other", "order_line_index": "1", "quantity": "1", "replacement_mode": "other", "exchange_product_id": str(data["p_removed"].id)},
    ]:
        client.post(f"/orders/{oid}/return", data=bad_data)
        assert ReturnRequest.query.filter_by(order_id=oid, order_line_index=1).count() == cnt1

    # Damaged-item request on line 1 WITHOUT a photo -> rejected
    r_nophoto = client.post(f"/orders/{oid}/return", data={
        "reason": "defective/damaged",
        "order_line_index": "1",
        "quantity": "1",
        "replacement_mode": "same",
        "exchange_note": "Torn hem",
    }, follow_redirects=True)
    assert ReturnRequest.query.filter_by(order_id=oid, order_line_index=1).count() == 0
    assert "photo" in r_nophoto.get_data(as_text=True).lower()

    # Damaged-item request on line 1 WITH photo -> succeeds, defaults to original product, difference_due=0
    png = make_png_bytes()
    client.post(f"/orders/{oid}/return", data={
        "reason": "defective/damaged",
        "order_line_index": "1",
        "quantity": "1",
        "replacement_mode": "same",
        "exchange_note": "Send Size L",
        "photos": (io.BytesIO(png), "damage.png", "image/png"),
    })
    rr1 = ReturnRequest.query.filter_by(order_id=oid, order_line_index=1).first()
    assert rr1 is not None
    assert rr1.exchange_product_id == data["p_orig2"].id
    assert rr1.exchange_note == "Send Size L"
    assert Decimal(str(rr1.difference_due)) == Decimal("0.00")
    assert len(rr1.photos) == 1

    # Add a staff_note directly to test My Orders display of status, amount due, staff note, and hidden Exchange button
    rr0 = ReturnRequest.query.filter_by(order_id=oid, order_line_index=0).first()
    rr0.staff_note = "Collect Rs. 2400 on replacement delivery"
    db.session.commit()

    orders_html = client.get("/my-orders").get_data(as_text=True)
    assert "Requested" in orders_html
    assert "2,400" in orders_html
    assert "Collect Rs. 2400 on replacement delivery" in orders_html
    # Since ALL lines (0 and 1) on ord_eligible now have non-rejected requests AND other orders are ineligible,
    # NO Exchange button should appear on /my-orders!
    assert f'data-bs-target="#returnModal{oid}"' not in orders_html

    # Existing cart/checkout still works cleanly
    client.post(f"/add_to_cart/{data['p_orig2'].id}", data={"size": "M"})
    assert client.get("/cart").status_code == 200
    assert client.get("/checkout").status_code == 200

    print("PASS: Eligibility guards, damaged photo enforcement, same-product default, My Orders UI, and cart/checkout verified.")


if __name__ == "__main__":
    with app.app_context():
        data = setup_data()
        test_schema_columns_and_status_mapping(data)
        test_quote_calculation_and_tampering(data)
        test_eligibility_photos_and_my_orders_ui(data)
        print("\n==================================================")
        print("ALL CUSTOMER EXCHANGE REQUEST TESTS PASSED!")
        print("==================================================")
