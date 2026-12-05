# This standalone integration suite checks complimentary gift tiers and checkout.
# It imports app.py, models.py, and the gift-tier seeder using in-memory SQLite.
# If you only remember one thing: no Supabase data is used by this test suite.
"""
Comprehensive test suite for Part 4: Complimentary Gift Tiers.
Runs strictly against an isolated in-memory SQLite database.
"""
import os
import sys
import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
os.environ['USE_SUPABASE'] = 'false'
os.environ['DATABASE_URL'] = 'sqlite:///:memory:'

from sqlalchemy import event as sa_event
import app as app_mod
from models import db, User, Product, Event, EventProduct, Order, GiftTier, GiftTierItem, OrderGift
import seed_gift_tiers as seed_mod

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


# Rebuild the test database, clear caches, seed tiers, and create sample products.
# It takes no arguments and returns a dictionary shared by the tests below.
# Called once by the script entry point; all database changes are isolated.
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

    # Seed the 4 gift tiers (initially INACTIVE)
    seed_mod.seed_gift_tiers()

    # Products for boundary and discount tests
    p_17700 = Product(name="Silk Saree 17700", category="Womenswear", brand="Sarees", price=17700.0, img="test.jpg")
    p_20500 = Product(name="Silk Saree 20500", category="Womenswear", brand="Sarees", price=20500.0, img="test.jpg")
    p_25000 = Product(name="Bridal Silk 25000", category="Womenswear", brand="Sarees", price=25000.0, img="test.jpg")
    p_10000 = Product(name="Banarasi 10000", category="Womenswear", brand="Sarees", price=10000.0, img="test.jpg")
    db.session.add_all([p_17700, p_20500, p_25000, p_10000])
    db.session.commit()

    return {
        "admin": admin,
        "staff": staff,
        "customer": customer,
        "p_17700": p_17700,
        "p_20500": p_20500,
        "p_25000": p_25000,
        "p_10000": p_10000,
    }


# Verify seeded tiers start inactive, match exact bill ranges, and honor dates.
# It uses the current test database, changes tier dates/flags, and returns nothing.
# Called by the entry point after setup_data().
def test_inactive_and_tier_boundaries():
    print("\n[TEST 1] Inactive Seeded Tiers & Exact Boundaries")
    # While inactive, nothing matches
    assert app_mod.get_matching_gift_tier(15000) is None
    assert app_mod.get_matching_gift_tier(55000) is None

    # Activate all 4 seeded tiers
    for tier in GiftTier.query.all():
        tier.is_active = True
    db.session.commit()

    # Exact boundaries
    assert app_mod.get_matching_gift_tier(14999) is None
    t1 = app_mod.get_matching_gift_tier(15000)
    assert t1 is not None and t1.min_amount == 15000
    assert app_mod.get_matching_gift_tier(19999).id == t1.id

    t2 = app_mod.get_matching_gift_tier(20000)
    assert t2 is not None and t2.min_amount == 20000
    assert app_mod.get_matching_gift_tier(29999).id == t2.id

    t3 = app_mod.get_matching_gift_tier(30000)
    assert t3 is not None and t3.min_amount == 30000
    assert app_mod.get_matching_gift_tier(49999).id == t3.id

    t4 = app_mod.get_matching_gift_tier(50000)
    assert t4 is not None and t4.min_amount == 50000
    assert app_mod.get_matching_gift_tier(250000).id == t4.id

    # Verify each tier's items are complete and independent
    assert [i.name for i in t1.items] == ["Handkerchief set"]
    assert [i.name for i in t2.items] == ["Handkerchief set", "Bag", "Towel"]
    assert [i.name for i in t3.items] == ["Handkerchief set", "Bag", "Towel", "Tote bag"]
    assert [i.name for i in t4.items] == ["Handkerchief set", "Bag", "Towel", "Tote bag", "Big bag"]

    # Expired valid_to / future valid_from
    today = app_mod.now_ist().date()
    t1_db = GiftTier.query.get(t1.id)
    t1_db.valid_to = today - datetime.timedelta(days=1)
    db.session.commit()
    assert app_mod.get_matching_gift_tier(15000) is None, "Expired valid_to must award nothing"

    t1_db.valid_to = today + datetime.timedelta(days=5)
    t1_db.valid_from = today + datetime.timedelta(days=1)
    db.session.commit()
    assert app_mod.get_matching_gift_tier(15000) is None, "Future valid_from must award nothing"

    t1_db.valid_from = None
    t1_db.valid_to = None
    db.session.commit()
    assert app_mod.get_matching_gift_tier(15000).id == t1.id
    print("PASS: Exact boundaries (14999..50000) & IST date validity checks passed.")


