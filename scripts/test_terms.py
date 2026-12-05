# This standalone suite checks the terms gate, safe redirects, and session behavior.
# It imports app.py and models.py and uses an in-memory SQLite database.
# If you only remember one thing: no Supabase data is used.
"""Acceptance-gate and Terms & Conditions tests using in-memory SQLite."""
import os
import re
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
os.environ['USE_SUPABASE'] = 'false'
os.environ['DATABASE_URL'] = 'sqlite:///:memory:'
os.environ['FLASK_DEBUG'] = 'true'

import app as app_mod
from models import ProductImage, db
from sqlalchemy import event as sa_event

app = app_mod.app
app.config['TESTING'] = True
app.config['WTF_CSRF_ENABLED'] = False


# Create and return a Flask test client for one test scenario.
# Takes no arguments and changes no application data.
# The tests call it when they need a fresh cookie and session.
def new_client():
    return app.test_client()


# Mark the test client's session as having accepted a terms version.
# Inputs are the client and optional version; updates the session and returns nothing.
# Tests use it to start from an already-accepted state.
def accepted(client, version=None):
    with client.session_transaction() as session:
        session['terms_version'] = version or app_mod.TERMS_VERSION


# Check redirects for protected pages and access to public health/media routes.
# Takes no arguments, makes test requests, and stores one test image row.
# Called by run_tests() and returns nothing.
def test_gate_and_public_exemptions():
    client = new_client()
    home = client.get('/')
    assert home.status_code == 302
    parsed = urlsplit(home.location)
    assert parsed.path == '/terms/accept'
    assert parse_qs(parsed.query).get('next') == ['/']

    terms = client.get('/terms')
    assert terms.status_code == 200
    terms_html = terms.get_data(as_text=True)
    assert 'Plain summary' in terms_html
    assert 'independent student portfolio project' in terms_html
    assert 'not the official website' in terms_html
    assert 'not associated with' in terms_html
    assert 'Last updated' in terms_html
    assert 'WatsonAssistantChatEntry.js' not in terms_html

    health = client.get('/healthz')
    assert health.status_code == 200
    assert health.get_data(as_text=True) == 'ok'

    assert client.get('/static/theme.css').status_code == 200

    with app.app_context():
        image = ProductImage(
            content_type='image/jpeg',
            data=b'demo-image',
            byte_size=len(b'demo-image'),
        )
        db.session.add(image)
        db.session.commit()
        image_id = image.id
    assert client.get(f'/media/product/{image_id}').status_code == 200


# Verify /healthz succeeds without issuing a database query.
# Takes no arguments; installs a temporary query listener and removes it afterward.
# Called by run_tests() and returns nothing.
def test_healthz_does_not_query_database():
    client = new_client()
    with client.session_transaction() as session:
        session['user_id'] = 999999

    queries = []

    # Record each SQL statement observed by SQLAlchemy's query event.
    # The event system supplies the arguments; this callback appends to a list.
    def record_query(conn, cursor, statement, parameters, context, executemany):
        queries.append(statement)

    with app.app_context():
        sa_event.listen(db.engine, 'before_cursor_execute', record_query)
        try:
            response = client.get('/healthz')
        finally:
            sa_event.remove(db.engine, 'before_cursor_execute', record_query)

    assert response.status_code == 200
    assert queries == []


