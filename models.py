from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, date
from sqlalchemy import CheckConstraint, UniqueConstraint

# Initialize SQLAlchemy instance
db = SQLAlchemy()

# User model for storing registered user details
class User(db.Model):
    # Primary key (unique identifier for each user)
    id = db.Column(db.Integer, primary_key=True)
    # User's full name (from Google profile or registration)
    name = db.Column(db.String(120), nullable=False)
    # User's email (must be unique and required)
    email = db.Column(db.String(120), unique=True, nullable=False)
    # Google OAuth unique subject ID (sub)
    google_id = db.Column(db.String(100), unique=True, nullable=True)
    # Legacy hashed password column (kept nullable for schema compatibility, no longer used)
    password_hash = db.Column(db.String(256), nullable=True)
    # Role for RBAC (customer, staff, admin)
    role = db.Column(db.String(20), default='customer', index=True)
    # Timestamp when the account was created (default: current time)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

# Feedback model for storing customer feedback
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
class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    customer_name = db.Column(db.String(120), nullable=False)
    customer_email = db.Column(db.String(120), nullable=False)
    customer_phone = db.Column(db.String(20), nullable=True)
    shipping_address = db.Column(db.Text, nullable=True)
    total_amount = db.Column(db.Float, nullable=False)
    status = db.Column(db.String(20), default='Pending') # Pending, Processing, Shipped, Delivered, Cancelled
    items = db.Column(db.JSON, nullable=False, default=list) # Array of line items: id, name, price, qty, size
    status_history = db.Column(db.JSON, nullable=False, default=list) # Array of {status, timestamp}
    delivered_at = db.Column(db.DateTime, nullable=True)
    product_stock_restored = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def __init__(self, **kwargs):
        kwargs.setdefault('product_stock_restored', False)
        super().__init__(**kwargs)
    gifts = db.relationship('OrderGift', backref='order', lazy='select',
                            cascade='all, delete-orphan', order_by='OrderGift.id.asc()')


class ReturnRequest(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    order_line_index = db.Column(db.Integer, nullable=True)
    quantity = db.Column(db.Integer, nullable=False, default=1)
    exchange_product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=True, index=True)
    exchange_note = db.Column(db.Text, nullable=True)
    original_amount = db.Column(db.Numeric(10, 2), nullable=True)
    replacement_amount = db.Column(db.Numeric(10, 2), nullable=True)
    difference_due = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    difference_paid_at = db.Column(db.DateTime, nullable=True)
    replacement_stock_taken = db.Column(db.Boolean, nullable=False, default=False)
    returned_stock_restored = db.Column(db.Boolean, nullable=False, default=False)
    reason = db.Column(db.String(40), nullable=False)
    details = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(30), nullable=False, default='Requested', index=True)
    staff_note = db.Column(db.Text, nullable=True)
    staff_note_history = db.Column(db.JSON, nullable=False, default=list)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    order = db.relationship('Order', backref='return_requests')
    user = db.relationship('User')
    exchange_product = db.relationship('Product', foreign_keys=[exchange_product_id])
    photos = db.relationship('ReturnPhoto', backref='return_request', lazy=True,
                             cascade='all, delete-orphan')

    __table_args__ = (
        CheckConstraint('difference_due >= 0', name='ck_return_request_difference_due_non_negative'),
    )

    def __init__(self, **kwargs):
        kwargs.setdefault('quantity', 1)
        kwargs.setdefault('difference_due', 0)
        kwargs.setdefault('replacement_stock_taken', False)
        kwargs.setdefault('returned_stock_restored', False)
        super().__init__(**kwargs)


