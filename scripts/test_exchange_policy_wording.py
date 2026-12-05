# This standalone suite checks exchange-policy wording across customer and staff pages.
# It imports app.py and models.py and uses an in-memory SQLite database.
# If you only remember one thing: it does not use Supabase data.
"""
Tests for Return & Exchange Policy rewrite and exchange wording pass.
Verifies wording, policy page sections, refund sentence audit, product/cart/checkout links,
My Orders / Staff Dashboard / Staff Exchange Requests labels, and non-interference.
Runs strictly against an isolated in-memory SQLite database (never Supabase).
"""
import os
import re
import sys
import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
os.environ['USE_SUPABASE'] = 'false'
os.environ['DATABASE_URL'] = 'sqlite:///:memory:'

import app as app_mod
from models import db, User, Product, Order, ReturnRequest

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


# Rebuild the isolated database and create users, a product, and delivered orders.
# Takes no arguments and returns a dictionary shared by the test functions.
# Called once by the script entry point; its writes stay in the test database.
def setup_data():
    db.drop_all()
    db.create_all()
    app_mod.clear_event_cache()
    app_mod.clear_gift_tier_cache()

    admin = User(name="Admin", email="admin@test.local", role="admin")
    staff = User(name="Staff", email="staff@test.local", role="staff")
    customer = User(name="Customer", email="cust@test.local", role="customer")
    db.session.add_all([admin, staff, customer])
    db.session.flush()

    prod = Product(
        name="Silk Exchange Test Saree",
        category="Womenswear",
        brand="Sarees",
        price=3500.0,
        img="saree_test.jpg",
        stock=5,
        is_active=True,
    )
    db.session.add(prod)
    db.session.flush()

    delivered_order = Order(
        user_id=customer.id,
        customer_name=customer.name,
        customer_email=customer.email,
        total_amount=3500.0,
        status="Delivered",
        delivered_at=app_mod.now_ist() - datetime.timedelta(days=1),
        items=[{
            "id": prod.id,
            "name": prod.name,
            "price": 3500,
            "unit_price_paid": 3500,
            "original_price": 3500.0,
            "discount_percent": 0.0,
            "multi_item_discount_percent": 0.0,
            "event_id": None,
            "event_name": None,
            "qty": 1,
            "size": None,
        }],
    )
    db.session.add(delivered_order)
    db.session.flush()

    old_delivered_order = Order(
        user_id=customer.id,
        customer_name=customer.name,
        customer_email=customer.email,
        total_amount=3500.0,
        status="Delivered",
        delivered_at=app_mod.now_ist() - datetime.timedelta(days=15),
        items=delivered_order.items,
    )
    db.session.add(old_delivered_order)
    db.session.flush()

    ret_req = ReturnRequest(
        order_id=old_delivered_order.id,
        user_id=customer.id,
        reason="wrong size",
        details="Need larger size",
        status="Requested",
    )
    db.session.add(ret_req)
    db.session.commit()

    return {
        "admin": admin,
        "staff": staff,
        "customer": customer,
        "prod": prod,
        "delivered_order": delivered_order,
        "ret_req": ret_req,
    }


# Check the policy page link, required sections, and dynamic exchange window.
# Input is the fixture dictionary; it makes test-client requests and returns nothing.
# Called by the entry point after setup_data().
def test_footer_and_policy_page(data):
    print("\n[TEST 1] Footer Link, Policy Page Status 200, & All Required Sections")
    client = app.test_client()

    home_html = client.get("/").get_data(as_text=True)
    assert 'href="/return-policy"' in home_html
    assert "Return &amp; Exchange Policy" in home_html or "Return & Exchange Policy" in home_html

    resp = client.get("/return-policy")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    # Title, Last updated, Contents TOC
    assert "Return &amp; Exchange Policy" in html or "Return & Exchange Policy" in html
    assert "Last updated" in html
    assert "Contents" in html

    # All required sections and details
    for snippet in [
        f"{app_mod.RETURN_WINDOW_DAYS} days",
        "do not give cash refunds",
        "unused, unwashed",
        "tags, labels, and packaging intact",
        "Non-exchangeable",
        "My Orders",
        "2,500",
        "3,200",
        "700",
        "3,000",
        "2,200",
        "800",
        "Same-product exchanges",
        "no price difference",
        "48 hours",
        "Cash on Delivery",
        "Complimentary gifts",
        "Jayalaxmi Silks",
        "Bannanje, Udupi, Udupi-Dist",
        "Karnataka-576101",
        "9:30 AM",
    ]:
        assert snippet.lower() in html.lower(), f"Missing policy snippet: {snippet!r}"

    # Verify return_window_days actually comes from RETURN_WINDOW_DAYS dynamically
    tpl_path = os.path.join(app.root_path, "templates", "return_policy.html")
    with open(tpl_path, "r", encoding="utf-8") as fh:
        tpl_src = fh.read()
    assert "{{ return_window_days }}" in tpl_src
    print("PASS: Footer link opens /return-policy (200) with TOC, Last updated, dynamic window, and all sections.")


