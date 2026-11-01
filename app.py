# Importing the essentials:
# Flask for web framework, render_template for HTML pages,
# request/session/redirect/url_for for handling forms and navigation, flash for user-friendly messages.
# models.py holds our database setup and User/Feedback models.
from flask import Flask, render_template, request, redirect, url_for, session, flash
from models import db, User, Feedback, Order, PendingProduct, Product
from werkzeug.utils import secure_filename
from werkzeug.middleware.proxy_fix import ProxyFix
from authlib.integrations.flask_client import OAuth
from flask_migrate import Migrate
from dotenv import load_dotenv
from functools import wraps
import os
import datetime

# Load environment variables from .env file (if it exists)
load_dotenv()

# Initialize the Flask app. The instance_relative_config=True lets us keep
# config and database files in a separate "instance" folder.
app = Flask(__name__, instance_relative_config=True)

# Apply ProxyFix middleware so Flask respects reverse proxy headers (e.g. Render)
# Ensures url_for(..., _external=True) generates https:// when behind a TLS-terminating proxy.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

# --- SECURE SECRET KEY ---
# Looks for a strong random key on Vercel, falls back to a development string locally
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev_fallback_key_only_unsecure')

# --- DATABASE CONFIGURATION ---
# Toggle between Supabase (Postgres) and local SQLite via USE_SUPABASE env var.
# Set USE_SUPABASE=true in .env or Vercel env to use Supabase.
# Set USE_SUPABASE=false (or omit) to use local SQLite.
use_supabase = os.environ.get('USE_SUPABASE', 'false').strip().lower() == 'true'

def normalize_db_url(url: str) -> str:
    """Normalize PostgreSQL connection strings for SQLAlchemy compatibility.
    
    1. Fix legacy 'postgres://' scheme to 'postgresql://'.
    2. If no specific driver dialect is provided (i.e. starts with 'postgresql://'
       and not 'postgresql+...'), default to 'postgresql+psycopg2://' so that
       SQLAlchemy (especially v2.1+) uses psycopg2-binary instead of raising
       ModuleNotFoundError: No module named 'psycopg'.
    """
    if not url:
        return url
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://") and not url.startswith("postgresql+"):
        url = "postgresql+psycopg2://" + url[len("postgresql://"):]
    return url

if use_supabase:
    # --- SUPABASE (Postgres) ---
    # Use the Supavisor connection-pooling URL (port 6543) for app traffic.
    supabase_url = os.environ.get('SUPABASE_DB_URL', '')
    if not supabase_url:
        raise RuntimeError(
            "USE_SUPABASE is true but SUPABASE_DB_URL is not set. "
            "Add it to your .env or environment variables."
        )



    app.config['SQLALCHEMY_DATABASE_URI'] = normalize_db_url(supabase_url)
    # Connection pool settings tuned for Supavisor (port 6543)
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
        'pool_pre_ping': True,    # Verify connections before use (handles Supavisor timeouts)
        'pool_size': 5,           # Max persistent connections in the pool
        'max_overflow': 10,       # Extra connections allowed under load
        'pool_recycle': 300,      # Recycle connections every 5 min (Supavisor default timeout)
    }
else:
    # --- LOCAL SQLite FALLBACK ---
    # Check if a DATABASE_URL is set (e.g. on Vercel) before falling back to file-based SQLite
    db_url = os.environ.get('DATABASE_URL')
    if db_url:


        app.config['SQLALCHEMY_DATABASE_URI'] = normalize_db_url(db_url)
    else:
        os.makedirs(app.instance_path, exist_ok=True)
        app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(app.instance_path, 'shop.db')

app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# Hook up SQLAlchemy and Flask-Migrate with our app.
db.init_app(app)
migrate = Migrate(app, db)

# --- GOOGLE OAUTH SETUP ---
oauth = OAuth(app)
oauth.register(
    name='google',
    client_id=os.environ.get('GOOGLE_CLIENT_ID'),
    client_secret=os.environ.get('GOOGLE_CLIENT_SECRET'),
    server_metadata_url='https://accounts.google.com/.well-known/openid-configuration',
    client_kwargs={
        'scope': 'openid email profile'
    }
)

