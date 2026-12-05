# This standalone suite checks storefront pages for catalog-management controls.
# It imports app.py and models.py and uses an in-memory SQLite database.
# If you only remember one thing: customer pages must not expose deletion actions.
"""Verify storefront cards have no management deletion controls."""
import os
import re
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
os.environ['USE_SUPABASE'] = 'false'
os.environ['DATABASE_URL'] = 'sqlite:///:memory:'
os.environ.setdefault('FLASK_DEBUG', 'true')

import app as app_mod
from models import Product, User, db

app = app_mod.app
app.config['TESTING'] = True
app.config['WTF_CSRF_ENABLED'] = False
app.config['TERMS_GATE_ENABLED'] = False
app.config['SESSION_COOKIE_SECURE'] = False


# Rebuild the test database and create users plus active and inactive products.
# Takes no arguments and returns user IDs and product IDs for the test functions.
# Called by run_tests(); all rows are isolated test data.
def setup_data():
    with app.app_context():
        db.drop_all()
        db.create_all()

        users = {}
        for role in ('admin', 'staff', 'customer'):
            user = User(
                name=f'Test {role.title()}',
                email=f'{role}@example.test',
                role=role,
            )
            db.session.add(user)
            users[role] = user

        products = {
            'menswear': Product(
                name='Test Menswear Shirt',
                category='Menswear',
                brand='Peter England',
                price=2500,
                img='missing-shirt.jpg',
                stock=10,
            ),
            'menswear_alt': Product(
                name='Test Casual Shirt',
                category='Menswear',
                brand='Flying Machine',
                price=1800,
                img='missing-casual-shirt.jpg',
                stock=10,
            ),
            'womenswear': Product(
                name='Test Silk Saree',
                category='Womenswear',
                brand='Silk Sarees',
                price=5200,
                img='missing-saree.jpg',
                stock=10,
            ),
            'kidswear': Product(
                name='Test Sibling Set',
                category='Kidswear',
                brand='Sibling Sets',
                price=3200,
                img='missing-sibling-set.jpg',
                stock=10,
            ),
            'watches': Product(
                name='Test Watch',
                category='Watches',
                brand='Titan',
                price=4200,
                img='missing-watch.jpg',
                stock=10,
            ),
            'inactive': Product(
                name='Test Inactive Product',
                category='Menswear',
                brand='Peter England',
                price=1500,
                img='missing-inactive.jpg',
                stock=0,
                is_active=False,
            ),
        }
        db.session.add_all(products.values())
        db.session.commit()
        return (
            {role: user.id for role, user in users.items()},
            {name: product.id for name, product in products.items()},
        )


# Create a test client with a role session and an optional cart.
# Inputs are the user ID, role, and optional cart; returns the configured client.
# Page tests call it to make requests as different users.
def make_client(user_id, role, cart=None):
    client = app.test_client()
    with client.session_transaction() as session:
        session['user_id'] = user_id
        session['user_name'] = f'Test {role.title()}'
        session['user_role'] = role
        if cart is not None:
            session['cart'] = cart
    return client


# Assert a storefront response contains no deletion or removal controls.
# Input is a Flask response; it raises on a failed check and returns nothing.
# Called for landing, catalog, product, offer, and cart pages.
def assert_no_storefront_delete_controls(response):
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'bi-trash' not in html
    assert 'requestDeletionModal' not in html
    assert '/admin/delete-product' not in html
    assert '/admin/delete-category' not in html
    assert '/staff/request-deletion' not in html
    assert '/remove_item/' not in html
    form_tags = re.findall(r'<form\b[^>]*>', html, flags=re.IGNORECASE)
    for form_tag in form_tags:
        assert not re.search(r'(?:delete|remove|deletion)', form_tag, flags=re.IGNORECASE)


# Check storefront and cart pages for each role and reject management controls.
# Inputs are the ID dictionaries from setup_data(); sends GET requests only.
# Called by run_tests() and returns nothing.
def test_storefront_pages_for_all_roles(user_ids, product_ids):
    landing_pages = [
        ('/', None),
        ('/menswear', 'Explore'),
        ('/womenswear', 'Explore'),
        ('/kidswear', 'Explore'),
        ('/watches', 'Explore'),
    ]
    brand_pages = [
        '/menswear/Peter%20England',
        '/menswear/Flying%20Machine',
        '/womenswear/Silk%20Sarees',
        '/kidswear/Sibling%20Sets',
        '/watches/Titan',
        '/category/Menswear',
        f'/product/{product_ids["menswear"]}',
        '/offers',
    ]

    for role, user_id in user_ids.items():
        client = make_client(user_id, role)
        for path, expected_button in landing_pages:
            response = client.get(path)
            assert_no_storefront_delete_controls(response)
            if expected_button:
                assert expected_button in response.get_data(as_text=True)

        for path in brand_pages:
            response = client.get(path)
            assert_no_storefront_delete_controls(response)
            if path.startswith(('/menswear/', '/womenswear/', '/kidswear/', '/watches/', '/category/')):
                assert 'View Details' in response.get_data(as_text=True)

        cart = make_client(
            user_id,
            role,
            cart=[{'id': product_ids['menswear'], 'qty': 1, 'size': None}],
        )
        assert_no_storefront_delete_controls(cart.get('/cart'))


