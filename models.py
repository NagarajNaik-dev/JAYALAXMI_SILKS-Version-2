from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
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
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class ReturnRequest(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    reason = db.Column(db.String(40), nullable=False)
    details = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(20), nullable=False, default='Requested', index=True)
    staff_note = db.Column(db.Text, nullable=True)
    staff_note_history = db.Column(db.JSON, nullable=False, default=list)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    order = db.relationship('Order', backref='return_requests')
    user = db.relationship('User')
    photos = db.relationship('ReturnPhoto', backref='return_request', lazy=True,
                             cascade='all, delete-orphan')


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

# Product model for storing catalog items
class Product(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    category = db.Column(db.String(100), nullable=False)
    brand = db.Column(db.String(100), nullable=False)
    price = db.Column(db.Float, nullable=False)
    img = db.Column(db.String(200), nullable=False)
    is_premium = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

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
            "is_premium": self.is_premium
        }