# Search templates and rendered policy wording for unintended refund promises.
# Input is the fixture dictionary; it reads files and makes one test request.
# Called by the entry point and returns nothing.
def test_refund_audit_across_templates_and_app(data):
    print("\n[TEST 2] Refund & Money-Back Wording Audit Across All Templates")
    templates_dir = os.path.join(app.root_path, "templates")
    for root, _, files in os.walk(templates_dir):
        for fname in files:
            if not fname.endswith(".html"):
                continue
            fpath = os.path.join(root, fname)
            with open(fpath, "r", encoding="utf-8") as fh:
                content = fh.read()
            lower = content.lower()
            assert "money back" not in lower and "money-back" not in lower, f"'money back' found in {fname}"
            assert "view return policy" not in lower, f"Old 'View return policy' found in {fname}"
            assert "easy returns" not in lower, f"Old 'easy returns' found in {fname}"
            assert "arrange the applicable refund" not in lower, f"Refund promise found in {fname}"
            assert "within 7 business days" not in lower, f"7 business days refund promise found in {fname}"

    # Inspect every sentence mentioning 'refund' in rendered policy page
    client = app.test_client()
    policy_html = client.get("/return-policy").get_data(as_text=True)
    plain = re.sub(r"<[^>]+>", " ", policy_html)
    plain = re.sub(r"\s+", " ", plain)
    sentences = re.split(r"(?<=[.!?])\s+", plain)
    refund_sentences = [s.strip() for s in sentences if "refund" in s.lower()]
    assert len(refund_sentences) >= 1, "Policy page should explicitly state we do not give refunds"
    for s in refund_sentences:
        sl = s.lower()
        assert any(neg in sl for neg in ("no cash refund", "do not give", "no refund", "not refundable")), (
            f"Unexpected non-negative refund sentence in policy: {s!r}"
        )
    print(f"  Policy 'refund' sentences verified ({len(refund_sentences)}):")
    for s in refund_sentences:
        print(f"    - {s}")
    print("PASS: No template promises a refund or money back; all remaining 'refund' sentences state no refunds.")


# Check exchange-policy wording and links on product, cart, and checkout pages.
# Input is the fixture dictionary; it signs in and uses a test client.
# Called by the entry point; changes remain in the isolated test database.
def test_product_cart_checkout_exchange_lines(data):
    print("\n[TEST 3] Product Detail, Cart, and Checkout Exchange Policy Lines")
    client = app.test_client()
    login_as(client, data["customer"])

    # Product detail
    det_html = client.get(f"/product/{data['prod'].id}").get_data(as_text=True)
    expected_phrase = f"{app_mod.RETURN_WINDOW_DAYS}-day easy exchange"
    assert expected_phrase in det_html
    assert "View exchange policy" in det_html
    assert 'href="/return-policy"' in det_html

    # Cart
    client.post(f"/add_to_cart/{data['prod'].id}")
    cart_html = client.get("/cart").get_data(as_text=True)
    assert expected_phrase in cart_html
    assert 'href="/return-policy"' in cart_html
    assert 'target="_blank"' in cart_html
    assert 'rel="noopener"' in cart_html
    assert "View exchange policy" in cart_html

    # Checkout
    chk_html = client.get("/checkout").get_data(as_text=True)
    assert expected_phrase in chk_html
    assert 'href="/return-policy"' in chk_html
    assert 'target="_blank"' in chk_html
    assert 'rel="noopener"' in chk_html
    assert "View exchange policy" in chk_html
    print("PASS: Exchange lines and new-tab links verified on product detail, cart, and checkout.")


# Check customer exchange requests, staff labels, and key pages for each role.
# Input is the fixture dictionary; it submits a test request and checks responses.
# Called by the entry point and returns nothing.
def test_my_orders_staff_labels_and_unchanged_backend(data):
    print("\n[TEST 4] My Orders 'Exchange' Button, Staff 'Exchange Requests' Labels, & Existing Pages")
    cust_client = app.test_client()
    login_as(cust_client, data["customer"])
    orders_html = cust_client.get("/my-orders").get_data(as_text=True)
    assert ">Exchange</button>" in orders_html
    assert ">Return</button>" not in orders_html
    assert "Request exchange for Order" in orders_html
    assert "Submit exchange request" in orders_html

    # Submitting an exchange request still works on the untouched /orders/<id>/return route & statuses
    r_sub = cust_client.post(
        f"/orders/{data['delivered_order'].id}/return",
        data={"reason": "wrong size", "details": "Need M"},
        follow_redirects=True,
    )
    assert r_sub.status_code == 200
    assert "exchange request has been submitted" in r_sub.get_data(as_text=True).lower()
    assert app_mod.RETURN_STATUSES == [
        'Requested', 'Approved', 'Rejected', 'Received', 'Replacement Dispatched', 'Completed'
    ]

    staff_client = app.test_client()
    login_as(staff_client, data["staff"])
    dash_html = staff_client.get("/staff/dashboard").get_data(as_text=True)
    assert "Exchange Requests" in dash_html
    assert "Manage Returns" not in dash_html

    staff_ret_html = staff_client.get("/staff/returns").get_data(as_text=True)
    assert "Exchange Requests" in staff_ret_html

    staff_det_html = staff_client.get(f"/staff/returns/{data['ret_req'].id}").get_data(as_text=True)
    assert f"Exchange Request #{data['ret_req'].id}" in staff_det_html
    assert "Back to exchange requests" in staff_det_html

    # Existing core pages unaffected
    assert app.test_client().get("/login").status_code == 200
    for path in ["/", "/offline-store", "/feedback"]:
        assert cust_client.get(path).status_code == 200
    assert staff_client.get("/staff/catalog").status_code == 200

    admin_client = app.test_client()
    login_as(admin_client, data["admin"])
    assert admin_client.get("/admin/dashboard").status_code == 200

    print("PASS: My Orders, Staff Dashboard, Staff Exchange Requests labels, and existing routes verified.")


if __name__ == "__main__":
    with app.app_context():
        data = setup_data()
        test_footer_and_policy_page(data)
        test_refund_audit_across_templates_and_app(data)
        test_product_cart_checkout_exchange_lines(data)
        test_my_orders_staff_labels_and_unchanged_backend(data)
        print("\n==================================================")
        print("ALL EXCHANGE WORDING & POLICY TESTS PASSED!")
        print("==================================================")