# Confirm catalog management actions remain visible to staff and admin.
# Input is the user-ID dictionary; it requests both role-specific catalog pages.
# Called by run_tests() and returns nothing.
def test_catalog_management_controls_remain(user_ids):
    admin_client = make_client(user_ids['admin'], 'admin')
    staff_client = make_client(user_ids['staff'], 'staff')

    admin_page = admin_client.get('/staff/catalog')
    assert admin_page.status_code == 200
    admin_html = admin_page.get_data(as_text=True)
    assert 'Catalog &amp; Product Management' in admin_html
    assert 'Active Categories' in admin_html
    assert 'Edit' in admin_html
    assert 'Remove from store' in admin_html
    assert 'Restore' in admin_html
    assert 'action="/admin/delete-category"' in admin_html

    staff_page = staff_client.get('/staff/catalog')
    assert staff_page.status_code == 200
    staff_html = staff_page.get_data(as_text=True)
    assert 'Catalog &amp; Product Management' in staff_html
    assert 'Active Categories' in staff_html
    assert 'Edit' in staff_html
    assert 'Remove from store' in staff_html
    assert 'Restore' in staff_html
    assert 'Request Deletion' in staff_html
    assert 'requestDeletionModal' in staff_html
    assert 'action="/staff/request-deletion"' in staff_html


# Check removed routes stay absent and retained mutation routes accept POST only.
# Inputs are the ID dictionaries; it checks route metadata and customer responses.
# Called by run_tests() and returns nothing.
def test_removed_and_kept_routes(user_ids, product_ids):
    endpoints = {rule.endpoint for rule in app.url_map.iter_rules()}
    assert 'remove_item' not in endpoints

    removed_client = app.test_client()
    assert removed_client.get(f'/remove_item/{product_ids["menswear"]}').status_code == 404
    assert removed_client.post(f'/remove_item/{product_ids["menswear"]}').status_code == 404

    post_only_endpoints = (
        'admin_event_delete',
        'admin_event_product_remove',
        'admin_remove_staff',
        'admin_gift_tier_delete',
        'admin_gift_item_delete',
        'delete_feedback_entry',
        'delete_product_review',
        'staff_remove_product',
        'staff_restore_product',
        'admin_delete_product',
        'admin_delete_category',
        'staff_request_deletion',
        'handle_deletion_request',
    )
    for endpoint in post_only_endpoints:
        rules = [rule for rule in app.url_map.iter_rules() if rule.endpoint == endpoint]
        assert rules, f'Missing kept endpoint {endpoint}'
        for rule in rules:
            assert 'POST' in rule.methods, f'{endpoint} does not accept POST'
            assert not rule.methods.intersection({'GET', 'PUT', 'PATCH', 'DELETE'}), (
                f'{endpoint} accepts a method other than POST: {rule.methods}'
            )

    customer = make_client(user_ids['customer'], 'customer')
    customer_posts = (
        ('/admin/events/1/delete', {}),
        ('/admin/events/1/products/1/remove', {}),
        ('/admin/users/1/remove-staff', {}),
        ('/admin/gifts/tiers/1/delete', {}),
        ('/admin/gifts/items/1/delete', {}),
        ('/admin/feedback/1/delete', {}),
        ('/staff/feedback/reviews/1/delete', {}),
        (f'/staff/products/{product_ids["menswear"]}/remove', {}),
        (f'/staff/products/{product_ids["menswear"]}/restore', {}),
        (f'/admin/delete-product/{product_ids["menswear"]}', {}),
        ('/admin/delete-category', {'category': 'Kidswear', 'brand': 'Sibling Sets'}),
        ('/staff/request-deletion', {'request_type': 'DELETE_PRODUCT'}),
        ('/admin/deletion-requests/1/approve', {}),
    )
    for path, data in customer_posts:
        response = customer.post(path, data=data)
        assert response.status_code == 403, f'{path} returned {response.status_code}'


# Set up shared fixtures, run the three test groups, and print their results.
# Takes no arguments and returns nothing; called by the script entry point.
def run_tests():
    user_ids, product_ids = setup_data()
    tests = (
        ('storefront pages for all roles', lambda: test_storefront_pages_for_all_roles(user_ids, product_ids)),
        ('Catalog management controls', lambda: test_catalog_management_controls_remain(user_ids)),
        ('removed and kept routes', lambda: test_removed_and_kept_routes(user_ids, product_ids)),
    )
    for name, test in tests:
        test()
        print(f'PASS: {name}')
    print('ALL STOREFRONT DELETE-CONTROL TESTS PASSED')


if __name__ == '__main__':
    run_tests()