def get_product_by_id(pid):
    return Product.query.get(pid)

# Decorator to restrict routes to admin only
def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if session.get('user_role') != 'admin':
            return render_template('admin_403.html'), 403
        return f(*args, **kwargs)
    return decorated_function

# Decorator to restrict routes to admin or staff
def staff_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if session.get('user_role') not in ['admin', 'staff']:
            return render_template('admin_403.html'), 403
        return f(*args, **kwargs)
    return decorated_function

# Context processor: inject cart count into all templates.
# This way, the navbar can always show how many items are in the cart.
@app.context_processor
def inject_cart_count():
    cart = session.get('cart', [])
    return {"cart_count": sum(item['qty'] for item in cart)}

# Jinja template filters for clean, professional currency formatting
@app.template_filter('currency')
def currency_filter(value):
    if value is None or value == '':
        return "₹0"
    try:
        val = float(value)
        if val.is_integer():
            return f"₹{int(val):,}"
        else:
            return f"₹{val:,.2f}".rstrip('0').rstrip('.')
    except (ValueError, TypeError):
        return f"₹{value}"

@app.template_filter('format_price')
def format_price_filter(value):
    if value is None or value == '':
        return "0"
    try:
        val = float(value)
        if val.is_integer():
            return f"{int(val):,}"
        else:
            return f"{val:,.2f}".rstrip('0').rstrip('.')
    except (ValueError, TypeError):
        return str(value)

# Synchronize session state with the database on every request
# This ensures role changes (promotions/demotions) take effect immediately
@app.before_request
def sync_user_session():
    user_id = session.get('user_id')
    if user_id:
        user = User.query.get(user_id)
        if user:
            session['user_role'] = user.role
            session['user_name'] = user.name
        else:
            session.clear()



# Routes (pages)

def get_featured_products(limit=6):
    """
    Select a balanced mix of products across all departments:
    Womenswear, Menswear, Kidswear / Children Wear, and Watches.
    Falls back to any available products if a category has insufficient items.
    """
    category_conditions = [
        db.func.lower(Product.category) == 'womenswear',
        db.func.lower(Product.category) == 'menswear',
        Product.category.in_(['Kidswear', 'Children Wear']),
        db.func.lower(Product.category) == 'watches'
    ]
    featured = []
    seen_ids = set()

    for cond in category_conditions:
        quota = 2 if len(featured) < 4 else 1
        items = Product.query.filter(cond).order_by(Product.id.asc()).limit(quota).all()
        for item in items:
            if item.id not in seen_ids and len(featured) < limit:
                featured.append(item)
                seen_ids.add(item.id)

    if len(featured) < limit:
        remaining_needed = limit - len(featured)
        fillers = Product.query.filter(~Product.id.in_(seen_ids)).order_by(Product.id.asc()).limit(remaining_needed).all()
        for f in fillers:
            featured.append(f)
            seen_ids.add(f.id)

    return featured

# Home page
@app.route('/')
def home():
    featured_products = get_featured_products(limit=6)
    return render_template("home.html", featured_products=featured_products)

# --- GOOGLE OAUTH AUTHENTICATION ROUTES ---

@app.route('/auth/google')
def auth_google():
    """Redirect user to Google OAuth consent screen."""
    redirect_uri = url_for('auth_google_callback', _external=True)
    return oauth.google.authorize_redirect(redirect_uri)

