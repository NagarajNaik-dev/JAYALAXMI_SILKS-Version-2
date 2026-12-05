# This standalone integration suite checks event authorization, cache, and pricing.
# It imports app.py and models.py and uses an in-memory SQLite database.
# If you only remember one thing: the suite compares server prices through checkout.
"""
Comprehensive test suite for Part 2 Review Fixes (A, B, C) & Part 3 (Event Discounts).
Runs strictly against an isolated in-memory SQLite database so Supabase is never touched.
"""
import os
import sys
import datetime

# Force isolated in-memory SQLite BEFORE importing app
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
os.environ['USE_SUPABASE'] = 'false'
os.environ['DATABASE_URL'] = 'sqlite:///:memory:'

from sqlalchemy import event as sa_event
import app as app_mod
from models import db, User, Product, Event, EventProduct, Order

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
        sess['cart'] = []


# Rebuild the in-memory database, clear event cache, and create test users,
# products, and events. Returns the shared fixture dictionary used by the tests.
# Called once by the script entry point; all changes stay in the test database.
def setup_base_data():
    db.drop_all()
    db.create_all()
    app_mod.clear_event_cache()

    admin = User(name="Admin User", email="admin@test.local", role="admin")
    staff = User(name="Staff User", email="staff@test.local", role="staff")
    customer = User(name="Customer User", email="cust@test.local", role="customer")
    db.session.add_all([admin, staff, customer])
    db.session.flush()

    today = app_mod.now_ist().date()
    ev_main = Event(
        name="Deepavali Silk Fest",
        event_type="festival",
        theme="diwali",
        headline="Deepavali Celebrations",
        subtext="Celebrate in pure silk.",
        starts_on=today - datetime.timedelta(days=1),
        ends_on=today + datetime.timedelta(days=5),
        priority=100,
        web_discount_percent=8.0,
        store_offer_text="Visit store for 20% off",
        is_active=True,
    )
    ev_low = Event(
        name="Weekend Special",
        event_type="season",
        theme="generic",
        starts_on=today - datetime.timedelta(days=1),
        ends_on=today + datetime.timedelta(days=10),
        priority=50,
        web_discount_percent=5.0,
        is_active=True,
    )
    db.session.add_all([ev_main, ev_low])
    db.session.flush()

    # 30 Womenswear products (first 10 linked to ev_main)
    womens = []
    for i in range(30):
        p = Product(
            name=f"Kanchipuram Silk {i+1}",
            category="Womenswear",
            brand="Sarees",
            price=1000.0 + i * 100.0,
            img="test.jpg",
            is_premium=False,
        )
        db.session.add(p)
        womens.append(p)

    # Menswear, Kidswear, Watches for card & cart tests
    mens_discounted = Product(name="Silk Kurta", category="Menswear", brand="Royal", price=1000.0, img="test.jpg", is_premium=False)
    mens_regular = Product(name="Cotton Shirt", category="Menswear", brand="Royal", price=500.0, img="test.jpg", is_premium=False)
    kids_regular = Product(name="Kids Kurta", category="Kidswear", brand="Minis", price=1005.0, img="test.jpg", is_premium=False)
    watch_regular = Product(name="Classic Watch", category="Watches", brand="Titan", price=1500.0, img="test.jpg", is_premium=False)
    saree_premium = Product(name="Bridal Royal Zari", category="Womenswear", brand="Sarees", price=5000.0, img="test.jpg", is_premium=True)
    db.session.add_all([mens_discounted, mens_regular, kids_regular, watch_regular, saree_premium])
    db.session.flush()

    for p in womens[:10]:
        db.session.add(EventProduct(event_id=ev_main.id, product_id=p.id))
    db.session.add(EventProduct(event_id=ev_main.id, product_id=mens_discounted.id))
    # Overlap mens_discounted in ev_low too (5% vs 8% -> must pick 8%, no stacking)
    db.session.add(EventProduct(event_id=ev_low.id, product_id=mens_discounted.id))
    db.session.commit()

    return {
        "admin": admin,
        "staff": staff,
        "customer": customer,
        "ev_main": ev_main,
        "ev_low": ev_low,
        "womens": womens,
        "mens_discounted": mens_discounted,
        "mens_regular": mens_regular,
        "kids_regular": kids_regular,
        "watch_regular": watch_regular,
        "saree_premium": saree_premium,
    }