class ReturnPhoto(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    return_request_id = db.Column(db.Integer, db.ForeignKey('return_request.id'),
                                  nullable=False, index=True)
    content_type = db.Column(db.String(50), nullable=False)
    data = db.Column(db.LargeBinary, nullable=False)
    byte_size = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class ProductReview(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    rating = db.Column(db.Integer, nullable=False)
    comment = db.Column(db.String(1000), nullable=True)
    is_visible = db.Column(db.Boolean, nullable=False, default=True, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    product = db.relationship('Product', backref='reviews')
    user = db.relationship('User')

    __table_args__ = (
        UniqueConstraint('user_id', 'product_id', name='uq_product_review_user_product'),
        CheckConstraint('rating >= 1 AND rating <= 5', name='ck_product_review_rating'),
    )

# PendingProduct model for staff proposed items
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


class ProductImage(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    content_type = db.Column(db.String(50), nullable=False)
    data = db.Column(db.LargeBinary, nullable=False)
    byte_size = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


# Product model for storing catalog items
class Product(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    category = db.Column(db.String(100), nullable=False)
    brand = db.Column(db.String(100), nullable=False)
    price = db.Column(db.Float, nullable=False)
    img = db.Column(db.String(200), nullable=False)
    stock = db.Column(db.Integer, nullable=True)  # NULL = untracked (always available)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    is_premium = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def __init__(self, **kwargs):
        kwargs.setdefault('is_premium', False)
        kwargs.setdefault('is_active', True)
        super().__init__(**kwargs)

    @property
    def sub_category(self):
        return self.brand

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
class Event(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    event_type = db.Column(db.String(20), nullable=False, default='festival') # festival, season
    theme = db.Column(db.String(30), nullable=False, default='generic') # diwali, dasara, monsoon, generic
    headline = db.Column(db.String(200), nullable=True)
    subtext = db.Column(db.String(500), nullable=True)
    starts_on = db.Column(db.Date, nullable=True)
    ends_on = db.Column(db.Date, nullable=True)
    festival_date = db.Column(db.Date, nullable=True)
    repeat_yearly = db.Column(db.Boolean, default=False, nullable=False)
    priority = db.Column(db.Integer, default=0, nullable=False)
    web_discount_percent = db.Column(db.Float, default=0.0, nullable=False)
    store_offer_text = db.Column(db.String(200), nullable=True)
    is_active = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    products = db.relationship('EventProduct', backref='event', lazy='dynamic', cascade='all, delete-orphan')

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


class EventProduct(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey('event.id'), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=False, index=True)

    product = db.relationship('Product', backref=db.backref('event_links', lazy='dynamic'))

    __table_args__ = (
        UniqueConstraint('event_id', 'product_id', name='uq_event_product'),
    )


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

    items = db.relationship('GiftTierItem', backref='tier', lazy='select',
                            cascade='all, delete-orphan', order_by='GiftTierItem.id.asc()')

    def __init__(self, **kwargs):
        kwargs.setdefault('is_active', False)
        kwargs.setdefault('sort_order', 0)
        super().__init__(**kwargs)

    def is_valid_at(self, when_ist):
        if not self.is_active:
            return False
        current_date = when_ist.date() if hasattr(when_ist, 'date') else when_ist
        if self.valid_from and current_date < self.valid_from:
            return False
        if self.valid_to and current_date > self.valid_to:
            return False
        return True

    def matches_amount(self, bill_value):
        if bill_value < self.min_amount:
            return False
        if self.max_amount is not None and bill_value > self.max_amount:
            return False
        return True


class GiftTierItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    tier_id = db.Column(db.Integer, db.ForeignKey('gift_tier.id', ondelete='CASCADE'), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    quantity = db.Column(db.Integer, default=1, nullable=False)
    choice_group = db.Column(db.String(80), nullable=True)
    stock = db.Column(db.Integer, nullable=True)  # NULL = untracked

    def __init__(self, **kwargs):
        kwargs.setdefault('quantity', 1)
        super().__init__(**kwargs)


class OrderGift(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id', ondelete='CASCADE'), nullable=False, index=True)
    gift_tier_item_id = db.Column(db.Integer, db.ForeignKey('gift_tier_item.id', ondelete='SET NULL'), nullable=True)
    tier_name = db.Column(db.String(120), nullable=False)
    item_name = db.Column(db.String(120), nullable=False)
    quantity = db.Column(db.Integer, default=1, nullable=False)
    stock_restored = db.Column(db.Boolean, default=False, nullable=False)

    def __init__(self, **kwargs):
        kwargs.setdefault('quantity', 1)
        kwargs.setdefault('stock_restored', False)
        super().__init__(**kwargs)