# Check acceptance, decline behavior, missing checkbox handling, and safe redirects.
# Takes no arguments; sends test requests and changes only the test client's session.
# Called by run_tests() and returns nothing.
def test_accept_decline_and_safe_next_paths():
    client = new_client()
    page = client.get('/terms/accept?next=%2Fcart')
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'Before you continue' in html
    assert 'Terms &amp; Conditions' in html
    assert 'target="_blank"' in html
    assert re.search(r'<input[^>]*type="checkbox"[^>]*required', html)
    assert 'I have read and agree to the Terms &amp; Conditions' in html
    assert 'Accept &amp; continue' in html
    assert 'Decline' in html
    assert 'WatsonAssistantChatEntry.js' not in html

    declined = client.post(
        '/terms/accept',
        data={'action': 'decline', 'next': '/cart'},
    )
    assert declined.status_code == 200
    declined_html = declined.get_data(as_text=True)
    assert "can't be used without accepting" in declined_html
    assert 'href="/terms/accept' in declined_html
    with client.session_transaction() as session:
        assert 'terms_version' not in session

    missing_box = client.post(
        '/terms/accept',
        data={'action': 'accept', 'next': '/cart'},
    )
    assert missing_box.status_code == 400
    with client.session_transaction() as session:
        assert 'terms_version' not in session

    accepted_response = client.post(
        '/terms/accept',
        data={'action': 'accept', 'accept_terms': 'yes', 'next': '/cart'},
    )
    assert accepted_response.status_code == 302
    assert urlsplit(accepted_response.location).path == '/cart'
    with client.session_transaction() as session:
        assert session['terms_version'] == app_mod.TERMS_VERSION
        assert session.permanent is True

    for unsafe_next in ('//evil.com', 'https://evil.com'):
        unsafe_client = new_client()
        response = unsafe_client.post(
            '/terms/accept',
            data={
                'action': 'accept',
                'accept_terms': 'yes',
                'next': unsafe_next,
            },
        )
        assert response.status_code == 302
        assert response.location == '/'


# Check Google sign-in redirects and require acceptance of the current terms version.
# Takes no arguments; mocks token exchange and temporarily changes TERMS_VERSION.
# Restores the original version in finally; called by run_tests().
def test_oauth_callback_and_terms_version_gate():
    client = new_client()
    oauth_start = client.get('/auth/google')
    assert oauth_start.status_code == 302
    assert urlsplit(oauth_start.location).path == '/terms/accept'
    assert parse_qs(urlsplit(oauth_start.location).query).get('next') == ['/auth/google']

    with patch.object(
        app_mod.oauth.google,
        'authorize_access_token',
        side_effect=AssertionError('OAuth callback must stop before token exchange'),
    ):
        callback = client.get('/auth/google/callback')
    assert callback.status_code == 302
    assert urlsplit(callback.location).path == '/terms/accept'
    assert parse_qs(urlsplit(callback.location).query).get('next') == ['/auth/google']

    old_version = app_mod.TERMS_VERSION
    try:
        app_mod.TERMS_VERSION = '2099-12-31'
        stale_client = new_client()
        accepted(stale_client, old_version)
        response = stale_client.get('/')
        assert response.status_code == 302
        assert urlsplit(response.location).path == '/terms/accept'
    finally:
        app_mod.TERMS_VERSION = old_version


# Verify an unaccepted session cannot log out or use the chat endpoint.
# Takes no arguments, sends two test requests, and returns nothing.
# Called by run_tests().
def test_unaccepted_mutations_and_chat_are_forbidden():
    client = new_client()
    response = client.post('/logout')
    assert response.status_code == 403

    chat = client.post('/chat', json={'message': 'hello'})
    assert chat.status_code == 403
    assert chat.is_json
    assert 'error' in chat.get_json()


# Check the terms link and confirm logout preserves acceptance in the session.
# Takes no arguments, sends test requests, and returns nothing.
# Called by run_tests().
def test_footer_and_logout_preserve_acceptance():
    client = new_client()
    accepted(client)
    page = client.get('/terms')
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'href="/terms"' in html
    assert 'Terms &amp; Conditions' in html

    home = client.get('/')
    assert home.status_code == 200
    assert 'WatsonAssistantChatEntry.js' in home.get_data(as_text=True)

    logout = client.post('/logout')
    assert logout.status_code == 302
    with client.session_transaction() as session:
        assert session['terms_version'] == app_mod.TERMS_VERSION
        assert 'user_id' not in session
    assert client.get('/').status_code == 200


# Reset the in-memory database, run each gate test, and print the results.
# Takes no arguments and returns nothing; called by the script entry point.
def run_tests():
    assert app.config.get('TERMS_GATE_ENABLED') is True
    with app.app_context():
        db.drop_all()
        db.create_all()

    tests = [
        test_gate_and_public_exemptions,
        test_healthz_does_not_query_database,
        test_accept_decline_and_safe_next_paths,
        test_oauth_callback_and_terms_version_gate,
        test_unaccepted_mutations_and_chat_are_forbidden,
        test_footer_and_logout_preserve_acceptance,
    ]
    for test in tests:
        test()
        print(f'PASS: {test.__name__}')
    print('ALL TERMS ACCEPTANCE TESTS PASSED')


if __name__ == '__main__':
    run_tests()
