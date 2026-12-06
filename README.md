# Jayalaxmi Silks

**A Flask storefront and store-operations portfolio project for silk and ethnic wear.**

[![Python](https://img.shields.io/badge/Python-3.11.9-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-3.0.0-000000?logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Supabase-3ECF8E?logo=supabase&logoColor=white)](https://supabase.com/)
[![Render](https://img.shields.io/badge/Deploy-Render-46E3B7?logo=render&logoColor=black)](https://render.com/)

**Live demo:** [Open the storefront](https://jayalaxmi-silks-version-2.onrender.com/)

![Jayalaxmi Silks homepage hero](docs/screenshots/01-home-hero.png)

## Overview

Jayalaxmi Silks is a personal portfolio project that models the shopping and store-operations workflows of an ethnic-wear retailer.
It brings product discovery, a session cart, server-priced checkout, and order history into one Flask application.
Staff tools cover catalog updates, order fulfillment, feedback, and exchange requests.
Admin tools manage staff access, product proposals, seasonal events, and complimentary-gift tiers.
The project focuses on reliable checkout rules and practical operational workflows rather than a separate frontend or payment platform.

## Engineering highlights

### One server-side pricing path

`calculate_cart_pricing` re-reads current products and is used by cart and checkout; the resulting priced lines and total are saved to the order. The Part 3 script checks six cart/checkout/order scenarios, including event discounts, multi-item discounts, premium items, and changed offers.

### Historical order-line prices

Each JSON line records the unit price paid, original price, event and multi-item discounts, and event identifiers. Exchange quotes use the saved purchase price instead of a product's later catalog price.

### Conditional inventory updates

Checkout updates tracked stock with a conditional database update inside the order transaction; insufficient stock rolls the order back. Tests cover simultaneous checkouts, exchange dispatch races, gift stock, and exact-once restoration.

### Measured event and gift caching

The event cache is process-local, request-aware, and invalidated on committed changes. In `test_part3.py`, category event queries measured 2 cold / 0 warm; `test_part4.py` measured gift-tier queries at 1 cold / 0 warm for cart and 0 warm for checkout.

### IST-aware business dates

Shared time helpers use a fixed UTC+05:30 offset and treat naive datetimes as UTC before conversion. Event windows, gift eligibility, and exchange timing use these helpers; `test_part1.py` verifies the offset and rounding behavior.

### Exchange-only return policy

Customers can request an exchange for an eligible delivered order within the configured seven-day window. The policy does not promise cash refunds or store credit for a lower-priced replacement; staff records any amount due for a higher-priced replacement.

### Image normalization and role gates

Uploads are checked for allowed image signatures and decoded by Pillow, then orientation-corrected, converted, resized, and re-encoded before database storage. Staff and admin routes are guarded by role decorators, with separate customer access checks for return photos.

## Features

### Customer

- Browse Menswear, Womenswear, Kidswear, and Watches by category and brand.
- View product details, customer reviews, active event offers, and complimentary gift tiers.
- Add products to a session-based cart; the server recalculates price and stock at checkout.
- Place cash-on-delivery orders, view order history, and cancel eligible orders.
- Request an exchange for an eligible delivered order; cash refunds are not offered.

### Staff

- Review an operations dashboard, orders, feedback, and the exchange queue.
- Add, edit, hide, restore, or propose catalog products; uploaded images are stored in the database.
- Update order fulfillment status and move exchange requests through the staff workflow.

### Admin

- Promote customer accounts to staff or remove staff access.
- Review staff product proposals and deletion requests.
- Manage event offers, event-product links, premium products, and complimentary-gift tiers.
- Moderate product reviews and oversee store-wide orders and catalog activity.

## Architecture

Flask renders the storefront templates and serves application routes. The chatbot is the IBM watsonx Assistant Web Chat embed in the shared base template; its browser widget loads from IBM's hosted web-chat script.

```mermaid
flowchart LR
    Browser[Browser and Flask-rendered pages]
    App[Flask application on Render]
    Database[(Supabase PostgreSQL)]
    Google[Google OAuth and OpenID Connect]
    Assistant[IBM watsonx Assistant Web Chat]

    Browser -->|HTTPS requests and forms| App
    App -->|SQLAlchemy| Database
    Browser <-->|OAuth redirect and callback| Google
    Browser -->|Loads hosted chat widget| Assistant
```

### Checkout request flow

```mermaid
sequenceDiagram
    participant B as Browser
    participant F as Flask application
    participant D as Supabase PostgreSQL
    B->>F: POST /checkout with delivery details
    F->>F: Read cart from signed session and validate request
    F->>D: Load current products, events, and gift tiers
    F->>F: Recalculate prices, discounts, eligibility, and totals
    F->>D: Conditional stock updates and order insert
    Note over D: Order line snapshots are stored in the Order JSON column
    D-->>F: Commit succeeds, or a stock check rejects the checkout
    F-->>B: Redirect to order confirmation, or keep cart and report conflict
```

## Data model

The diagram follows SQLAlchemy foreign keys. `Order.items` and `Order.status_history` are JSON columns, not separate order-line or status-history tables. `Product.img` stores a static path or `/media/product/<id>` reference; it is not a foreign key to `ProductImage`.

```mermaid
erDiagram
    USER {
        int id PK
        string email UK
        string google_id UK
        string role
    }
    FEEDBACK {
        int id PK
        string email
        string status
    }
    PRODUCT {
        int id PK
        string name
        string category
        float price
        int stock
        boolean is_active
        boolean is_premium
    }
    ORDER {
        int id PK
        int user_id FK
        float total_amount
        string status
        json items
        json status_history
    }
    RETURN_REQUEST {
        int id PK
        int order_id FK
        int user_id FK
        int exchange_product_id FK
        int order_line_index
        int quantity
        numeric difference_due
        string status
    }
    RETURN_PHOTO {
        int id PK
        int return_request_id FK
        binary data
        string content_type
    }
    PRODUCT_REVIEW {
        int id PK
        int product_id FK
        int user_id FK
        int rating
        boolean is_visible
    }
    PENDING_PRODUCT {
        int id PK
        int proposed_by_id FK
        string name
        string status
    }
    PRODUCT_IMAGE {
        int id PK
        binary data
        string content_type
        int byte_size
    }
    EVENT {
        int id PK
        string name
        date starts_on
        date ends_on
        boolean is_active
    }
    EVENT_PRODUCT {
        int id PK
        int event_id FK
        int product_id FK
    }
    DELETION_REQUEST {
        int id PK
        int requested_by_id FK
        string request_type
        string status
    }
    GIFT_TIER {
        int id PK
        string name
        int min_amount
        int max_amount
        boolean is_active
    }
    GIFT_TIER_ITEM {
        int id PK
        int tier_id FK
        string name
        int quantity
        int stock
    }
    ORDER_GIFT {
        int id PK
        int order_id FK
        int gift_tier_item_id FK
        string item_name
        int quantity
    }

    USER o|--o{ ORDER : places
    ORDER ||--o{ RETURN_REQUEST : has
    USER ||--o{ RETURN_REQUEST : requests
    PRODUCT o|--o{ RETURN_REQUEST : replacement
    RETURN_REQUEST ||--o{ RETURN_PHOTO : includes
    USER ||--o{ PRODUCT_REVIEW : writes
    PRODUCT ||--o{ PRODUCT_REVIEW : receives
    USER ||--o{ PENDING_PRODUCT : proposes
    EVENT ||--o{ EVENT_PRODUCT : includes
    PRODUCT ||--o{ EVENT_PRODUCT : appears_in
    USER ||--o{ DELETION_REQUEST : submits
    GIFT_TIER ||--o{ GIFT_TIER_ITEM : defines
    ORDER ||--o{ ORDER_GIFT : includes
    GIFT_TIER_ITEM o|--o{ ORDER_GIFT : awarded_as
```

`USER o|--o{ ORDER` reflects nullable `Order.user_id`. Some foreign keys have no explicit ORM relationship property: for example, `Order.user_id`, `PendingProduct.proposed_by_id`, `DeletionRequest.requested_by_id`, and `OrderGift.gift_tier_item_id`. Feedback has no user foreign key. See the [column-level model reference](docs/data-model.md) for all columns and constraints.

| Table | Purpose |
|---|---|
| `user` | Google-linked identity and application role. |
| `product` | Store catalog, pricing, visibility, and optional tracked stock. |
| `order` | Customer/order totals, JSON line snapshots, status history, and delivery state. |
| `return_request`, `return_photo` | Exchange request, its status/price details, and private supporting images. |
| `product_review`, `feedback` | Product reviews and general customer feedback. |
| `pending_product` | Staff-proposed catalog items awaiting admin review. |
| `product_image` | Processed product image bytes stored in the database. |
| `event`, `event_product` | Time-bounded offers and event-to-product links. |
| `gift_tier`, `gift_tier_item`, `order_gift` | Complimentary-gift thresholds, options, and order snapshots. |
| `deletion_request` | Staff requests for admin-reviewed catalog deletions. |

## Screenshots

| Screen | Capture |
|---|---|
| Homepage with event | ![Homepage hero, festive event offer, featured products, and categories](docs/screenshots/homepage-event.jpeg) |
| Festive banner and offers | ![Active seasonal banner and eligible product offers](docs/screenshots/02-festive-banner.jpeg) |
| Intro animation | ![First-visit Jayalaxmi Silks intro animation](docs/screenshots/03-intro-animation.png) |
| Product detail and reviews | ![Product details and reviews](docs/screenshots/04-product-detail-reviews.jpeg) |
| Cart and gifts | ![Cart totals and complimentary gifts](docs/screenshots/05-cart-gifts.jpeg) |
| Checkout | ![Checkout review and cash-on-delivery order form](docs/screenshots/06-checkout.jpeg) |
| Order confirmation | ![Order success page](docs/screenshots/07-order-success.jpeg) |
| Orders and exchange | ![Customer order history and exchange request](docs/screenshots/08-my-orders-exchange.jpeg) |
| Staff dashboard | ![Staff dashboard](docs/screenshots/09-staff-dashboard.jpeg) |
| Staff exchange queue | ![Staff exchange queue](docs/screenshots/10-staff-exchange-queue.jpeg) |
| Admin events | ![Admin event management](docs/screenshots/11-admin-events.jpeg) |
| Admin gifts | ![Admin gift tier management](docs/screenshots/12-admin-gifts.jpeg) |
| Admin dashboard | ![Admin dashboard](docs/screenshots/13-admin-dashboard.jpeg) |
| Mobile homepage | ![Responsive mobile homepage](docs/screenshots/14-mobile-home.jpeg) |
| Chatbot | ![IBM watsonx Assistant web chat](docs/screenshots/15-chatbot.png) |
| Admin event products | ![Admin assigning products to a festive event](docs/screenshots/16-admin-event-products.jpeg) |

## Security

| Control | Implementation |
|---|---|
| Google sign-in | Authlib Google OAuth/OIDC routes in `app.py`; no password-login flow. `User.password_hash` is a nullable legacy column and is not used for sign-in. |
| Role-based authorization | `admin_required` and `staff_required` decorators in `app.py`; a request hook refreshes the session role from the stored user. |
| CSRF protection | Global Flask-WTF `CSRFProtect`; POST forms and JSON endpoints are covered by `scripts/test_security.py`. |
| Session cookie flags | `HttpOnly`, `SameSite=Lax`, `Secure` outside debug mode, and a seven-day permanent-session lifetime in `app.py`. |
| Security headers | `add_security_headers` sets `nosniff`, frame, referrer, and permissions policies; HSTS is sent for HTTPS requests. |
| Secret handling | `.env` is ignored by `.gitignore`; `.env.example` contains configuration placeholders. `SECRET_KEY` is required unless debug mode is enabled. |
| Price and inventory validation | Checkout calls the server pricing function and conditionally updates stock; submitted browser totals are not authoritative. |
| Upload validation | `process_uploaded_image` checks content type, magic bytes, Pillow decoding, and a 5 MB request limit before re-encoding. |
| Return-photo privacy | `serve_return_photo` returns a photo only to its owning customer or staff/admin; unauthorized/missing requests return 404. |
| Reverse-proxy headers | `ProxyFix` is configured for one trusted proxy hop for forwarded client, scheme, host, and prefix headers. |

### Known limitations and future hardening

- No Supabase row-level-security policies or SQL policy files are defined in this repository; access control is enforced in the Flask application.
- The security tests explicitly confirm there is no Content Security Policy header. Add one after accounting for the Google and IBM web-chat origins.
- Event and gift caches are per-process rather than shared across Render workers.
- Product and exchange-photo bytes are stored in PostgreSQL; object storage could reduce database growth.
- Set `ADMIN_EMAIL` explicitly. The current OAuth callback has a source-defined fallback if it is omitted, and the admin UI does not promote an existing user to admin.
- `.gitignore` excludes `scripts/`; confirm the test scripts are tracked in your repository if you want them available in a fresh clone.

## Testing

The ten local application test scripts set `USE_SUPABASE=false` and use `sqlite:///:memory:` before importing the app. The two concurrency suites additionally create and remove a temporary SQLite file for their cross-thread race checks. Run each script from the repository root in a fresh process:

```powershell
python -X utf8 scripts\test_part1.py
```

`-X utf8` avoids Windows console encoding errors in scripts that print the rupee symbol. Current results: **10 local test scripts passed**. `test_watson.py` was not run because it contacts the IBM service and requires real IBM credentials. These are assertion scripts, not a pytest suite.

| Script | What it verifies |
|---|---|
| `scripts/test_part1.py` | IST conversion, half-up rounding, effective prices, order-line snapshots, and model fields. |
| `scripts/test_part2.py` | Event date windows, yearly recurrence, discount cap/selection, premium exclusions, and event references. |
| `scripts/test_part3.py` | Admin authorization, event-cache query counts, offers UI, six pricing cases, saved totals, and event-expiry repricing. |
| `scripts/test_part4.py` | Gift thresholds, post-discount eligibility, choice validation, stock restoration, admin access, and gift-cache query counts. |
| `scripts/test_part_a_images.py` | Product image upload validation, normalization, storage/serving, replacement, and proposal images. |
| `scripts/test_part_b_products.py` | Staff catalog operations, product visibility, reviews, stock enforcement, cancellation restoration, and checkout race handling. |
| `scripts/test_exchange_policy_wording.py` | Exchange-only policy wording and customer/staff UI labels. |
| `scripts/test_exchange_request_customer.py` | Exchange eligibility, quote calculation, tampering resistance, photo requirements, and order UI. |
| `scripts/test_exchange_staff_workflow.py` | Staff exchange transitions, stock handling, difference-paid gate, permissions, and dispatch race handling. |
| `scripts/test_security.py` | CSRF, safe HTTP methods, cookie flags, headers, OAuth redirect, and production secret-key startup guard. |
| `scripts/test_watson.py` | Live IBM Assistant connectivity check; external call, not an in-memory application test. |

For `test_watson.py`, configure IBM credentials separately and run it only when you intend to make a live service request.

## Local setup

### Prerequisites

- Python 3.11.9 (the repository's `.python-version`), Git, and a Google OAuth client for sign-in.
- SQLite is the local default. A Supabase PostgreSQL database is optional for local development.

### Install and configure

```bash
git clone https://github.com/NagarajNaik-dev/JAYALAXMI_SILKS-Version-2.git
cd JAYALAXMI_SILKS-Version-2
python -m venv .venv
```

Activate the environment (`.venv\Scripts\Activate.ps1` in PowerShell, or `source .venv/bin/activate` on macOS/Linux), then:

```bash
python -m pip install -r requirements.txt
```

Copy `.env.example` to `.env` (`Copy-Item .env.example .env` in PowerShell), then replace placeholders. For local SQLite, set `USE_SUPABASE=false` and remove or empty the sample `DATABASE_URL` entry; otherwise a configured `DATABASE_URL` takes precedence over the SQLite file fallback.

| Variable | Required? | Purpose |
|---|---|---|
| `USE_SUPABASE` | Optional; defaults to `false` | Selects Supabase when set to `true`; otherwise the app uses `DATABASE_URL` or local SQLite. |
| `SUPABASE_DB_URL` | Required when `USE_SUPABASE=true` | Supabase PostgreSQL connection string; the app is configured for the Supavisor pooler. |
| `DATABASE_URL` | Optional | Alternative SQLAlchemy database URL when Supabase mode is off; leave unset for the default local SQLite file. |
| `SECRET_KEY` | Required outside debug mode | Signs Flask session cookies. Use a randomly generated value and keep it out of source control. |
| `ADMIN_EMAIL` | Optional in code; set for admin onboarding | Google account email granted the admin role when its account is first created. |
| `GOOGLE_CLIENT_ID` | Required for Google sign-in | OAuth client identifier from Google Cloud. |
| `GOOGLE_CLIENT_SECRET` | Required for Google sign-in | OAuth client secret from Google Cloud. |
| `PORT` | Optional | Local Flask port; Render supplies its own port at runtime. |
| `HOST` | Optional, local server only | Bind address for `python app.py`; defaults to all interfaces. |
| `FLASK_DEBUG` | Optional; keep `false` outside local development | Enables Flask debug behavior when set to `true` or `1`. |
| `WATSON_API_KEY` | Optional for the app; required by the live check | IBM Assistant API credential read by `scripts/test_watson.py`. |
| `WATSON_URL` | Optional for the app; required by the live check | IBM Assistant service endpoint read by `scripts/test_watson.py`. |
| `WATSON_ENVIRONMENT_ID` | Optional for the app; required by the live check | Assistant environment identifier read by `scripts/test_watson.py`. |

The app calls `db.create_all()` during startup and creates the local database under `instance/shop.db` when no database URL is configured. Seed the selected database in this order:

```bash
python seed_products.py
python seed_events.py
python seed_gift_tiers.py
```

The event and gift seeders create inactive drafts; an admin must review dates/settings and activate them. Start the development server with:

```bash
python app.py
```

Open `http://127.0.0.1:5000`. Add the local callback `http://127.0.0.1:5000/auth/google/callback` to the Google OAuth client's authorized redirect URIs.

### Make an account admin

Set `ADMIN_EMAIL` to the exact Google account email **before that account's first sign-in**. The callback assigns the admin role when it creates a new user. If the account already exists, changing the environment variable alone does not promote it; use a controlled database update.

## Deployment on Render

Create a Render Web Service from the repository and configure:

| Render setting | Value |
|---|---|
| Build command | `pip install -r requirements.txt` |
| Start command | `gunicorn app:app --bind 0.0.0.0:$PORT` |
| Runtime | Python 3.11.9 |

Set `USE_SUPABASE=true`, `SUPABASE_DB_URL`, `SECRET_KEY`, `ADMIN_EMAIL`, `GOOGLE_CLIENT_ID`, and `GOOGLE_CLIENT_SECRET` in Render's environment settings. Do not set `FLASK_DEBUG=true` in production. The repository has no Render manifest; these are dashboard settings.

Use the existing Supabase Supavisor pooler URL on port `6543` for `SUPABASE_DB_URL`. When `USE_SUPABASE=true`, the app applies its PostgreSQL connection-pool, timeout, and TCP keepalive settings automatically; SQLite does not use these options. No additional Render environment variables are required.

Register `https://jayalaxmi-silks-version-2.onrender.com/auth/google/callback` as an authorized Google OAuth redirect URI.

The GitHub Actions workflow at `.github/workflows/supabase-keepalive.yml` runs `SELECT 1` on Supabase every Monday and Thursday at 06:00 UTC, with a manual dispatch option. Add `SUPABASE_DB_URL` as a GitHub Actions repository secret for the workflow; do not put it in workflow source.

## Project structure

```text
.
|-- app.py                         # Flask routes, pricing, auth, checkout, and operational workflows
|-- models.py                      # SQLAlchemy tables, columns, and model relationships
|-- db.py                          # Reserved database helper module
|-- seed_products.py               # Catalog data seeder
|-- seed_events.py                 # Inactive event-draft seeder
|-- seed_gift_tiers.py             # Inactive gift-tier seeder
|-- requirements.txt               # Python dependencies
|-- .env.example                   # Environment-variable template
|-- .github/workflows/             # Supabase keep-alive workflow
|-- docs/
|   |-- data-model.md              # ER diagram and all model columns
|-- scripts/                       # Standalone checks (ignored by current .gitignore)
|-- static/                        # CSS, JavaScript, and product/store images
`-- templates/                     # Flask/Jinja storefront and staff/admin pages
```

## Reviewer quick tour

1. **Customer:** Open the home page, browse a category, inspect a product/reviews, add it to the cart, and follow checkout through the order confirmation and My Orders.
2. **Staff:** Open the staff dashboard, inspect the order and exchange queues, then visit catalog and feedback tools.
3. **Admin:** Review the dashboard, events, gift tiers, user/staff management, and product approvals.

Customer sign-in uses Google OAuth. Staff access for reviewers can be granted by the admin on request.

## Roadmap

- Add a payment integration if the portfolio scope expands beyond cash-on-delivery checkout.
- Define and test Supabase RLS policies alongside the application's role checks.
- Add a Content Security Policy and test it against Google OAuth and the IBM chat widget.
- Move uploaded image bytes to managed object storage and use a shared cache across web workers.
- Track the standalone test scripts in Git and run them in CI.

## Author

**NAGARAJ LAKSHMAN NAIK**  
Email: [nn936616@gmail.com](mailto:nn936616@gmail.com)  
LinkedIn: [Nagaraj Naik](https://www.linkedin.com/in/nagaraj-naik-148323325/)