@app.route('/auth/google/callback')
def auth_google_callback():
    """Handle the callback from Google OAuth."""
    try:
        token = oauth.google.authorize_access_token()
    except Exception as e:
        flash(f"Google authentication failed: {e}", "danger")
        return redirect(url_for('login'))

    user_info = token.get('userinfo')
    if not user_info:
        try:
            user_info = oauth.google.userinfo(token=token)
        except Exception:
            pass

    if not user_info or not user_info.get('email'):
        flash("Could not retrieve email from Google profile.", "danger")
        return redirect(url_for('login'))

    email = user_info['email'].strip().lower()
    name = user_info.get('name') or user_info.get('given_name') or email.split('@')[0]
    google_id = str(user_info.get('sub'))

    # Look up user by email to handle returning users, legacy password accounts, and pre-added staff
    user = User.query.filter_by(email=email).first()

    if user:
        # Returning user or pre-existing account: link google_id if missing
        if not user.google_id and google_id:
            user.google_id = google_id
        if not user.name and name:
            user.name = name
        db.session.commit()
    else:
        # Brand-new user: register with role based on ADMIN_EMAIL
        admin_email = os.environ.get('ADMIN_EMAIL', 'nn936616@gmail.com').strip().lower()
        role = 'admin' if email == admin_email else 'customer'
        user = User(
            name=name,
            email=email,
            google_id=google_id,
            role=role
        )
        db.session.add(user)
        db.session.commit()

    # Save user session
    session['user_id'] = user.id
    session['user_name'] = user.name
    session['user_role'] = user.role
    flash(f"Welcome, {user.name}!", "success")
    return redirect(url_for('home'))

# Single login / register entry point pointing to Google OAuth
@app.route('/login')
@app.route('/register')
def login():
    if session.get('user_id'):
        return redirect(url_for('home'))
    return render_template("login.html")

# Logout: clears session and returns to home.
@app.route('/logout')
def logout():
    session.clear()
    flash("Logged out successfully.", "info")
    return redirect(url_for('home'))

# Category view: show products in a given category.
@app.route('/category/<string:category>')
def category_view(category):
    products = Product.query.filter(db.func.lower(Product.category) == category.lower()).order_by(Product.id).all()
    if not products:
        flash("Category not found.", "danger")
        return redirect(url_for('home'))
    return render_template("products.html", category=category, products=products)

@app.route('/product/<int:pid>')
def product_detail(pid):
    product = get_product_by_id(pid)
    if not product:
        flash("Product not found.", "danger")
        return redirect(url_for('home'))
    
    needs_sizing = True
    if product.brand == 'Sarees' or product.category.lower() == 'watches':
        needs_sizing = False
    
    return render_template("product_detail.html", product=product, needs_sizing=needs_sizing)

# Add product to cart by ID.
@app.route('/add_to_cart/<int:pid>', methods=['GET', 'POST'])
def add_to_cart(pid):
    # Require login
    if 'user_id' not in session:
        flash("Please log in to add items to your cart.", "warning")
        return redirect(url_for('login'))

    product = get_product_by_id(pid)
    if not product:
        flash("Product not found.", "danger")
        return redirect(url_for('home'))

    size = request.args.get('size') or request.form.get('size')
    
    needs_sizing = True
    if product.brand == 'Sarees' or product.category.lower() == 'watches':
        needs_sizing = False
        size = None
        
    if needs_sizing and not size:
        flash("Please select a size.", "warning")
        return redirect(url_for('product_detail', pid=pid))

    cart = session.get('cart', [])
    # If product already in cart with same size, increase qty.
    for item in cart:
        if item['id'] == pid and item.get('size') == size:
            item['qty'] += 1
            break
    else:
        # Otherwise, add new entry.
        cart.append({
            "id": product.id,
            "name": product.name,
            "price": product.price,
            "qty": 1,
            "size": size
        })
    session['cart'] = cart
    flash(f"Added {product.name} to cart.", "success")
    return redirect(url_for('view_cart'))

# Cart page: shows items, subtotal, discount, and final total.
@app.route('/cart')
def view_cart():
    # Require login before showing cart
    if 'user_id' not in session:
        flash("Please log in to view your cart.", "warning")
        return redirect(url_for('login'))

    cart = session.get('cart', [])
    subtotal = sum(item['price'] * item['qty'] for item in cart)
    total_items = sum(item['qty'] for item in cart)

    # Simple discount rule: buy 2+ items → 10% off.
    discount = 0
    if total_items >= 2:
        discount = round(subtotal * 0.10, 2)
        flash("Discount applied: 10% off!", "success")

    final_total = round(subtotal - discount, 2)

    return render_template(
        "cart.html",
        cart=cart,
        subtotal=subtotal,
        discount=discount,
        final_total=final_total
    )