# Check that the discounted bill selects a tier and the cart shows progress.
# Input is the fixture dictionary; it issues requests and changes test events.
# Called by the entry point and returns nothing.
def test_discount_after_bill_value_and_cart_nudge(data):
    print("\n[TEST 2] Discounted Bill Value & Cart Progress Nudge")
    client = app.test_client()
    login_as(client, data["customer"])

    # Create 10% event on p_20500 -> 20500 * 0.90 = 18,450 (Tier 1, NOT Tier 2!)
    today = app_mod.now_ist().date()
    ev = Event(
        name="10% Off Fest",
        starts_on=today - datetime.timedelta(days=1),
        ends_on=today + datetime.timedelta(days=5),
        web_discount_percent=10.0,
        is_active=True,
    )
    db.session.add(ev)
    db.session.flush()
    db.session.add(EventProduct(event_id=ev.id, product_id=data["p_20500"].id))
    db.session.commit()

    client.post(f"/add_to_cart/{data['p_20500'].id}")
    checkout_html = client.get("/checkout").get_data(as_text=True)
    assert "₹18,450" in checkout_html
    assert "Silver Gift Tier" in checkout_html
    assert "Gold Gift Tier" not in checkout_html

    # Clean up event and test cart nudge at 17,700 -> "Add ₹2,300 more to unlock a free Bag or Towel"
    ev.is_active = False
    db.session.commit()
    with client.session_transaction() as sess:
        sess["cart"] = []
    client.post(f"/add_to_cart/{data['p_17700'].id}")
    cart_html = client.get("/cart").get_data(as_text=True)
    assert "Add ₹2,300 more to unlock a free" in cart_html
    assert "Complimentary gifts are while stocks last" in cart_html

    # Cart below 15,000 hides gift card on checkout
    with client.session_transaction() as sess:
        sess["cart"] = []
    client.post(f"/add_to_cart/{data['p_10000'].id}")
    checkout_low_html = client.get("/checkout").get_data(as_text=True)
    assert "You've unlocked these complimentary gifts" not in checkout_low_html
    print("PASS: Post-discount bill value decides tier; cart nudge & checkout visibility verified.")


