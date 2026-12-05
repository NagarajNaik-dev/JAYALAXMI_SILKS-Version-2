# This standalone suite checks staff product management, inventory, and checkout.
# It imports app.py and models.py and uses in-memory and temporary SQLite databases.
# If you only remember one thing: no Supabase data is used.
"""
Tests for PART B: Staff Product Management, Storefront Visibility, Atomic Stock,
and Exact-Once Cancellation Restoration.
Runs strictly against isolated in-memory / temporary SQLite databases (never Supabase).
"""
import io
import os
import sys
import tempfile
import threading
import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
os.environ['USE_SUPABASE'] = 'false'
os.environ['DATABASE_URL'] = 'sqlite:///:memory:'

from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import app as app_mod
from models import (
    db, User, Product, ProductImage, Order, Event, EventProduct,
    GiftTier, GiftTierItem, OrderGift, ProductReview
)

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


# Create PNG bytes in memory for product-image upload tests.
# Input is the image size; returns encoded bytes without writing a file.
# Called by the staff product-edit scenario.
def make_png_bytes(size=(400, 400)):
    img = Image.new('RGB', size, color=(128, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    return buf.getvalue()


# Rebuild the isolated database and create users, products, events, and gifts.
# Takes no arguments and returns a dictionary shared by the test functions.
# Called once by the entry point; all rows are test data.
def setup_data():
    db.drop_all()
    db.create_all()
    app_mod.clear_event_cache()
    app_mod.clear_gift_tier_cache()

    admin = User(name="Admin", email="admin@test.local", role="admin")
    staff = User(name="Staff", email="staff@test.local", role="staff")
    cust1 = User(name="Customer One", email="cust1@test.local", role="customer")
    cust2 = User(name="Customer Two", email="cust2@test.local", role="customer")
    db.session.add_all([admin, staff, cust1, cust2])
    db.session.flush()

    today = app_mod.now_ist().date()
    ev = Event(
        name="Festive Test Sale",
        event_type="festival",
        theme="diwali",
        headline="10% Off Silks",
        starts_on=today - datetime.timedelta(days=1),
        ends_on=today + datetime.timedelta(days=5),
        priority=10,
        web_discount_percent=10,
        is_active=True,
    )
    db.session.add(ev)
    db.session.flush()

    tier = GiftTier(
        name="Gold Gift Tier",
        min_amount=5000,
        max_amount=None,
        is_active=True,
        sort_order=1,
    )
    db.session.add(tier)
    db.session.flush()
    gift_item = GiftTierItem(tier_id=tier.id, name="Silk Pouch", quantity=1, stock=5)
    db.session.add(gift_item)

    p_tracked = Product(
        name="Limited Kanchipuram Saree",
        category="Womenswear",
        brand="Sarees",
        price=6000.0,
        img="kanchipuram_legacy.jpg",
        stock=3,
        is_active=True,
    )
    p_untracked = Product(
        name="Untracked Heritage Watch",
        category="Watches",
        brand="Titan",
        price=2500.0,
        img="watch_legacy.jpg",
        stock=None,
        is_active=True,
    )
    p_sized = Product(
        name="Wedding Silk Kurta",
        category="Menswear",
        brand="Manyavar",
        price=3000.0,
        img="kurta_legacy.jpg",
        stock=2,
        is_active=True,
    )
    p_zero = Product(
        name="Sold Out Lehenga",
        category="Womenswear",
        brand="Lehengas",
        price=8000.0,
        img="lehenga_legacy.jpg",
        stock=0,
        is_active=True,
    )
    db.session.add_all([p_tracked, p_untracked, p_sized, p_zero])
    db.session.flush()

    db.session.add(EventProduct(event_id=ev.id, product_id=p_tracked.id))
    db.session.add(ProductReview(product_id=p_untracked.id, user_id=cust1.id, rating=5, comment="Classic timepiece!"))
    db.session.commit()
    app_mod.clear_event_cache()
    app_mod.clear_gift_tier_cache()

    return {
        "admin": admin,
        "staff": staff,
        "cust1": cust1,
        "cust2": cust2,
        "ev": ev,
        "tier": tier,
        "gift_item": gift_item,
        "p_tracked": p_tracked,
        "p_untracked": p_untracked,
        "p_sized": p_sized,
        "p_zero": p_zero,
    }


# Check default inventory tracking, product visibility, and order stock flags.
# Takes no arguments, reads model defaults, and returns nothing.
# Called by the entry point before route tests.
def test_models_and_defaults():
    print("\n[TEST 1] Model Columns & Defaults")
    p = Product(name="Check", category="Watches", brand="Fastrack", price=1000.0, img="x.jpg")
    assert p.stock is None
    assert p.is_active is True
    o = Order(customer_name="A", customer_email="a@b.c", total_amount=1000.0, items=[])
    assert o.product_stock_restored is False
    print("PASS: Product.stock=None, Product.is_active=True, Order.product_stock_restored=False verified.")


# Check staff permissions, catalog search/edit validation, and remove/restore.
# Input is the fixture dictionary; it sends requests and updates test rows.
# Called by the entry point and returns nothing.
def test_staff_rbac_search_edit_validation_and_remove_restore(data):
    print("\n[TEST 2] Staff RBAC, Catalog Search/Filter, Edit Validation, Remove & Restore")
    cust_client = app.test_client()
    login_as(cust_client, data["cust1"])
    p_id = data["p_tracked"].id

    for method, url in [
        ("GET", "/staff/catalog"),
        ("GET", "/staff/add-product"),
        ("GET", f"/staff/products/{p_id}/edit"),
        ("POST", f"/staff/products/{p_id}/edit"),
        ("POST", f"/staff/products/{p_id}/remove"),
        ("POST", f"/staff/products/{p_id}/restore"),
    ]:
        resp = cust_client.open(url, method=method)
        assert resp.status_code == 403, f"Customer should receive 403 for {method} {url}, got {resp.status_code}"

    # Staff can view catalog, search, filter by category, edit, remove, restore; but NOT toggle is_premium
    staff_client = app.test_client()
    login_as(staff_client, data["staff"])
    assert staff_client.post(f"/admin/products/{p_id}/toggle-premium").status_code == 403

    r_list = staff_client.get("/staff/catalog?q=Kanchipuram&category=Womenswear")
    assert r_list.status_code == 200
    html_list = r_list.get_data(as_text=True)
    assert "Limited Kanchipuram Saree" in html_list
    assert "Wedding Silk Kurta" not in html_list

    # Edit validation: price <= 0 rejected, negative stock rejected, non-integer stock rejected
    staff_client.post(f"/staff/products/{p_id}/edit", data={
        "name": "Bad Price", "category": "Womenswear", "brand": "Sarees", "price": "0", "stock": "5"
    })
    db.session.refresh(data["p_tracked"])
    assert data["p_tracked"].name == "Limited Kanchipuram Saree"

    staff_client.post(f"/staff/products/{p_id}/edit", data={
        "name": "Neg Stock", "category": "Womenswear", "brand": "Sarees", "price": "6000", "stock": "-2"
    })
    db.session.refresh(data["p_tracked"])
    assert data["p_tracked"].stock == 3

    staff_client.post(f"/staff/products/{p_id}/edit", data={
        "name": "Bad Stock", "category": "Womenswear", "brand": "Sarees", "price": "6000", "stock": "2.5"
    })
    db.session.refresh(data["p_tracked"])
    assert data["p_tracked"].stock == 3

    # Reject invalid image upload during edit without corrupting product
    staff_client.post(f"/staff/products/{p_id}/edit", data={
        "name": "Corrupt Img", "category": "Womenswear", "brand": "Sarees", "price": "6000", "stock": "3",
        "image": (io.BytesIO(b"not-an-image"), "evil.png", "image/png"),
    })
    db.session.refresh(data["p_tracked"])
    assert data["p_tracked"].name == "Limited Kanchipuram Saree"
    assert data["p_tracked"].img == "kanchipuram_legacy.jpg"

    # Valid edit + optional image replacement + event cache clearing check
    # Prime event cache first
    app_mod.get_live_events()
    assert app_mod._event_cache["events"] is not None

    png = make_png_bytes((1200, 800))
    r_edit = staff_client.post(f"/staff/products/{p_id}/edit", data={
        "name": "Royal Kanchipuram Saree",
        "category": "Womenswear",
        "brand": "Sarees",
        "price": "6500",
        "stock": "4",
        "image": (io.BytesIO(png), "royal.png", "image/png"),
    })
    assert r_edit.status_code == 302
    assert app_mod._event_cache["events"] is None, "Editing a product must clear the event cache"

    db.session.refresh(data["p_tracked"])
    assert data["p_tracked"].name == "Royal Kanchipuram Saree"
    assert data["p_tracked"].price == 6500.0
    assert data["p_tracked"].stock == 4
    assert data["p_tracked"].img.startswith("/media/product/")

    # Blank stock becomes NULL (untracked), then set back to 4
    staff_client.post(f"/staff/products/{p_id}/edit", data={
        "name": "Royal Kanchipuram Saree",
        "category": "Womenswear",
        "brand": "Sarees",
        "price": "6500",
        "stock": "",
    })
    db.session.refresh(data["p_tracked"])
    assert data["p_tracked"].stock is None
    staff_client.post(f"/staff/products/{p_id}/edit", data={
        "name": "Royal Kanchipuram Saree",
        "category": "Womenswear",
        "brand": "Sarees",
        "price": "6500",
        "stock": "4",
    })

    # Admin still owns is_premium toggle
    admin_client = app.test_client()
    login_as(admin_client, data["admin"])
    assert admin_client.post(f"/admin/products/{p_id}/toggle-premium").status_code in (200, 302)
    db.session.refresh(data["p_tracked"])
    assert data["p_tracked"].is_premium is True
    # Restore back to standard & re-link event
    admin_client.post(f"/admin/products/{p_id}/toggle-premium")
    db.session.add(EventProduct(event_id=data["ev"].id, product_id=p_id))
    db.session.commit()
    app_mod.clear_event_cache()

    print("PASS: Staff RBAC, catalog search/filter, validation, image replacement, and admin-only premium verified.")


# Check removed products disappear while existing order prices remain unchanged.
# Input is the fixture; it creates an order and checks role-specific pages.
# Called by the entry point and returns nothing.
def test_storefront_removal_and_past_order_snapshots(data):
    print("\n[TEST 3] Storefront Removal (is_active=False), 404 Detail, Cart Drop, & Past Order Snapshots")
    # Place an order with p_tracked while active & priced at 6500 (10% event off -> 5850)
    cust_client = app.test_client()
    login_as(cust_client, data["cust1"])
    cust_client.post(f"/add_to_cart/{data['p_tracked'].id}", data={"size": "M"})
    r_ord = cust_client.post("/checkout", data={"phone": "9999999999", "address": "Udupi"}, follow_redirects=True)
    assert "Congratulations!" in r_ord.get_data(as_text=True)
    past_order = Order.query.order_by(Order.id.desc()).first()
    snap_price = app_mod.get_order_item_snapshot(past_order.items[0])["unit_price_paid"]
    assert snap_price == 5850.0
    db.session.refresh(data["p_tracked"])
    assert data["p_tracked"].stock == 3

    # Put p_tracked into cust2's cart before removing it
    cust2_client = app.test_client()
    login_as(cust2_client, data["cust2"])
    cust2_client.post(f"/add_to_cart/{data['p_tracked'].id}", data={"size": "S"})
    cust2_client.post(f"/add_to_cart/{data['p_untracked'].id}")

    # Staff removes p_tracked (is_active=False, never deleted) + changes price on untracked watch
    staff_client = app.test_client()
    login_as(staff_client, data["staff"])
    staff_client.post(f"/staff/products/{data['p_tracked'].id}/remove", follow_redirects=True)
    db.session.refresh(data["p_tracked"])
    assert data["p_tracked"].is_active is False
    assert Product.query.get(data["p_tracked"].id) is not None, "Product row must NOT be deleted on remove"

    # Update price of p_tracked to 9999 to confirm past order snapshots never change
    staff_client.post(f"/staff/products/{data['p_tracked'].id}/edit", data={
        "name": "Royal Kanchipuram Saree", "category": "Womenswear", "brand": "Sarees", "price": "9999", "stock": "3"
    })
    assert "Royal Kanchipuram Saree" in cust_client.get("/my-orders").get_data(as_text=True)
    assert "5,850" in cust_client.get("/my-orders").get_data(as_text=True)

    # Customer storefront surfaces must NOT include p_tracked
    anon = app.test_client()
    for path in ["/", "/category/Womenswear", "/womenswear/Sarees", "/offers", "/cart"]:
        if path == "/cart":
            login_as(anon, data["cust1"])
        html = anon.get(path, follow_redirects=True).get_data(as_text=True)
        assert "Royal Kanchipuram Saree" not in html, f"Removed product leaked onto {path}"

    # Product detail & review return 404 for customers
    login_as(anon, data["cust1"])
    assert anon.get(f"/product/{data['p_tracked'].id}").status_code == 404
    assert anon.post(f"/product/{data['p_tracked'].id}/review", data={"rating": "5"}).status_code == 404

    # Staff event product picker excludes inactive product from available_products
    assert "Royal Kanchipuram Saree" not in staff_client.get(
        f"/admin/events/{data['ev'].id}/products?category=Womenswear"
    ).get_data(as_text=True).split("Product Catalog Picker")[1]

    # cust2 cart drops removed product with notice while keeping untracked product
    cart_html = cust2_client.get("/cart").get_data(as_text=True)
    assert "no longer available" in cart_html.lower()
    assert "Untracked Heritage Watch" in cart_html
    with cust2_client.session_transaction() as sess:
        assert [i["id"] for i in sess["cart"]] == [data["p_untracked"].id]

    # Restore product -> back on storefront
    staff_client.post(f"/staff/products/{data['p_tracked'].id}/restore", follow_redirects=True)
    db.session.refresh(data["p_tracked"])
    assert data["p_tracked"].is_active is True
    assert anon.get(f"/product/{data['p_tracked'].id}").status_code == 200
    assert "Royal Kanchipuram Saree" in anon.get("/womenswear/Sarees").get_data(as_text=True)
    print("PASS: Removed product excluded across storefront, 404 detail/review, cart dropped with notice, past snapshots intact.")


# Check cart limits, checkout stock changes, race rollback, and one-time restoration.
# Input is the fixture dictionary; it changes test inventory and creates orders.
# Called by the entry point and returns nothing.
def test_stock_enforcement_cart_checkout_and_cancel_restore(data):
    print("\n[TEST 4] Stock 0 Blocking, Multi-Size Cap, Checkout Decrement, Race Rollback, & Exact-Once Cancel")
    client = app.test_client()
    login_as(client, data["cust2"])

    # Stock 0 shows 'Out of stock' badge on card + detail, blocks add-to-cart
    cat_html = client.get("/womenswear/Lehengas").get_data(as_text=True)
    assert "Out of stock" in cat_html
    det_html = client.get(f"/product/{data['p_zero'].id}").get_data(as_text=True)
    assert "Out of stock" in det_html
    assert 'disabled' in det_html

    r_add_zero = client.post(f"/add_to_cart/{data['p_zero'].id}", data={"size": "M"}, follow_redirects=True)
    assert "out of stock" in r_add_zero.get_data(as_text=True).lower()
    with client.session_transaction() as sess:
        assert len(sess.get("cart", [])) == 0

    # Per-product stock across sizes (p_sized stock == 2)
    client.post(f"/add_to_cart/{data['p_sized'].id}", data={"size": "M"})
    client.post(f"/add_to_cart/{data['p_sized'].id}", data={"size": "L"})
    r_over = client.post(f"/add_to_cart/{data['p_sized'].id}", data={"size": "XL"}, follow_redirects=True)
    assert "stock" in r_over.get_data(as_text=True).lower()
    with client.session_transaction() as sess:
        total_sized_qty = sum(i["qty"] for i in sess["cart"] if i["id"] == data["p_sized"].id)
        assert total_sized_qty == 2

    # Attempting to update qty to 5 is capped back to stock
    r_upd = client.post(f"/update_qty/{data['p_sized'].id}", data={"qty": "5", "size": "M"}, follow_redirects=True)
    assert "adjusted" in r_upd.get_data(as_text=True).lower()
    with client.session_transaction() as sess:
        total_sized_qty = sum(i["qty"] for i in sess["cart"] if i["id"] == data["p_sized"].id)
        assert total_sized_qty == 2

    # Reset cart cleanly with 1 unit of p_sized (stock 2) and verify cart == checkout == order total
    with client.session_transaction() as sess:
        sess["cart"] = []
    client.post(f"/add_to_cart/{data['p_sized'].id}", data={"size": "M"})
    client.post(f"/add_to_cart/{data['p_untracked'].id}")
    with client.session_transaction() as sess:
        cart_pricing = app_mod.calculate_cart_pricing(sess["cart"])
        expected_total = cart_pricing["final_total"]

    r_checkout_page = client.get("/checkout")
    assert f"{expected_total:,}" in r_checkout_page.get_data(as_text=True)

    # Simulated race / depletion after GET /checkout before POST /checkout:
    # Make p_sized stock=0 right before POST /checkout -> order must FAIL cleanly & leave cart INTACT!
    data["p_sized"].stock = 0
    db.session.commit()
    orders_before = Order.query.count()
    r_fail = client.post("/checkout", data={"phone": "9876543210", "address": "Udupi"})
    assert r_fail.status_code == 409
    assert Order.query.count() == orders_before, "Failed checkout must not create any Order row"
    with client.session_transaction() as sess:
        assert len(sess["cart"]) == 2, "Failed checkout must leave cart intact"

    # Restore p_sized.stock = 2 and place order successfully -> stock becomes 1, untracked remains None
    data["p_sized"].stock = 2
    db.session.commit()
    r_ok = client.post("/checkout", data={"phone": "9876543210", "address": "Udupi"}, follow_redirects=True)
    assert "Congratulations!" in r_ok.get_data(as_text=True)
    placed_order = Order.query.order_by(Order.id.desc()).first()
    assert int(placed_order.total_amount) == expected_total
    db.session.refresh(data["p_sized"])
    db.session.refresh(data["p_untracked"])
    assert data["p_sized"].stock == 1
    assert data["p_untracked"].stock is None

    # Cancel order by customer -> stock restored to 2, flag True
    r_cancel = client.post(f"/orders/{placed_order.id}/cancel", follow_redirects=True)
    assert "cancelled" in r_cancel.get_data(as_text=True).lower()
    db.session.refresh(data["p_sized"])
    db.session.refresh(placed_order)
    assert data["p_sized"].stock == 2
    assert placed_order.product_stock_restored is True

    # Staff/Admin trying to cancel the same order again must NOT double-restore!
    staff_client = app.test_client()
    login_as(staff_client, data["staff"])
    staff_client.post(f"/staff/order/{placed_order.id}/status", data={"status": "Cancelled"})
    db.session.refresh(data["p_sized"])
    assert data["p_sized"].stock == 2, f"Expected stock 2 (no double restore), got {data['p_sized'].stock}"

    # Staff cancelling a fresh Pending order restores once, Admin double-cancel does not double-restore
    login_as(client, data["cust1"])
    client.post(f"/add_to_cart/{data['p_sized'].id}", data={"size": "S"})
    client.post("/checkout", data={"phone": "9876543210", "address": "Udupi"})
    order2 = Order.query.order_by(Order.id.desc()).first()
    db.session.refresh(data["p_sized"])
    assert data["p_sized"].stock == 1

    login_as(staff_client, data["staff"])
    staff_client.post(f"/staff/order/{order2.id}/status", data={"status": "Cancelled"})
    db.session.refresh(data["p_sized"])
    assert data["p_sized"].stock == 2

    admin_client = app.test_client()
    login_as(admin_client, data["admin"])
    admin_client.post(f"/admin/order/{order2.id}/status", data={"status": "Cancelled"})
    db.session.refresh(data["p_sized"])
    assert data["p_sized"].stock == 2

    # Reviews untouched check
    r_det = client.get(f"/product/{data['p_untracked'].id}").get_data(as_text=True)
    assert "Classic timepiece!" in r_det
    print("PASS: Stock enforcement, cart cap, checkout atomic decrement, rollback, exact-once restore, and reviews verified.")


# Launch two checkouts against a temporary SQLite database and check the race result.
# Takes no arguments; runs a child process and cleans its temporary database.
# Called last by the entry point.
def test_simultaneous_checkout_cannot_oversell():
    print("\n[TEST 5] Simultaneous Two-Thread Checkout Oversell Prevention")
    import subprocess
    tmp_dir = tempfile.TemporaryDirectory()
    db_path = os.path.join(tmp_dir.name, "race_test.db").replace("\\", "/")
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))

    child_code = f"""
import os, sys, threading
sys.path.insert(0, {repo_root!r})
os.environ['USE_SUPABASE'] = 'false'
os.environ['DATABASE_URL'] = 'sqlite:///{db_path}?timeout=15'

import app as app_mod
from models import db, User, Product, Order

app = app_mod.app
app.config['TESTING'] = True
app.config['WTF_CSRF_ENABLED'] = False
app.config['TERMS_GATE_ENABLED'] = False

with app.app_context():
    db.drop_all()
    db.create_all()
    app_mod.clear_event_cache()
    app_mod.clear_gift_tier_cache()
    u1 = User(name="Racer 1", email="r1@test.local", role="customer")
    u2 = User(name="Racer 2", email="r2@test.local", role="customer")
    prod = Product(
        name="Last Piece Banarasi",
        category="Womenswear",
        brand="Sarees",
        price=4000.0,
        img="banarasi.jpg",
        stock=1,
        is_active=True,
    )
    db.session.add_all([u1, u2, prod])
    db.session.commit()
    u1_id, u2_id, prod_id = u1.id, u2.id, prod.id

barrier = threading.Barrier(2)
results = []
results_lock = threading.Lock()

def worker(uid, uname):
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["user_id"] = uid
        sess["user_name"] = uname
        sess["user_role"] = "customer"
    r_add = c.post(f"/add_to_cart/{{prod_id}}")
    assert r_add.status_code == 302
    with c.session_transaction() as sess:
        assert len(sess.get("cart", [])) == 1, "Cart must contain the item before checkout race"
    barrier.wait(timeout=10)
    resp = c.post("/checkout", data={{"phone": "9999999999", "address": "Udupi"}})
    with c.session_transaction() as sess:
        remaining_cart = list(sess.get("cart", []))
    with results_lock:
        results.append((resp.status_code, remaining_cart))

t1 = threading.Thread(target=worker, args=(u1_id, "Racer 1"))
t2 = threading.Thread(target=worker, args=(u2_id, "Racer 2"))
t1.start()
t2.start()
t1.join(timeout=20)
t2.join(timeout=20)

assert len(results) == 2
statuses = sorted(r[0] for r in results)
assert statuses == [302, 409], f"Expected [302, 409] across simultaneous race, got {{statuses}} (results={{results}})"
loser_cart = [r[1] for r in results if r[0] == 409][0]
assert len(loser_cart) == 1, "Loser thread cart must remain intact"

with app.app_context():
    final_prod = Product.query.get(prod_id)
    assert final_prod.stock == 0, f"Oversell occurred! stock={{final_prod.stock}}"
    assert Order.query.count() == 1, f"Expected 1 order, got {{Order.query.count()}}"
    db.engine.dispose()
"""
    try:
        proc = subprocess.run(
            [sys.executable, "-c", child_code],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert proc.returncode == 0, f"Concurrency subprocess failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    finally:
        tmp_dir.cleanup()

    print("PASS: Simultaneous checkouts cannot oversell; 1 order succeeded, stock=0, loser cart intact.")


if __name__ == "__main__":
    with app.app_context():
        test_models_and_defaults()
        data = setup_data()
        test_staff_rbac_search_edit_validation_and_remove_restore(data)
        test_storefront_removal_and_past_order_snapshots(data)
        test_stock_enforcement_cart_checkout_and_cancel_restore(data)
    test_simultaneous_checkout_cannot_oversell()
    print("\n==================================================")
    print("ALL PART B STAFF PRODUCT MANAGEMENT TESTS PASSED!")
    print("==================================================")
