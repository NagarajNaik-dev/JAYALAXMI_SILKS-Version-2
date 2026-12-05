# These classes describe the database tables used by the Flask application.
# app.py and the seed scripts use them to load and save project data.
# If you only remember one thing: this file defines data shape, not web routes.
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, date
from sqlalchemy import CheckConstraint, UniqueConstraint

# Initialize SQLAlchemy instance
db = SQLAlchemy()

# User model for storing registered user details
# An account created when a person signs in through Google.
# app.py reads the role from this row to decide which protected routes may run.
class User(db.Model):
    # Primary key (unique identifier for each user)
    id = db.Column(db.Integer, primary_key=True)
    # User's full name (from Google profile or registration)
    name = db.Column(db.String(120), nullable=False)
    # User's email (must be unique and required)
    email = db.Column(db.String(120), unique=True, nullable=False)
    # Google OAuth unique subject ID (sub)
    # Google's stable subject value links future sign-ins to this account.
    google_id = db.Column(db.String(100), unique=True, nullable=True)
    # Legacy hashed password column (kept nullable for schema compatibility, no longer used)
    # Legacy compatibility field; the current sign-in flow does not use it.
    password_hash = db.Column(db.String(256), nullable=True)
    # Role for RBAC (customer, staff, admin)
    # The role is checked by app.py's customer, staff, and admin guards.
    role = db.Column(db.String(20), default='customer', index=True)
    # Timestamp when the account was created (default: current time)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

# Feedback model for storing customer feedback
# A message submitted through the customer feedback page.
# Staff routes use its status to separate unread messages from reviewed ones.
class Feedback(db.Model):
    # Primary key (unique identifier for each feedback entry)
    id = db.Column(db.Integer, primary_key=True)
    # Name of the person giving feedback (required)
    name = db.Column(db.String(120), nullable=False)
    # Email of the person giving feedback (required)
    email = db.Column(db.String(120), nullable=False)
    # Feedback message (required, stored as text)
    message = db.Column(db.Text, nullable=False)
    # Review status: Unread or Reviewed
    status = db.Column(db.String(20), nullable=False, default='Unread', index=True)
    # Timestamp when the feedback was submitted (default: current time)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

# Order model for storing customer orders
# A checkout record with customer details, saved totals, and status history.
# Its product lines are snapshots in JSON, while gifts use separate rows.
class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    # This can be empty for guest or older orders without a linked account.
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    customer_name = db.Column(db.String(120), nullable=False)
    customer_email = db.Column(db.String(120), nullable=False)
    customer_phone = db.Column(db.String(20), nullable=True)
    shipping_address = db.Column(db.Text, nullable=True)
    # The total calculated by the server when checkout creates the order.
    total_amount = db.Column(db.Float, nullable=False)
    status = db.Column(db.String(20), default='Pending') # Pending, Processing, Shipped, Delivered, Cancelled
    # Each line keeps purchase-time product details and price, not live catalog values.
    items = db.Column(db.JSON, nullable=False, default=list) # Array of line items: id, name, price, qty, size
    # A compact history of order status changes and their timestamps.
    status_history = db.Column(db.JSON, nullable=False, default=list) # Array of {status, timestamp}
    delivered_at = db.Column(db.DateTime, nullable=True)
    # Prevents cancellation logic from restoring the same product stock twice.
    product_stock_restored = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Supply the stock guard default before SQLAlchemy initializes the row.
    def __init__(self, **kwargs):
        kwargs.setdefault('product_stock_restored', False)
        super().__init__(**kwargs)
    # Links this order to its separately stored complimentary gift rows.
    gifts = db.relationship('OrderGift', backref='order', lazy='select',
                            cascade='all, delete-orphan', order_by='OrderGift.id.asc()')