# Test gift-choice validation, stock changes, out-of-stock handling, and cancellation.
# Input is the fixture dictionary; it creates orders and updates test inventory.
# Called by the entry point and returns nothing.
def test_choice_validation_stock_and_cancel_restore(data):
    print("\n[TEST 3] Choice Group Validation, Atomic Stock Decrement, Out-of-Stock Skip, & Single Cancel Restore")
    client = app.test_client()
    login_as(client, data["customer"])

    # Set tracked stock on Tier 2 items (20,000 - 29,999)
    t2 = GiftTier.query.filter_by(min_amount=20000).first()
    hanky = GiftTierItem.query.filter_by(tier_id=t2.id, name="Handkerchief set").first()
    bag = GiftTierItem.query.filter_by(tier_id=t2.id, name="Bag").first()
    towel = GiftTierItem.query.filter_by(tier_id=t2.id, name="Towel").first()
    hanky.stock = 1
    bag.stock = 1
    towel.stock = 5
    db.session.commit()

    # Also grab a Tier 4 item id to test cross-tier tampering
    t4 = GiftTier.query.filter_by(min_amount=50000).first()
    big_bag = GiftTierItem.query.filter_by(tier_id=t4.id, name="Big bag").first()

    client.post(f"/add_to_cart/{data['p_25000'].id}")
    checkout_get = client.get("/checkout")
    checkout_html = checkout_get.get_data(as_text=True)
    assert "You've unlocked these complimentary gifts, delivered with your order" in checkout_html
    assert f'value="{bag.id}"' in checkout_html
    assert f'value="{towel.id}"' in checkout_html

    # 1) Missing required choice -> 400 rejected, no order created
    before_count = Order.query.count()
    r_missing = client.post("/checkout", data={"phone": "9999999999", "address": "Udupi"})
    assert r_missing.status_code == 400
    assert Order.query.count() == before_count

    # 2) Tampered choice (Tier 4 Big bag id on Tier 2 order) -> 400 rejected, no order created
    r_tamper = client.post(
        "/checkout",
        data={"phone": "9999999999", "address": "Udupi", "gift_choice_bag_or_towel": str(big_bag.id)},
    )
    assert r_tamper.status_code == 400
    assert Order.query.count() == before_count

    # 3) Valid choice (Bag) -> order placed, total=25000 unchanged, stock decremented atomically
    r_ok = client.post(
        "/checkout",
        data={"phone": "9999999999", "address": "Udupi", "gift_choice_bag_or_towel": str(bag.id), "total_amount": "1"},
        follow_redirects=True,
    )
    assert r_ok.status_code == 200
    success_html = r_ok.get_data(as_text=True)
    assert "Complimentary Gifts Included" in success_html
    assert "Bag" in success_html
    assert "Handkerchief set" in success_html
    assert "Complimentary gifts are while stocks last" in success_html

    order1 = Order.query.order_by(Order.id.desc()).first()
    assert int(order1.total_amount) == 25000
    assert {g.item_name for g in order1.gifts} == {"Handkerchief set", "Bag"}

    db.session.refresh(hanky)
    db.session.refresh(bag)
    db.session.refresh(towel)
    assert hanky.stock == 0
    assert bag.stock == 0
    assert towel.stock == 5

    # 4) Verify gifts appear on My Orders, Staff Orders ("Pack with this order"), and Admin Dashboard
    my_orders_html = client.get("/my-orders").get_data(as_text=True)
    assert "Complimentary Gifts" in my_orders_html
    assert "Bag" in my_orders_html

    login_as(client, data["staff"])
    staff_orders_html = client.get("/staff/orders").get_data(as_text=True)
    assert "Pack with this order" in staff_orders_html
    assert "Handkerchief set" in staff_orders_html

    # 5) Next customer at 25,000: Handkerchief set & Bag are at stock 0!
    # Checkout should only offer Towel; order succeeds & out-of-stock Handkerchief set is skipped politely!
    login_as(client, data["customer"])
    client.post(f"/add_to_cart/{data['p_25000'].id}")
    checkout2_html = client.get("/checkout").get_data(as_text=True)
    assert f'value="{bag.id}"' not in checkout2_html, "Out-of-stock Bag must not be offered"
    assert f'value="{towel.id}"' in checkout2_html

    # Simulate race: someone drops Towel stock to 0 right after GET /checkout before POST /checkout
    towel.stock = 0
    db.session.commit()

    r_race = client.post(
        "/checkout",
        data={"phone": "9999999999", "address": "Udupi", "gift_choice_bag_or_towel": str(towel.id)},
        follow_redirects=True,
    )
    assert r_race.status_code == 200
    race_html = r_race.get_data(as_text=True)
    assert "Congratulations!" in race_html, "Out-of-stock gift must NEVER block the order"
    assert "out of stock" in race_html.lower()
    order2 = Order.query.order_by(Order.id.desc()).first()
    assert order2.id != order1.id
    assert len(order2.gifts) == 0

    # 6) Cancel order1 -> stock restored EXACTLY ONCE
    client.post(f"/orders/{order1.id}/cancel", follow_redirects=True)
    db.session.refresh(hanky)
    db.session.refresh(bag)
    assert hanky.stock == 1
    assert bag.stock == 1

    # Second cancel attempt (via staff status update to Cancelled) must NOT double-restore!
    login_as(client, data["staff"])
    client.post(f"/staff/order/{order1.id}/status", data={"status": "Cancelled"})
    db.session.refresh(hanky)
    db.session.refresh(bag)
    assert hanky.stock == 1, f"Expected stock 1 (no double restore), got {hanky.stock}"
    assert bag.stock == 1, f"Expected stock 1 (no double restore), got {bag.stock}"

    # Staff cancelling a Pending order with tracked gift restores stock once
    login_as(client, data["customer"])
    client.post(f"/add_to_cart/{data['p_25000'].id}")
    client.post(
        "/checkout",
        data={"phone": "9999999999", "address": "Udupi", "gift_choice_bag_or_towel": str(bag.id)},
    )
    order3 = Order.query.order_by(Order.id.desc()).first()
    db.session.refresh(bag)
    assert bag.stock == 0
    login_as(client, data["staff"])
    client.post(f"/staff/order/{order3.id}/status", data={"status": "Cancelled"})
    db.session.refresh(bag)
    assert bag.stock == 1
    print("PASS: Choice validation, tampering rejection, atomic stock decrement/skip, and exact-once cancel restore passed.")


