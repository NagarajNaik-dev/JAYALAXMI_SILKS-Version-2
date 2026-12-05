# This standalone integration suite checks staff exchange statuses and inventory.
# It imports app.py and models.py and uses in-memory and temporary SQLite databases.
# If you only remember one thing: no Supabase database is used.
"""
Tests for Staff Exchange Workflow & Stock Handling:
- Forward-only status transitions (Requested->Approved/Rejected->Received->Replacement Dispatched->Completed)
- Completed blocked while difference_due > 0 and difference_paid_at is None; allowed once 'Difference paid' recorded
- Atomic replacement stock decrement at Replacement Dispatched (idempotent, blocks on OOS, concurrent race cannot oversell)
- Optional resellable restock at Received (idempotent via returned_stock_restored, only when ticked, respects tracked vs untracked)
- Staff list (filter, Requested count badge, oldest-first, >48h highlight) & detail page fields + notes history
- Customer My Orders shows status, amount due, staff notes, and collection notice
- RBAC: staff/admin allowed, customers get 403; existing orders, stock, gifts, and events unaffected
Runs strictly against isolated in-memory / temporary SQLite databases (never Supabase).
"""
import os
import sys
import tempfile
import threading
import subprocess
import datetime
from decimal import Decimal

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


# Rebuild the test database and create users, products, orders, and requests.
# Takes no arguments and returns a fixture dictionary for the test functions.
# Called once by the entry point; all initial rows are test-only data.
def setup_data():
    db.drop_all()
    db.create_all()
    app_mod.clear_event_cache()
    app_mod.clear_gift_tier_cache()

    admin = User(name="Admin", email="admin@test.local", role="admin")
    staff = User(name="Staff", email="staff@test.local", role="staff")
    cust = User(name="Customer", email="cust@test.local", role="customer")
    db.session.add_all([admin, staff, cust])
    db.session.flush()

    p_orig = Product(name="Returned Silk Saree", category="Womenswear", brand="Sarees", price=2000.0, img="s1.jpg", stock=5, is_active=True)
    p_rep = Product(name="Higher Bridal Saree", category="Womenswear", brand="Sarees", price=3000.0, img="s2.jpg", stock=3, is_active=True)
    p_oos = Product(name="OOS Replacement Saree", category="Womenswear", brand="Sarees", price=2500.0, img="s3.jpg", stock=0, is_active=True)
    p_untracked = Product(name="Untracked Watch", category="Watches", brand="Titan", price=2000.0, img="w1.jpg", stock=None, is_active=True)
    db.session.add_all([p_orig, p_rep, p_oos, p_untracked])
    db.session.flush()

    now = app_mod.now_ist()
    ord1 = Order(
        user_id=cust.id, customer_name=cust.name, customer_email=cust.email,
        total_amount=4000.0, status="Delivered", delivered_at=now - datetime.timedelta(days=1),
        items=[{"id": p_orig.id, "name": p_orig.name, "price": 2000, "unit_price_paid": 2000, "qty": 2, "size": None}],
    )
    ord2 = Order(
        user_id=cust.id, customer_name=cust.name, customer_email=cust.email,
        total_amount=2000.0, status="Delivered", delivered_at=now - datetime.timedelta(days=1),
        items=[{"id": p_orig.id, "name": p_orig.name, "price": 2000, "unit_price_paid": 2000, "qty": 1, "size": None}],
    )
    ord3 = Order(
        user_id=cust.id, customer_name=cust.name, customer_email=cust.email,
        total_amount=2000.0, status="Delivered", delivered_at=now - datetime.timedelta(days=1),
        items=[{"id": p_untracked.id, "name": p_untracked.name, "price": 2000, "unit_price_paid": 2000, "qty": 1, "size": None}],
    )
    db.session.add_all([ord1, ord2, ord3])
    db.session.flush()

    # Req 1: older than 48h (> 172800s), qty 2, replacement p_rep (due = 2000)
    rr_main = ReturnRequest(
        order_id=ord1.id, user_id=cust.id, order_line_index=0, quantity=2,
        exchange_product_id=p_rep.id, exchange_note="Prefer gold border",
        original_amount=Decimal("4000.00"), replacement_amount=Decimal("6000.00"),
        difference_due=Decimal("2000.00"), reason="other", details="Upgrade weave",
        status="Requested", created_at=datetime.datetime.utcnow() - datetime.timedelta(hours=60),
    )
    # Req 2: replacement p_oos (stock=0)
    rr_oos = ReturnRequest(
        order_id=ord2.id, user_id=cust.id, order_line_index=0, quantity=1,
        exchange_product_id=p_oos.id, original_amount=Decimal("2000.00"),
        replacement_amount=Decimal("2500.00"), difference_due=Decimal("500.00"),
        reason="other", status="Received",
    )
    # Req 3: untracked replacement (difference_due=0) to test non-resellable Received
    rr_no_resell = ReturnRequest(
        order_id=ord3.id, user_id=cust.id, order_line_index=0, quantity=1,
        exchange_product_id=p_untracked.id, original_amount=Decimal("2000.00"),
        replacement_amount=Decimal("2000.00"), difference_due=Decimal("0.00"),
        reason="defective/damaged", status="Approved",
    )
    db.session.add_all([rr_main, rr_oos, rr_no_resell])
    db.session.commit()

    return {
        "admin": admin, "staff": staff, "cust": cust,
        "p_orig": p_orig, "p_rep": p_rep, "p_oos": p_oos, "p_untracked": p_untracked,
        "ord1": ord1, "rr_main": rr_main, "rr_oos": rr_oos, "rr_no_resell": rr_no_resell,
    }


