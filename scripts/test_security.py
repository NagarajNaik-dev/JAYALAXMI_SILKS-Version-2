# This standalone suite checks CSRF, cookies, headers, and startup security guards.
# It imports app.py and models.py and uses an in-memory SQLite database.
# If you only remember one thing: the security checks avoid Supabase data.
"""
Security & Hardening Tests:
- Flask-WTF CSRFProtect enabled globally (no routes exempted)
- POST without csrf_token rejected & POST with csrf_token works for:
  add to cart, checkout, order cancel, review submit, exchange request,
  staff status update, admin event toggle, gift tier toggle
- JSON CSRF error returns JSON 400; normal HTML CSRF error redirects with flash
- No GET request changes any data (including former GET mutations /add_to_cart and /logout)
- Session cookie flags (HttpOnly, SameSite=Lax, Secure outside FLASK_DEBUG) and 7-day permanent lifetime
- Security headers present (including HSTS strictly on secure requests, no CSP)
- App refuses to start without SECRET_KEY when FLASK_DEBUG is false; allows fallback in debug mode
- /auth/google redirects (302) and existing core pages return 200
Runs strictly in an isolated in-memory database (never Supabase).
"""
import os
import re
import sys
import subprocess
import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
os.environ['USE_SUPABASE'] = 'false'
os.environ['DATABASE_URL'] = 'sqlite:///:memory:'
os.environ.setdefault('SECRET_KEY', 'test_secret_key_for_isolated_security_suite')

import app as app_mod
from models import (
    db, User, Product, Order, ProductReview, ReturnRequest,
    Event, GiftTier
)

app = app_mod.app
app.config['TESTING'] = True
app.config['TERMS_GATE_ENABLED'] = False
assert app.config.get('WTF_CSRF_ENABLED', True) is True


# Give a test client the session values from a user-info dictionary.
# It takes the client and user details, updates the session, and returns nothing.
# Tests call it before requests that require a particular role.
def login_as(client, user_info):
    with client.session_transaction() as sess:
        sess['user_id'] = user_info['id']
        sess['user_name'] = user_info['name']
        sess['user_role'] = user_info['role']


# Find a CSRF token in a rendered form or meta tag.
# Input is HTML text; returns the token or raises if neither location is present.
# Security tests call it before making protected POST requests.
def extract_csrf_from_html(html):
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    if m:
        return m.group(1)
    m_meta = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', html)
    assert m_meta, "Could not find csrf_token in rendered HTML"
    return m_meta.group(1)


# Rebuild the isolated database and create users, products, events, and orders.
# Takes no arguments and returns a dictionary of IDs and role data.
# Called once by the script entry point; all rows are test-only data.
def setup_data():
    with app.app_context():
        db.drop_all()
        db.create_all()
        app_mod.clear_event_cache()
        app_mod.clear_gift_tier_cache()

        admin = User(name="Admin", email="admin@test.local", role="admin")
        staff = User(name="Staff", email="staff@test.local", role="staff")
        cust = User(name="Customer", email="cust@test.local", role="customer")
        db.session.add_all([admin, staff, cust])
        db.session.flush()

        prod = Product(
            name="Security Test Saree",
            category="Womenswear",
            brand="Sarees",
            price=2000.0,
            img="s1.jpg",
            stock=10,
            is_active=True,
        )
        db.session.add(prod)
        db.session.flush()

        today = app_mod.now_ist().date()
        ev = Event(
            name="Security Event",
            event_type="festival",
            theme="diwali",
            starts_on=today,
            ends_on=today + datetime.timedelta(days=2),
            priority=5,
            web_discount_percent=10,
            is_active=False,
        )
        tier = GiftTier(name="Security Tier", min_amount=1500, is_active=False)
        db.session.add_all([ev, tier])
        db.session.flush()

        delivered_order = Order(
            user_id=cust.id,
            customer_name=cust.name,
            customer_email=cust.email,
            total_amount=2000.0,
            status="Delivered",
            delivered_at=app_mod.now_ist() - datetime.timedelta(days=1),
            items=[{"id": prod.id, "name": prod.name, "price": 2000, "unit_price_paid": 2000, "qty": 1, "size": None}],
        )
        pending_order = Order(
            user_id=cust.id,
            customer_name=cust.name,
            customer_email=cust.email,
            total_amount=2000.0,
            status="Pending",
            items=[{"id": prod.id, "name": prod.name, "price": 2000, "unit_price_paid": 2000, "qty": 1, "size": None}],
        )
        db.session.add_all([delivered_order, pending_order])
        db.session.commit()

        return {
            "admin": {"id": admin.id, "name": admin.name, "role": admin.role},
            "staff": {"id": staff.id, "name": staff.name, "role": staff.role},
            "cust": {"id": cust.id, "name": cust.name, "role": cust.role},
            "prod_id": prod.id,
            "ev_id": ev.id,
            "tier_id": tier.id,
            "delivered_order_id": delivered_order.id,
            "pending_order_id": pending_order.id,
        }