# Check staff/customer access to admin routes and reject invalid event offers.
# Input is the fixture from setup_base_data(); requests and assertions have no return.
# Called by the entry point and writes only test records to the isolated database.
def test_authorization_audit(data):
    print("\n[A] AUTHORIZATION AUDIT")
    client = app.test_client()
    ev_id = data["ev_main"].id
    prod_id = data["mens_regular"].id
    prem_id = data["saree_premium"].id

    # State-changing routes that MUST require admin (403 for staff and customer)
    admin_only_posts = [
        ("/admin/events/new", {"name": "Unauthorized Event", "web_discount_percent": "5"}),
        (f"/admin/events/{ev_id}/edit", {"name": "Hacked", "web_discount_percent": "5"}),
        (f"/admin/events/{ev_id}/toggle", {}),
        (f"/admin/events/{ev_id}/duplicate", {}),
        (f"/admin/events/{ev_id}/delete", {}),
        (f"/admin/events/{ev_id}/products/add", {"product_id": str(prod_id)}),
        (f"/admin/events/{ev_id}/products/add-category", {"category": "Menswear"}),
        (f"/admin/events/{ev_id}/products/{data['mens_discounted'].id}/remove", {}),
        (f"/admin/products/{prod_id}/toggle-premium", {}),
    ]
    admin_only_gets = [
        "/admin/events/new",
        f"/admin/events/{ev_id}/edit",
    ]

    for role_name, user in [("customer", data["customer"]), ("staff", data["staff"])]:
        login_as(client, user)
        for url in admin_only_gets:
            resp = client.get(url)
            assert resp.status_code == 403, f"{role_name} should get 403 on GET {url}, got {resp.status_code}"
        for url, payload in admin_only_posts:
            resp = client.post(url, data=payload)
            assert resp.status_code == 403, f"{role_name} should get 403 on POST {url}, got {resp.status_code}"

    # Staff retains read-only access to /admin/events and /admin/events/<id>/products
    login_as(client, data["staff"])
    assert client.get("/admin/events").status_code == 200
    assert client.get(f"/admin/events/{ev_id}/products").status_code == 200

    # Customer blocked from /admin/events and /admin/events/<id>/products too
    login_as(client, data["customer"])
    assert client.get("/admin/events").status_code == 403
    assert client.get(f"/admin/events/{ev_id}/products").status_code == 403

    # Admin can toggle premium and add/remove non-premium, and server rejects premium product addition
    login_as(client, data["admin"])
    resp_prem = client.post(f"/admin/events/{ev_id}/products/add", data={"product_id": str(prem_id)}, follow_redirects=True)
    assert resp_prem.status_code == 200
    assert EventProduct.query.filter_by(event_id=ev_id, product_id=prem_id).first() is None, "Premium product must NOT be added"

    # Admin discount > 10% rejected
    resp_over = client.post("/admin/events/new", data={"name": "Too High", "web_discount_percent": "15"}, follow_redirects=True)
    assert resp_over.status_code == 200
    assert Event.query.filter_by(name="Too High").first() is None, "Event with >10% discount must be rejected"

    print("PASS: All state-changing routes strictly enforce @admin_required; staff has read-only access; premium & >10% rejected.")