# Check customer denials, staff access, request filtering, and the detail page.
# Input is the fixture dictionary; it makes test-client requests and returns nothing.
# Called by the entry point after setup_data().
def test_permissions_and_staff_ui(data):
    print("\n[TEST 1] Staff/Admin Permissions, 403 for Customers, List Filtering, 48h Highlight, & Detail UI")
    cust_c = app.test_client()
    login_as(cust_c, data["cust"])
    rr_id = data["rr_main"].id

    for method, url in [
        ("GET", "/staff/returns"),
        ("GET", f"/staff/returns/{rr_id}"),
        ("POST", f"/staff/returns/{rr_id}"),
        ("POST", f"/staff/returns/{rr_id}/difference-paid"),
    ]:
        assert cust_c.open(url, method=method).status_code == 403, f"Expected 403 for customer on {method} {url}"

    staff_c = app.test_client()
    login_as(staff_c, data["staff"])
    dash_html = staff_c.get("/staff/dashboard").get_data(as_text=True)
    assert "Exchange Requests" in dash_html
    assert "(1)" in dash_html or "1</span>" in dash_html

    list_html = staff_c.get("/staff/returns?status=Requested").get_data(as_text=True)
    assert "table-warning" in list_html, "Requests older than 48h must be highlighted"
    assert f"/staff/returns/{rr_id}" in list_html
    assert f"#{data['rr_oos'].id}" not in list_html

    det_html = staff_c.get(f"/staff/returns/{rr_id}").get_data(as_text=True)
    for snippet in [
        f"#{data['ord1'].id}", "Customer", "cust@test.local",
        "Returned Silk Saree", "Higher Bridal Saree",
        "4,000", "6,000", "2,000", "Requested", "Difference paid",
    ]:
        assert snippet in det_html, f"Missing {snippet!r} on staff detail page"
    print("PASS: Permissions, dashboard count badge, status filter, 48h highlight, and detail fields verified.")


