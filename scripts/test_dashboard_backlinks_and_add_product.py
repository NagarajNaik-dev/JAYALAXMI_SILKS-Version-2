import os
import sys

os.environ['USE_SUPABASE'] = 'false'
os.environ['DATABASE_URL'] = 'sqlite:///:memory:'
os.environ['SECRET_KEY'] = 'test-secret-key'

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import url_for  # noqa: E402
from app import app, db, User, Product, Event, GiftTier, Order, ReturnRequest  # noqa: E402


def _seed_data():
    with app.app_context():
        db.create_all()
        admin = User(name='Admin User', email='admin@example.com', role='admin')
        staff = User(name='Staff User', email='staff@example.com', role='staff')
        customer = User(name='Customer User', email='customer@example.com', role='customer')
        product = Product(name='Test Silk Saree', category='Womenswear', brand='Sarees', price=4999.0, img='test.jpg')
        event = Event(name='Diwali Sale', headline='Diwali Sale', theme='diwali', web_discount_percent=10, is_active=True)
        tier = GiftTier(name='Silver Tier', min_amount=10000, is_active=True)
        db.session.add_all([admin, staff, customer, product, event, tier])
        db.session.flush()

        order = Order(
            user_id=customer.id,
            items=[{'id': product.id, 'name': product.name, 'price': 4999.0, 'qty': 1}],
            total_amount=4999.0,
            status='Delivered',
        )
        db.session.add(order)
        db.session.flush()

        rr = ReturnRequest(
            order_id=order.id,
            user_id=customer.id,
            order_line_index=0,
            quantity=1,
            reason='Size issue',
            status='Requested',
        )
        db.session.add(rr)
        db.session.commit()
        return admin.id, staff.id, customer.id, product.id, event.id, tier.id, rr.id


def _login_as(client, user_id, role, name):
    with client.session_transaction() as sess:
        sess['user_id'] = user_id
        sess['user_role'] = role
        sess['user_name'] = name
        sess['terms_version'] = app.config.get('TERMS_VERSION', '1')


def run_tests():
    admin_id, staff_id, customer_id, pid, eid, tid, rrid = _seed_data()

    with app.test_request_context():
        admin_dash_url = url_for('admin_dashboard')
        staff_dash_url = url_for('staff_dashboard')
        catalog_url = url_for('staff_catalog')
        returns_url = url_for('staff_returns')
        events_url = url_for('admin_events')
        gifts_url = url_for('admin_gifts')

        staff_and_admin_dashboard_pages = [
            url_for('staff_add_product'),
            url_for('staff_orders'),
            returns_url,
            url_for('staff_feedback'),
            catalog_url,
            events_url,
            gifts_url,
        ]
        admin_only_dashboard_pages = [
            url_for('admin_approvals'),
            url_for('admin_users'),
        ]
        form_or_detail_pages = [
            (url_for('propose_product'), catalog_url, 'Back to Catalog', True),
            (url_for('staff_product_edit', pid=pid), catalog_url, 'Back to Catalog', True),
            (url_for('staff_return_detail', return_id=rrid), returns_url, 'Back to exchange requests', True),
            (url_for('admin_event_products', event_id=eid), events_url, 'Back to Events', True),
            (url_for('admin_event_new'), events_url, 'Back to Events', False),
            (url_for('admin_event_edit', event_id=eid), events_url, 'Back to Events', False),
            (url_for('admin_gift_tier_edit', tier_id=tid), gifts_url, 'Back to Gift Tiers', False),
        ]
        all_protected_urls = (
            [admin_dash_url, staff_dash_url]
            + staff_and_admin_dashboard_pages
            + admin_only_dashboard_pages
            + [p[0] for p in form_or_detail_pages]
        )

    with app.test_client() as client:
        # Customer gets 403 on all staff/admin pages
        _login_as(client, customer_id, 'customer', 'Customer User')
        for path in all_protected_urls:
            resp = client.get(path)
            assert resp.status_code == 403, f"Expected 403 for customer on {path}, got {resp.status_code}"

        # Staff gets 403 on admin-only pages
        _login_as(client, staff_id, 'staff', 'Staff User')
        for path in [admin_dash_url] + admin_only_dashboard_pages + [p[0] for p in form_or_detail_pages if not p[3]]:
            resp = client.get(path)
            assert resp.status_code == 403, f"Expected 403 for staff on {path}, got {resp.status_code}"

        # Admin sees Admin Dashboard back link on dashboard-linked pages
        _login_as(client, admin_id, 'admin', 'Admin User')
        for path in staff_and_admin_dashboard_pages + admin_only_dashboard_pages:
            resp = client.get(path)
            assert resp.status_code == 200, f"Expected 200 for admin on {path}, got {resp.status_code}"
            html = resp.get_data(as_text=True)
            assert f'href="{admin_dash_url}"' in html, f"Missing {admin_dash_url} on {path} for admin"
            assert f'href="{staff_dash_url}"' not in html, f"Unexpected {staff_dash_url} on {path} for admin"

        # Staff sees Staff Dashboard back link on @staff_required dashboard-linked pages
        _login_as(client, staff_id, 'staff', 'Staff User')
        for path in staff_and_admin_dashboard_pages:
            resp = client.get(path)
            assert resp.status_code == 200, f"Expected 200 for staff on {path}, got {resp.status_code}"
            html = resp.get_data(as_text=True)
            assert f'href="{staff_dash_url}"' in html, f"Missing {staff_dash_url} on {path} for staff"
            assert 'Admin Dashboard' not in html, f"Unexpected Admin Dashboard on {path} for staff"

        # Form/detail pages return to their parent list page
        for path, expected_target, expected_label, staff_allowed in form_or_detail_pages:
            _login_as(client, admin_id, 'admin', 'Admin User')
            resp = client.get(path)
            assert resp.status_code == 200, f"Expected 200 for admin on {path}, got {resp.status_code}"
            html = resp.get_data(as_text=True)
            assert f'href="{expected_target}"' in html, f"Missing {expected_target} on {path}"
            assert expected_label in html, f"Missing '{expected_label}' on {path}"

            if staff_allowed:
                _login_as(client, staff_id, 'staff', 'Staff User')
                sresp = client.get(path)
                assert sresp.status_code == 200, f"Expected 200 for staff on {path}, got {sresp.status_code}"
                shtml = sresp.get_data(as_text=True)
                assert f'href="{expected_target}"' in shtml, f"Missing {expected_target} on {path} for staff"

    print("All audited staff/admin back-button and permission checks passed.")


if __name__ == '__main__':
    run_tests()
