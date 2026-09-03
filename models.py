from flask_sqlalchemy import SQLAlchemy
from datetime import datetime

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
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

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
            "img": self.img
        }