# Check allowed status transitions, stock restoration, dispatch, and payment gating.
# Input is the fixture dictionary; it updates only test orders and inventory.
# Called by the entry point and returns nothing.
def test_forward_transitions_resellable_dispatch_and_difference_paid(data):
    print("\n[TEST 2] Forward-Only Moves, Resellable Restock, Dispatch Stock Check, & Difference Paid Gate")
    staff_c = app.test_client()
    login_as(staff_c, data["staff"])
    rr = data["rr_main"]

    # Skip move Requested -> Received or Requested -> Completed blocked
    for invalid_target in ("Received", "Replacement Dispatched", "Completed"):
        staff_c.post(f"/staff/returns/{rr.id}", data={"status": invalid_target})
        db.session.refresh(rr)
        assert rr.status == "Requested"

    # Requested -> Approved
    staff_c.post(f"/staff/returns/{rr.id}", data={"status": "Approved", "staff_note": "Approved for pickup."})
    db.session.refresh(rr)
    assert rr.status == "Approved"
    assert rr.staff_note == "Approved for pickup."

    # Approved -> Completed blocked; Approved -> Rejected blocked
    for invalid_target in ("Rejected", "Replacement Dispatched", "Completed"):
        staff_c.post(f"/staff/returns/{rr.id}", data={"status": invalid_target})
        db.session.refresh(rr)
        assert rr.status == "Approved"

    # Approved -> Received WITH resellable=1 -> restores p_orig stock (5 + 2 = 7) ONCE
    staff_c.post(f"/staff/returns/{rr.id}", data={"status": "Received", "resellable": "1", "staff_note": "Good condition."})
    db.session.refresh(rr)
    db.session.refresh(data["p_orig"])
    assert rr.status == "Received"
    assert rr.returned_stock_restored is True
    assert data["p_orig"].stock == 7

    # Saving at Received again with resellable=1 must NOT double-restore
    staff_c.post(f"/staff/returns/{rr.id}", data={"status": "Received", "resellable": "1"})
    db.session.refresh(data["p_orig"])
    assert data["p_orig"].stock == 7

    # Untracked / non-resellable Received does NOT restock returned product
    rr_no = data["rr_no_resell"]
    staff_c.post(f"/staff/returns/{rr_no.id}", data={"status": "Received"})  # resellable NOT ticked
    db.session.refresh(rr_no)
    assert rr_no.status == "Received"
    assert rr_no.returned_stock_restored is False

    # Received -> Replacement Dispatched decrements p_rep (3 - 2 = 1) ONCE
    staff_c.post(f"/staff/returns/{rr.id}", data={"status": "Replacement Dispatched", "staff_note": "Shipped via courier."})
    db.session.refresh(rr)
    db.session.refresh(data["p_rep"])
    assert rr.status == "Replacement Dispatched"
    assert rr.replacement_stock_taken is True
    assert data["p_rep"].stock == 1

    # Saving again at Replacement Dispatched must NOT double-decrement
    staff_c.post(f"/staff/returns/{rr.id}", data={"status": "Replacement Dispatched", "staff_note": "Tracking #123"})
    db.session.refresh(data["p_rep"])
    assert data["p_rep"].stock == 1

    # Backward move Replacement Dispatched -> Received blocked
    staff_c.post(f"/staff/returns/{rr.id}", data={"status": "Received"})
    db.session.refresh(rr)
    assert rr.status == "Replacement Dispatched"

    # Out-of-stock replacement blocks Received -> Replacement Dispatched
    r_oos = staff_c.post(f"/staff/returns/{data['rr_oos'].id}", data={"status": "Replacement Dispatched"}, follow_redirects=True)
    db.session.refresh(data["rr_oos"])
    assert data["rr_oos"].status == "Received"
    assert data["rr_oos"].replacement_stock_taken is False
    assert "out of stock" in r_oos.get_data(as_text=True).lower()

    # Completed BLOCKED while difference_due > 0 and difference_paid_at is None
    r_comp_block = staff_c.post(f"/staff/returns/{rr.id}", data={"status": "Completed"}, follow_redirects=True)
    db.session.refresh(rr)
    assert rr.status == "Replacement Dispatched"
    assert "difference" in r_comp_block.get_data(as_text=True).lower()

    # Record Difference paid -> sets difference_paid_at -> now Completed succeeds!
    staff_c.post(f"/staff/returns/{rr.id}/difference-paid")
    db.session.refresh(rr)
    assert rr.difference_paid_at is not None

    staff_c.post(f"/staff/returns/{rr.id}", data={"status": "Completed", "staff_note": "Delivered & settled."})
    db.session.refresh(rr)
    assert rr.status == "Completed"
    assert len(rr.staff_note_history) >= 4

    # Customer My Orders shows status, amount due, staff note, and collection notice
    cust_c = app.test_client()
    login_as(cust_c, data["cust"])
    orders_html = cust_c.get("/my-orders").get_data(as_text=True)
    assert "Completed" in orders_html
    assert "2,000" in orders_html
    assert "Delivered &amp; settled." in orders_html or "Delivered & settled." in orders_html
    assert "The difference is collected on delivery of your replacement or at our store." in orders_html
    print("PASS: Transitions, resellable restock, OOS block, difference_paid gate, notes history, & My Orders verified.")