# Check staff/admin access, tier validation, and cached gift-tier query counts.
# Input is the fixture dictionary; it sends requests and installs a SQL listener.
# Called by the entry point and returns nothing.
def test_admin_gifts_rbac_validation_and_query_count(data):
    print("\n[TEST 4] /admin/gifts RBAC, Range Validation, & Caching Query Count")
    client = app.test_client()
    t1 = GiftTier.query.filter_by(min_amount=15000).first()
    item1 = t1.items[0]

    # Staff: 200 read-only on GET /admin/gifts, 403 on all mutations
    login_as(client, data["staff"])
    r_staff = client.get("/admin/gifts")
    assert r_staff.status_code == 200
    assert "Read-Only Staff View" in r_staff.get_data(as_text=True)

    for url, payload in [
        ("/admin/gifts/tiers/new", {"name": "Hack", "min_amount": "1000"}),
        (f"/admin/gifts/tiers/{t1.id}/edit", {"name": "Hack", "min_amount": "15000", "max_amount": "19999"}),
        (f"/admin/gifts/tiers/{t1.id}/toggle", {}),
        (f"/admin/gifts/tiers/{t1.id}/delete", {}),
        (f"/admin/gifts/tiers/{t1.id}/items/add", {"name": "Hack"}),
        (f"/admin/gifts/items/{item1.id}/edit", {"name": "Hack", "quantity": "1"}),
        (f"/admin/gifts/items/{item1.id}/delete", {}),
    ]:
        assert client.post(url, data=payload).status_code == 403, f"Staff must get 403 on POST {url}"

    # Customer: 403 on GET and POST
    login_as(client, data["customer"])
    assert client.get("/admin/gifts").status_code == 403

    # Admin validation: overlapping active tier, min >= max, non-positive amounts rejected
    login_as(client, data["admin"])
    client.post(
        "/admin/gifts/tiers/new",
        data={"name": "Bad Negative", "min_amount": "0", "is_active": "1"},
    )
    assert GiftTier.query.filter_by(name="Bad Negative").first() is None

    client.post(
        "/admin/gifts/tiers/new",
        data={"name": "Bad MinMax", "min_amount": "20000", "max_amount": "15000", "is_active": "1"},
    )
    assert GiftTier.query.filter_by(name="Bad MinMax").first() is None

    client.post(
        "/admin/gifts/tiers/new",
        data={"name": "Bad Overlap", "min_amount": "18000", "max_amount": "22000", "is_active": "1"},
    )
    assert GiftTier.query.filter_by(name="Bad Overlap").first() is None

    # Query count check on /cart and /checkout
    login_as(client, data["customer"])
    client.post(f"/add_to_cart/{data['p_25000'].id}")

    queries = []
    # Collect SQL statements as the database engine runs each query.
    # SQLAlchemy supplies these arguments; the callback appends statements locally.
    def before_exec(conn, cursor, statement, parameters, context, executemany):
        queries.append(statement)

    sa_event.listen(db.engine, "before_cursor_execute", before_exec)
    try:
        app_mod.clear_gift_tier_cache()
        queries.clear()
        client.get("/cart")
        cold_gift_q = sum(1 for q in queries if "gift_tier" in q.lower())

        queries.clear()
        client.get("/cart")
        warm_gift_q = sum(1 for q in queries if "gift_tier" in q.lower())

        queries.clear()
        client.get("/checkout")
        checkout_warm_q = sum(1 for q in queries if "gift_tier" in q.lower())

        print(f"  Cart cold gift_tier queries: {cold_gift_q}, Cart warm: {warm_gift_q}, Checkout warm: {checkout_warm_q}")
        assert cold_gift_q <= 1, f"Expected <= 1 gift tier query when cold, got {cold_gift_q}"
        assert warm_gift_q == 0, f"Expected 0 gift tier queries when warm, got {warm_gift_q}"
        assert checkout_warm_q == 0
    finally:
        sa_event.remove(db.engine, "before_cursor_execute", before_exec)

    # Existing core pages unaffected
    assert app.test_client().get("/").status_code == 200
    assert app.test_client().get("/login").status_code == 200
    assert app.test_client().get("/category/Womenswear").status_code == 200
    login_as(client, data["admin"])
    assert client.get("/admin/dashboard").status_code == 200
    assert client.get("/admin/events").status_code == 200

    print("PASS: /admin/gifts RBAC, range validation, <=1 query caching, and regression checks passed.")


if __name__ == "__main__":
    with app.app_context():
        data = setup_data()
        test_inactive_and_tier_boundaries()
        test_discount_after_bill_value_and_cart_nudge(data)
        test_choice_validation_stock_and_cancel_restore(data)
        test_admin_gifts_rbac_validation_and_query_count(data)
        print("\n==================================================")
        print("ALL PART 4 GIFT TIER TESTS PASSED!")
        print("==================================================")