# A customer's request to exchange a line from a delivered order.
# Staff update its status, payment marker, notes, stock flags, and photos.
class ReturnRequest(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    # Points to the purchased line in Order.items, which is a JSON array.
    order_line_index = db.Column(db.Integer, nullable=True)
    quantity = db.Column(db.Integer, nullable=False, default=1)
    exchange_product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=True, index=True)
    exchange_note = db.Column(db.Text, nullable=True)
    # These amounts preserve the quote used for this exchange request.
    original_amount = db.Column(db.Numeric(10, 2), nullable=True)
    replacement_amount = db.Column(db.Numeric(10, 2), nullable=True)
    difference_due = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    difference_paid_at = db.Column(db.DateTime, nullable=True)
    # Guards prevent duplicate stock changes during repeated staff actions.
    replacement_stock_taken = db.Column(db.Boolean, nullable=False, default=False)
    returned_stock_restored = db.Column(db.Boolean, nullable=False, default=False)
    reason = db.Column(db.String(40), nullable=False)
    details = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(30), nullable=False, default='Requested', index=True)
    staff_note = db.Column(db.Text, nullable=True)
    # A JSON history of staff notes; the current note is stored separately.
    staff_note_history = db.Column(db.JSON, nullable=False, default=list)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    # These relationships connect the request to its order, owner, replacement,
    # and uploaded evidence.
    order = db.relationship('Order', backref='return_requests')
    user = db.relationship('User')
    exchange_product = db.relationship('Product', foreign_keys=[exchange_product_id])
    photos = db.relationship('ReturnPhoto', backref='return_request', lazy=True,
                             cascade='all, delete-orphan')

    __table_args__ = (
        CheckConstraint('difference_due >= 0', name='ck_return_request_difference_due_non_negative'),
    )

    # Set safe stock and amount defaults before SQLAlchemy initializes the row.
    def __init__(self, **kwargs):
        kwargs.setdefault('quantity', 1)
        kwargs.setdefault('difference_due', 0)
        kwargs.setdefault('replacement_stock_taken', False)
        kwargs.setdefault('returned_stock_restored', False)
        super().__init__(**kwargs)