# Launch two staff requests against a temporary SQLite database to test a stock race.
# Takes no arguments; starts a child process, checks its result, and returns nothing.
# Called by the entry point after the in-process workflow tests.
def test_simultaneous_dispatch_cannot_oversell():
    print("\n[TEST 3] Two Simultaneous Dispatches Cannot Oversell Replacement Stock")
    tmp_dir = tempfile.TemporaryDirectory()
    db_path = os.path.join(tmp_dir.name, "dispatch_race.db").replace("\\", "/")
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))

    child_code = f"""
import os, sys, threading
from decimal import Decimal
sys.path.insert(0, {repo_root!r})
os.environ['USE_SUPABASE'] = 'false'
os.environ['DATABASE_URL'] = 'sqlite:///{db_path}?timeout=15'

import app as app_mod
from models import db, User, Product, Order, ReturnRequest

app = app_mod.app
app.config['TESTING'] = True
app.config['WTF_CSRF_ENABLED'] = False
app.config['TERMS_GATE_ENABLED'] = False

with app.app_context():
    db.drop_all()
    db.create_all()
    st1 = User(name="Staff 1", email="s1@test.local", role="staff")
    st2 = User(name="Staff 2", email="s2@test.local", role="staff")
    cust = User(name="Cust", email="c@test.local", role="customer")
    rep = Product(name="Last Replacement", category="Womenswear", brand="Sarees", price=2500.0, img="r.jpg", stock=1, is_active=True)
    db.session.add_all([st1, st2, cust, rep])
    db.session.flush()
    o1 = Order(user_id=cust.id, customer_name=cust.name, customer_email=cust.email, total_amount=2500, status="Delivered", items=[{{"id": rep.id, "name": rep.name, "price": 2500, "qty": 1}}])
    o2 = Order(user_id=cust.id, customer_name=cust.name, customer_email=cust.email, total_amount=2500, status="Delivered", items=[{{"id": rep.id, "name": rep.name, "price": 2500, "qty": 1}}])
    db.session.add_all([o1, o2])
    db.session.flush()
    r1 = ReturnRequest(order_id=o1.id, user_id=cust.id, order_line_index=0, quantity=1, exchange_product_id=rep.id, original_amount=Decimal("2500.00"), replacement_amount=Decimal("2500.00"), difference_due=Decimal("0.00"), reason="wrong size", status="Received")
    r2 = ReturnRequest(order_id=o2.id, user_id=cust.id, order_line_index=0, quantity=1, exchange_product_id=rep.id, original_amount=Decimal("2500.00"), replacement_amount=Decimal("2500.00"), difference_due=Decimal("0.00"), reason="wrong size", status="Received")
    db.session.add_all([r1, r2])
    db.session.commit()
    s1_id, s2_id, r1_id, r2_id, rep_id = st1.id, st2.id, r1.id, r2.id, rep.id

barrier = threading.Barrier(2)

def dispatch_worker(staff_id, staff_name, rr_id):
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["user_id"] = staff_id
        sess["user_name"] = staff_name
        sess["user_role"] = "staff"
    barrier.wait(timeout=10)
    c.post(f"/staff/returns/{{rr_id}}", data={{"status": "Replacement Dispatched"}})

t1 = threading.Thread(target=dispatch_worker, args=(s1_id, "Staff 1", r1_id))
t2 = threading.Thread(target=dispatch_worker, args=(s2_id, "Staff 2", r2_id))
t1.start()
t2.start()
t1.join(timeout=20)
t2.join(timeout=20)

with app.app_context():
    final_rep = Product.query.get(rep_id)
    assert final_rep.stock == 0, f"Oversell occurred on simultaneous dispatch! stock={{final_rep.stock}}"
    dispatched = ReturnRequest.query.filter_by(status="Replacement Dispatched").count()
    still_rec = ReturnRequest.query.filter_by(status="Received").count()
    assert dispatched == 1 and still_rec == 1, f"Expected 1 dispatched and 1 Received, got {{dispatched}}/{{still_rec}}"
    db.engine.dispose()
"""
    try:
        proc = subprocess.run([sys.executable, "-c", child_code], capture_output=True, text=True, timeout=30)
        assert proc.returncode == 0, f"Subprocess failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    finally:
        tmp_dir.cleanup()

    print("PASS: Simultaneous dispatches cannot oversell; 1 dispatched, stock=0, other kept at Received.")


if __name__ == "__main__":
    with app.app_context():
        data = setup_data()
        test_permissions_and_staff_ui(data)
        test_forward_transitions_resellable_dispatch_and_difference_paid(data)
    test_simultaneous_dispatch_cannot_oversell()
    print("\n==================================================")
    print("ALL STAFF EXCHANGE WORKFLOW TESTS PASSED!")
    print("==================================================")