# Remove an item from cart.
@app.route('/remove_item/<int:pid>')
def remove_item(pid):
    cart = session.get('cart', [])
    cart = [item for item in cart if item['id'] != pid]
    session['cart'] = cart
    flash("Item removed.", "info")
    return redirect(url_for('view_cart'))

# Update quantity of a cart item.
@app.route('/update_qty/<int:pid>', methods=['POST'])
def update_qty(pid):
    qty = int(request.form.get('qty', 1))
    cart = session.get('cart', [])
    for item in cart:
        if item['id'] == pid:
            item['qty'] = max(1, qty)  # Prevent zero or negative qty.
            break
    session['cart'] = cart
    flash("Quantity updated.", "success")
    return redirect(url_for('view_cart'))

# Checkout: process order
@app.route('/checkout', methods=['GET', 'POST'])
def checkout():
    if 'user_id' not in session:
        flash("Please log in to checkout.", "warning")
        return redirect(url_for('login'))
        
    cart = session.get('cart', [])
    if not cart:
        flash("Your cart is empty.", "warning")
        return redirect(url_for('home'))

    subtotal = sum(item['price'] * item['qty'] for item in cart)
    total_items = sum(item['qty'] for item in cart)
    discount = round(subtotal * 0.10, 2) if total_items >= 2 else 0
    final_total = round(subtotal - discount, 2)

    if request.method == 'POST':
        phone = request.form.get('phone', '').strip()
        address = request.form.get('address', '').strip()
        
        if not phone or not address:
            flash("Shipping details are required.", "warning")
            return render_template("checkout.html", final_total=final_total)
            
        user = User.query.get(session['user_id'])
        
        order = Order(
            user_id=user.id,
            customer_name=user.name,
            customer_email=user.email,
            customer_phone=phone,
            shipping_address=address,
            total_amount=final_total,
            status='Pending',
            items=cart,
            status_history=[{'status': 'Pending', 'timestamp': datetime.datetime.utcnow().isoformat()}]
        )
        db.session.add(order)
        db.session.commit()
        
        session['cart'] = []
        session['order_success_id'] = order.id
        return redirect(url_for('order_success'))
        
    return render_template("checkout.html", final_total=final_total)

# Order success confirmation page (shows once per order)
@app.route('/order-success')
def order_success():
    if 'user_id' not in session:
        flash("Please log in to view your order confirmation.", "warning")
        return redirect(url_for('login'))
        
    order_id = session.pop('order_success_id', None)
    if not order_id:
        # If user refreshes or visits directly, redirect to normal past orders
        return redirect(url_for('my_orders'))
        
    order = Order.query.filter_by(id=order_id, user_id=session['user_id']).first()
    if not order:
        return redirect(url_for('my_orders'))
        
    return render_template("order_success.html", order=order)

# Offline store info page.
@app.route('/offline-store')
def offline_store():
    return render_template("offline_store.html")

@app.route('/feedback', methods=['GET', 'POST'])
def feedback():
    # Check if user is logged in
    if 'user_id' not in session:
        flash("Please log in to submit feedback.", "warning")
        return redirect(url_for('login'))

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip()
        message = request.form.get('message', '').strip()

        # Validate fields
        if not name or not email or not message:
            flash("All fields are required.", "warning")
            return render_template("feedback.html")

        # Save feedback
        fb = Feedback(name=name, email=email, message=message)
        db.session.add(fb)
        db.session.commit()

        flash("Thank you for your feedback!", "success")
        return redirect(url_for('home'))

    # GET request → show feedback form
    return render_template("feedback.html")

# Menswear landing page: shows list of brands.
@app.route('/menswear')
def menswear():
    brands = [b[0] for b in db.session.query(Product.brand).filter(db.func.lower(Product.category) == 'menswear').group_by(Product.brand).order_by(db.func.min(Product.id)).all()]
    return render_template("menswear.html", brands=brands)