# Measure event-query counts for cold and warm pages and verify cache invalidation.
# Input is the shared fixture; SQLAlchemy calls before_exec during database queries.
# Removes its temporary query listener in finally and returns nothing.
def test_performance_and_caching(data):
    print("\n[B] PERFORMANCE & CACHING")
    client = app.test_client()
    queries = []

    # Collect SQL statements as the database engine runs each query.
    # SQLAlchemy supplies these arguments; the callback appends statements locally.
    def before_exec(conn, cursor, statement, parameters, context, executemany):
        queries.append(statement)

    sa_event.listen(db.engine, "before_cursor_execute", before_exec)
    try:
        # 1. Cold cache measurement
        app_mod.clear_event_cache()
        queries.clear()
        r_home_cold = client.get("/")
        assert r_home_cold.status_code == 200
        home_cold_total = len(queries)
        home_cold_event = sum(1 for q in queries if "event" in q.lower())

        app_mod.clear_event_cache()
        queries.clear()
        r_cat_cold = client.get("/category/Womenswear")
        assert r_cat_cold.status_code == 200
        cat_cold_total = len(queries)
        cat_cold_event = sum(1 for q in queries if "event" in q.lower())

        # 2. Warm cache measurement
        queries.clear()
        r_home_warm = client.get("/")
        assert r_home_warm.status_code == 200
        home_warm_total = len(queries)
        home_warm_event = sum(1 for q in queries if "event" in q.lower())

        queries.clear()
        r_cat_warm = client.get("/category/Womenswear")
        assert r_cat_warm.status_code == 200
        cat_warm_total = len(queries)
        cat_warm_event = sum(1 for q in queries if "event" in q.lower())

        print(f"  Home cold: total={home_cold_total}, event_queries={home_cold_event}")
        print(f"  Home warm: total={home_warm_total}, event_queries={home_warm_event}")
        print(f"  Category (30 products) cold: total={cat_cold_total}, event_queries={cat_cold_event}")
        print(f"  Category (30 products) warm: total={cat_warm_total}, event_queries={cat_warm_event}")

        assert cat_cold_event <= 2, f"Category cold event queries must be <= 2, got {cat_cold_event}"
        assert cat_warm_event == 0, f"Category warm event queries must be 0, got {cat_warm_event}"
        assert home_cold_event <= 2, f"Home cold event queries must be <= 2, got {home_cold_event}"
        assert home_warm_event == 0, f"Home warm event queries must be 0, got {home_warm_event}"

        # 3. Verify cache invalidation on commit
        ev = data["ev_main"]
        ev.web_discount_percent = 10.0
        db.session.commit()
        assert app_mod.effective_price(data["mens_discounted"]).discount_percent == 10.0
        ev.web_discount_percent = 8.0
        db.session.commit()
        assert app_mod.effective_price(data["mens_discounted"]).discount_percent == 8.0
    finally:
        sa_event.remove(db.engine, "before_cursor_execute", before_exec)

    print("PASS: Cold cache <= 2 event queries, warm cache == 0 event queries, cache auto-invalidates on mutations.")


# Check the Offers link, event ribbons, and the empty state when events are inactive.
# Input is the shared fixture; HTTP responses and temporary event changes are asserted.
# Called by the entry point and returns nothing.
def test_offers_link_and_ui(data):
    print("\n[C] OFFERS LINK & PART 3 UI RIBBONS")
    client = app.test_client()

    # Live event -> Offers link present, ribbons present
    html_home = client.get("/").get_data(as_text=True)
    assert 'href="/offers"' in html_home, "Offers navbar link must show while an event is live"

    html_cat = client.get("/category/Womenswear").get_data(as_text=True)
    assert "Festive offer -8%" in html_cat

    html_brand = client.get("/menswear/Royal").get_data(as_text=True)
    assert "Festive offer -8%" in html_brand
    assert "920" in html_brand
    assert "1,000" in html_brand

    html_detail = client.get(f"/product/{data['mens_discounted'].id}").get_data(as_text=True)
    assert "Festive offer -8%" in html_detail
    assert "Offer ends " in html_detail
    assert "920" in html_detail

    # Non-discounted product detail has NO ribbon
    html_detail_reg = client.get(f"/product/{data['watch_regular'].id}").get_data(as_text=True)
    assert "Festive offer -" not in html_detail_reg
    assert "Offer ends " not in html_detail_reg

    # Deactivate all events -> Offers link hidden, /offers shows friendly empty message with category links
    data["ev_main"].is_active = False
    data["ev_low"].is_active = False
    db.session.commit()

    html_home_off = client.get("/").get_data(as_text=True)
    assert 'href="/offers"' not in html_home_off, "Offers navbar link must be hidden when no event is live"
    assert "Festive offer -" not in html_home_off

    html_offers_off = client.get("/offers").get_data(as_text=True)
    assert "No active" in html_offers_off or "no active" in html_offers_off.lower()
    for cat_link in ["/menswear", "/womenswear", "/kidswear", "/watches"]:
        assert cat_link in html_offers_off, f"/offers empty state must link to {cat_link}"

    # Reactivate events
    data["ev_main"].is_active = True
    data["ev_low"].is_active = True
    db.session.commit()
    print("PASS: Offers navbar link & ribbons appear only while live; friendly empty /offers works.")


