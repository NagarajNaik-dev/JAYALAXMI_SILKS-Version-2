# Jayalaxmi Silks — E-Commerce Platform

[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat&logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-3.0+-000000?style=flat&logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-2.0+-D71F00?style=flat&logo=sqlalchemy&logoColor=white)](https://www.sqlalchemy.org/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Supabase-336791?style=flat&logo=postgresql&logoColor=white)](https://supabase.com/)
[![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?style=flat&logo=docker&logoColor=white)](https://www.docker.com/)
[![License](https://img.shields.io/badge/License-MIT-green.svg?style=flat)](LICENSE)

A web-based e-commerce platform built for **Jayalaxmi Silks**, a premier ethnic and contemporary apparel brand. The platform provides a seamless shopping experience for customers alongside a role-based operations dashboard for store staff and administrators.

---

## Table of Contents

- [Key Features](#key-features)
  - [Customer Experience](#customer-experience)
  - [Staff Operations Portal](#staff-operations-portal)
  - [Administrative Control Panel](#administrative-control-panel)
  - [Authentication & Security](#authentication--security)
- [Tech Stack](#tech-stack)
- [Project Structure](#project-structure)
- [Getting Started](#getting-started)
  - [Prerequisites](#prerequisites)
  - [Installation & Setup](#installation--setup)
  - [Database Seeding](#database-seeding)
  - [Running the Application](#running-the-application)
- [Docker Deployment](#docker-deployment)
- [Environment Configuration](#environment-configuration)
- [Role-Based Access Control (RBAC)](#role-based-access-control-rbac)
- [Database Management](#database-management)

---

## Key Features

### Customer Experience
- **Multi-Category Catalog:** Curated departments across **Menswear**, **Womenswear**, **Children Wear**, and **Watches** featuring leading brands (Peter England, Manyavar, Ramraj, Kanchipuram, Banarasi, Fastrack, Titan, etc.).
- **Curated Homepage:** Cross-category "Featured Picks" providing an authentic mix of department highlights, trust signals, and responsive hero banners.
- **Product Details & Sizing:** Dynamic product detail views with size selectors (`S`, `M`, `L`, `XL`, `XXL`) and breadcrumbs.
- **Shopping Cart & Checkout:** Persistent session-based cart with dynamic quantity updates, automatic discount calculations, and cash-on-delivery (COD) checkout.
- **Order Management & Tracking:** Instant order confirmation receipts, comprehensive order history (`/my-orders`), and self-service order cancellation for eligible orders.
- **Customer Feedback:** Dedicated feedback submission portal with direct persistence for store reviews.
- **Localized Currency Formatting:** Universal Indian Rupee currency formatting (`₹2,500`) across all catalog, cart, checkout, order, and admin views.

### Staff Operations Portal
- **Staff Dashboard (`/staff/dashboard`):** Operational metrics, quick navigation, and recent order feeds.
- **Catalog Management (`/staff/add-product`):** Direct upload and publishing of new inventory items with image attachments into the live catalog.
- **Product Proposals (`/staff/propose-product`):** Staging pipeline for staff to submit proposed products for administrative approval.
- **Order Fulfillment (`/staff/orders`):** Order status management (`Pending` &rarr; `Processing` &rarr; `Shipped` &rarr; `Delivered` &rarr; `Cancelled`) with automated status history timeline recording.

### Administrative Control Panel
- **Admin Dashboard (`/admin/dashboard`):** Comprehensive metrics (total revenue, order volumes, active users, catalog statistics) and global order inspection modals.
- **User & Staff Management (`/admin/users`):** Dynamic Role-Based Access Control allowing administrators to promote registered Google accounts to `staff` or demote staff to `customer` with single-click actions.
- **Product Approval Workflow (`/admin/approvals`):** Review, approve, or reject pending product proposals submitted by staff members.

### Authentication & Security
- **Passwordless Google OAuth 2.0:** Secure authentication via Authlib and Google OpenID Connect (no plaintext or local password storage).
- **Real-Time Session Synchronization:** Automatic role synchronization via request hooks to apply promotions/demotions immediately without re-login.
- **Strict Route Guards:** Decorator-enforced authorization (`@admin_required`, `@staff_required`) preventing unauthorized endpoint access.

---

## Tech Stack

| Layer | Technology | Purpose |
| :--- | :--- | :--- |
| **Backend Framework** | [Flask](https://flask.palletsprojects.com/) | WSGI web application framework and routing |
| **Database ORM** | [Flask-SQLAlchemy](https://flask-sqlalchemy.palletsprojects.com/) | Object-Relational Mapping and model management |
| **Database (Production)** | [PostgreSQL (Supabase)](https://supabase.com/) | Managed cloud database with Supavisor connection pooling |
| **Database (Development)** | [SQLite](https://www.sqlite.org/) | Zero-config local file-based database fallback |
| **Authentication** | [Authlib](https://authlib.org/) | Google OAuth 2.0 / OpenID Connect integration |
| **WSGI Server** | [Gunicorn](https://gunicorn.org/) | Production HTTP and WSGI server |
| **Containerization** | [Docker](https://www.docker.com/) | Container packaging (`python:3.11-slim`) |
| **Frontend Styling** | [Bootstrap 5](https://getbootstrap.com/) & Vanilla CSS | Responsive design with brand palette (Maroon, Cream, Gold) |
| **Icons** | [Bootstrap Icons](https://icons.getbootstrap.com/) | Visual iconography across cards, buttons, and navigation |

---

## Project Structure

```plaintext
JAYALAXMI_SILKS/
├── app.py                  # Main Flask application entry point, routes, and filters
├── models.py               # SQLAlchemy database models (User, Product, Order, etc.)
├── db.py                   # Database helper module
├── seed_products.py        # Master catalog seeder (200+ curated products)
├── migrate_data.py         # SQLite to Supabase PostgreSQL migration utility
├── requirements.txt        # Pinned Python package dependencies
├── Dockerfile              # Multi-stage production container configuration
├── .dockerignore           # Excluded files from Docker build context
├── .env.example            # Sample environment variables template
├── static/
│   ├── theme.css           # Brand stylesheets, utilities, and animations
│   ├── home_banner.jpg     # Showroom hero banner image
│   ├── images/             # Catalog product images and user uploads
│   └── icons/              # Brand icon assets
└── templates/
    ├── base.html           # Master layout with navbar, notifications, and footer
    ├── home.html           # Homepage with hero banner, category cards & picks
    ├── products.html       # Full catalog browsing with brand filters
    ├── brand.html          # Dynamic brand-filtered product listings
    ├── product_detail.html # Single product view with sizing and cart actions
    ├── cart.html           # Shopping cart review and discount calculation
    ├── checkout.html       # Shipping details and COD order placement
    ├── my_orders.html      # Customer order tracking and cancellation
    ├── order_success.html  # Order confirmation and invoice breakdown
    ├── admin_dashboard.html# Executive admin portal and order management
    ├── admin_users.html    # User role management (Customer / Staff promotion)
    ├── admin_approvals.html# Staff product proposal review and approval
    ├── staff_dashboard.html# Staff home and operational KPIs
    ├── staff_orders.html   # Staff order status updating and timeline
    ├── staff_add_product.html # Direct catalog addition form
    ├── propose_product.html# Staff proposal submission form
    └── feedback.html       # Customer review submission form
```

---

## Getting Started

### Prerequisites
- **Python 3.11+** installed on your system.
- **Git** for version control.
- A **Google Cloud Console** project with OAuth 2.0 Client Credentials configured.

---

### Installation & Setup

1. **Clone the Repository:**
   ```bash
   git clone https://github.com/your-username/jayalaxmi-silks.git
   cd jayalaxmi-silks
   ```

2. **Create and Activate a Virtual Environment:**
   ```bash
   # Windows
   python -m venv venv
   venv\Scripts\activate

   # macOS / Linux
   python3 -m venv venv
   source venv/bin/activate
   ```

3. **Install Dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

4. **Configure Environment Variables:**
   Copy the `.env.example` template to create your local `.env` file:
   ```bash
   cp .env.example .env
   ```
   Open `.env` and fill in your values:
   ```dotenv
   # Development Database Toggle
   USE_SUPABASE=false

   # Flask Secret Key
   SECRET_KEY=your-secure-random-secret-key

   # Primary Admin Email
   ADMIN_EMAIL=your-email@gmail.com

   # Google OAuth Credentials
   GOOGLE_CLIENT_ID=your-google-client-id.apps.googleusercontent.com
   GOOGLE_CLIENT_SECRET=your-google-client-secret
   ```

---

### Database Seeding

Populate the database with the master 200+ product catalog across all categories and brands:

```bash
python seed_products.py
```

---

### Running the Application

Start the local Flask development server:

```bash
python app.py
```

The application will be accessible at `http://localhost:5000`.

---

## Docker Deployment

The application is containerized using `python:3.11-slim` and served via Gunicorn.

### 1. Build the Docker Image
```bash
docker build -t jayalaxmi-silks:latest .
```

### 2. Run the Container
```bash
docker run -d \
  --name jayalaxmi-app \
  -p 5000:5000 \
  --env-file .env \
  jayalaxmi-silks:latest
```

### 3. Cloud Deployment
This container is ready for one-click deployment on modern cloud platforms:
- **Render / Railway / Fly.io:** Deploy as a Web Service by connecting your repository. Set environment variables in the platform dashboard.
- **Google Cloud Run:** Deploy the container image with continuous delivery.

---

## Environment Configuration

| Variable | Required | Default | Description |
| :--- | :---: | :---: | :--- |
| `USE_SUPABASE` | Yes | `false` | When set to `true`, uses Supabase PostgreSQL; when `false`, uses local SQLite. |
| `SUPABASE_DB_URL` | If Supabase | `""` | Supabase connection pooling URI (port 6543, `postgresql://...`). |
| `DATABASE_URL` | Optional | `""` | Generic PostgreSQL connection URI if deploying outside Supabase. |
| `SECRET_KEY` | Yes | `dev_fallback...` | Cryptographic secret key used for session signing and security. |
| `ADMIN_EMAIL` | Yes | `""` | Google account email automatically granted `admin` role upon first login. |
| `GOOGLE_CLIENT_ID` | Yes | `""` | OAuth 2.0 Client ID from Google Cloud Console. |
| `GOOGLE_CLIENT_SECRET` | Yes | `""` | OAuth 2.0 Client Secret from Google Cloud Console. |
| `PORT` | Optional | `5000` | Port on which the web server binds (configured automatically on cloud hosts). |

---

## Role-Based Access Control (RBAC)

The system maintains a 3-tier authorization hierarchy:

```mermaid
graph TD
    A[Registered Google User] -->|Default Role| B(Customer)
    B -->|Admin Promotion| C(Staff)
    A -->|Matches ADMIN_EMAIL| D(Admin)
    C -->|Admin Demotion| B
```

1. **Customer:**
   - Default role for all new logins.
   - Catalog browsing, cart management, checkout, and personal order tracking.
2. **Staff:**
   - Promoted by an Admin via `/admin/users`.
   - Access to Staff Portal, direct catalog publishing, product proposals, and order fulfillment status updates.
3. **Admin:**
   - Configured via `ADMIN_EMAIL` match.
   - Full platform privileges: user role management, product approval queue, catalog management, and global store oversight.

---

## Database Management

### Migrating Local SQLite Data to Supabase PostgreSQL
To migrate existing local SQLite data (users, feedback, products, orders) to a Supabase cloud database:

1. Configure `SUPABASE_DB_URL` and set `USE_SUPABASE=true` in `.env`.
2. Run the migration utility:
   ```bash
   python migrate_data.py
   ```
3. The script transfers all records while preserving primary key sequences and foreign key relationships.

---

## License

Distributed under the MIT License. See `LICENSE` for more information.