@app.route('/menswear/<string:brand>')
def menswear_brand(brand):
    # Show products for a specific menswear brand
    items = Product.query.filter(db.func.lower(Product.category) == 'menswear', Product.brand == brand).order_by(Product.id).all()
    if items:
        return render_template("brand.html", brand=brand, products=items)
    else:
        flash("Brand not found", "warning")
        return redirect(url_for('menswear'))

@app.route('/womenswear')
def womenswear():
    brands = [b[0] for b in db.session.query(Product.brand).filter(db.func.lower(Product.category) == 'womenswear').group_by(Product.brand).order_by(db.func.min(Product.id)).all()]
    return render_template("womenswear.html", brands=brands)

@app.route('/womenswear/<string:brand>')
def womenswear_brand(brand):
    # Show products for a specific womenswear brand
    items = Product.query.filter(db.func.lower(Product.category) == 'womenswear', Product.brand == brand).order_by(Product.id).all()
    if items:
        return render_template("womenswear_brand.html", brand=brand, items=items)
    else:
        flash("Brand not found", "warning")
        return redirect(url_for('womenswear'))

@app.route('/kidswear')
def kidswear():
    brands = [b[0] for b in db.session.query(Product.brand).filter(Product.category.in_(['Kidswear', 'Children Wear'])).group_by(Product.brand).order_by(db.func.min(Product.id)).all()]
    return render_template("kidswear.html", brands=brands)

@app.route('/kidswear/<string:brand>')
def kidswear_brand(brand):
    # Show products for a specific kidswear brand
    items = Product.query.filter(Product.category.in_(['Kidswear', 'Children Wear']), Product.brand == brand).order_by(Product.id).all()
    if items:
        return render_template("kidswear_brand.html", brand=brand, items=items)
    else:
        flash("Brand not found", "warning")
        return redirect(url_for('kidswear'))

@app.route('/watches')
def watches():
    brands = [b[0] for b in db.session.query(Product.brand).filter(db.func.lower(Product.category) == 'watches').group_by(Product.brand).order_by(db.func.min(Product.id)).all()]
    return render_template("watches.html", brands=brands)

@app.route('/watches/<string:brand>')
def watches_brand(brand):
    # Show products for a specific watches brand
    items = Product.query.filter(db.func.lower(Product.category) == 'watches', Product.brand == brand).order_by(Product.id).all()
    if items:
        return render_template("watches_brand.html", brand=brand, products=items)
    else:
        flash("Brand not found", "warning")
        return redirect(url_for('watches'))

@app.context_processor
def inject_user():
    return dict(
        user_name=session.get("user_name", "Guest"),
        user_role=session.get("user_role", "customer")
    )

@app.route('/my-orders')
def my_orders():
    if 'user_id' not in session:
        flash("Please log in to view orders.", "warning")
        return redirect(url_for('login'))
    orders = Order.query.filter_by(user_id=session['user_id']).order_by(Order.id.desc()).all()
    return render_template("my_orders.html", orders=orders)

@app.route('/orders/<int:order_id>/cancel', methods=['POST'])
def cancel_order(order_id):
    if 'user_id' not in session:
        return render_template('admin_403.html'), 403
    order = Order.query.get_or_404(order_id)
    if order.user_id != session['user_id']:
        return render_template('admin_403.html'), 403
    if order.status in ['Pending', 'Processing']:
        order.status = 'Cancelled'
        history = list(order.status_history)
        history.append({'status': 'Cancelled', 'timestamp': datetime.datetime.utcnow().isoformat()})
        order.status_history = history
        db.session.commit()
        flash("Order cancelled successfully.", "success")
    else:
        flash("Order cannot be cancelled at this stage.", "danger")
    return redirect(url_for('my_orders'))

# --- ADMIN DASHBOARD & ORDER MANAGEMENT ---

@app.route('/admin/dashboard')
@admin_required
def admin_dashboard():
    orders = Order.query.order_by(Order.id.desc()).all()
    user_count = User.query.count()
    staff_count = User.query.filter_by(role='staff').count()
    pending_approvals_count = PendingProduct.query.filter_by(status='pending').count()
    return render_template(
        "admin_dashboard.html",
        orders=orders,
        user_count=user_count,
        staff_count=staff_count,
        pending_approvals_count=pending_approvals_count
    )