# Add items, compare cart and checkout totals, submit checkout, then verify the order.
# Inputs describe the test client, product quantities/sizes, and expected totals.
# Returns the saved Order row; called by the pricing-case test below.
def place_and_verify_order(client, items_to_add, expected_total, expected_festive_savings=0, expected_multi_savings=0):
    with client.session_transaction() as sess:
        sess["cart"] = []

    for prod, qty, size in items_to_add:
        for _ in range(qty):
            form_data = {"price": "1", "total": "1"}  # Tampered fields that MUST be ignored
            if size:
                form_data["size"] = size
            r = client.post(f"/add_to_cart/{prod.id}", data=form_data)
            assert r.status_code == 302

    cart_resp = client.get("/cart")
    assert cart_resp.status_code == 200
    cart_html = cart_resp.get_data(as_text=True)

    checkout_resp = client.get("/checkout")
    assert checkout_resp.status_code == 200
    checkout_html = checkout_resp.get_data(as_text=True)

    formatted_expected = f"₹{expected_total:,}"
    assert formatted_expected in cart_html, f"Expected {formatted_expected} in cart page"
    assert formatted_expected in checkout_html, f"Expected {formatted_expected} in checkout page"

    if expected_festive_savings > 0:
        assert "Festive offer savings" in cart_html
        assert "Festive offer savings" in checkout_html
    if expected_multi_savings > 0:
        assert "Multi-item savings" in cart_html
        assert "Multi-item savings" in checkout_html

    # Submit checkout with tampered price fields
    post_resp = client.post(
        "/checkout",
        data={"phone": "9876543210", "address": "Udupi Main Rd", "price": "1", "total_amount": "1", "discount": "9999"},
        follow_redirects=True,
    )
    assert post_resp.status_code == 200
    order = Order.query.order_by(Order.id.desc()).first()
    assert order is not None
    assert int(order.total_amount) == expected_total, f"Order total {order.total_amount} != expected {expected_total}"

    # Verify My Orders displays matching total
    my_orders_html = client.get("/my-orders").get_data(as_text=True)
    assert formatted_expected in my_orders_html
    return order


# Compare saved order-line prices with cart and checkout prices across discount cases.
# Input is the fixture dictionary; it creates test orders and returns nothing.
# Called by the entry point after shared data has been set up.
def test_cart_checkout_order_cases(data):
    print("\n[PART 3] CART = CHECKOUT = SAVED ORDER ACROSS ALL PRICING CASES")
    client = app.test_client()
    login_as(client, data["customer"])

    # Case 1: No discount (1 regular item, ₹1,500)
    o1 = place_and_verify_order(client, [(data["watch_regular"], 1, None)], expected_total=1500)
    assert o1.items[0]["unit_price_paid"] == 1500
    assert o1.items[0]["discount_percent"] == 0.0
    assert o1.items[0]["multi_item_discount_percent"] == 0.0
    print("  Case 1 (No discount): ₹1,500 == ₹1,500 == ₹1,500 PASS")

    # Case 2: Event discount only (1 discounted item, ₹1,000 - 8% = ₹920; overlaps 5% & 8% -> 8%, no stacking)
    o2 = place_and_verify_order(client, [(data["mens_discounted"], 1, "M")], expected_total=920, expected_festive_savings=80)
    assert o2.items[0]["unit_price_paid"] == 920
    assert o2.items[0]["discount_percent"] == 8.0
    assert o2.items[0]["multi_item_discount_percent"] == 0.0
    assert o2.items[0]["event_id"] == data["ev_main"].id
    print("  Case 2 (Event discount, overlapping non-stacking): ₹920 == ₹920 == ₹920 PASS")

    # Case 3: Multi-item only (2 non-event items of ₹1,005 -> round_half_up(1005*0.9)=905 each -> ₹1,810)
    o3 = place_and_verify_order(client, [(data["kids_regular"], 2, "M")], expected_total=1810, expected_multi_savings=200)
    assert o3.items[0]["unit_price_paid"] == 905
    assert o3.items[0]["discount_percent"] == 0.0
    assert o3.items[0]["multi_item_discount_percent"] == 10.0
    print("  Case 3 (Multi-item only + half-up rounding): ₹1,810 == ₹1,810 == ₹1,810 PASS")

    # Case 4: Mix of event-discounted (₹1,000 -> ₹920) + undiscounted (₹500 -> ₹450 multi-item) = ₹1,370
    o4 = place_and_verify_order(
        client,
        [(data["mens_discounted"], 1, "L"), (data["mens_regular"], 1, "L")],
        expected_total=1370,
        expected_festive_savings=80,
        expected_multi_savings=50,
    )
    by_id = {it["id"]: it for it in o4.items}
    assert by_id[data["mens_discounted"].id]["unit_price_paid"] == 920
    assert by_id[data["mens_discounted"].id]["multi_item_discount_percent"] == 0.0
    assert by_id[data["mens_regular"].id]["unit_price_paid"] == 450
    assert by_id[data["mens_regular"].id]["multi_item_discount_percent"] == 10.0
    print("  Case 4 (Mix event + multi-item, no stacking): ₹1,370 == ₹1,370 == ₹1,370 PASS")

    # Case 5a: 2 Premium products (₹5,000 each -> never discounted -> ₹10,000)
    o5a = place_and_verify_order(client, [(data["saree_premium"], 2, None)], expected_total=10000)
    assert o5a.items[0]["unit_price_paid"] == 5000
    assert o5a.items[0]["discount_percent"] == 0.0
    assert o5a.items[0]["multi_item_discount_percent"] == 0.0
    print("  Case 5a (2 Premium products): ₹10,000 == ₹10,000 == ₹10,000 PASS")

    # Case 5b: 1 Premium (₹5,000) + 1 Regular non-event (₹500 -> ₹450) = ₹5,450
    o5b = place_and_verify_order(
        client,
        [(data["saree_premium"], 1, None), (data["mens_regular"], 1, "S")],
        expected_total=5450,
        expected_multi_savings=50,
    )
    by_id_5b = {it["id"]: it for it in o5b.items}
    assert by_id_5b[data["saree_premium"].id]["unit_price_paid"] == 5000
    assert by_id_5b[data["mens_regular"].id]["unit_price_paid"] == 450
    print("  Case 5b (Premium + Regular in cart): ₹5,450 == ₹5,450 == ₹5,450 PASS")