# Verify protected POSTs reject missing tokens and accept valid form/header tokens.
# Input is the fixture dictionary; it makes test requests and creates test records.
# Called by the entry point and returns nothing.
def test_csrf_rejection_and_acceptance(data):
    print("\n[TEST 1] CSRF Rejection Without Token & Acceptance With Token")
    cust_c = app.test_client()
    login_as(cust_c, data["cust"])

    token = extract_csrf_from_html(cust_c.get(f"/product/{data['prod_id']}").get_data(as_text=True))

    # 1. Add to cart & Remove from cart
    r_bad = cust_c.post(f"/add_to_cart/{data['prod_id']}")
    assert r_bad.status_code in (302, 400)
    with cust_c.session_transaction() as sess:
        assert len(sess.get("cart", [])) == 0

    r_ok = cust_c.post(f"/add_to_cart/{data['prod_id']}", data={"csrf_token": token})
    assert r_ok.status_code == 302
    with cust_c.session_transaction() as sess:
        assert len(sess.get("cart", [])) == 1

    # 2. Checkout
    with app.app_context():
        orders_before = Order.query.count()
    r_bad_chk = cust_c.post("/checkout", data={"phone": "9999999999", "address": "Udupi"})
    assert r_bad_chk.status_code in (302, 400)
    with app.app_context():
        assert Order.query.count() == orders_before

    chk_token = extract_csrf_from_html(cust_c.get("/checkout").get_data(as_text=True))
    r_ok_chk = cust_c.post("/checkout", data={"phone": "9999999999", "address": "Udupi", "csrf_token": chk_token})
    assert r_ok_chk.status_code == 302
    with app.app_context():
        assert Order.query.count() == orders_before + 1
        new_order_id = Order.query.order_by(Order.id.desc()).first().id

    # 3. Order cancel
    r_bad_cancel = cust_c.post(f"/orders/{new_order_id}/cancel")
    assert r_bad_cancel.status_code in (302, 400)
    with app.app_context():
        assert Order.query.get(new_order_id).status == "Pending"

    ord_token = extract_csrf_from_html(cust_c.get("/my-orders").get_data(as_text=True))
    r_ok_cancel = cust_c.post(f"/orders/{new_order_id}/cancel", data={"csrf_token": ord_token})
    assert r_ok_cancel.status_code == 302
    with app.app_context():
        assert Order.query.get(new_order_id).status == "Cancelled"

    # 4. Review submit
    r_bad_rev = cust_c.post(f"/product/{data['prod_id']}/review", data={"rating": "5", "comment": "Great"})
    assert r_bad_rev.status_code in (302, 400)
    with app.app_context():
        assert ProductReview.query.count() == 0

    r_ok_rev = cust_c.post(f"/product/{data['prod_id']}/review", data={"rating": "5", "comment": "Great", "csrf_token": token})
    assert r_ok_rev.status_code == 302
    with app.app_context():
        assert ProductReview.query.count() == 1

    # 5. Exchange request
    r_bad_ex = cust_c.post(f"/orders/{data['delivered_order_id']}/return", data={
        "reason": "wrong size", "order_line_index": "0", "quantity": "1", "replacement_mode": "same"
    })
    assert r_bad_ex.status_code in (302, 400)
    with app.app_context():
        assert ReturnRequest.query.count() == 0

    r_ok_ex = cust_c.post(f"/orders/{data['delivered_order_id']}/return", data={
        "reason": "wrong size", "order_line_index": "0", "quantity": "1",
        "replacement_mode": "same", "csrf_token": ord_token
    })
    assert r_ok_ex.status_code == 302
    with app.app_context():
        assert ReturnRequest.query.count() == 1

    # 6. Staff order status update
    staff_c = app.test_client()
    login_as(staff_c, data["staff"])
    staff_token = extract_csrf_from_html(staff_c.get("/staff/orders").get_data(as_text=True))

    r_bad_st = staff_c.post(f"/staff/order/{data['pending_order_id']}/status", data={"status": "Processing"})
    assert r_bad_st.status_code in (302, 400)
    with app.app_context():
        assert Order.query.get(data["pending_order_id"]).status == "Pending"

    r_ok_st = staff_c.post(f"/staff/order/{data['pending_order_id']}/status", data={"status": "Processing", "csrf_token": staff_token})
    assert r_ok_st.status_code == 302
    with app.app_context():
        assert Order.query.get(data["pending_order_id"]).status == "Processing"

    # 7. Admin event toggle (via X-CSRFToken header) & 8. Gift tier toggle
    admin_c = app.test_client()
    login_as(admin_c, data["admin"])
    admin_token = extract_csrf_from_html(admin_c.get("/admin/events").get_data(as_text=True))

    r_bad_ev = admin_c.post(f"/admin/events/{data['ev_id']}/toggle")
    assert r_bad_ev.status_code in (302, 400)
    with app.app_context():
        assert Event.query.get(data["ev_id"]).is_active is False

    r_ok_ev = admin_c.post(f"/admin/events/{data['ev_id']}/toggle", headers={"X-CSRFToken": admin_token})
    assert r_ok_ev.status_code == 302
    with app.app_context():
        assert Event.query.get(data["ev_id"]).is_active is True

    gift_token = extract_csrf_from_html(admin_c.get("/admin/gifts").get_data(as_text=True))
    r_bad_gift = admin_c.post(f"/admin/gifts/tiers/{data['tier_id']}/toggle")
    assert r_bad_gift.status_code in (302, 400)
    with app.app_context():
        assert GiftTier.query.get(data["tier_id"]).is_active is False

    r_ok_gift = admin_c.post(f"/admin/gifts/tiers/{data['tier_id']}/toggle", data={"csrf_token": gift_token})
    assert r_ok_gift.status_code == 302
    with app.app_context():
        assert GiftTier.query.get(data["tier_id"]).is_active is True

    # JSON endpoint CSRF error returns JSON 400
    r_json_csrf = cust_c.post("/add_to_cart/1", json={"size": "M"}, headers={"Accept": "application/json"})
    assert r_json_csrf.status_code == 400
    assert r_json_csrf.is_json and "error" in r_json_csrf.get_json()

    print("PASS: All 8 CSRF workflows + X-CSRFToken + JSON 400 error handler verified.")


