# JAYALAXMI SILKS Project Architecture

## 1. Project Overview
This project is a web-based e-commerce platform for a clothing and accessories store. It allows users to browse products, add items to a cart, place orders, and manage account-related activities. It also includes an admin panel for overseeing products, approvals, staff, and orders.

## 2. Architecture Summary
The application follows a typical Flask web application architecture:

- Frontend: HTML templates with CSS styling
- Backend: Python Flask application
- Database: SQLite (through Flask-SQLAlchemy)
- Server deployment: Vercel-compatible Python app structure

The app is organized into separate modules for clarity:

- app.py: Main Flask application entry point
- models.py: Database models and structure
- db.py: Database configuration and initialization
- templates/: HTML files for pages
- static/: CSS and images for frontend assets

## 3. Request Flow
A typical user request flows through the application like this:

1. User opens a page in the browser.
2. Flask routes in app.py receive the request.
3. The route may read or write data through the database models.
4. The backend renders an HTML template from the templates folder.
5. The browser displays the final page using CSS and images from static.

Example flow for placing an order:

1. User selects products and adds them to cart.
2. Checkout page is loaded.
3. Order details are submitted to Flask route.
4. Backend validates and stores the order data.
5. Confirmation or order status page is rendered.

## 4. Main Components

### Frontend
- Built using Flask templates and Jinja2
- HTML pages are stored in the templates folder
- Styling is handled by CSS in static/theme.css
- Images are served from static/images and templates/images

### Backend
- Flask handles routing, request processing, and page rendering
- Python is used for business logic, form handling, and database interactions
- Routes manage pages such as home, products, cart, checkout, login, register, admin dashboard, and approvals

### Database
- **Primary (Production):** Supabase-hosted PostgreSQL accessed via Supavisor connection pooling (port 6543)
- **Fallback (Development):** SQLite file at `instance/shop.db` for local development
- **Toggle:** Set `USE_SUPABASE=true` in `.env` for Postgres, or `false` for SQLite
- **ORM:** SQLAlchemy via Flask-SQLAlchemy
- **Migrations:** Flask-Migrate (Alembic) for schema versioning
- Models define entities: User, Feedback, Order, PendingProduct, Product

### Authentication
- Google OAuth 2.0 / OpenID Connect via Authlib
- Passwordless login and unified registration flow
- Role assignment: matching `ADMIN_EMAIL` receives 'admin', pre-added staff receive 'staff', all others receive 'customer'
- Legacy accounts and pre-added staff automatically linked by email upon first Google sign-in

### Environment Variables
- Database credentials and config are loaded from `.env` via `python-dotenv`
- `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` for OAuth
- `ADMIN_EMAIL` for designating admin accounts
- See `.env.example` for the full list of required variables
- Key toggle: `USE_SUPABASE` controls which database backend is active

## 5. Why Python and Flask Are Used
Python is chosen because it is:

- Easy to read and maintain
- Fast to develop with
- Well-supported for web applications
- Suitable for building small to medium-sized business applications

Flask is used because it is:

- Lightweight and simple
- Easy to integrate with SQLAlchemy and Jinja2
- Ideal for this type of project where the application is not extremely large
- Flexible for adding routes and features quickly

## 6. Why Supabase (PostgreSQL) Is Used
Supabase was adopted because:

- It provides a managed PostgreSQL database with connection pooling (Supavisor)
- It supports serverless deployments (e.g. Vercel) where SQLite cannot persist data
- PostgreSQL offers better concurrency, JSON support, and scalability than SQLite
- The Supabase dashboard provides a web UI for inspecting data
- SQLite is retained as a zero-config local development fallback via the `USE_SUPABASE` toggle

## 7. Why HTML/CSS Are Used
HTML and CSS are used for the frontend because:

- They are standard web technologies
- They integrate naturally with Flask templates
- They are easy to maintain for a straightforward e-commerce UI
- They provide fast rendering without heavy frontend complexity

## 8. Why This Architecture Fits the Project
This architecture is appropriate because the project is a business website with moderate complexity. A Flask + PostgreSQL + HTML/CSS setup is enough to deliver:

- Product browsing
- User authentication
- Cart and order management
- Admin controls
- Simple deployment on Vercel with Supabase

It keeps the project easy to understand and maintain while still being scalable for future enhancements.

## 9. Possible Future Improvements
As the application grows, the project could be upgraded with:

- A more advanced frontend framework such as React or Bootstrap-based components
- REST API support for mobile apps
- Better authentication and role management (e.g. Flask-Login, OAuth)
- Cloud storage for product images (e.g. Supabase Storage)
- Supabase Row Level Security (RLS) for finer-grained access control