# Verify checkout reprices a cart after its event ends and legacy orders still render.
# Input is the fixture dictionary; it creates orders and issues customer/staff requests.
# Called last by the entry point and returns nothing.
def test_event_ended_while_cart_open_and_legacy_orders(data):
    print("\n[EDGE CASES] EVENT ENDED WHILE CART OPEN & LEGACY ORDERS")
    client = app.test_client()
    login_as(client, data["customer"])

    # Add discounted item while event is live (₹920)
    r = client.post(f"/add_to_cart/{data['mens_discounted'].id}", data={"size": "M"})
    assert r.status_code == 302
    with client.session_transaction() as sess:
        assert sess["cart"][0]["unit_price_paid"] == 920

    # Now deactivate event while cart is open
    data["ev_main"].is_active = False
    data["ev_low"].is_active = False
    db.session.commit()

    # Place order directly -> server must re-price to current ₹1,000 and show notice!
    resp = client.post(
        "/checkout",
        data={"phone": "9876543210", "address": "Udupi"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "ended or changed" in html.lower()
    order = Order.query.order_by(Order.id.desc()).first()
    assert int(order.total_amount) == 1000, f"Expected re-priced order total 1000, got {order.total_amount}"

    # Legacy order without snapshot fields renders cleanly on /my-orders
    legacy = Order(
        user_id=data["customer"].id,
        customer_name=data["customer"].name,
        customer_email=data["customer"].email,
        total_amount=2250.0,
        status="Delivered",
        items=[{"id": data["watch_regular"].id, "name": "Legacy Watch", "price": 1250.0, "qty": 2, "size": None}],
    )
    db.session.add(legacy)
    db.session.commit()
    my_orders_resp = client.get("/my-orders")
    assert my_orders_resp.status_code == 200
    assert "Legacy Watch" in my_orders_resp.get_data(as_text=True)

    # Existing pages unaffected
    anon_client = app.test_client()
    assert anon_client.get("/login").status_code == 200
    assert anon_client.get("/return-policy").status_code == 200
    assert anon_client.get("/offline-store").status_code == 200
    login_as(client, data["admin"])
    assert client.get("/admin/dashboard").status_code == 200
    assert client.get("/admin/events").status_code == 200
    assert client.get("/staff/orders").status_code == 200

    print("PASS: Event expiration mid-cart re-prices with notice; legacy orders & core routes unaffected.")


if __name__ == "__main__":
    with app.app_context():
        data = setup_base_data()
        test_authorization_audit(data)
        test_performance_and_caching(data)
        test_offers_link_and_ui(data)
        test_cart_checkout_order_cases(data)
        test_event_ended_while_cart_open_and_legacy_orders(data)
        print("\n==================================================")
        print("ALL PART 2 FIXES & PART 3 TESTS PASSED!")
        print("==================================================")