# Confirm GET routes do not change the session or persisted order/review/exchange data.
# Input is the fixture dictionary; it compares database state before and after requests.
# Called by the entry point and returns nothing.
def test_no_get_state_mutation(data):
    print("\n[TEST 2] No GET Request Changes State")
    c = app.test_client()
    login_as(c, data["cust"])

    assert c.get(f"/add_to_cart/{data['prod_id']}").status_code == 405
    assert c.get("/logout").status_code == 405

    with c.session_transaction() as sess:
        assert sess.get("user_id") == data["cust"]["id"]
        assert len(sess.get("cart", [])) == 0

    with app.app_context():
        before_orders = Order.query.count()
        before_reviews = ProductReview.query.count()
        before_returns = ReturnRequest.query.count()

    for path in ["/", "/offers", "/womenswear", "/womenswear/Sarees", f"/product/{data['prod_id']}", "/offline-store", "/return-policy", "/my-orders"]:
        assert c.get(path).status_code == 200

    with app.app_context():
        assert Order.query.count() == before_orders
        assert ProductReview.query.count() == before_reviews
        assert ReturnRequest.query.count() == before_returns
    print("PASS: State-changing routes reject GET (405); GET views do not mutate data.")


# Check session-cookie flags, response headers, Google redirect, and POST form tokens.
# Input is the fixture dictionary; OAuth metadata is mocked to avoid a live sign-in.
# Called by the entry point and returns nothing.
def test_cookie_flags_headers_and_oauth(data):
    print("\n[TEST 3] Cookie Flags, Security Headers, & Core /auth/google Redirect")
    assert app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert app.config["SESSION_COOKIE_SAMESITE"] == "Lax"
    assert app.config["SESSION_COOKIE_SECURE"] is True
    assert app.config["PERMANENT_SESSION_LIFETIME"] == datetime.timedelta(days=7)

    c = app.test_client()
    r_http = c.get("/")
    assert r_http.status_code == 200
    assert r_http.headers.get("X-Content-Type-Options") == "nosniff"
    assert r_http.headers.get("X-Frame-Options") == "SAMEORIGIN"
    assert r_http.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
    assert r_http.headers.get("Permissions-Policy") == "camera=(), microphone=(), geolocation=()"
    assert "Content-Security-Policy" not in r_http.headers
    assert "Strict-Transport-Security" not in r_http.headers

    r_https = c.get("/", base_url="https://localhost")
    hsts = r_https.headers.get("Strict-Transport-Security", "")
    assert hsts == "max-age=15552000", f"Unexpected HSTS header: {hsts!r}"

    login_as(c, data["cust"])
    csrf_tok = extract_csrf_from_html(c.get("/").get_data(as_text=True))
    r_sess = c.post("/logout", data={"csrf_token": csrf_tok})
    assert r_sess.status_code == 302
    set_cookie = " | ".join(r_sess.headers.getlist("Set-Cookie"))
    assert "HttpOnly" in set_cookie
    assert "SameSite=Lax" in set_cookie
    assert "Secure" in set_cookie

    from unittest.mock import patch
    with patch.object(
        app_mod.oauth.google,
        "load_server_metadata",
        return_value={"authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth"},
    ):
        r_oauth = app.test_client().get("/auth/google")
    assert r_oauth.status_code == 302
    assert "accounts.google.com" in (r_oauth.location or "")

    templates_dir = os.path.join(app.root_path, "templates")
    for root, _, files in os.walk(templates_dir):
        for fname in files:
            if not fname.endswith(".html"):
                continue
            fpath = os.path.join(root, fname)
            with open(fpath, "r", encoding="utf-8") as fh:
                content = fh.read()
            for match in re.finditer(r'<form\b[^>]*method=["\']post["\'][^>]*>(.*?)</form>', content, flags=re.IGNORECASE | re.DOTALL):
                body = match.group(1)
                assert "csrf_token" in body, f"POST form missing csrf_token in {fname}: {match.group(0)[:120]}"

    print("PASS: Cookie flags, security headers, HSTS, OAuth redirect, and all template POST CSRF tokens verified.")