@app.route('/admin/order/<int:order_id>/status', methods=['POST'])
@admin_required
def update_order_status(order_id):
    order = Order.query.get_or_404(order_id)
    new_status = request.form.get('status')
    valid_statuses = ['Pending', 'Processing', 'Shipped', 'Delivered', 'Cancelled']
    if new_status in valid_statuses:
        order.status = new_status
        history = list(order.status_history or [])
        history.append({
            'status': new_status,
            'timestamp': datetime.datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S UTC'),
            'updated_by': 'Admin'
        })
        order.status_history = history
        db.session.commit()
        flash(f"Order #{order.id} status updated to {new_status}.", "success")
    else:
        flash("Invalid status update.", "danger")
    return redirect(url_for('admin_dashboard'))

# --- ADMIN USER MANAGEMENT ---

@app.route('/admin/users')
@admin_required
def admin_users():
    users = User.query.order_by(User.id.asc()).all()
    return render_template('admin_users.html', users=users)

@app.route('/admin/users/<int:user_id>/make-staff', methods=['POST'])
@admin_required
def admin_make_staff(user_id):
    user = User.query.get_or_404(user_id)
    if user.role == 'admin':
        flash("Admin user roles cannot be modified.", "danger")
        return redirect(url_for('admin_users'))
    
    user.role = 'staff'
    db.session.commit()
    flash(f"User '{user.name}' ({user.email}) has been promoted to Staff.", "success")
    return redirect(url_for('admin_users'))

@app.route('/admin/users/<int:user_id>/remove-staff', methods=['POST'])
@admin_required
def admin_remove_staff(user_id):
    user = User.query.get_or_404(user_id)
    if user.role == 'admin':
        flash("Admin user roles cannot be modified.", "danger")
        return redirect(url_for('admin_users'))
    
    user.role = 'customer'
    db.session.commit()
    flash(f"Staff privileges removed for '{user.name}' ({user.email}).", "info")
    return redirect(url_for('admin_users'))

@app.route('/admin/staff')
@admin_required
def admin_staff():
    # Legacy route redirect to unified User Management
    return redirect(url_for('admin_users'))

# --- STAFF DASHBOARD & DIRECT PRODUCT MANAGEMENT ---

@app.route('/staff/dashboard')
@staff_required
def staff_dashboard():
    orders_count = Order.query.count()
    pending_orders_count = Order.query.filter_by(status='Pending').count()
    products_count = Product.query.count()
    pending_proposals_count = PendingProduct.query.filter_by(status='pending').count()
    recent_orders = Order.query.order_by(Order.id.desc()).limit(10).all()
    return render_template(
        'staff_dashboard.html',
        orders_count=orders_count,
        pending_orders_count=pending_orders_count,
        products_count=products_count,
        pending_proposals_count=pending_proposals_count,
        recent_orders=recent_orders
    )

@app.route('/staff/add-product', methods=['GET', 'POST'])
@staff_required
def staff_add_product():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        category = request.form.get('category', '').strip()
        brand = request.form.get('brand', '').strip()
        price_str = request.form.get('price', '').strip()
        image = request.files.get('image')

        if not name or not category or not brand or not price_str:
            flash("All product fields are required.", "warning")
            return redirect(url_for('staff_add_product'))

        try:
            price = float(price_str)
            if price <= 0:
                raise ValueError()
        except ValueError:
            flash("Please provide a valid positive price.", "warning")
            return redirect(url_for('staff_add_product'))

        if not image or not image.filename:
            flash("A product image is required.", "warning")
            return redirect(url_for('staff_add_product'))

        raw_filename = secure_filename(image.filename)
        timestamp = datetime.datetime.utcnow().strftime('%Y%m%d%H%M%S')
        filename = f"{timestamp}_{raw_filename}"
        image_dest = os.path.join(app.static_folder, 'images', filename)
        image.save(image_dest)

        # Directly insert into Product catalog (immediately live)
        new_product = Product(
            name=name,
            category=category,
            brand=brand,
            price=price,
            img=filename
        )
        db.session.add(new_product)
        db.session.commit()

        flash(f"Product '{new_product.name}' was added directly to the catalog and is now live!", "success")
        return redirect(url_for('staff_add_product'))

    # Distinct brands for autocomplete/suggestions
    existing_brands = [b[0] for b in db.session.query(Product.brand).distinct().order_by(Product.brand).all()]
    return render_template('staff_add_product.html', existing_brands=existing_brands)