# Private image evidence attached to an exchange request.
# app.py checks ownership or staff access before serving the stored bytes.
class ReturnPhoto(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    return_request_id = db.Column(db.Integer, db.ForeignKey('return_request.id'),
                                  nullable=False, index=True)
    content_type = db.Column(db.String(50), nullable=False)
    # The validated image bytes are stored in the database, not a public folder.
    data = db.Column(db.LargeBinary, nullable=False)
    byte_size = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


# A customer's rating and optional comment for one catalog product.
# Database constraints allow one review per user/product and ratings from 1 to 5.
class ProductReview(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    rating = db.Column(db.Integer, nullable=False)
    comment = db.Column(db.String(1000), nullable=True)
    is_visible = db.Column(db.Boolean, nullable=False, default=True, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    # Links the review to the item being rated and the account that wrote it.
    product = db.relationship('Product', backref='reviews')
    user = db.relationship('User')

    __table_args__ = (
        UniqueConstraint('user_id', 'product_id', name='uq_product_review_user_product'),
        CheckConstraint('rating >= 1 AND rating <= 5', name='ck_product_review_rating'),
    )

# PendingProduct model for staff proposed items
# A product proposal waiting for an admin decision.
# Staff create it; admin approval routes can later add it to the live catalog.
class PendingProduct(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    category = db.Column(db.String(100), nullable=False)
    brand = db.Column(db.String(100), nullable=False)
    price = db.Column(db.Float, nullable=False)
    image_filename = db.Column(db.String(200), nullable=False)
    proposed_by_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    status = db.Column(db.String(20), default='pending') # pending, approved, rejected
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


# A normalized product image stored as bytes in the database.
# Product.img holds the media reference; this table has no product foreign key.
class ProductImage(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    content_type = db.Column(db.String(50), nullable=False)
    # The processed image bytes served by the media route in app.py.
    data = db.Column(db.LargeBinary, nullable=False)
    byte_size = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


# Product model for storing catalog items
# A product shown in the storefront or managed by staff.
# EventProduct links eligible items to events; Product.img stores its image reference.
class Product(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    category = db.Column(db.String(100), nullable=False)
    brand = db.Column(db.String(100), nullable=False)
    price = db.Column(db.Float, nullable=False)
    # A static image path or the app's database-media URL for an uploaded image.
    img = db.Column(db.String(200), nullable=False)
    # NULL means inventory is not tracked; zero means tracked but unavailable.
    stock = db.Column(db.Integer, nullable=True)  # NULL = untracked (always available)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    is_premium = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Preserve defaults for catalog visibility and premium pricing.
    def __init__(self, **kwargs):
        kwargs.setdefault('is_premium', False)
        kwargs.setdefault('is_active', True)
        super().__init__(**kwargs)

    # Keep the older sub_category name available as an alias for brand.
    @property
    def sub_category(self):
        return self.brand

    # Return the catalog fields needed by code that serializes a product.
    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "brand": self.brand,
            "sub_category": self.brand,
            "price": self.price,
            "img": self.img,
            "stock": self.stock,
            "is_active": self.is_active,
            "is_premium": self.is_premium
        }

# Event and EventProduct models for festive seasons and promotional discounts
# An event banner and its date/discount rules.
# EventProduct rows connect the event to the products eligible for its offer.
class Event(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    event_type = db.Column(db.String(20), nullable=False, default='festival') # festival, season
    theme = db.Column(db.String(30), nullable=False, default='generic') # diwali, dasara, monsoon, generic
    headline = db.Column(db.String(200), nullable=True)
    subtext = db.Column(db.String(500), nullable=True)
    # These dates can be left unset for an inactive draft event.
    starts_on = db.Column(db.Date, nullable=True)
    ends_on = db.Column(db.Date, nullable=True)
    festival_date = db.Column(db.Date, nullable=True)
    # Reuse the month/day window each year instead of the original calendar year.
    repeat_yearly = db.Column(db.Boolean, default=False, nullable=False)
    priority = db.Column(db.Integer, default=0, nullable=False)
    # Web pricing uses this percentage; store_offer_text is display copy only.
    web_discount_percent = db.Column(db.Float, default=0.0, nullable=False)
    store_offer_text = db.Column(db.String(200), nullable=True)
    is_active = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    products = db.relationship('EventProduct', backref='event', lazy='dynamic', cascade='all, delete-orphan')

    # Check whether this event is active for the supplied IST date or datetime.
    def is_active_at(self, when_ist):
        if not self.is_active or not self.starts_on or not self.ends_on:
            return False
        if hasattr(when_ist, 'date'):
            current_date = when_ist.date()
        else:
            current_date = when_ist

        if not self.repeat_yearly:
            return self.starts_on <= current_date <= self.ends_on

        # Repeat yearly: match month and day every year, including ranges crossing new year
        s_m, s_d = self.starts_on.month, self.starts_on.day
        e_m, e_d = self.ends_on.month, self.ends_on.day
        c_m, c_d = current_date.month, current_date.day

        if (s_m, s_d) <= (e_m, e_d):
            return (s_m, s_d) <= (c_m, c_d) <= (e_m, e_d)
        else:
            return (c_m, c_d) >= (s_m, s_d) or (c_m, c_d) <= (e_m, e_d)

    # Return the end date for this year's recurrence, or None without an end date.
    def effective_end_date(self, when_ist=None):
        """Return the active end date for this event cycle in IST."""
        if not self.ends_on:
            return None
        if not self.repeat_yearly:
            return self.ends_on
        if when_ist is None:
            current_date = datetime.utcnow().date()
        else:
            current_date = when_ist.date() if hasattr(when_ist, 'date') else when_ist
        e_year = current_date.year
        if self.starts_on and (self.starts_on.month, self.starts_on.day) > (self.ends_on.month, self.ends_on.day):
            if (current_date.month, current_date.day) >= (self.starts_on.month, self.starts_on.day):
                e_year = current_date.year + 1
        try:
            return date(e_year, self.ends_on.month, self.ends_on.day)
        except ValueError:
            return date(e_year, self.ends_on.month, 28)


# A join row connecting one event to one eligible product.
# Its unique constraint prevents duplicate links for the same pair.
class EventProduct(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey('event.id'), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=False, index=True)

    # Provides access from the link row to its product.
    product = db.relationship('Product', backref=db.backref('event_links', lazy='dynamic'))

    __table_args__ = (
        UniqueConstraint('event_id', 'product_id', name='uq_event_product'),
    )


# A staff request for an admin to remove a product or category.
# Admin routes change its status after reviewing the target and reason.
class DeletionRequest(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    request_type = db.Column(db.String(30), nullable=False)  # DELETE_CATEGORY or DELETE_PRODUCT
    target_id = db.Column(db.Integer, nullable=True)
    target_name = db.Column(db.String(200), nullable=False)
    parent_section = db.Column(db.String(100), nullable=True)
    requested_by_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    reason = db.Column(db.String(500), nullable=True)
    status = db.Column(db.String(20), nullable=False, default='Pending', index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    requested_by = db.relationship('User')


# A bill-value range that can unlock a set of complimentary gifts.
# Admins control its active dates, items, and display order.
class GiftTier(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    min_amount = db.Column(db.Integer, nullable=False)
    max_amount = db.Column(db.Integer, nullable=True)  # NULL for top tier
    is_active = db.Column(db.Boolean, default=False, nullable=False)
    valid_from = db.Column(db.Date, nullable=True)
    valid_to = db.Column(db.Date, nullable=True)
    sort_order = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Links the tier to its gift choices; deleting a tier removes these items.
    items = db.relationship('GiftTierItem', backref='tier', lazy='select',
                            cascade='all, delete-orphan', order_by='GiftTierItem.id.asc()')

    # Keep new tiers inactive until an admin reviews and enables them.
    def __init__(self, **kwargs):
        kwargs.setdefault('is_active', False)
        kwargs.setdefault('sort_order', 0)
        super().__init__(**kwargs)

    # Check whether the tier is active on the supplied IST date.
    def is_valid_at(self, when_ist):
        if not self.is_active:
            return False
        current_date = when_ist.date() if hasattr(when_ist, 'date') else when_ist
        if self.valid_from and current_date < self.valid_from:
            return False
        if self.valid_to and current_date > self.valid_to:
            return False
        return True

    # Check whether a discounted bill falls inside this tier's amount range.
    def matches_amount(self, bill_value):
        if bill_value < self.min_amount:
            return False
        if self.max_amount is not None and bill_value > self.max_amount:
            return False
        return True


# One gift option inside a gift tier.
# NULL stock means the app does not track the available quantity.
class GiftTierItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    tier_id = db.Column(db.Integer, db.ForeignKey('gift_tier.id', ondelete='CASCADE'), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    quantity = db.Column(db.Integer, default=1, nullable=False)
    # Items with the same group can be presented as customer choices.
    choice_group = db.Column(db.String(80), nullable=True)
    stock = db.Column(db.Integer, nullable=True)  # NULL = untracked

    # Default each newly created gift option to one item.
    def __init__(self, **kwargs):
        kwargs.setdefault('quantity', 1)
        super().__init__(**kwargs)


# A gift awarded to an order, saved separately from its product-line JSON.
# Saved names remain readable if the source tier or gift option later changes.
class OrderGift(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id', ondelete='CASCADE'), nullable=False, index=True)
    # Optional source link; the saved names remain if that gift option is deleted.
    gift_tier_item_id = db.Column(db.Integer, db.ForeignKey('gift_tier_item.id', ondelete='SET NULL'), nullable=True)
    tier_name = db.Column(db.String(120), nullable=False)
    item_name = db.Column(db.String(120), nullable=False)
    quantity = db.Column(db.Integer, default=1, nullable=False)
    stock_restored = db.Column(db.Boolean, default=False, nullable=False)

    # Default gift quantity and its stock-restoration guard.
    def __init__(self, **kwargs):
        kwargs.setdefault('quantity', 1)
        kwargs.setdefault('stock_restored', False)
        super().__init__(**kwargs)