# Check production startup rejects a missing key while debug startup permits fallback.
# Takes no arguments; launches subprocesses with isolated settings and checks results.
# Called by the entry point after the request-based security tests.
def test_secret_key_startup_guard():
    print("\n[TEST 4] SECRET_KEY Startup Guard Outside Debug Mode")
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
    env_prod = os.environ.copy()
    env_prod["USE_SUPABASE"] = "false"
    env_prod["DATABASE_URL"] = "sqlite:///:memory:"
    env_prod["FLASK_DEBUG"] = "false"
    env_prod["SECRET_KEY"] = ""

    p_fail = subprocess.run([sys.executable, "-c", "import app"], cwd=repo_root, env=env_prod, capture_output=True, text=True, timeout=15)
    assert p_fail.returncode != 0, "App MUST refuse to start without SECRET_KEY outside debug mode"
    assert "RuntimeError" in p_fail.stderr and "SECRET_KEY" in p_fail.stderr

    env_debug = env_prod.copy()
    env_debug["FLASK_DEBUG"] = "true"
    p_ok = subprocess.run([sys.executable, "-c", "import app; assert app.app.config['SESSION_COOKIE_SECURE'] is False"], cwd=repo_root, env=env_debug, capture_output=True, text=True, timeout=15)
    assert p_ok.returncode == 0, f"App should start in debug mode with fallback SECRET_KEY:\n{p_ok.stderr}"
    print("PASS: App refuses to start without SECRET_KEY outside debug mode and allows fallback in debug mode.")


if __name__ == "__main__":
    data = setup_data()
    test_csrf_rejection_and_acceptance(data)
    test_no_get_state_mutation(data)
    test_cookie_flags_headers_and_oauth(data)
    test_secret_key_startup_guard()
    print("\n==================================================")
    print("ALL SECURITY & CSRF TESTS PASSED!")
    print("==================================================")