# --- STAFF ORDER MANAGEMENT ---

@app.route('/staff/orders')
@staff_required
def staff_orders():
    orders = Order.query.order_by(Order.id.desc()).all()
    return render_template('staff_orders.html', orders=orders)

@app.route('/staff/order/<int:order_id>/status', methods=['POST'])
@staff_required
def staff_update_order_status(order_id):
    order = Order.query.get_or_404(order_id)
    new_status = request.form.get('status')
    valid_statuses = ['Pending', 'Processing', 'Shipped', 'Delivered', 'Cancelled']
    if new_status in valid_statuses:
        order.status = new_status
        history = list(order.status_history or [])
        updater = session.get('user_name', 'Staff')
        history.append({
            'status': new_status,
            'timestamp': datetime.datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S UTC'),
            'updated_by': updater
        })
        order.status_history = history
        db.session.commit()
        flash(f"Order #{order.id} status updated to {new_status}.", "success")
    else:
        flash("Invalid order status selected.", "danger")
    return redirect(request.referrer or url_for('staff_orders'))

# --- PROPOSAL WORKFLOW (PRESERVED) ---

@app.route('/staff/propose-product', methods=['GET', 'POST'])
@staff_required
def propose_product():
    if request.method == 'POST':
        name = request.form.get('name')
        category = request.form.get('category')
        brand = request.form.get('brand')
        price = request.form.get('price')
        image = request.files.get('image')
        
        if image and image.filename:
            raw_filename = secure_filename(image.filename)
            timestamp = datetime.datetime.utcnow().strftime('%Y%m%d%H%M%S')
            filename = f"prop_{timestamp}_{raw_filename}"
            image.save(os.path.join(app.static_folder, 'images', filename))
            
            proposal = PendingProduct(
                name=name, category=category, brand=brand, 
                price=float(price), image_filename=filename, 
                proposed_by_id=session['user_id']
            )
            db.session.add(proposal)
            db.session.commit()
            flash("Product proposed successfully! Waiting for Admin approval.", "success")
            return redirect(url_for('propose_product'))
    return render_template('propose_product.html')

@app.route('/admin/approvals')
@admin_required
def admin_approvals():
    pending = PendingProduct.query.filter_by(status='pending').all()
    return render_template('admin_approvals.html', pending=pending)

@app.route('/admin/approvals/<int:pid>/<action>', methods=['POST'])
@admin_required
def update_approval(pid, action):
    proposal = PendingProduct.query.get_or_404(pid)
    if action == 'approve':
        proposal.status = 'approved'
        # Persist the newly approved product into the Product database table
        new_product = Product(
            name=proposal.name,
            category=proposal.category,
            brand=proposal.brand,
            price=proposal.price,
            img=proposal.image_filename
        )
        db.session.add(new_product)
        db.session.commit()
        flash(f"Product '{proposal.name}' approved and added to catalog!", "success")
    elif action == 'reject':
        proposal.status = 'rejected'
        db.session.commit()
        flash("Product rejected.", "warning")
    return redirect(url_for('admin_approvals'))

# Startup Logic
with app.app_context():
    try:
        db.create_all()
    except Exception as e:
        app.logger.warning(
            f"Warning: db.create_all() encountered an error during startup: {e}. "
            "If the database is booting or network is resolving, tables will be accessed on first request."
        )

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    host = os.environ.get("HOST", "0.0.0.0")
    debug_mode = os.environ.get("FLASK_DEBUG", "false").lower() in ("true", "1")
    app.run(host=host, port=port, debug=debug_mode)