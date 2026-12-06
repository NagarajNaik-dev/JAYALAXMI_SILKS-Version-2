# Flask entry point: config, helpers, pricing, events, gifts, sign-in, and routes.
# Templates use route context; seed commands import this app and its helpers.
# If you only remember one thing: server-side helpers drive pricing and access.
# Importing the essentials:
# Flask for web framework, render_template for HTML pages,
# request/session/redirect/url_for for handling forms and navigation, flash for user-friendly messages.
# models.py holds our database setup and User/Feedback models.
from flask import Flask, render_template, request, redirect, url_for, session, flash, abort, send_file, jsonify, g, has_request_context, has_app_context, make_response
from flask_wtf.csrf import CSRFProtect, CSRFError
from itsdangerous import BadSignature, URLSafeTimedSerializer
from models import db, User, Feedback, Order, PendingProduct, Product, ProductImage, ProductReview, ReturnRequest, ReturnPhoto, Event, EventProduct, DeletionRequest, GiftTier, GiftTierItem, OrderGift
from werkzeug.utils import secure_filename
from werkzeug.middleware.proxy_fix import ProxyFix
from authlib.integrations.flask_client import OAuth
from flask_migrate import Migrate
from dotenv import load_dotenv
from functools import wraps
import os
import datetime
import io
import uuid
import time
import threading
import math
from urllib.parse import urlsplit
from dataclasses import dataclass
from sqlalchemy import case, or_, null, event as sa_event
from sqlalchemy.orm import joinedload
from PIL import Image, ImageOps, UnidentifiedImageError
from decimal import Decimal, ROUND_HALF_UP
from collections import namedtuple, defaultdict

# India Standard Time (UTC+05:30) fixed offset (India does not observe DST)
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))

# Return the current timezone-aware India Standard Time value.
# Takes no arguments and returns a datetime; time helpers and routes call it.
def now_ist() -> datetime.datetime:
    """Return current time in India Standard Time (UTC+05:30)."""
    return datetime.datetime.now(IST)

# Convert a UTC-naive or timezone-aware datetime to India Standard Time.
# Input may be a datetime or None; returns the converted datetime or None.
# Used by date-sensitive event, gift, and exchange checks.
def to_ist(dt):
    """Normalize a naive (assumed UTC) or aware datetime to IST."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(IST)

# Round a price to whole rupees using half-up rounding.
# Input is a numeric value; returns an integer, or zero when the value is None.
# Pricing helpers call it for displayed and saved amounts.
def round_half_up(value: float) -> int:
    """Round a numerical price to the nearest whole rupee (round half up)."""
    if value is None:
        return 0
    return int(Decimal(str(value)).quantize(Decimal('1'), rounding=ROUND_HALF_UP))

# Apply a percentage discount with Decimal arithmetic, then round half up.
# Inputs are the original price and percent; returns the whole-rupee price.
# The shared pricing engine uses this to avoid binary-float rounding surprises.
def apply_discount_and_round(price_value, discount_percent) -> int:
    """Apply percentage discount using exact Decimal arithmetic and round half up to whole rupees."""
    d_price = Decimal(str(price_value))
    d_pct = Decimal(str(discount_percent))
    discounted = d_price * (Decimal('100') - d_pct) / Decimal('100')
    return int(discounted.quantize(Decimal('1'), rounding=ROUND_HALF_UP))

# Store the final price, original price, discount percent, and event together.
# Pricing helpers return this immutable tuple-like result for templates and routes.
class EffectivePrice(namedtuple('EffectivePrice', ['final_price', 'original_price', 'discount_percent', 'event'])):
    # Report whether the calculated price has a positive discount.
    # Takes no arguments and returns a boolean; callers use it for display decisions.
    @property
    def has_discount(self):
        return self.discount_percent > 0

    # Return the rounded difference between the original and final prices.
    # Takes no arguments and returns a whole-rupee amount.
    @property
    def discount_amount(self):
        return max(0, round_half_up(self.original_price) - self.final_price)

MAX_WEB_DISCOUNT_PERCENT = 10
EVENT_CACHE_TTL_SECONDS = 60

_event_cache_lock = threading.Lock()
_event_cache = {
    'expires_at': 0.0,
    'events': None,
}

@dataclass(frozen=True)
class CachedEvent:
    # Frozen copy of event details and linked product IDs used by cached lookups.
    id: int
    name: str
    event_type: str
    theme: str
    headline: object
    subtext: object
    starts_on: object
    ends_on: object
    festival_date: object
    repeat_yearly: bool
    priority: int
    web_discount_percent: float
    store_offer_text: object
    is_active: bool
    product_ids: frozenset

    # Check whether this event covers a supplied IST date or datetime.
    # Returns a boolean and handles yearly ranges that cross the calendar year.
    def is_active_at(self, when_ist):
        if not self.is_active or not self.starts_on or not self.ends_on:
            return False
        current_date = when_ist.date() if hasattr(when_ist, 'date') else when_ist
        if not self.repeat_yearly:
            return self.starts_on <= current_date <= self.ends_on
        s_m, s_d = self.starts_on.month, self.starts_on.day
        e_m, e_d = self.ends_on.month, self.ends_on.day
        c_m, c_d = current_date.month, current_date.day
        if (s_m, s_d) <= (e_m, e_d):
            return (s_m, s_d) <= (c_m, c_d) <= (e_m, e_d)
        return (c_m, c_d) >= (s_m, s_d) or (c_m, c_d) <= (e_m, e_d)

    # Resolve the applicable end date for a normal or recurring event.
    # Input is an optional IST date/datetime; returns a date or None.
    def effective_end_date(self, when_ist=None):
        if not self.ends_on:
            return None
        if not self.repeat_yearly:
            return self.ends_on
        if when_ist is None:
            when_ist = now_ist()
        current_date = when_ist.date() if hasattr(when_ist, 'date') else when_ist
        e_year = current_date.year
        if self.starts_on and (self.starts_on.month, self.starts_on.day) > (self.ends_on.month, self.ends_on.day):
            if (current_date.month, current_date.day) >= (self.starts_on.month, self.starts_on.day):
                e_year = current_date.year + 1
        try:
            return datetime.date(e_year, self.ends_on.month, self.ends_on.day)
        except ValueError:
            return datetime.date(e_year, self.ends_on.month, 28)

# Clear cached event snapshots for later requests and the active request.
# Takes no arguments, returns nothing, and is called after event/product changes.
def clear_event_cache():
    """Invalidate both the process-memory cache and any current-request flask.g cache."""
    with _event_cache_lock:
        _event_cache['events'] = None
        _event_cache['expires_at'] = 0.0
    if has_app_context() and hasattr(g, '_active_events_by_req'):
        delattr(g, '_active_events_by_req')

# Load active events and product links into request and process-memory snapshots.
# Takes no arguments; reads the database and returns an immutable tuple of snapshots.
# The cache avoids repeating the event and link queries until it expires or is cleared.
def _load_active_events_snapshot():
    """
    Load all active Event records and their linked product IDs once per request (flask.g)
    backed by a 60-second process-memory cache. Adds at most 2 DB queries when cold
    and 0 queries when warm.
    """
    in_req = has_request_context()
    req_id = id(request._get_current_object()) if in_req else None
    if in_req:
        req_cache = getattr(g, '_active_events_by_req', None)
        if req_cache is not None and req_cache[0] == req_id:
            return req_cache[1]

    now_mono = time.monotonic()
    with _event_cache_lock:
        if _event_cache['events'] is not None and now_mono < _event_cache['expires_at']:
            snapshot = _event_cache['events']
            if in_req:
                g._active_events_by_req = (req_id, snapshot)
            return snapshot

    try:
        events = Event.query.filter_by(is_active=True).all()
        by_event = defaultdict(set)
        if events:
            event_ids = [ev.id for ev in events]
            links = (
                db.session.query(EventProduct.event_id, EventProduct.product_id)
                .filter(EventProduct.event_id.in_(event_ids))
                .all()
            )
            for eid, pid in links:
                by_event[eid].add(pid)

        snapshot = tuple(
            CachedEvent(
                id=ev.id,
                name=ev.name,
                event_type=ev.event_type,
                theme=ev.theme,
                headline=ev.headline,
                subtext=ev.subtext,
                starts_on=ev.starts_on,
                ends_on=ev.ends_on,
                festival_date=ev.festival_date,
                repeat_yearly=bool(ev.repeat_yearly),
                priority=int(ev.priority or 0),
                web_discount_percent=float(ev.web_discount_percent or 0.0),
                store_offer_text=ev.store_offer_text,
                is_active=bool(ev.is_active),
                product_ids=frozenset(by_event.get(ev.id, ()))
            )
            for ev in events
        )
        with _event_cache_lock:
            _event_cache['events'] = snapshot
            _event_cache['expires_at'] = time.monotonic() + EVENT_CACHE_TTL_SECONDS
        if in_req:
            g._active_events_by_req = (req_id, snapshot)
        return snapshot
    except Exception:
        return ()

GIFT_DISCLAIMER = "Complimentary gifts are while stocks last, have no cash value, and are not refundable or exchangeable."
GIFT_CACHE_TTL_SECONDS = 60

_gift_cache_lock = threading.Lock()
_gift_cache = {
    'expires_at': 0.0,
    'tiers': None,
}

@dataclass(frozen=True)
class CachedGiftTierItem:
    # Frozen gift-option data copied from a GiftTierItem database row.
    id: int
    tier_id: int
    name: str
    quantity: int
    choice_group: object
    stock: object

    # Check whether tracked stock can cover this option's quantity.
    # Takes no arguments and returns a boolean; None stock means untracked.
    @property
    def is_in_stock(self):
        return self.stock is None or self.stock >= self.quantity

@dataclass(frozen=True)
class CachedGiftTier:
    # Frozen tier data and its options, used by checkout and gift displays.
    id: int
    name: str
    min_amount: int
    max_amount: object
    is_active: bool
    valid_from: object
    valid_to: object
    sort_order: int
    items: tuple

    # Check whether the tier is active on the supplied IST date or datetime.
    # Returns a boolean without changing the cached tier.
    def is_valid_at(self, when_ist):
        if not self.is_active:
            return False
        current_date = when_ist.date() if hasattr(when_ist, 'date') else when_ist
        if self.valid_from and current_date < self.valid_from:
            return False
        if self.valid_to and current_date > self.valid_to:
            return False
        return True

    # Check whether a discounted bill amount falls inside this tier's range.
    # Input is the bill value; returns a boolean.
    def matches_amount(self, bill_value):
        if bill_value < self.min_amount:
            return False
        if self.max_amount is not None and bill_value > self.max_amount:
            return False
        return True

# Clear cached gift-tier snapshots for later requests and the active request.
# Takes no arguments, returns nothing, and is called after tier or item changes.
def clear_gift_tier_cache():
    """Invalidate both the process-memory gift tier cache and current-request flask.g cache."""
    with _gift_cache_lock:
        _gift_cache['tiers'] = None
        _gift_cache['expires_at'] = 0.0
    if has_app_context() and hasattr(g, '_active_gift_tiers_by_req'):
        delattr(g, '_active_gift_tiers_by_req')

# Load active tiers with their gift options into request and process caches.
# Takes no arguments; reads the database and returns immutable tier snapshots.
# The short-lived cache avoids repeating the tier query until expiry or invalidation.
def _load_active_gift_tiers_snapshot():
    """
    Load all active GiftTier records and their GiftTierItems once per request (flask.g)
    backed by a 60-second process-memory cache. Adds at most 1 DB query when cold and 0 when warm.
    """
    in_req = has_request_context()
    req_id = id(request._get_current_object()) if in_req else None
    if in_req:
        req_cache = getattr(g, '_active_gift_tiers_by_req', None)
        if req_cache is not None and req_cache[0] == req_id:
            return req_cache[1]

    now_mono = time.monotonic()
    with _gift_cache_lock:
        if _gift_cache['tiers'] is not None and now_mono < _gift_cache['expires_at']:
            snapshot = _gift_cache['tiers']
            if in_req:
                g._active_gift_tiers_by_req = (req_id, snapshot)
            return snapshot

    try:
        tiers = (
            GiftTier.query
            .options(joinedload(GiftTier.items))
            .filter(GiftTier.is_active.is_(True))
            .order_by(GiftTier.sort_order.asc(), GiftTier.min_amount.asc(), GiftTier.id.asc())
            .all()
        )
        snapshot = tuple(
            CachedGiftTier(
                id=t.id,
                name=t.name,
                min_amount=int(t.min_amount),
                max_amount=int(t.max_amount) if t.max_amount is not None else None,
                is_active=bool(t.is_active),
                valid_from=t.valid_from,
                valid_to=t.valid_to,
                sort_order=int(t.sort_order or 0),
                items=tuple(
                    CachedGiftTierItem(
                        id=it.id,
                        tier_id=it.tier_id,
                        name=it.name,
                        quantity=int(it.quantity or 1),
                        choice_group=it.choice_group,
                        stock=int(it.stock) if it.stock is not None else None,
                    )
                    for it in sorted(t.items, key=lambda x: x.id)
                ),
            )
            for t in tiers
        )
        with _gift_cache_lock:
            _gift_cache['tiers'] = snapshot
            _gift_cache['expires_at'] = time.monotonic() + GIFT_CACHE_TTL_SECONDS
        if in_req:
            g._active_gift_tiers_by_req = (req_id, snapshot)
        return snapshot
    except Exception:
        return ()

# Return active tiers that are valid on the requested date in IST.
# Input is an optional date/datetime; returns valid tiers or an empty list on failure.
# Cart and checkout helpers use this result to choose gift offers.
def get_valid_gift_tiers(when=None):
    """Return all currently active and date-valid gift tiers in IST."""
    try:
        if when is None:
            when = now_ist()
        elif when.tzinfo is None:
            when = to_ist(when)
        snapshot = _load_active_gift_tiers_snapshot()
        return [t for t in snapshot if t.is_valid_at(when)]
    except Exception:
        return []

# Find the single valid gift tier whose amount range contains the bill value.
# Inputs are the discounted bill and optional date; returns a tier or None.
# Checkout and cart summaries use the result to select an award.
def get_matching_gift_tier(bill_value, when=None):
    """Pick the single active gift tier matching bill_value (in IST)."""
    valid_tiers = get_valid_gift_tiers(when)
    for tier in valid_tiers:
        if tier.matches_amount(bill_value):
            return tier
    return None

# Describe the new gifts unlocked by moving from the current tier to the next.
# Inputs are the current and next tier; returns customer-facing text.
# The cart summary uses this label for its progress message.
def _describe_tier_unlock(current_tier, next_tier):
    """Return a customer-friendly description of what unlocking next_tier grants."""
    current_keys = set()
    if current_tier:
        for it in current_tier.items:
            current_keys.add((it.name.strip().lower(), (it.choice_group or '').strip().lower()))

    new_fixed = []
    new_groups = defaultdict(list)
    for it in next_tier.items:
        key = (it.name.strip().lower(), (it.choice_group or '').strip().lower())
        if key in current_keys:
            continue
        if it.choice_group:
            new_groups[it.choice_group].append(it.name)
        else:
            new_fixed.append(it.name)

    parts = []
    for g_names in new_groups.values():
        parts.append(" or ".join(g_names))
    parts.extend(new_fixed)

    if not parts:
        # Fallback if all item names overlapped or custom config
        all_groups = defaultdict(list)
        all_fixed = []
        for it in next_tier.items:
            if it.choice_group:
                all_groups[it.choice_group].append(it.name)
            else:
                all_fixed.append(it.name)
        parts = [" or ".join(v) for v in all_groups.values()] + all_fixed

    return ", ".join(parts) if parts else next_tier.name

# Group a gift tier's required items and choices for cart and checkout templates.
# It returns stock-aware display data, or None when no tier is selected.
# get_gift_cart_summary calls this after choosing the matching tier.
def build_gift_tier_view(tier):
    """Organize a gift tier's items into fixed items and choice groups."""
    if not tier:
        return None
    fixed_items = []
    groups_map = {}
    group_order = []
    for it in tier.items:
        if it.choice_group:
            gname = it.choice_group.strip()
            if gname not in groups_map:
                groups_map[gname] = []
                group_order.append(gname)
            groups_map[gname].append(it)
        else:
            fixed_items.append(it)

    choice_groups = []
    for gname in group_order:
        g_items = groups_map[gname]
        in_stock = [it for it in g_items if it.is_in_stock]
        out_of_stock = [it for it in g_items if not it.is_in_stock]
        choice_groups.append({
            'group': gname,
            'field_name': f'gift_choice_{gname}',
            'items': g_items,
            'in_stock_items': in_stock,
            'out_of_stock_items': out_of_stock,
        })

    return {
        'tier': tier,
        'fixed_items': [it for it in fixed_items if it.is_in_stock],
        'out_of_stock_fixed': [it for it in fixed_items if not it.is_in_stock],
        'choice_groups': choice_groups,
    }

# Find the current and next gift tiers for a bill and return display context.
# Inputs are the eligible bill amount and optional comparison time; no data is saved.
# Cart and checkout routes call this to show gifts and the amount needed to unlock one.
def get_gift_cart_summary(bill_value, when=None):
    """Build cart/checkout complimentary gift context (at most 1 DB query when cold)."""
    valid_tiers = get_valid_gift_tiers(when)
    current_tier = None
    next_tier = None
    for t in valid_tiers:
        if t.matches_amount(bill_value):
            current_tier = t
        elif t.min_amount > bill_value and next_tier is None:
            next_tier = t

    nudge_amount = (next_tier.min_amount - bill_value) if next_tier else 0
    nudge_label = _describe_tier_unlock(current_tier, next_tier) if next_tier else None

    return {
        'has_any_active_tier': len(valid_tiers) > 0,
        'current_tier': current_tier,
        'gift_view': build_gift_tier_view(current_tier) if current_tier else None,
        'next_tier': next_tier,
        'nudge_amount': nudge_amount,
        'nudge_label': nudge_label,
        'disclaimer': GIFT_DISCLAIMER,
    }

# Restore tracked gift quantities for an order inside the caller's transaction.
# The result is True when at least one gift quantity was restored.
# WHY: Marking each order-gift row first makes repeated calls safe from double returns.
def restore_order_gift_stock(order):
    """
    Atomically restore tracked gift stock for an order at most once (idempotent).
    Returns True if any gift stock was restored.
    """
    if not order:
        return False
    order_gifts = OrderGift.query.filter_by(order_id=order.id).all()
    if not order_gifts:
        return False

    restored_any = False
    for og in order_gifts:
        updated = (
            db.session.query(OrderGift)
            .filter(
                OrderGift.id == og.id,
                OrderGift.stock_restored.is_(False),
            )
            .update({OrderGift.stock_restored: True}, synchronize_session=False)
        )
        if updated == 1 and og.gift_tier_item_id is not None:
            res = (
                db.session.query(GiftTierItem)
                .filter(
                    GiftTierItem.id == og.gift_tier_item_id,
                    GiftTierItem.stock.isnot(None),
                )
                .update(
                    {GiftTierItem.stock: GiftTierItem.stock + og.quantity},
                    synchronize_session=False,
                )
            )
            if res > 0:
                restored_any = True
    return restored_any

# Restore tracked product quantities from an order's saved item list.
# The caller handles the database transaction; this returns whether restoration ran.
# WHY: A conditional order update lets only one caller restore stock for this order.
def restore_order_product_stock(order):
    """
    Atomically restore tracked product stock for a cancelled order at most once (idempotent).
    Runs inside the caller's active transaction and returns True if restored.
    """
    if not order:
        return False
    updated = (
        db.session.query(Order)
        .filter(
            Order.id == order.id,
            Order.product_stock_restored.is_(False),
        )
        .update({Order.product_stock_restored: True}, synchronize_session=False)
    )
    if updated != 1:
        return False

    qty_by_pid = defaultdict(int)
    for item in (order.items or []):
        try:
            pid = int(item.get('id'))
            qty = max(1, int(item.get('qty', 1)))
        except (TypeError, ValueError):
            continue
        qty_by_pid[pid] += qty

    for pid, qty in sorted(qty_by_pid.items()):
        db.session.query(Product).filter(
            Product.id == pid,
            Product.stock.isnot(None),
        ).update(
            {Product.stock: Product.stock + qty},
            synchronize_session=False,
        )
    return True

# Convert an optional staff stock field to an integer or None for untracked stock.
# Invalid and negative values raise ValueError for the calling form to report.
def _parse_stock_input(raw_stock):
    """Parse optional product stock input: blank -> None (untracked), else non-negative integer."""
    if raw_stock is None:
        return None
    text = str(raw_stock).strip()
    if not text:
        return None
    try:
        val = int(text)
    except ValueError:
        raise ValueError("Stock must be a whole number (0 or higher), or left blank for untracked.")
    if val < 0:
        raise ValueError("Stock cannot be negative (enter 0 or higher, or leave blank).")
    return val

# Convert a YYYY-MM-DD form value to a date, returning None for blank or invalid input.
# Event and gift-tier admin routes use this before saving date fields.
def parse_date(date_str):
    """Parse YYYY-MM-DD date string to a datetime.date object."""
    if not date_str or not str(date_str).strip():
        return None
    try:
        return datetime.datetime.strptime(str(date_str).strip(), '%Y-%m-%d').date()
    except (ValueError, TypeError):
        return None

# Return cached events active at the supplied time, defaulting to current IST.
# Storefront pricing and event displays call this; database loading is delegated
# to the shared snapshot helper.
def get_live_events(when=None):
    """Return all currently live CachedEvent objects in IST without per-call DB queries."""
    try:
        if when is None:
            when = now_ist()
        elif when.tzinfo is None:
            when = to_ist(when)
        snapshot = _load_active_events_snapshot()
        return [e for e in snapshot if e.is_active_at(when)]
    except Exception:
        return []

# Choose one live event for the storefront banner and return it, or None.
# The banner uses priority first and the soonest effective end date as the tie-break.
def get_active_banner_event(when=None):
    """
    Select the single live event to display on banners.
    Rule: Highest priority first, then soonest end date.
    """
    try:
        live = get_live_events(when)
        if not live:
            return None
        if when is None:
            when = now_ist()
        elif when.tzinfo is None:
            when = to_ist(when)

        live.sort(key=lambda ev: (-ev.priority, ev.effective_end_date(when) or datetime.date.max))
        return live[0]
    except Exception:
        return None

# Return each live event discount that applies to a product ID.
# effective_price uses this cached lookup to choose the strongest event discount.
def get_active_events_for_product(product_id, when=None):
    """Look up live event discounts for a product from the cached snapshot (0 DB queries when warm)."""
    try:
        live = get_live_events(when)
        return [
            (ev, float(ev.web_discount_percent or 0.0))
            for ev in live
            if product_id in ev.product_ids
        ]
    except Exception:
        return []

# Calculate one product's current event-adjusted price and its pricing details.
# It reads cached live-event data and returns an EffectivePrice without saving changes.
# WHY: Premium products are excluded here so callers share the same pricing rule.
def effective_price(product, when=None):
    """
    Calculate effective price for a product at a given time in IST.
    Returns EffectivePrice(final_price, original_price, discount_percent, event).
    Final price is rounded to the nearest whole rupee (half up).
    """
    if product is None:
        return EffectivePrice(0, 0, 0, None)
    
    orig = float(product.price)
    if when is None:
        when = now_ist()
    elif when.tzinfo is None:
        when = to_ist(when)

    best_event = None
    best_discount_percent = 0.0

    # Premium products are strictly excluded from event discounts
    is_premium = getattr(product, 'is_premium', False)
    if not is_premium:
        active_events = get_active_events_for_product(product.id, when)
        if active_events:
            for ev, disc in active_events:
                if disc > best_discount_percent:
                    best_discount_percent = disc
                    best_event = ev

    if best_discount_percent > 0:
        final_price = apply_discount_and_round(orig, best_discount_percent)
    else:
        final_price = round_half_up(orig)

    return EffectivePrice(
        final_price=final_price,
        original_price=orig,
        discount_percent=best_discount_percent,
        event=best_event
    )

# Read saved unit-price and discount details from an order-line dictionary.
# A product is an optional fallback for older lines without recorded price fields.
# Exchange calculations and order displays use the returned normalized values.
def get_order_item_snapshot(item, product=None):
    """
    Retrieve price snapshot from an order line item dictionary.
    Falls back to stored price or product price if snapshot fields are absent.
    """
    if not item:
        return {
            'unit_price_paid': 0.0,
            'original_price': 0.0,
            'discount_percent': 0.0,
            'multi_item_discount_percent': 0.0,
            'event_id': None,
            'event_name': None,
        }
    unit_paid = item.get('unit_price_paid')
    if unit_paid is None:
        unit_paid = item.get('price')
    if unit_paid is None and product:
        unit_paid = product.price
    orig = item.get('original_price')
    if orig is None:
        orig = item.get('price')
    if orig is None and product:
        orig = product.price
    discount_pct = item.get('discount_percent', 0.0)
    multi_item_pct = item.get('multi_item_discount_percent', 0.0)
    event_id = item.get('event_id')
    event_name = item.get('event_name')
    return {
        'unit_price_paid': float(unit_paid or 0.0),
        'original_price': float(orig or 0.0),
        'discount_percent': float(discount_pct or 0.0),
        'multi_item_discount_percent': float(multi_item_pct or 0.0),
        'event_id': event_id,
        'event_name': event_name,
    }

# Validate cart lines against current products and stock, then calculate server prices.
# It returns priced items, totals, savings, notices, and whether stock changed.
# Cart and checkout routes call it so submitted browser prices are never trusted.
def calculate_cart_pricing(raw_cart, when=None):
    """
    Re-price cart items on the server using current catalog prices, live event
    discounts, and non-stacking multi-item discount (10% per line for 2+ total items,
    applied only to non-premium lines with no active event discount).
    """
    if when is None:
        when = now_ist()
    elif when.tzinfo is None:
        when = to_ist(when)

    raw_cart = raw_cart or []
    product_ids = list({item.get('id') for item in raw_cart if item.get('id') is not None})
    products_by_id = {}
    if product_ids:
        products_by_id = {p.id: p for p in Product.query.filter(Product.id.in_(product_ids)).all()}

    remaining_stock_by_pid = {
        p.id: int(p.stock) for p in products_by_id.values() if p.stock is not None
    }
    valid_lines = []
    notices = []
    stock_changed = False
    for raw in raw_cart:
        pid = raw.get('id')
        prod = products_by_id.get(pid)
        if not prod or not prod.is_active:
            name = raw.get('name') or f"Item #{pid}"
            notices.append(f"Notice: '{name}' is no longer available and was removed from your cart.")
            stock_changed = True
            continue
        try:
            qty = max(1, int(raw.get('qty', 1)))
        except (TypeError, ValueError):
            qty = 1
        if prod.stock is not None:
            remaining = max(0, remaining_stock_by_pid.get(prod.id, 0))
            if remaining <= 0:
                if prod.stock <= 0:
                    notices.append(f"Notice: '{prod.name}' is currently out of stock and was removed from your cart.")
                else:
                    notices.append(f"Notice: Only {prod.stock} unit(s) of '{prod.name}' are available; extra line was removed from your cart.")
                stock_changed = True
                continue
            if qty > remaining:
                qty = remaining
                remaining_stock_by_pid[prod.id] = 0
                notices.append(
                    f"Notice: Only {prod.stock} unit(s) of '{prod.name}' are available. "
                    f"Quantity in your cart was adjusted to {qty}."
                )
                stock_changed = True
            else:
                remaining_stock_by_pid[prod.id] = remaining - qty
        size = raw.get('size')
        valid_lines.append((raw, prod, qty, size))

    total_items = sum(qty for _, _, qty, _ in valid_lines)
    multi_item_eligible = total_items >= 2

    priced_items = []
    original_subtotal = 0
    festive_savings = 0
    multi_item_savings = 0
    final_total = 0

    for raw, prod, qty, size in valid_lines:
        eff = effective_price(prod, when=when)
        base_unit = round_half_up(eff.original_price)

        prev_event_id = raw.get('event_id')
        prev_disc = float(raw.get('discount_percent') or 0.0)
        if prev_event_id is not None and prev_disc > 0:
            if eff.event is None or eff.event.id != prev_event_id or eff.discount_percent < prev_disc:
                notices.append(
                    f"Notice: The festive offer on '{prod.name}' has ended or changed. "
                    f"Current price {currency_filter(eff.final_price)} is now applied."
                )

        is_premium = bool(getattr(prod, 'is_premium', False))
        event_discount_percent = float(eff.discount_percent or 0.0)
        event_id = eff.event.id if (eff.event and event_discount_percent > 0) else None
        event_name = eff.event.name if (eff.event and event_discount_percent > 0) else None

        if is_premium:
            unit_price_paid = base_unit
            event_discount_percent = 0.0
            multi_item_discount_percent = 0.0
            event_id = None
            event_name = None
        elif event_discount_percent > 0:
            unit_price_paid = eff.final_price
            multi_item_discount_percent = 0.0
            festive_savings += max(0, base_unit - unit_price_paid) * qty
        elif multi_item_eligible:
            multi_item_discount_percent = 10.0
            unit_price_paid = apply_discount_and_round(prod.price, 10)
            multi_item_savings += max(0, base_unit - unit_price_paid) * qty
        else:
            multi_item_discount_percent = 0.0
            unit_price_paid = eff.final_price

        line_total = unit_price_paid * qty
        original_subtotal += base_unit * qty
        final_total += line_total

        priced_items.append({
            "id": prod.id,
            "name": prod.name,
            "price": unit_price_paid,
            "unit_price_paid": unit_price_paid,
            "original_price": float(prod.price),
            "base_unit_price": base_unit,
            "discount_percent": event_discount_percent,
            "multi_item_discount_percent": multi_item_discount_percent,
            "event_id": event_id,
            "event_name": event_name,
            "is_premium": is_premium,
            "qty": qty,
            "size": size,
            "line_total": line_total,
            "available_stock": prod.stock,
        })

    return {
        "items": priced_items,
        "original_subtotal": original_subtotal,
        "festive_savings": festive_savings,
        "multi_item_savings": multi_item_savings,
        "total_savings": festive_savings + multi_item_savings,
        "final_total": final_total,
        "total_items": total_items,
        "notices": notices,
        "stock_changed": stock_changed,
    }

# Load environment variables from .env file (if it exists)
load_dotenv()

# Initialize the Flask app. The instance_relative_config=True lets us keep
# config and database files in a separate "instance" folder.
app = Flask(__name__, instance_relative_config=True)
app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024
app.config.setdefault('TERMS_GATE_ENABLED', True)
TERMS_VERSION = '2026-12-05'
TERMS_CONSENT_COOKIE = 'terms_consent'
TERMS_CONSENT_MAX_AGE = 180 * 24 * 60 * 60


# Create the timed signer used to verify a browser's saved Terms acceptance.
# It uses Flask's secret key and does not change session or database state.
def _terms_consent_signer():
    return URLSafeTimedSerializer(
        app.config['SECRET_KEY'],
        salt='jayalaxmi-terms-acceptance',
    )


# Check whether this browser accepted the current Terms version in its session
# or signed consent cookie; the request gate calls this on each protected visit.
def _has_current_terms_acceptance():
    if session.get('terms_version') == TERMS_VERSION:
        return True

    token = request.cookies.get(TERMS_CONSENT_COOKIE)
    if not token:
        return False

    try:
        return _terms_consent_signer().loads(
            token,
            max_age=TERMS_CONSENT_MAX_AGE,
        ) == TERMS_VERSION
    except BadSignature:
        return False


# Keep post-acceptance redirects on this site; unsafe or external paths go home.
# The Terms page and Google sign-in flow use this for their next-path parameter.
def _safe_terms_next_path(value):
    if not isinstance(value, str) or not value.startswith('/') or value.startswith('//') or '\\' in value:
        return url_for('home')
    parsed = urlsplit(value)
    if parsed.scheme or parsed.netloc or any(ord(char) < 32 for char in value):
        return url_for('home')
    return value


# Start request and SQL timings only for signed-in admin sessions.
@app.before_request
def start_admin_request_timing():
    if session.get('user_id') is None or session.get('user_role') != 'admin':
        return None
    g._admin_request_started_at = time.perf_counter()
    g._admin_db_metrics = {
        'query_count': 0,
        'db_ms': 0.0,
        'slowest_statements': [],
    }


# Require current Terms acceptance before protected requests reach their route.
# This applies to every method, with static files, health checks, and media exempt.
@app.before_request
def enforce_terms_acceptance():
    if not app.config.get('TERMS_GATE_ENABLED', True):
        return None

    path = request.path
    if (
        request.endpoint == 'static'
        or path in ('/terms', '/terms/accept', '/healthz')
        or path.startswith('/media/')
    ):
        return None

    if _has_current_terms_acceptance():
        return None

    if request.endpoint == 'auth_google_callback':
        return redirect(url_for('terms_accept', next=url_for('auth_google')))

    is_chat_request = path.rstrip('/').lower() == '/chat' or path.lower().startswith('/chat/')
    wants_json = (
        request.is_json
        or request.accept_mimetypes['application/json'] > request.accept_mimetypes['text/html']
    )
    if is_chat_request or wants_json:
        return jsonify({'error': 'Accept the Terms & Conditions before continuing.'}), 403
    if request.method != 'GET':
        return 'Accept the Terms & Conditions before continuing.', 403

    next_path = request.full_path[:-1] if request.full_path.endswith('?') else request.full_path
    return redirect(url_for('terms_accept', next=next_path))

# Handle requests larger than Flask's configured upload limit with a clear response.
# Browser form posts are redirected back with a warning outside testing mode.
@app.errorhandler(413)
def request_entity_too_large(error):
    flash("Uploaded file is too large. Maximum allowed size is 5 MB.", "warning")
    return redirect(request.referrer or url_for('home')) if request.method == 'POST' and not app.config.get('TESTING') else ("Uploaded file exceeds 5 MB limit.", 413)
RETURN_WINDOW_DAYS = 7
RETURN_REASONS = ['wrong size', 'defective/damaged', 'not as described', 'wrong item', 'other']
RETURN_STATUSES = [
    'Requested', 'Approved', 'Rejected', 'Received',
    'Replacement Dispatched', 'Completed'
]
RETURN_STATUS_TRANSITIONS = {
    'Requested': {'Requested', 'Approved', 'Rejected'},
    'Approved': {'Approved', 'Received'},
    'Received': {'Received', 'Replacement Dispatched'},
    'Replacement Dispatched': {'Replacement Dispatched', 'Completed'},
    'Rejected': {'Rejected'},
    'Completed': {'Completed'},
}
LEGACY_RETURN_STATUS_MAP = {'Refunded': 'Completed', 'Exchanged': 'Completed'}

# Map an older exchange status to the current status name without saving a change.
# Return-request displays and transition checks use this compatibility helper.
def normalize_return_status(status):
    return LEGACY_RETURN_STATUS_MAP.get(status, status)

# Update legacy return rows once and commit only when at least one row changed.
# Startup calls this migration helper to keep old status values readable.
def map_legacy_return_statuses():
    """Map legacy 'Refunded' / 'Exchanged' ReturnRequest rows to 'Completed'."""
    updated = ReturnRequest.query.filter(
        ReturnRequest.status.in_(list(LEGACY_RETURN_STATUS_MAP.keys()))
    ).update({ReturnRequest.status: 'Completed'}, synchronize_session=False)
    if updated:
        db.session.commit()
    return updated
RETURN_PHOTO_MAX_BYTES = 5 * 1024 * 1024
RETURN_PHOTO_MAX_COUNT = 3
RETURN_PHOTO_CONTENT_TYPES = {'image/png', 'image/jpeg', 'image/webp'}
RETURN_PHOTO_FORMATS = {'PNG', 'JPEG', 'WEBP'}

# Apply ProxyFix middleware so Flask respects reverse proxy headers (e.g. Render)
# Ensures url_for(..., _external=True) generates https:// when behind a TLS-terminating proxy.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

# --- SECURE SECRET KEY, SESSION COOKIES, & CSRF PROTECTION ---
is_debug_mode = os.environ.get("FLASK_DEBUG", "false").strip().lower() in ("true", "1")
secret_key = os.environ.get("SECRET_KEY", "").strip()
if not secret_key:
    if is_debug_mode:
        secret_key = "dev_fallback_key_only_unsecure"
    else:
        raise RuntimeError(
            "SECRET_KEY environment variable is required when running outside debug mode (FLASK_DEBUG=true)."
        )
app.config['SECRET_KEY'] = secret_key
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = not is_debug_mode
app.config['PERMANENT_SESSION_LIFETIME'] = datetime.timedelta(days=7)

csrf = CSRFProtect(app)

# Return a safe error response when a request fails CSRF token validation.
# JSON callers get JSON; browser forms get a warning and a redirect.
@app.errorhandler(CSRFError)
def handle_csrf_error(e):
    is_json_req = (
        request.is_json
        or request.path.startswith('/exchange/quote')
        or request.path.startswith('/staff/api/')
        or (request.accept_mimetypes['application/json'] > request.accept_mimetypes['text/html'])
    )
    if is_json_req:
        return jsonify({"error": "Invalid or missing CSRF token. Please refresh and try again."}), 400
    flash("Your form session expired or the security token was invalid. Please try again.", "warning")
    return redirect(request.referrer or url_for('home'))

# Add baseline browser security headers to each response without replacing
# headers already set by another part of the application.
@app.after_request
def add_security_headers(response):
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    response.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
    forwarded_proto = request.headers.get('X-Forwarded-Proto', '').split(',')[0].strip().lower()
    if request.is_secure or forwarded_proto == 'https':
        response.headers.setdefault('Strict-Transport-Security', 'max-age=15552000')
    metrics = getattr(g, '_admin_db_metrics', None)
    if (
        metrics is not None
        and session.get('user_id') is not None
        and session.get('user_role') == 'admin'
    ):
        total_ms = (time.perf_counter() - g._admin_request_started_at) * 1000
        response.headers['Server-Timing'] = (
            f"total;dur={total_ms:.1f}, db;dur={metrics['db_ms']:.1f}, "
            f"queries;desc=\"{metrics['query_count']}\""
        )
        if total_ms > 800:
            slowest = '; '.join(
                f'{duration_ms:.1f}ms {statement}'
                for duration_ms, statement in metrics['slowest_statements']
            )
            app.logger.info(
                'slow_admin_request path=%s total_ms=%.1f query_count=%d db_ms=%.1f slowest_statements=%s',
                request.path,
                total_ms,
                metrics['query_count'],
                metrics['db_ms'],
                slowest,
            )
    return response

# --- DATABASE CONFIGURATION ---
# Toggle between Supabase (Postgres) and local SQLite via USE_SUPABASE env var.
# Set USE_SUPABASE=true in .env or Vercel env to use Supabase.
# Set USE_SUPABASE=false (or omit) to use local SQLite.
use_supabase = os.environ.get('USE_SUPABASE', 'false').strip().lower() == 'true'

# Normalize legacy PostgreSQL URL schemes and select the psycopg2 driver.
# Database configuration calls this before handing a URL to SQLAlchemy.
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
        'max_overflow': 5,        # Extra connections allowed under load
        'pool_recycle': 280,      # Recycle before the pooler's idle connection timeout
        'connect_args': {
            'connect_timeout': 10,
            'keepalives': 1,
            'keepalives_idle': 30,
            'keepalives_interval': 10,
            'keepalives_count': 5,
        },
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
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 7 * 24 * 60 * 60

# Hook up SQLAlchemy and Flask-Migrate with our app.
db.init_app(app)
migrate = Migrate(app, db)

_last_physical_connection_opened_at = None
_connection_log_lock = threading.Lock()


def _log_physical_database_connection(dbapi_connection, connection_record):
    global _last_physical_connection_opened_at
    opened_at = time.monotonic()
    with _connection_log_lock:
        previous_opened_at = _last_physical_connection_opened_at
        _last_physical_connection_opened_at = opened_at
    if previous_opened_at is None:
        app.logger.info('New physical database connection opened; seconds_since_previous=unknown')
    else:
        app.logger.info(
            'New physical database connection opened; seconds_since_previous=%.3f',
            opened_at - previous_opened_at,
        )


def _record_admin_sql_start(conn, cursor, statement, parameters, context, executemany):
    if not has_request_context():
        return
    metrics = getattr(g, '_admin_db_metrics', None)
    if metrics is None:
        return
    context._admin_query_started_at = time.perf_counter()
    context._admin_query_statement = statement
    metrics['query_count'] += 1


def _finish_admin_sql_timing(context):
    if context is None or not hasattr(context, '_admin_query_started_at'):
        return
    if not has_request_context():
        return
    metrics = getattr(g, '_admin_db_metrics', None)
    started_at = context._admin_query_started_at
    statement = context._admin_query_statement
    del context._admin_query_started_at
    del context._admin_query_statement
    if metrics is None:
        return
    duration_ms = (time.perf_counter() - started_at) * 1000
    metrics['db_ms'] += duration_ms
    statement_text = ' '.join(statement.split())
    if len(statement_text) > 120:
        statement_text = statement_text[:117] + '...'
    metrics['slowest_statements'].append((duration_ms, statement_text))
    metrics['slowest_statements'].sort(key=lambda entry: entry[0], reverse=True)
    del metrics['slowest_statements'][3:]


def _record_admin_sql_end(conn, cursor, statement, parameters, context, executemany):
    _finish_admin_sql_timing(context)


def _record_admin_sql_error(exception_context):
    _finish_admin_sql_timing(exception_context.execution_context)


with app.app_context():
    _instrumented_engine = db.engine
sa_event.listen(_instrumented_engine, 'connect', _log_physical_database_connection)
sa_event.listen(_instrumented_engine, 'before_cursor_execute', _record_admin_sql_start)
sa_event.listen(_instrumented_engine, 'after_cursor_execute', _record_admin_sql_end)
sa_event.listen(_instrumented_engine, 'handle_error', _record_admin_sql_error)

# Mark event or gift caches for refresh when related rows change in a transaction.
# The SQLAlchemy session event runs before each commit and stores flags on that session.
@sa_event.listens_for(db.session.__class__, 'before_commit')
def _track_event_cache_invalidation(sess):
    tracked_events = (Event, EventProduct, Product)
    tracked_gifts = (GiftTier, GiftTierItem)
    for obj in list(sess.new) + list(sess.dirty) + list(sess.deleted):
        if isinstance(obj, tracked_events):
            sess.info['_clear_event_cache'] = True
        if isinstance(obj, tracked_gifts):
            sess.info['_clear_gift_cache'] = True

# Clear only the affected in-memory snapshots after the database commit succeeds.
# The preceding before-commit listener sets these session flags.
@sa_event.listens_for(db.session.__class__, 'after_commit')
def _invalidate_event_cache_on_commit(sess):
    if sess.info.pop('_clear_event_cache', False):
        clear_event_cache()
    if sess.info.pop('_clear_gift_cache', False):
        clear_gift_tier_cache()

# Discard pending cache-refresh flags when a transaction rolls back.
# This listener prevents failed changes from triggering a later cache clear.
@sa_event.listens_for(db.session.__class__, 'after_rollback')
def _reset_event_cache_flag_on_rollback(sess):
    sess.info.pop('_clear_event_cache', None)
    sess.info.pop('_clear_gift_cache', None)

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

# Fetch one product by its database ID; callers handle a missing result.
# Product and staff routes use this small query helper.
def get_product_by_id(pid):
    return Product.query.get(pid)

# Restrict a route to sessions whose stored role is admin.
# It returns a wrapper that renders the access-denied page for other roles.
# Decorator to restrict routes to admin only
def admin_required(f):
    # Check the session role before calling the wrapped administrator route.
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if session.get('user_role') != 'admin':
            return render_template('admin_403.html'), 403
        return f(*args, **kwargs)
    return decorated_function

# Restrict a route to admin or staff sessions; other roles get the denied page.
# The returned wrapper checks the session each time the decorated route is called.
# Decorator to restrict routes to admin or staff
def staff_required(f):
    # Check for either allowed staff role before calling the wrapped route.
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if session.get('user_role') not in ['admin', 'staff']:
            return render_template('admin_403.html'), 403
        return f(*args, **kwargs)
    return decorated_function

# Context processor: inject cart count into all templates.
# This way, the navbar can always show how many items are in the cart.
# Return the total quantities from the current browser session's cart.
@app.context_processor
def inject_cart_count():
    cart = session.get('cart', [])

    return {"cart_count": sum(item['qty'] for item in cart)}

# Provide role-appropriate dashboard back-link URL and label to templates.
# Admin sessions receive Admin Dashboard; staff and other roles receive Staff Dashboard.
@app.context_processor
def inject_dashboard_link():
    if session.get('user_role') == 'admin':
        return {
            "dashboard_url": url_for('admin_dashboard'),
            "dashboard_label": "Admin Dashboard",
        }
    return {
        "dashboard_url": url_for('staff_dashboard'),
        "dashboard_label": "Staff Dashboard",
    }

NAV_CATEGORIES = [
    {"label": "Menswear", "endpoint": "menswear", "icon": "bi-person-standing"},
    {"label": "Womenswear", "endpoint": "womenswear", "icon": "bi-bag-heart"},
    {"label": "Kidswear", "endpoint": "kidswear", "icon": "bi-stars"},
    {"label": "Watches", "endpoint": "watches", "icon": "bi-watch"},
    {"label": "Offline Store", "endpoint": "offline_store", "icon": "bi-shop"},
]

# Make shared store settings and current cached event data available to templates.
# Flask calls this while building each template context.
@app.context_processor
def inject_store_constants():
    return {
        "return_window_days": RETURN_WINDOW_DAYS,
        "effective_price": effective_price,
        "now_ist": now_ist,
        "get_order_item_snapshot": get_order_item_snapshot,
        "active_banner_event": get_active_banner_event(),
        "live_events": get_live_events(),
        "MAX_WEB_DISCOUNT_PERCENT": MAX_WEB_DISCOUNT_PERCENT,
        "GIFT_DISCLAIMER": GIFT_DISCLAIMER,
        "nav_categories": NAV_CATEGORIES
    }

# Expose the shared pricing helper as a Jinja filter for product displays.
# Templates pass a product and receive its EffectivePrice result.
@app.template_filter('effective_price')
def effective_price_filter(product):
    return effective_price(product)

# Format a percentage without unnecessary trailing zeroes for templates.
# Invalid values are returned as text instead of raising during page rendering.
@app.template_filter('format_percent')
def format_percent_filter(value):
    if value is None or value == '':
        return "0"
    try:
        val = float(value)
        if val.is_integer():
            return str(int(val))
        return f"{val:.2f}".rstrip('0').rstrip('.')
    except (ValueError, TypeError):
        return str(value)

PRODUCT_PLACEHOLDER_STATIC = 'images/product-placeholder.svg'
ALLOWED_PRODUCT_IMAGE_EXTS = {'jpg', 'jpeg', 'png', 'webp'}
MAX_PRODUCT_IMAGE_BYTES = 5 * 1024 * 1024

# Classify a stored image reference as a remote URL or safe local relative path.
# Invalid, empty, and traversal-like values return None for the image fallback.
def normalize_product_image_ref(img_value):
    """Normalize a stored Product.img value into ('url', url) or ('local', rel_path) or None."""
    if img_value is None:
        return None
    raw = str(img_value).strip()
    if not raw or raw.lower() in ('none', 'null'):
        return None
    normalized = raw.replace('\\', '/')
    if normalized.startswith(('http://', 'https://')):
        return ('url', normalized)
    for prefix in ('/static/images/', 'static/images/', '/uploads/', 'uploads/', '/'):
        if normalized.startswith(prefix):
            normalized = normalized[len(prefix):]
    normalized = normalized.lstrip('/')
    if not normalized or '..' in normalized.split('/'):
        return None
    return ('local', normalized)

# Resolve a local product image to an existing non-empty file under static/images.
# Returns both its disk path and relative name, or (None, None) when unavailable.
def resolve_product_image_disk_path(img_value):
    """Return (disk_path, resolved_rel_path) if the local image file exists and is non-empty, else (None, None)."""
    ref = normalize_product_image_ref(img_value)
    if not ref or ref[0] != 'local':
        return None, None
    rel_path = ref[1]
    images_dir = os.path.join(app.static_folder, 'images')
    candidate = os.path.join(images_dir, rel_path)
    if os.path.isfile(candidate) and os.path.getsize(candidate) > 0:
        return candidate, rel_path
    # Case-insensitive fallback within static/images
    if '/' not in rel_path and os.path.isdir(images_dir):
        target_lower = rel_path.lower()
        try:
            for entry in os.listdir(images_dir):
                if entry.lower() == target_lower:
                    ci_path = os.path.join(images_dir, entry)
                    if os.path.isfile(ci_path) and os.path.getsize(ci_path) > 0:
                        return ci_path, entry
        except OSError:
            pass
    return None, None

# Check whether bytes begin with a supported PNG, JPEG, or WebP file signature.
# Upload validation uses this before asking Pillow to decode the image.
def has_valid_image_magic_bytes(raw_data: bytes) -> bool:
    """Verify real image magic bytes for PNG, JPEG, or WebP."""
    if not raw_data:
        return False
    if raw_data.startswith(b'\x89PNG\r\n\x1a\n'):
        return True
    if raw_data.startswith(b'\xff\xd8\xff'):
        return True
    if len(raw_data) >= 12 and raw_data[:4] == b'RIFF' and raw_data[8:12] == b'WEBP':
        return True
    return False

# Validate an uploaded image, correct its orientation, resize it, and encode it.
# It consumes the upload stream and returns image bytes plus their MIME type.
# Image-saving and exchange-photo routes call it; invalid uploads raise ValueError.
def process_uploaded_image(upload, max_dim=1000, output_format='WEBP', quality=85, require_ext=False):
    """
    Shared Pillow image validation and normalization helper.
    Verifies filename, extension (if required), content_type, 5 MB limit, magic bytes,
    Pillow verify(), EXIF orientation, RGB conversion, and thumbnail resize.
    Returns (processed_bytes, content_type).
    """
    if not upload or not upload.filename:
        raise ValueError("An image file is required.")
    if require_ext:
        ext = os.path.splitext(upload.filename)[1].lstrip('.').lower()
        if ext not in ALLOWED_PRODUCT_IMAGE_EXTS:
            raise ValueError("Unsupported image type. Please upload a PNG, JPG/JPEG, or WebP image.")
    if upload.content_type not in RETURN_PHOTO_CONTENT_TYPES:
        raise ValueError("Photos must be PNG, JPG/JPEG, or WebP images.")
    raw_data = upload.read()
    if not raw_data:
        raise ValueError("The uploaded image file is empty.")
    if len(raw_data) > MAX_PRODUCT_IMAGE_BYTES:
        raise ValueError("Image size must be 5 MB or smaller.")
    if not has_valid_image_magic_bytes(raw_data):
        raise ValueError("File magic bytes do not match a valid PNG, JPG/JPEG, or WebP image.")
    try:
        with Image.open(io.BytesIO(raw_data)) as image:
            if image.format not in RETURN_PHOTO_FORMATS:
                raise ValueError("Each photo must be a PNG, JPG/JPEG, or WebP image.")
            image.verify()
        with Image.open(io.BytesIO(raw_data)) as image:
            image = ImageOps.exif_transpose(image).convert('RGB')
            image.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            output = io.BytesIO()
            fmt_upper = output_format.upper()
            if fmt_upper == 'WEBP':
                image.save(output, format='WEBP', quality=quality)
                mime = 'image/webp'
            else:
                image.save(output, format='JPEG', quality=quality, optimize=True)
                mime = 'image/jpeg'
            normalized = output.getvalue()
    except (UnidentifiedImageError, OSError):
        raise ValueError("One of the selected files is not a valid image.")
    return normalized, mime

# Process an admin-uploaded product image and add its bytes to the current session.
# It flushes to obtain an ID, then returns the row and its /media URL.
def save_product_image_to_db(upload):
    """Process an uploaded product image and persist it as a ProductImage row."""
    data, content_type = process_uploaded_image(
        upload, max_dim=1000, output_format='WEBP', quality=85, require_ext=True
    )
    img_row = ProductImage(
        content_type=content_type,
        data=data,
        byte_size=len(data),
    )
    db.session.add(img_row)
    db.session.flush()
    return img_row, f"/media/product/{img_row.id}"

# Point a product at a newly stored image and try to clean up its former image.
# Database changes remain in the caller's transaction; the new row and URL are returned.
def replace_product_image(product, upload):
    """Create a new ProductImage row, point product.img to it, and delete the old one best-effort."""
    old_img = product.img
    img_row, new_url = save_product_image_to_db(upload)
    product.img = new_url
    db.session.flush()
    _cleanup_unreferenced_product_image(old_img)
    return img_row, new_url

# Resolve a stored image reference for templates, using the placeholder if unavailable.
# Both Jinja filter names call this helper with a URL, media path, or legacy file name.
@app.template_filter('product_img_url')
@app.template_filter('product_image_url')
def product_img_url(img_value):
    """Return '/...' or 'http...' as-is; otherwise resolve existing static images as before."""
    if img_value is None:
        return url_for('static', filename=PRODUCT_PLACEHOLDER_STATIC)
    raw = str(img_value).strip()
    if not raw or raw.lower() in ('none', 'null'):
        return url_for('static', filename=PRODUCT_PLACEHOLDER_STATIC)
    if raw.startswith('/') or raw.startswith(('http://', 'https://')):
        return raw
    _, resolved_rel = resolve_product_image_disk_path(raw)
    if not resolved_rel:
        return url_for('static', filename=PRODUCT_PLACEHOLDER_STATIC)
    return url_for('static', filename=f'images/{resolved_rel}')

product_image_url = product_img_url

# Share image helpers and pending staff deletion-request markers with templates.
# Staff and admin pages trigger a database lookup; customer pages get empty marker sets.
@app.context_processor
def inject_image_helpers():
    pending_products = set()
    pending_categories = set()
    if session.get('user_role') in ('admin', 'staff'):
        try:
            reqs = DeletionRequest.query.filter_by(status='Pending').all()
            for r in reqs:
                if r.request_type == 'DELETE_PRODUCT' and r.target_id is not None:
                    pending_products.add(r.target_id)
                elif r.request_type == 'DELETE_CATEGORY' and r.parent_section and r.target_name:
                    pending_categories.add((r.parent_section.lower(), r.target_name.lower()))
        except Exception:
            pass
    return {
        "product_img_url": product_img_url,
        "product_image_url": product_img_url,
        "product_placeholder_url": url_for('static', filename=PRODUCT_PLACEHOLDER_STATIC),
        "pending_deletion_products": pending_products,
        "pending_deletion_categories": pending_categories,
    }

# Jinja template filters for clean, professional currency formatting
# Render a value as rupees with grouping and no unnecessary decimal zeroes.
# Templates use this filter for amounts that include the currency symbol.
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

# Format a price with grouping and optional decimals but without a currency symbol.
# Templates use it when the surrounding label already supplies the currency.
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


# Provide Terms version and acceptance state to every rendered template.
# The state is checked per request and is not written by this context processor.
@app.context_processor
def inject_terms_context():
    terms_gate_enabled = app.config.get('TERMS_GATE_ENABLED', True)
    return {
        'terms_version': TERMS_VERSION,
        'terms_accepted': (
            not terms_gate_enabled
            or _has_current_terms_acceptance()
        ),
    }


# Synchronize session state with the database on every request
# This ensures role changes (promotions/demotions) take effect immediately
# Refresh the signed-in user's name and role, or clear a stale session.
# This runs before routes except the health check and makes role changes effective.
@app.before_request
def sync_user_session():
    if request.endpoint == 'healthz':
        return None

    user_id = session.get('user_id')
    if user_id:
        user = User.query.get(user_id)
        if user:
            session['user_role'] = user.role
            session['user_name'] = user.name
        else:
            session.clear()


# Show the current Terms text to any visitor; the route renders terms.html.
# GET /terms is public so the acceptance gate can send first-time visitors here.
@app.route('/terms')
def terms():
    return render_template('terms.html')


# Display the acceptance form or record the visitor's choice and signed consent.
# GET and POST /terms/accept are public so the Terms gate can complete.
# A successful POST updates the session and consent cookie; a decline clears both.
@app.route('/terms/accept', methods=['GET', 'POST'])
def terms_accept():
    next_path = request.values.get('next', '/')

    if request.method == 'POST':
        if request.form.get('action') == 'decline':
            session.pop('terms_version', None)
            response = make_response(render_template(
                'terms_accept.html',
                next_path=next_path,
                declined=True,
            ))
            response.delete_cookie(TERMS_CONSENT_COOKIE, path='/')
            return response

        if request.form.get('accept_terms') != 'yes':
            return render_template(
                'terms_accept.html',
                next_path=next_path,
                error='Please accept the Terms & Conditions to continue.',
            ), 400

        session['terms_version'] = TERMS_VERSION
        session.permanent = True
        response = redirect(_safe_terms_next_path(next_path))
        response.set_cookie(
            TERMS_CONSENT_COOKIE,
            _terms_consent_signer().dumps(TERMS_VERSION),
            max_age=TERMS_CONSENT_MAX_AGE,
            secure=app.config.get('SESSION_COOKIE_SECURE', False),
            httponly=True,
            samesite=app.config.get('SESSION_COOKIE_SAMESITE', 'Lax'),
            path='/',
        )
        return response

    return render_template(
        'terms_accept.html',
        next_path=next_path,
        declined=False,
    )


# Return a small public health-check response without querying the database.
# GET /healthz is used by deployment health checks and bypasses the Terms gate.
@app.route('/healthz')
def healthz():
    return 'ok'



# Routes (pages)

# Select a varied set of active products across the store's main categories.
# The home route passes a maximum count and receives Product rows for its page.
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
        items = Product.query.filter(cond, Product.is_active.is_(True)).order_by(Product.id.asc()).limit(quota).all()
        for item in items:
            if item.id not in seen_ids and len(featured) < limit:
                featured.append(item)
                seen_ids.add(item.id)

    if len(featured) < limit:
        remaining_needed = limit - len(featured)
        fillers = (
            Product.query
            .filter(~Product.id.in_(seen_ids), Product.is_active.is_(True))
            .order_by(Product.id.asc())
            .limit(remaining_needed)
            .all()
        )
        for f in fillers:
            featured.append(f)
            seen_ids.add(f.id)

    return featured

# Choose active products with live offers first, then newest products.
# Product detail and cart pages can exclude IDs already shown and set a result limit.
def get_recommended_products(exclude_ids=None, limit=8):
    """
    Recommend up to `limit` catalog products using a single lightweight query:
    1) Active-offer (non-premium) products first,
    2) Newest arrivals (created_at desc, id desc),
    excluding any IDs already in `exclude_ids`.
    """
    exclude_set = set(exclude_ids or [])
    offer_product_ids = set()
    for ev in get_live_events():
        offer_product_ids.update(ev.product_ids)

    query = Product.query.filter(Product.is_active.is_(True))
    if exclude_set:
        query = query.filter(~Product.id.in_(exclude_set))

    if offer_product_ids:
        offer_rank = db.case(
            (db.and_(Product.id.in_(offer_product_ids), Product.is_premium.is_(False)), 0),
            else_=1
        )
        query = query.order_by(offer_rank.asc(), Product.created_at.desc(), Product.id.desc())
    else:
        query = query.order_by(Product.created_at.desc(), Product.id.desc())

    return query.limit(limit).all()

# Aggregate visible review averages and counts for the requested product IDs.
# Listing routes pass their displayed IDs and receive a map keyed by product ID.
def product_rating_map(product_ids):
    if not product_ids:
        return {}
    rows = (
        db.session.query(
            ProductReview.product_id,
            db.func.avg(ProductReview.rating),
            db.func.count(ProductReview.id)
        )
        .filter(ProductReview.product_id.in_(product_ids), ProductReview.is_visible.is_(True))
        .group_by(ProductReview.product_id)
        .all()
    )
    return {
        product_id: {'average': round(float(average), 1), 'count': count}
        for product_id, average, count in rows
    }

# Check whether an order is delivered and still within the exchange time window.
# Exchange routes use this result before accepting a customer's request.
def return_eligibility(order):
    if order.status != 'Delivered':
        return False
    delivered_at = order.delivered_at or order.created_at
    if not delivered_at:
        return False
    delivered_ist = to_ist(delivered_at)
    return now_ist() <= delivered_ist + datetime.timedelta(days=RETURN_WINDOW_DAYS)

# Find the newest non-rejected exchange request for an order or one order line.
# Exchange eligibility checks use it to prevent overlapping active requests.
def active_return_request(order_id, line_index=None):
    active_list = ReturnRequest.query.filter(
        ReturnRequest.order_id == order_id,
        ReturnRequest.status != 'Rejected'
    ).order_by(ReturnRequest.created_at.desc()).all()
    if line_index is None:
        return active_list[0] if active_list else None
    for rr in active_list:
        if rr.order_line_index == line_index or rr.order_line_index is None:
            return rr
    return None

# Return order-line positions that can start a new exchange request.
# It excludes lines with an active request and returns an empty list if the order
# is not eligible or has an older order-wide request.
def eligible_exchange_line_indices(order, active_requests=None):
    """Return 0-based indices of order.items eligible for a new exchange request."""
    if not order or not return_eligibility(order):
        return []
    items = list(order.items or [])
    if not items:
        return []
    if active_requests is None:
        active_list = ReturnRequest.query.filter(
            ReturnRequest.order_id == order.id,
            ReturnRequest.status != 'Rejected'
        ).all()
    else:
        active_list = [rr for rr in active_requests if rr.status != 'Rejected']
    if any(rr.order_line_index is None for rr in active_list):
        return []
    blocked = {rr.order_line_index for rr in active_list if rr.order_line_index is not None}
    return [idx for idx in range(len(items)) if idx not in blocked]

# Compare the saved original line price with today's replacement product price.
# Return both amounts, any extra due, and same-product or cheaper-item flags.
# Exchange quote and request handlers use this; it does not save database changes.
def calculate_exchange_amounts(order, line_index, quantity, replacement_product):
    """
    Single server-side price & difference calculation for a product exchange.
    Uses unit_price_paid from the order-line snapshot and live effective_price(replacement)
    (never applying multi-item discounts to replacements).
    """
    items = list(order.items or [])
    if line_index < 0 or line_index >= len(items):
        raise ValueError("Selected order item does not exist.")
    line = items[line_index]
    line_qty = max(1, int(line.get('qty', 1)))
    qty_int = int(quantity)
    if qty_int < 1 or qty_int > line_qty:
        raise ValueError(f"Quantity must be between 1 and {line_qty}.")

    snap = get_order_item_snapshot(line)
    unit_paid = Decimal(str(snap['unit_price_paid']))
    original_amount = (unit_paid * Decimal(qty_int)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    eff = effective_price(replacement_product)
    replacement_unit = Decimal(str(eff.final_price))
    replacement_amount = (replacement_unit * Decimal(qty_int)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    orig_pid = line.get('id')
    is_same_product = (
        orig_pid is not None
        and replacement_product is not None
        and int(orig_pid) == int(replacement_product.id)
    )
    if is_same_product:
        difference_due = Decimal('0.00')
    else:
        difference_due = max(Decimal('0.00'), replacement_amount - original_amount).quantize(
            Decimal('0.01'), rounding=ROUND_HALF_UP
        )
    is_cheaper = (not is_same_product) and (replacement_amount < original_amount)
    return {
        'original_amount': original_amount,
        'replacement_amount': replacement_amount,
        'difference_due': difference_due,
        'is_same_product': is_same_product,
        'is_cheaper': is_cheaper,
        'original_unit_price': float(unit_paid),
        'replacement_unit_price': int(eff.final_price),
    }

# Check order ownership, timing, line, quantity, and replacement stock on the server.
# It returns an HTTP-style error and message, or the selected line and product.
# Exchange request routes call it before changing stock or creating a request.
def validate_exchange_eligibility(order, user_id, line_index, quantity, replacement_product_id):
    """
    Validate all server-side eligibility rules for an exchange request.
    Returns (error_code, error_message, line_dict, replacement_product).
    """
    if not order:
        return 404, "Order not found.", None, None
    if order.user_id != user_id:
        return 403, "You are not authorized to access this order.", None, None
    if order.status != 'Delivered' or not return_eligibility(order):
        return 400, "This order is not eligible for an exchange.", None, None

    items = list(order.items or [])
    if line_index is None or line_index < 0 or line_index >= len(items):
        return 400, "Selected order line was not found.", None, None

    if active_return_request(order.id, line_index=line_index):
        return 400, "This order item already has an active exchange request.", None, None

    line = items[line_index]
    line_qty = max(1, int(line.get('qty', 1)))
    if quantity is None or quantity < 1 or quantity > line_qty:
        return 400, f"Quantity must be between 1 and {line_qty}.", None, None

    if replacement_product_id is None:
        return 400, "Please choose a valid replacement product.", None, None

    replacement = Product.query.get(replacement_product_id)
    if not replacement or not replacement.is_active:
        return 400, "Selected replacement product is not available.", None, None

    if replacement.stock is not None and replacement.stock < quantity:
        return 400, f"Selected replacement product does not have enough stock ({replacement.stock} available).", None, None

    return None, None, line, replacement

# Normalize one customer exchange photo to JPEG using the shared image validator.
# Exchange request upload handling calls this and receives bytes plus MIME type.
def process_return_photo(upload):
    return process_uploaded_image(upload, max_dim=1200, output_format='JPEG', quality=85, require_ext=False)

# Allow staff/admin or the request's owning customer to view its exchange photos.
# Photo-serving routes use the current session to make this access decision.
def return_photo_access_allowed(return_request):
    return (
        session.get('user_role') in ('staff', 'admin')
        or return_request.user_id == session.get('user_id')
    )

# Check whether the user has an order line for the product being reviewed.
# Review submission uses this order-history lookup to verify purchase eligibility.
def review_is_verified(user_id, product_id):
    orders = Order.query.filter_by(user_id=user_id).all()
    return any(
        any(item.get('id') == product_id for item in (order.items or []))
        for order in orders
    )


# Resolve purchase verification for a rendered set of reviews using one order query.
def verified_review_pairs(reviews):
    if not reviews:
        return set()
    user_ids = {review.user_id for review in reviews}
    purchased_products_by_user = defaultdict(set)
    if user_ids:
        order_lines = db.session.query(Order.user_id, Order.items).filter(
            Order.user_id.in_(user_ids)
        ).all()
        for user_id, items in order_lines:
            for item in items or []:
                product_id = item.get('id')
                if product_id is not None:
                    purchased_products_by_user[user_id].add(product_id)
    return {
        (review.user_id, review.product_id)
        for review in reviews
        if review.product_id in purchased_products_by_user.get(review.user_id, set())
    }


# Serve the site's favicon to any visitor.
# GET /favicon.ico is public and reads the file from Flask's static directory.
@app.route('/favicon.ico')
def favicon():
    return app.send_static_file('favicon.ico')

# Serve a database-stored product image with an ETag for browser caching.
# GET /media/product/<image_id> is public; the Terms gate exempts /media paths.
@app.route('/media/product/<int:image_id>')
def serve_product_image(image_id):
    """Serve permanently persisted product images from the database."""
    img_row = ProductImage.query.get_or_404(image_id)
    etag = f'"product-img-{img_row.id}-{img_row.byte_size}"'
    if request.headers.get('If-None-Match') == etag:
        resp = make_response(b'', 304)
        resp.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
        resp.headers['ETag'] = etag
        return resp
    resp = make_response(img_row.data)
    resp.mimetype = img_row.content_type
    resp.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
    resp.headers['ETag'] = etag
    return resp

# Home page
# Render the public storefront homepage with featured products and review ratings.
# GET / is public; the route supplies the template's product and rating data.
@app.route('/')
def home():
    featured_products = get_featured_products(limit=6)
    ratings = product_rating_map([product.id for product in featured_products])
    return render_template("home.html", featured_products=featured_products, ratings=ratings)

# List active event-offer products and the event selected for the banner.
# GET /offers is public and renders eligible products with their visible ratings.
@app.route('/offers')
def offers():
    """Festive offers page listing eligible products across currently active live events."""
    live = get_live_events()
    banner_event = get_active_banner_event()
    products = []
    if live:
        eligible_ids = set()
        for ev in live:
            eligible_ids.update(ev.product_ids)
        if eligible_ids:
            products = (
                Product.query
                .filter(
                    Product.id.in_(eligible_ids),
                    Product.is_premium.is_(False),
                    Product.is_active.is_(True),
                )
                .order_by(Product.id.asc())
                .all()
            )
    ratings = product_rating_map([p.id for p in products])
    return render_template('offers.html', products=products, live_events=live, active_banner_event=banner_event, ratings=ratings)

# --- GOOGLE OAUTH AUTHENTICATION ROUTES ---

# Start Google OAuth sign-in by redirecting the browser to Google's consent page.
# GET /auth/google is a public sign-in entry point after Terms acceptance.
@app.route('/auth/google')
def auth_google():
    """Redirect user to Google OAuth consent screen."""
    redirect_uri = url_for('auth_google_callback', _external=True)
    return oauth.google.authorize_redirect(redirect_uri)

# Complete Google OAuth sign-in, link or create a local user, and set session data.
# GET /auth/google/callback is a public provider callback; Terms gating may redirect
# an unaccepted visitor back through the acceptance page before sign-in completes.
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
    session.permanent = True
    session['user_id'] = user.id
    session['user_name'] = user.name
    session['user_role'] = user.role
    flash(f"Welcome, {user.name}!", "success")
    return redirect(url_for('home'))

# Show the shared Google sign-in page for both account entry paths.
# GET /login and GET /register are public; signed-in users go back to the home page.
# Single login / register entry point pointing to Google OAuth
@app.route('/login')
@app.route('/register')
def login():
    if session.get('user_id'):
        return redirect(url_for('home'))
    return render_template("login.html")

# End the current browser session while preserving its Terms acceptance version.
# POST /logout can be submitted by any session and redirects to the home page.
# Logout: clears session and returns to home.
@app.route('/logout', methods=['POST'])
def logout():
    terms_version = session.get('terms_version')
    session.clear()
    if terms_version:
        session['terms_version'] = terms_version
    flash("Logged out successfully.", "info")
    return redirect(url_for('home'))

# List active products for the category in the URL.
# GET /category/<category> is public and redirects home when the category is empty.
# Category view: show products in a given category.
@app.route('/category/<string:category>')
def category_view(category):
    products = (
        Product.query
        .filter(
            db.func.lower(Product.category) == category.lower(),
            Product.is_active.is_(True),
        )
        .order_by(Product.id)
        .all()
    )
    if not products:
        flash("Category not found.", "danger")
        return redirect(url_for('home'))
    ratings = product_rating_map([product.id for product in products])
    return render_template("products.html", category=category, products=products, ratings=ratings)

# Show one active product with visible reviews and rating details.
# GET /product/<pid> is public; staff and admins can also inspect inactive products.
@app.route('/product/<int:pid>')
def product_detail(pid):
    product = get_product_by_id(pid)
    if not product or (not product.is_active and session.get('user_role') not in ('staff', 'admin')):
        abort(404)
    
    needs_sizing = True
    if product.brand == 'Sarees' or product.category.lower() == 'watches':
        needs_sizing = False
    
    rating = product_rating_map([product.id]).get(product.id, {'average': 0, 'count': 0})
    breakdown_counts = dict(
        db.session.query(ProductReview.rating, db.func.count(ProductReview.id))
        .filter_by(product_id=product.id, is_visible=True)
        .group_by(ProductReview.rating)
        .all()
    )
    breakdown = {value: breakdown_counts.get(value, 0) for value in range(5, 0, -1)}
    page = request.args.get('page', 1, type=int)
    reviews = (
        ProductReview.query
        .options(joinedload(ProductReview.user))
        .filter_by(product_id=product.id, is_visible=True)
        .order_by(ProductReview.created_at.desc())
        .paginate(page=max(page, 1), per_page=10, error_out=False)
    )
    verified_reviews = verified_review_pairs(reviews.items)
    review_by_user = None
    if session.get('user_id'):
        review_by_user = ProductReview.query.filter_by(
            product_id=product.id, user_id=session['user_id']
        ).first()
    return render_template(
        "product_detail.html", product=product, needs_sizing=needs_sizing,
        rating=rating, breakdown=breakdown, reviews=reviews,
        review_by_user=review_by_user, verified_reviews=verified_reviews
    )

# Save or update the signed-in customer's rating and comment for an active product.
# POST /product/<pid>/review requires sign-in; the route redirects back to the product.
@app.route('/product/<int:pid>/review', methods=['POST'])
def submit_product_review(pid):
    if 'user_id' not in session:
        flash("Please sign in to write a review.", "warning")
        return redirect(url_for('product_detail', pid=pid))
    product = Product.query.filter(Product.id == pid, Product.is_active.is_(True)).first_or_404()
    try:
        rating = int(request.form.get('rating', '0'))
    except ValueError:
        rating = 0
    comment = request.form.get('comment', '').strip()
    if rating not in range(1, 6):
        flash("Please choose a rating from 1 to 5 stars.", "warning")
        return redirect(url_for('product_detail', pid=product.id))
    if len(comment) > 1000:
        flash("Review comments must be 1000 characters or fewer.", "warning")
        return redirect(url_for('product_detail', pid=product.id))
    review = ProductReview.query.filter_by(
        product_id=product.id, user_id=session['user_id']
    ).first()
    if review:
        review.rating = rating
        review.comment = comment or None
        review.updated_at = datetime.datetime.utcnow()
    else:
        db.session.add(ProductReview(
            product_id=product.id, user_id=session['user_id'],
            rating=rating, comment=comment or None
        ))
    db.session.commit()
    flash("Your review has been saved.", "success")
    return redirect(url_for('product_detail', pid=product.id))

# Add product to cart by ID.
# POST /add_to_cart/<pid> requires sign-in and a valid product/size selection.
# It reprices the session cart and flashes any stock or offer notices.
@app.route('/add_to_cart/<int:pid>', methods=['POST'])
def add_to_cart(pid):
    # Require login
    if 'user_id' not in session:
        flash("Please log in to add items to your cart.", "warning")
        return redirect(url_for('login'))

    product = get_product_by_id(pid)
    if not product or not product.is_active:
        flash("This product is no longer available.", "warning")
        return redirect(url_for('home'))

    if product.stock is not None and product.stock <= 0:
        flash(f"Sorry, '{product.name}' is currently out of stock.", "warning")
        return redirect(url_for('product_detail', pid=pid))

    size = request.form.get('size')
    
    needs_sizing = True
    if product.brand == 'Sarees' or product.category.lower() == 'watches':
        needs_sizing = False
        size = None
        
    if needs_sizing and not size:
        flash("Please select a size.", "warning")
        return redirect(url_for('product_detail', pid=pid))

    cart = session.get('cart', [])

    if product.stock is not None:
        current_pid_qty = sum(
            max(1, int(it.get('qty', 1))) for it in cart if it.get('id') == product.id
        )
        if current_pid_qty + 1 > product.stock:
            flash(
                f"Only {product.stock} unit(s) of '{product.name}' are available and you already have {current_pid_qty} in your cart.",
                "warning",
            )
            return redirect(request.referrer or url_for('view_cart'))

    eff_add = effective_price(product)
    # If product already in cart with same size, increase qty.
    for item in cart:
        if item['id'] == pid and item.get('size') == size:
            item['qty'] = max(1, int(item.get('qty', 1))) + 1
            break
    else:
        # Otherwise, add new entry with current event snapshot so expiration can be detected.
        cart.append({
            "id": product.id,
            "name": product.name,
            "price": eff_add.final_price,
            "unit_price_paid": eff_add.final_price,
            "original_price": eff_add.original_price,
            "discount_percent": eff_add.discount_percent,
            "multi_item_discount_percent": 0.0,
            "event_id": eff_add.event.id if eff_add.event else None,
            "event_name": eff_add.event.name if eff_add.event else None,
            "qty": 1,
            "size": size
        })
    pricing = calculate_cart_pricing(cart)
    for notice in pricing['notices']:
        flash(notice, "warning")
    session['cart'] = pricing['items']
    flash(f"Added {product.name} to cart.", "success")
    return redirect(url_for('view_cart'))

# Cart page: shows items, subtotal, discount, and final total.
# GET /cart requires sign-in and renders the repriced cart and any gift information.
@app.route('/cart')
def view_cart():
    # Require login before showing cart
    if 'user_id' not in session:
        flash("Please log in to view your cart.", "warning")
        return redirect(url_for('login'))

    raw_cart = session.get('cart', [])
    pricing = calculate_cart_pricing(raw_cart)
    for notice in pricing['notices']:
        flash(notice, "warning")

    cart = pricing['items']
    session['cart'] = cart
    gift_info = get_gift_cart_summary(pricing['final_total']) if cart else None

    recommended_products = []
    ratings = {}
    if not cart:
        exclude_ids = [item.get('id') for item in cart if item.get('id')]
        recommended_products = get_recommended_products(exclude_ids=exclude_ids, limit=8)
        ratings = product_rating_map([p.id for p in recommended_products])

    return render_template(
        "cart.html",
        cart=cart,
        pricing=pricing,
        gift_info=gift_info,
        subtotal=pricing['original_subtotal'],
        discount=pricing['total_savings'],
        final_total=pricing['final_total'],
        recommended_products=recommended_products,
        ratings=ratings
    )
# Update quantity of a cart item.
# POST /update_qty/<pid> updates a matching item in the current browser cart.
# The route does not require a signed-in user and redirects to the cart page.
@app.route('/update_qty/<int:pid>', methods=['POST'])
def update_qty(pid):
    try:
        qty = int(request.form.get('qty', 1))
    except (TypeError, ValueError):
        qty = 1
    target_size = request.form.get('size')
    cart = session.get('cart', [])

    for item in cart:
        if item['id'] == pid and (target_size is None or item.get('size') == target_size):
            item['qty'] = max(1, qty)  # Prevent zero or negative qty.
            if target_size is not None:
                break
    pricing = calculate_cart_pricing(cart)
    for notice in pricing['notices']:
        flash(notice, "warning")
    session['cart'] = pricing['items']
    if not pricing['stock_changed']:
        flash("Quantity updated.", "success")
    return redirect(url_for('view_cart'))

# Checkout: process order
# GET /checkout displays a validated cart; POST /checkout creates the order.
# Both methods require sign-in and valid shipping details for a successful purchase.
# The POST may update product and gift stock and stores the order in the database.
@app.route('/checkout', methods=['GET', 'POST'])
def checkout():
    if 'user_id' not in session:
        flash("Please log in to checkout.", "warning")
        return redirect(url_for('login'))
        
    raw_cart = session.get('cart', [])
    pricing = calculate_cart_pricing(raw_cart)
    cart = pricing['items']

    if request.method == 'GET':
        for notice in pricing['notices']:
            flash(notice, "warning")
        session['cart'] = cart
        if not cart:
            flash("Your cart is empty.", "warning")
            return redirect(url_for('home'))
        gift_info = get_gift_cart_summary(pricing['final_total'])
        return render_template(
            "checkout.html",
            cart=cart,
            pricing=pricing,
            gift_info=gift_info,
            gift_view=gift_info['gift_view'],
            final_total=pricing['final_total']
        )

    # POST /checkout: if cart stock/availability changed before locking, fail whole order & keep cart intact
    if not raw_cart:
        flash("Your cart is empty.", "warning")
        return redirect(url_for('home'))

    gift_info = get_gift_cart_summary(pricing['final_total'])
    gift_view = gift_info['gift_view']
    matched_tier = gift_info['current_tier']

    if pricing['stock_changed'] or not cart:
        for notice in pricing['notices']:
            flash(notice, "warning")
        flash(
            "Your order was not placed because item stock or availability changed. Your cart has been left intact.",
            "danger",
        )
        session['cart'] = raw_cart
        return render_template(
            "checkout.html",
            cart=cart if cart else raw_cart,
            pricing=pricing,
            gift_info=gift_info,
            gift_view=gift_view,
            final_total=pricing['final_total']
        ), 409

    for notice in pricing['notices']:
        flash(notice, "warning")
    session['cart'] = cart

    if request.method == 'POST':
        phone = request.form.get('phone', '').strip()
        address = request.form.get('address', '').strip()
        
        if not phone or not address:
            flash("Shipping details are required.", "warning")
            return render_template(
                "checkout.html",
                cart=cart,
                pricing=pricing,
                gift_info=gift_info,
                gift_view=gift_view,
                final_total=pricing['final_total']
            )

        selected_choice_items = []
        if gift_view:
            for grp in gift_view['choice_groups']:
                if not grp['in_stock_items']:
                    continue
                raw_choice = request.form.get(grp['field_name'], '').strip()
                try:
                    choice_id = int(raw_choice)
                except (TypeError, ValueError):
                    flash(f"Please choose a complimentary gift option for {grp['group'].replace('_', ' ')}.", "warning")
                    return render_template(
                        "checkout.html",
                        cart=cart,
                        pricing=pricing,
                        gift_info=gift_info,
                        gift_view=gift_view,
                        final_total=pricing['final_total']
                    ), 400
                valid_by_id = {it.id: it for it in grp['items']}
                chosen_item = valid_by_id.get(choice_id)
                if not chosen_item:
                    flash("Invalid complimentary gift selection. Please select from the available options.", "danger")
                    return render_template(
                        "checkout.html",
                        cart=cart,
                        pricing=pricing,
                        gift_info=gift_info,
                        gift_view=gift_view,
                        final_total=pricing['final_total']
                    ), 400
                selected_choice_items.append(chosen_item)

        user = User.query.get(session['user_id'])
        
        # Transaction start: atomic per-product stock check/decrement + order creation + gift stock decrement
        qty_by_product = {}
        name_by_product = {}
        for item in cart:
            pid = item['id']
            qty_by_product[pid] = qty_by_product.get(pid, 0) + max(1, int(item.get('qty', 1)))
            name_by_product[pid] = item.get('name') or f"Product #{pid}"

        for pid, qty in sorted(qty_by_product.items()):
            rows_updated = (
                db.session.query(Product)
                .filter(
                    Product.id == pid,
                    Product.is_active.is_(True),
                    or_(Product.stock.is_(None), Product.stock >= qty),
                )
                .update(
                    {
                        Product.stock: db.case(
                            (Product.stock.is_(None), null()),
                            else_=Product.stock - qty,
                        )
                    },
                    synchronize_session=False,
                )
            )
            if rows_updated != 1:
                db.session.rollback()
                flash(
                    f"Sorry, '{name_by_product[pid]}' ran out of stock or has insufficient quantity. "
                    "Your order was not placed and your cart has been kept intact.",
                    "danger",
                )
                return render_template(
                    "checkout.html",
                    cart=cart,
                    pricing=pricing,
                    gift_info=gift_info,
                    gift_view=gift_view,
                    final_total=pricing['final_total']
                ), 409

        order = Order(
            user_id=user.id,
            customer_name=user.name,
            customer_email=user.email,
            customer_phone=phone,
            shipping_address=address,
            total_amount=pricing['final_total'],
            status='Pending',
            items=cart,
            product_stock_restored=False,
            status_history=[{'status': 'Pending', 'timestamp': now_ist().strftime('%Y-%m-%d %H:%M:%S IST')}]
        )
        db.session.add(order)
        db.session.flush()

        stock_changed = False
        if matched_tier and gift_view:
            items_to_award = list(gift_view['fixed_items']) + selected_choice_items
            for out_fixed in gift_view['out_of_stock_fixed']:
                flash(f"Note: Complimentary gift '{out_fixed.name}' is currently out of stock and could not be included (while stocks last).", "info")
            for grp in gift_view['choice_groups']:
                if not grp['in_stock_items'] and grp['out_of_stock_items']:
                    names = " / ".join(it.name for it in grp['out_of_stock_items'])
                    flash(f"Note: Complimentary gift options ({names}) are currently out of stock and could not be included (while stocks last).", "info")

            for g_item in items_to_award:
                if g_item.stock is None:
                    db.session.add(OrderGift(
                        order_id=order.id,
                        gift_tier_item_id=g_item.id,
                        tier_name=matched_tier.name,
                        item_name=g_item.name,
                        quantity=g_item.quantity,
                        stock_restored=False,
                    ))
                else:
                    rows_updated = (
                        db.session.query(GiftTierItem)
                        .filter(
                            GiftTierItem.id == g_item.id,
                            GiftTierItem.stock.isnot(None),
                            GiftTierItem.stock >= g_item.quantity,
                        )
                        .update(
                            {GiftTierItem.stock: GiftTierItem.stock - g_item.quantity},
                            synchronize_session=False,
                        )
                    )
                    if rows_updated == 1:
                        stock_changed = True
                        db.session.add(OrderGift(
                            order_id=order.id,
                            gift_tier_item_id=g_item.id,
                            tier_name=matched_tier.name,
                            item_name=g_item.name,
                            quantity=g_item.quantity,
                            stock_restored=False,
                        ))
                    else:
                        flash(f"Note: Complimentary gift '{g_item.name}' just went out of stock and could not be included (while stocks last).", "info")

        db.session.commit()
        if stock_changed:
            clear_gift_tier_cache()
        
        session['cart'] = []
        session['order_success_id'] = order.id
        return redirect(url_for('order_success'))
        
    return render_template(
        "checkout.html",
        cart=cart,
        pricing=pricing,
        gift_info=gift_info,
        gift_view=gift_view,
        final_total=pricing['final_total']
    )

# Order success confirmation page (shows once per order)
# GET /order-success requires sign-in and consumes the one-time order ID in session.
# It renders the confirmation only for the current customer, then returns to orders.
@app.route('/order-success')
def order_success():
    if 'user_id' not in session:
        flash("Please log in to view your order confirmation.", "warning")
        return redirect(url_for('login'))
        
    order_id = session.pop('order_success_id', None)
    if not order_id:
        # If user refreshes or visits directly, redirect to normal past orders
        return redirect(url_for('my_orders'))
        
    order = Order.query.options(joinedload(Order.gifts)).filter_by(id=order_id, user_id=session['user_id']).first()
    if not order:
        return redirect(url_for('my_orders'))
        
    return render_template("order_success.html", order=order)

# Show the public physical-store information page.
# GET /offline-store is available to any visitor.
# Offline store info page.
@app.route('/offline-store')
def offline_store():
    return render_template("offline_store.html")

# Show the public exchange and return policy page.
# GET /return-policy is available to any visitor.
@app.route('/return-policy')
def return_policy():
    return render_template("return_policy.html")

# Display the feedback form or save a signed-in user's submitted feedback.
# GET and POST /feedback require sign-in; a successful POST creates a Feedback row.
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

# List active menswear brands for public browsing.
# GET /menswear queries brand names and renders the department page.
# Menswear landing page: shows list of brands.
@app.route('/menswear')
def menswear():
    brands = [
        b[0] for b in db.session.query(Product.brand)
        .filter(db.func.lower(Product.category) == 'menswear', Product.is_active.is_(True))
        .group_by(Product.brand)
        .order_by(db.func.min(Product.id))
        .all()
    ]
    return render_template("menswear.html", brands=brands)

# Show active products for one menswear brand to public visitors.
# GET /menswear/<brand> supplies products and ratings or redirects to the brand list.
@app.route('/menswear/<string:brand>')
def menswear_brand(brand):
    # Show products for a specific menswear brand
    items = (
        Product.query
        .filter(
            db.func.lower(Product.category) == 'menswear',
            Product.brand == brand,
            Product.is_active.is_(True),
        )
        .order_by(Product.id)
        .all()
    )
    if items:
        return render_template("brand.html", brand=brand, products=items,
                               ratings=product_rating_map([item.id for item in items]))
    else:
        flash("Brand not found", "warning")
        return redirect(url_for('menswear'))

# List active womenswear brands for public browsing.
# GET /womenswear queries brand names and renders the department page.
@app.route('/womenswear')
def womenswear():
    brands = [
        b[0] for b in db.session.query(Product.brand)
        .filter(db.func.lower(Product.category) == 'womenswear', Product.is_active.is_(True))
        .group_by(Product.brand)
        .order_by(db.func.min(Product.id))
        .all()
    ]
    return render_template("womenswear.html", brands=brands)

# Show active products and ratings for one public womenswear brand page.
# GET /womenswear/<brand> redirects to the department page when no products match.
@app.route('/womenswear/<string:brand>')
def womenswear_brand(brand):
    # Show products for a specific womenswear brand
    items = (
        Product.query
        .filter(
            db.func.lower(Product.category) == 'womenswear',
            Product.brand == brand,
            Product.is_active.is_(True),
        )
        .order_by(Product.id)
        .all()
    )
    if items:
        return render_template("womenswear_brand.html", brand=brand, items=items,
                               ratings=product_rating_map([item.id for item in items]))
    else:
        flash("Brand not found", "warning")
        return redirect(url_for('womenswear'))

# List active kidswear brands, including the legacy Children Wear category.
# GET /kidswear is public and renders the department page.
@app.route('/kidswear')
def kidswear():
    brands = [
        b[0] for b in db.session.query(Product.brand)
        .filter(Product.category.in_(['Kidswear', 'Children Wear']), Product.is_active.is_(True))
        .group_by(Product.brand)
        .order_by(db.func.min(Product.id))
        .all()
    ]
    return render_template("kidswear.html", brands=brands)

# Show active products and ratings for one public kidswear brand page.
# GET /kidswear/<brand> redirects to the department page when no products match.
@app.route('/kidswear/<string:brand>')
def kidswear_brand(brand):
    # Show products for a specific kidswear brand
    items = (
        Product.query
        .filter(
            Product.category.in_(['Kidswear', 'Children Wear']),
            Product.brand == brand,
            Product.is_active.is_(True),
        )
        .order_by(Product.id)
        .all()
    )
    if items:
        return render_template("kidswear_brand.html", brand=brand, items=items,
                               ratings=product_rating_map([item.id for item in items]))
    else:
        flash("Brand not found", "warning")
        return redirect(url_for('kidswear'))

# List active watch brands for public browsing.
# GET /watches queries brand names and renders the department page.
@app.route('/watches')
def watches():
    brands = [
        b[0] for b in db.session.query(Product.brand)
        .filter(db.func.lower(Product.category) == 'watches', Product.is_active.is_(True))
        .group_by(Product.brand)
        .order_by(db.func.min(Product.id))
        .all()
    ]
    return render_template("watches.html", brands=brands)

# Show active products and ratings for one public watch brand page.
# GET /watches/<brand> redirects to the department page when no products match.
@app.route('/watches/<string:brand>')
def watches_brand(brand):
    # Show products for a specific watches brand
    items = (
        Product.query
        .filter(
            db.func.lower(Product.category) == 'watches',
            Product.brand == brand,
            Product.is_active.is_(True),
        )
        .order_by(Product.id)
        .all()
    )
    if items:
        return render_template("watches_brand.html", brand=brand, products=items,
                               ratings=product_rating_map([item.id for item in items]))
    else:
        flash("Brand not found", "warning")
        return redirect(url_for('watches'))

# Share the current user, review helper, exchange eligibility, and request count
# with templates; Flask runs this while rendering each page.
@app.context_processor
def inject_user():
    return dict(
        user_name=session.get("user_name", "Guest"),
        user_role=session.get("user_role", "customer"),
        review_is_verified=review_is_verified,
        return_eligibility=return_eligibility,
        requested_returns_count=ReturnRequest.query.filter_by(status='Requested').count()
    )

# Show the signed-in customer's orders, exchange requests, and eligible products.
# GET /my-orders requires sign-in and supplies the history template with display data.
@app.route('/my-orders')
def my_orders():
    if 'user_id' not in session:
        flash("Please log in to view orders.", "warning")
        return redirect(url_for('login'))
    orders = (
        Order.query
        .options(
            joinedload(Order.gifts),
            joinedload(Order.return_requests).joinedload(ReturnRequest.exchange_product),
            joinedload(Order.return_requests).joinedload(ReturnRequest.photos),
        )
        .filter_by(user_id=session['user_id'])
        .order_by(Order.id.desc())
        .all()
    )
    eligible_lines_by_order = {
        order.id: eligible_exchange_line_indices(order, active_requests=order.return_requests)
        for order in orders
    }
    requests_by_order = {}
    return_requests = {}
    latest_return_requests = {}
    return_photos = {}
    for order in orders:
        sorted_reqs = sorted(
            order.return_requests,
            key=lambda rr: (rr.created_at or datetime.datetime.min, rr.id),
            reverse=True,
        )
        requests_by_order[order.id] = sorted_reqs
        return_requests[order.id] = next((rr for rr in sorted_reqs if rr.status != 'Rejected'), None)
        latest_return_requests[order.id] = sorted_reqs[0] if sorted_reqs else None
        return_photos[order.id] = [photo for rr in order.return_requests for photo in rr.photos]

    exchange_products = (
        Product.query
        .filter(
            Product.is_active.is_(True),
            or_(Product.stock.is_(None), Product.stock >= 1),
        )
        .order_by(Product.name.asc())
        .all()
    )
    exchange_product_choices = [
        {
            "id": p.id,
            "name": p.name,
            "category": p.category,
            "brand": p.brand,
            "price": effective_price(p).final_price,
            "stock": p.stock,
        }
        for p in exchange_products
    ]
    return render_template(
        "my_orders.html",
        orders=orders,
        return_requests=return_requests,
        latest_return_requests=latest_return_requests,
        return_photos=return_photos,
        eligible_lines_by_order=eligible_lines_by_order,
        requests_by_order=requests_by_order,
        exchange_product_choices=exchange_product_choices,
        normalize_return_status=normalize_return_status,
    )

# Return a server-calculated exchange price quote as JSON.
# GET /exchange/quote requires sign-in and verifies that the order belongs to them.
@app.route('/exchange/quote')
def exchange_quote():
    if 'user_id' not in session:
        return jsonify({"error": "Authentication required."}), 401
    order_id = request.args.get('order_id', type=int)
    line_index = request.args.get('line_index', type=int)
    qty_raw = request.args.get('quantity', '1')
    try:
        quantity = int(qty_raw)
    except (TypeError, ValueError):
        return jsonify({"error": "Quantity must be a whole number."}), 400

    order = Order.query.get(order_id) if order_id is not None else None
    if not order:
        return jsonify({"error": "Order not found."}), 404

    replacement_mode = request.args.get('replacement_mode', '').strip().lower()
    rep_id = request.args.get('replacement_product_id', type=int) or request.args.get('exchange_product_id', type=int)
    if replacement_mode == 'same' and line_index is not None and 0 <= line_index < len(order.items or []):
        rep_id = (order.items or [])[line_index].get('id')

    err_code, err_msg, line, replacement = validate_exchange_eligibility(
        order, session['user_id'], line_index, quantity, rep_id
    )
    if err_code:
        return jsonify({"error": err_msg}), err_code

    quote = calculate_exchange_amounts(order, line_index, quantity, replacement)
    return jsonify({
        "original_amount": float(quote['original_amount']),
        "replacement_amount": float(quote['replacement_amount']),
        "difference_due": float(quote['difference_due']),
        "is_same_product": quote['is_same_product'],
        "is_cheaper": quote['is_cheaper'],
        "requires_acknowledgement": quote['is_cheaper'],
        "replacement_name": replacement.name,
        "replacement_stock": replacement.stock,
    })

# Submit an exchange request, optional photos, and the customer's replacement choice.
# POST /orders/<order_id>/return requires the signed-in owner of the order.
# It validates prices and stock on the server before saving the request and photos.
@app.route('/orders/<int:order_id>/return', methods=['POST'])
def create_return_request(order_id):
    if 'user_id' not in session:
        return render_template('admin_403.html'), 403
    order = Order.query.get_or_404(order_id)
    if order.user_id != session['user_id']:
        return render_template('admin_403.html'), 403

    items = list(order.items or [])
    raw_line_idx = request.form.get('order_line_index')
    if raw_line_idx is None or str(raw_line_idx).strip() == '':
        line_index = 0 if len(items) == 1 else None
    else:
        try:
            line_index = int(raw_line_idx)
        except (TypeError, ValueError):
            line_index = None

    raw_qty = request.form.get('quantity')
    if raw_qty is None or str(raw_qty).strip() == '':
        quantity = 1
    else:
        try:
            quantity = int(raw_qty)
        except (TypeError, ValueError):
            quantity = None

    reason = request.form.get('reason', '').strip()
    if reason not in RETURN_REASONS:
        flash("Please select a valid exchange reason.", "warning")
        return redirect(url_for('my_orders'))

    replacement_mode = request.form.get('replacement_mode', '').strip().lower()
    raw_rep_id = request.form.get('exchange_product_id') or request.form.get('replacement_product_id')
    if raw_rep_id is not None and str(raw_rep_id).strip() != '':
        try:
            explicit_rep_id = int(raw_rep_id)
        except (TypeError, ValueError):
            flash("Please choose a valid replacement product.", "warning")
            return redirect(url_for('my_orders'))
    else:
        explicit_rep_id = None

    if replacement_mode == 'same':
        rep_id = items[line_index].get('id') if (line_index is not None and 0 <= line_index < len(items)) else None
    elif replacement_mode == 'other':
        rep_id = explicit_rep_id
    elif explicit_rep_id is not None:
        rep_id = explicit_rep_id
    else:
        # Default replacement for damaged/defective/wrong item or minimal single-item submission is the same product
        rep_id = items[line_index].get('id') if (line_index is not None and 0 <= line_index < len(items)) else None

    err_code, err_msg, line, replacement = validate_exchange_eligibility(
        order, session['user_id'], line_index, quantity, rep_id
    )
    if err_code:
        flash(err_msg, "danger" if err_code == 403 or "not eligible" in err_msg.lower() else "warning")
        return redirect(url_for('my_orders'))

    details = request.form.get('details', '').strip()
    exchange_note = request.form.get('exchange_note', '').strip()
    if len(details) > 1000:
        flash("Exchange details must be 1000 characters or fewer.", "warning")
        return redirect(url_for('my_orders'))
    if len(exchange_note) > 1000:
        flash("Exchange notes must be 1000 characters or fewer.", "warning")
        return redirect(url_for('my_orders'))

    photos = [photo for photo in request.files.getlist('photos') if photo and photo.filename]
    if len(photos) > RETURN_PHOTO_MAX_COUNT:
        flash("You can attach up to 3 photos.", "warning")
        return redirect(url_for('my_orders'))
    if reason in ('defective/damaged', 'wrong item') and not photos:
        flash("At least one photo is required for defective/damaged or wrong item exchanges.", "warning")
        return redirect(url_for('my_orders'))

    # Server recomputes all amounts independently; browser-submitted amounts are ignored
    amounts = calculate_exchange_amounts(order, line_index, quantity, replacement)
    if amounts['is_cheaper']:
        ack = request.form.get('no_refund_acknowledged', '').strip().lower()
        if ack not in ('1', 'true', 'yes', 'on'):
            flash("Please tick the acknowledgement confirming that the price difference is NOT refunded.", "warning")
            return redirect(url_for('my_orders'))

    processed_photos = []
    try:
        processed_photos = [process_return_photo(photo) for photo in photos]
    except ValueError as exc:
        flash(str(exc), "warning")
        return redirect(url_for('my_orders'))

    return_request = ReturnRequest(
        order_id=order.id,
        user_id=session['user_id'],
        order_line_index=line_index,
        quantity=quantity,
        exchange_product_id=replacement.id,
        exchange_note=exchange_note or None,
        original_amount=amounts['original_amount'],
        replacement_amount=amounts['replacement_amount'],
        difference_due=amounts['difference_due'],
        reason=reason,
        details=details or None,
        status='Requested',
    )
    db.session.add(return_request)
    db.session.flush()
    for data, content_type in processed_photos:
        db.session.add(ReturnPhoto(
            return_request_id=return_request.id,
            content_type=content_type,
            data=data,
            byte_size=len(data)
        ))
    db.session.commit()
    flash("Your exchange request has been submitted.", "success")
    return redirect(url_for('my_orders'))

# Serve one stored exchange photo to its customer or to staff/admin.
# GET /returns/<return_id>/photos/<photo_id> hides missing or unauthorized photos.
@app.route('/returns/<int:return_id>/photos/<int:photo_id>')
def serve_return_photo(return_id, photo_id):
    if 'user_id' not in session:
        abort(404)
    return_request = ReturnRequest.query.filter_by(id=return_id).first()
    if not return_request or not return_photo_access_allowed(return_request):
        abort(404)
    photo = ReturnPhoto.query.filter_by(
        id=photo_id, return_request_id=return_request.id
    ).first()
    if not photo:
        abort(404)
    response = send_file(
        io.BytesIO(photo.data),
        mimetype=photo.content_type,
        download_name=f"return-{return_id}-photo-{photo.id}.jpg",
        max_age=0,
    )
    response.headers['Cache-Control'] = 'no-store'
    return response

# Cancel an order owned by the signed-in customer while it is Pending or Processing.
# POST /orders/<order_id>/cancel restores tracked product and gift stock once.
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
        restored = restore_order_gift_stock(order)
        restore_order_product_stock(order)
        db.session.commit()
        if restored:
            clear_gift_tier_cache()
        flash("Order cancelled successfully.", "success")
    else:
        flash("Order cannot be cancelled at this stage.", "danger")
    return redirect(url_for('my_orders'))

# --- ADMIN DASHBOARD & ORDER MANAGEMENT ---

# Show orders, account counts, pending approvals, and feedback to an admin.
# GET /admin/dashboard is restricted by the admin_required decorator.
@app.route('/admin/dashboard')
@admin_required
def admin_dashboard():
    order_page = max(request.args.get('order_page', 1, type=int), 1)
    feedback_page = max(request.args.get('feedback_page', 1, type=int), 1)
    order_pagination = (
        Order.query.options(joinedload(Order.gifts))
        .order_by(Order.id.desc())
        .paginate(page=order_page, per_page=25, error_out=False)
    )
    user_count = User.query.count()
    staff_count = User.query.filter_by(role='staff').count()
    pending_approvals_count = (
        PendingProduct.query.filter_by(status='pending').count()
        + DeletionRequest.query.filter_by(status='Pending').count()
    )
    feedback_pagination = Feedback.query.order_by(
        Feedback.created_at.desc(), Feedback.id.desc()
    ).paginate(page=feedback_page, per_page=25, error_out=False)
    unread_feedback_count = Feedback.query.filter_by(status='Unread').count()
    return render_template(
        "admin_dashboard.html",
        orders=order_pagination.items,
        order_pagination=order_pagination,
        user_count=user_count,
        staff_count=staff_count,
        pending_approvals_count=pending_approvals_count,
        feedback_entries=feedback_pagination.items,
        feedback_pagination=feedback_pagination,
        unread_feedback_count=unread_feedback_count
    )

# Change an order's status and record the transition in its status history.
# POST /admin/order/<order_id>/status is admin-only and restores stock on cancellation.
@app.route('/admin/order/<int:order_id>/status', methods=['POST'])
@admin_required
def update_order_status(order_id):
    order = Order.query.get_or_404(order_id)
    new_status = request.form.get('status')
    valid_statuses = ['Pending', 'Processing', 'Shipped', 'Delivered', 'Cancelled']
    if new_status in valid_statuses:
        order.status = new_status
        if new_status == 'Delivered' and not order.delivered_at:
            order.delivered_at = now_ist()
        restored = False
        if new_status == 'Cancelled':
            restored = restore_order_gift_stock(order)
            restore_order_product_stock(order)
        history = list(order.status_history or [])
        history.append({
            'status': new_status,
            'timestamp': datetime.datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S UTC'),
            'updated_by': 'Admin'
        })
        order.status_history = history
        db.session.commit()
        if restored:
            clear_gift_tier_cache()
        flash(f"Order #{order.id} status updated to {new_status}.", "success")
    else:
        flash("Invalid status update.", "danger")
    return redirect(url_for('admin_dashboard'))

# --- ADMIN USER MANAGEMENT ---

# List all accounts for an administrator to review.
# GET /admin/users is admin-only and renders the user-management page.
@app.route('/admin/users')
@admin_required
def admin_users():
    users = User.query.order_by(User.id.asc()).all()
    return render_template('admin_users.html', users=users)

# Promote a non-admin account to staff and save the updated role.
# POST /admin/users/<user_id>/make-staff is restricted to admins.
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

# Change a staff account back to customer; admin accounts are left unchanged.
# POST /admin/users/<user_id>/remove-staff is restricted to admins.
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

# Keep the older staff-management URL working by redirecting to user management.
# GET /admin/staff is admin-only.
@app.route('/admin/staff')
@admin_required
def admin_staff():
    # Legacy route redirect to unified User Management
    return redirect(url_for('admin_users'))

# --- ADMIN FESTIVE EVENTS & PROMOTIONS MANAGEMENT ---

# Show all event records; staff can view them and admins can also manage them.
# GET /admin/events requires staff or admin access.
@app.route('/admin/events')
@staff_required
def admin_events():
    """List all festive events. Staff has read-only view; Admin has write privileges."""
    events = Event.query.order_by(Event.priority.desc(), Event.id.desc()).all()
    return render_template('admin_events.html', events=events)

# Display the new-event form or validate and save a new event.
# GET and POST /admin/events/new are admin-only; POST updates the database.
@app.route('/admin/events/new', methods=['GET', 'POST'])
@admin_required
def admin_event_new():
    """Create a new festive event."""
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        event_type = request.form.get('event_type', 'festival').strip()
        theme = request.form.get('theme', 'generic').strip()
        headline = request.form.get('headline', '').strip()
        subtext = request.form.get('subtext', '').strip()
        starts_on_str = request.form.get('starts_on', '').strip()
        ends_on_str = request.form.get('ends_on', '').strip()
        festival_date_str = request.form.get('festival_date', '').strip()
        repeat_yearly = request.form.get('repeat_yearly') == '1'
        try:
            priority = int(request.form.get('priority', 0))
        except ValueError:
            priority = 0
        try:
            web_discount_percent = float(request.form.get('web_discount_percent', 0.0))
        except ValueError:
            web_discount_percent = 0.0
        store_offer_text = request.form.get('store_offer_text', '').strip()
        is_active = request.form.get('is_active') == '1'

        if not name:
            flash("Event name is required.", "danger")
            return redirect(url_for('admin_event_new'))

        if not math.isfinite(web_discount_percent) or web_discount_percent < 0 or web_discount_percent > MAX_WEB_DISCOUNT_PERCENT:
            flash(f"Web discount percent must be between 0 and {MAX_WEB_DISCOUNT_PERCENT}%.", "danger")
            return redirect(url_for('admin_event_new'))

        starts_on = parse_date(starts_on_str)
        ends_on = parse_date(ends_on_str)
        festival_date = parse_date(festival_date_str)

        if is_active:
            if not starts_on or not ends_on:
                flash("An event cannot be activated without valid start and end dates.", "danger")
                return redirect(url_for('admin_event_new'))
            if not repeat_yearly and ends_on < starts_on:
                flash("End date must be on or after Start date.", "danger")
                return redirect(url_for('admin_event_new'))

        new_event = Event(
            name=name,
            event_type=event_type,
            theme=theme,
            headline=headline or None,
            subtext=subtext or None,
            starts_on=starts_on,
            ends_on=ends_on,
            festival_date=festival_date,
            repeat_yearly=repeat_yearly,
            priority=priority,
            web_discount_percent=web_discount_percent,
            store_offer_text=store_offer_text or None,
            is_active=is_active
        )
        db.session.add(new_event)
        db.session.commit()
        flash(f"Event '{new_event.name}' created successfully.", "success")
        return redirect(url_for('admin_events'))

    return render_template('admin_event_form.html', event=None)

# Display an event for editing or validate and save submitted event fields.
# GET and POST /admin/events/<event_id>/edit are admin-only.
@app.route('/admin/events/<int:event_id>/edit', methods=['GET', 'POST'])
@admin_required
def admin_event_edit(event_id):
    """Edit an existing festive event."""
    event = Event.query.get_or_404(event_id)
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        event_type = request.form.get('event_type', 'festival').strip()
        theme = request.form.get('theme', 'generic').strip()
        headline = request.form.get('headline', '').strip()
        subtext = request.form.get('subtext', '').strip()
        starts_on_str = request.form.get('starts_on', '').strip()
        ends_on_str = request.form.get('ends_on', '').strip()
        festival_date_str = request.form.get('festival_date', '').strip()
        repeat_yearly = request.form.get('repeat_yearly') == '1'
        try:
            priority = int(request.form.get('priority', 0))
        except ValueError:
            priority = 0
        try:
            web_discount_percent = float(request.form.get('web_discount_percent', 0.0))
        except ValueError:
            web_discount_percent = 0.0
        store_offer_text = request.form.get('store_offer_text', '').strip()
        is_active = request.form.get('is_active') == '1'

        if not name:
            flash("Event name is required.", "danger")
            return redirect(url_for('admin_event_edit', event_id=event.id))

        if not math.isfinite(web_discount_percent) or web_discount_percent < 0 or web_discount_percent > MAX_WEB_DISCOUNT_PERCENT:
            flash(f"Web discount percent must be between 0 and {MAX_WEB_DISCOUNT_PERCENT}%.", "danger")
            return redirect(url_for('admin_event_edit', event_id=event.id))

        starts_on = parse_date(starts_on_str)
        ends_on = parse_date(ends_on_str)
        festival_date = parse_date(festival_date_str)

        if is_active:
            if not starts_on or not ends_on:
                flash("An event cannot be activated without valid start and end dates.", "danger")
                return redirect(url_for('admin_event_edit', event_id=event.id))
            if not repeat_yearly and ends_on < starts_on:
                flash("End date must be on or after Start date.", "danger")
                return redirect(url_for('admin_event_edit', event_id=event.id))

        event.name = name
        event.event_type = event_type
        event.theme = theme
        event.headline = headline or None
        event.subtext = subtext or None
        event.starts_on = starts_on
        event.ends_on = ends_on
        event.festival_date = festival_date
        event.repeat_yearly = repeat_yearly
        event.priority = priority
        event.web_discount_percent = web_discount_percent
        event.store_offer_text = store_offer_text or None
        event.is_active = is_active
        db.session.commit()
        flash(f"Event '{event.name}' updated successfully.", "success")
        return redirect(url_for('admin_events'))

    return render_template('admin_event_form.html', event=event)

# Activate or deactivate an event after checking required dates.
# POST /admin/events/<event_id>/toggle is admin-only and commits the change.
@app.route('/admin/events/<int:event_id>/toggle', methods=['POST'])
@admin_required
def admin_event_toggle(event_id):
    """Toggle event active/inactive status with validation."""
    event = Event.query.get_or_404(event_id)
    if not event.is_active:
        if not event.starts_on or not event.ends_on:
            flash(f"Cannot activate '{event.name}': start and end dates must be set first.", "danger")
            return redirect(url_for('admin_events'))
        if not event.repeat_yearly and event.ends_on < event.starts_on:
            flash(f"Cannot activate '{event.name}': end date must be on or after start date.", "danger")
            return redirect(url_for('admin_events'))
        event.is_active = True
        flash(f"Event '{event.name}' is now active.", "success")
    else:
        event.is_active = False
        flash(f"Event '{event.name}' has been deactivated.", "info")
    db.session.commit()
    return redirect(url_for('admin_events'))

# Copy an event into an inactive draft with its dates advanced by one year.
# POST /admin/events/<event_id>/duplicate is admin-only and copies eligible links.
@app.route('/admin/events/<int:event_id>/duplicate', methods=['POST'])
@admin_required
def admin_event_duplicate(event_id):
    """Duplicate an event for the next year (inactive draft with dates moved forward by 1 year)."""
    event = Event.query.get_or_404(event_id)
    
    # Advance a date by one year, using February 28 when leap day is unavailable.
    def advance_year(d):
        if not d:
            return None
        try:
            return d.replace(year=d.year + 1)
        except ValueError:
            return d.replace(month=2, day=28, year=d.year + 1)

    new_starts_on = advance_year(event.starts_on)
    new_ends_on = advance_year(event.ends_on)
    new_festival_date = advance_year(event.festival_date)
    next_year = (event.starts_on.year + 1) if event.starts_on else (now_ist().year + 1)
    new_name = f"{event.name} ({next_year})"

    duplicated = Event(
        name=new_name,
        event_type=event.event_type,
        theme=event.theme,
        headline=event.headline,
        subtext=event.subtext,
        starts_on=new_starts_on,
        ends_on=new_ends_on,
        festival_date=new_festival_date,
        repeat_yearly=event.repeat_yearly,
        priority=event.priority,
        web_discount_percent=event.web_discount_percent,
        store_offer_text=event.store_offer_text,
        is_active=False
    )
    db.session.add(duplicated)
    db.session.flush()

    for link in event.products:
        if not link.product.is_premium:
            db.session.add(EventProduct(event_id=duplicated.id, product_id=link.product_id))

    db.session.commit()
    flash(f"Duplicated '{event.name}' as inactive draft '{duplicated.name}'.", "success")
    return redirect(url_for('admin_events'))

# Delete an event only when its ID is not recorded on saved order lines.
# POST /admin/events/<event_id>/delete is admin-only and commits on success.
@app.route('/admin/events/<int:event_id>/delete', methods=['POST'])
@admin_required
def admin_event_delete(event_id):
    """Delete an event only when no order references it."""
    event = Event.query.get_or_404(event_id)
    
    orders = Order.query.all()
    referenced_in_order = None
    for order in orders:
        if any(item.get('event_id') == event.id for item in (order.items or [])):
            referenced_in_order = order.id
            break

    if referenced_in_order:
        flash(f"Cannot delete '{event.name}': It is referenced by Order #{referenced_in_order}. Deactivate it instead to preserve sales history.", "danger")
        return redirect(url_for('admin_events'))

    name = event.name
    db.session.delete(event)
    db.session.commit()
    flash(f"Event '{name}' was deleted.", "success")
    return redirect(url_for('admin_events'))

# Browse products linked to an event and filter the available product list.
# GET /admin/events/<event_id>/products is available to staff and admins.
@app.route('/admin/events/<int:event_id>/products')
@staff_required
def admin_event_products(event_id):
    """Product picker per event: search, category/brand filter, premium status toggle."""
    event = Event.query.get_or_404(event_id)
    search_query = request.args.get('q', '').strip()
    selected_category = request.args.get('category', '').strip()

    linked_products = (
        Product.query.join(EventProduct, Product.id == EventProduct.product_id)
        .filter(EventProduct.event_id == event.id)
        .order_by(Product.name.asc())
        .all()
    )
    linked_product_ids = {p.id for p in linked_products}

    query = Product.query.filter(Product.is_active.is_(True))
    if search_query:
        query = query.filter(Product.name.ilike(f"%{search_query}%"))
    if selected_category:
        query = query.filter(db.func.lower(Product.category) == selected_category.lower())

    available_products = query.order_by(Product.name.asc()).all()
    categories = [
        c[0] for c in db.session.query(Product.category)
        .filter(Product.is_active.is_(True))
        .distinct()
        .order_by(Product.category)
        .all()
    ]

    return render_template(
        'admin_event_products.html',
        event=event,
        linked_products=linked_products,
        linked_product_ids=linked_product_ids,
        available_products=available_products,
        categories=categories,
        search_query=search_query,
        selected_category=selected_category
    )

# Link one active, non-premium product to an event if it is not already linked.
# POST /admin/events/<event_id>/products/add is admin-only.
@app.route('/admin/events/<int:event_id>/products/add', methods=['POST'])
@admin_required
def admin_event_product_add(event_id):
    """Add a single product to an event. Server strictly rejects premium products."""
    event = Event.query.get_or_404(event_id)
    product_id = request.form.get('product_id', type=int)
    product = Product.query.get_or_404(product_id)

    if not product.is_active:
        flash(f"Cannot add '{product.name}': Removed products are excluded from promotional events.", "danger")
        return redirect(url_for('admin_event_products', event_id=event.id))

    if product.is_premium:
        flash(f"Cannot add '{product.name}': Premium products are strictly excluded from all promotional events.", "danger")
        return redirect(url_for('admin_event_products', event_id=event.id))

    existing = EventProduct.query.filter_by(event_id=event.id, product_id=product.id).first()
    if not existing:
        db.session.add(EventProduct(event_id=event.id, product_id=product.id))
        db.session.commit()
        flash(f"Added '{product.name}' to event '{event.name}'.", "success")

    return redirect(request.referrer or url_for('admin_event_products', event_id=event.id))

# Link all active non-premium products in a selected category to an event.
# POST /admin/events/<event_id>/products/add-category is admin-only.
@app.route('/admin/events/<int:event_id>/products/add-category', methods=['POST'])
@admin_required
def admin_event_product_add_category(event_id):
    """Select and add all non-premium products in a category to the event."""
    event = Event.query.get_or_404(event_id)
    category = request.form.get('category', '').strip()

    if not category:
        flash("Please select a category.", "warning")
        return redirect(url_for('admin_event_products', event_id=event.id))

    non_premium_products = (
        Product.query.filter(
            db.func.lower(Product.category) == category.lower(),
            Product.is_active.is_(True),
        )
        .filter(Product.is_premium == False)
        .all()
    )

    added_count = 0
    for product in non_premium_products:
        if not EventProduct.query.filter_by(event_id=event.id, product_id=product.id).first():
            db.session.add(EventProduct(event_id=event.id, product_id=product.id))
            added_count += 1

    db.session.commit()
    flash(f"Added {added_count} non-premium products from '{category}' to '{event.name}'.", "success")
    return redirect(url_for('admin_event_products', event_id=event.id, category=category))

# Remove one product-event link if it exists.
# POST /admin/events/<event_id>/products/<product_id>/remove is admin-only.
@app.route('/admin/events/<int:event_id>/products/<int:product_id>/remove', methods=['POST'])
@admin_required
def admin_event_product_remove(event_id, product_id):
    """Remove a product from an event."""
    event = Event.query.get_or_404(event_id)
    link = EventProduct.query.filter_by(event_id=event.id, product_id=product_id).first()
    if link:
        db.session.delete(link)
        db.session.commit()
        flash("Product removed from event.", "info")
    return redirect(request.referrer or url_for('admin_event_products', event_id=event.id))

# Toggle a product's premium flag and remove its event links when it becomes premium.
# POST /admin/products/<product_id>/toggle-premium is admin-only.
@app.route('/admin/products/<int:product_id>/toggle-premium', methods=['POST'])
@admin_required
def admin_product_toggle_premium(product_id):
    """Toggle a product's premium status. If set to premium, automatically unlink from events."""
    product = Product.query.get_or_404(product_id)
    product.is_premium = not product.is_premium

    if not product.is_active:
        flash(f"Cannot add '{product.name}': Removed products are excluded from promotional events.", "danger")
        return redirect(url_for('admin_event_products', event_id=event.id))

    if product.is_premium:
        EventProduct.query.filter_by(product_id=product.id).delete()
        flash(f"Product '{product.name}' is now marked as Premium (automatically excluded from all events).", "info")
    else:
        flash(f"Product '{product.name}' is now Standard (eligible for events).", "info")

    db.session.commit()
    return redirect(request.referrer or url_for('admin_events'))

# --- ADMIN COMPLIMENTARY GIFT TIERS MANAGEMENT ---

# Check whether two inclusive gift-spend ranges overlap; None means no upper limit.
# Gift-tier validation uses this before allowing another active tier.
def _gift_ranges_overlap(min_a, max_a, min_b, max_b):
    upper_a = max_a if max_a is not None else float('inf')
    upper_b = max_b if max_b is not None else float('inf')
    return min_a <= upper_b and min_b <= upper_a

# Validate gift-tier form values and reject overlaps with other active tiers.
# It returns a model-field dictionary or an error message for the calling admin form.
# The optional tier ID is excluded while an existing tier is being edited.
def _validate_gift_tier_fields(name, min_raw, max_raw, valid_from_str, valid_to_str, sort_order_raw, is_active, exclude_tier_id=None):
    if not name:
        return None, "Tier name is required."
    try:
        min_amount = int(min_raw)
    except (TypeError, ValueError):
        return None, "Minimum amount must be a whole number."
    if min_amount <= 0:
        return None, "Minimum amount must be positive (greater than ₹0)."

    max_amount = None
    if max_raw is not None and str(max_raw).strip() != '':
        try:
            max_amount = int(max_raw)
        except (TypeError, ValueError):
            return None, "Maximum amount must be a whole number or left blank."
        if max_amount <= 0:
            return None, "Maximum amount must be positive."
        if min_amount >= max_amount:
            return None, "Minimum amount must be strictly less than maximum amount."

    valid_from = parse_date(valid_from_str)
    valid_to = parse_date(valid_to_str)
    if valid_from_str and not valid_from:
        return None, "Invalid Valid From date."
    if valid_to_str and not valid_to:
        return None, "Invalid Valid To date."
    if valid_from and valid_to and valid_to < valid_from:
        return None, "Valid To date must be on or after Valid From date."

    try:
        sort_order = int(sort_order_raw or 0)
    except (TypeError, ValueError):
        sort_order = 0

    if is_active:
        others = GiftTier.query.filter(GiftTier.is_active.is_(True))
        if exclude_tier_id is not None:
            others = others.filter(GiftTier.id != exclude_tier_id)
        for other in others.all():
            if _gift_ranges_overlap(min_amount, max_amount, other.min_amount, other.max_amount):
                return None, f"Active tier range overlaps with '{other.name}' (₹{other.min_amount:,} – {'above' if other.max_amount is None else f'₹{other.max_amount:,}'})."

    return {
        'name': name,
        'min_amount': min_amount,
        'max_amount': max_amount,
        'valid_from': valid_from,
        'valid_to': valid_to,
        'sort_order': sort_order,
        'is_active': is_active,
    }, None

# List gift tiers and their items; staff can view while admins can make changes.
# GET /admin/gifts requires staff or admin access.
@app.route('/admin/gifts')
@staff_required
def admin_gifts():
    """List complimentary gift tiers and items. Staff get read-only view; Admin can manage."""
    tiers = (
        GiftTier.query
        .options(joinedload(GiftTier.items))
        .order_by(GiftTier.sort_order.asc(), GiftTier.min_amount.asc(), GiftTier.id.asc())
        .all()
    )
    return render_template('admin_gifts.html', tiers=tiers)

# Validate and create a gift-spend tier, then refresh the tier cache.
# POST /admin/gifts/tiers/new is admin-only and reads tier fields from the form.
@app.route('/admin/gifts/tiers/new', methods=['POST'])
@admin_required
def admin_gift_tier_new():
    name = request.form.get('name', '').strip()
    is_active = request.form.get('is_active') == '1'
    parsed, err = _validate_gift_tier_fields(
        name=name,
        min_raw=request.form.get('min_amount'),
        max_raw=request.form.get('max_amount'),
        valid_from_str=request.form.get('valid_from', '').strip(),
        valid_to_str=request.form.get('valid_to', '').strip(),
        sort_order_raw=request.form.get('sort_order', 0),
        is_active=is_active,
    )
    if err:
        flash(err, "danger")
        return redirect(url_for('admin_gifts'))

    tier = GiftTier(**parsed)
    db.session.add(tier)
    db.session.commit()
    clear_gift_tier_cache()
    flash(f"Gift tier '{tier.name}' created.", "success")
    return redirect(url_for('admin_gifts'))

# Display a gift tier or validate and save its edited fields.
# GET and POST /admin/gifts/tiers/<tier_id>/edit are admin-only.
@app.route('/admin/gifts/tiers/<int:tier_id>/edit', methods=['GET', 'POST'])
@admin_required
def admin_gift_tier_edit(tier_id):
    tier = GiftTier.query.get_or_404(tier_id)
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        is_active = request.form.get('is_active') == '1'
        parsed, err = _validate_gift_tier_fields(
            name=name,
            min_raw=request.form.get('min_amount'),
            max_raw=request.form.get('max_amount'),
            valid_from_str=request.form.get('valid_from', '').strip(),
            valid_to_str=request.form.get('valid_to', '').strip(),
            sort_order_raw=request.form.get('sort_order', 0),
            is_active=is_active,
            exclude_tier_id=tier.id,
        )
        if err:
            flash(err, "danger")
            return redirect(url_for('admin_gift_tier_edit', tier_id=tier.id))

        for k, v in parsed.items():
            setattr(tier, k, v)
        db.session.commit()
        clear_gift_tier_cache()
        flash(f"Gift tier '{tier.name}' updated.", "success")
        return redirect(url_for('admin_gifts'))

    return render_template('admin_gift_tier_form.html', tier=tier)

# Activate or deactivate a gift tier after checking date and amount-range rules.
# POST /admin/gifts/tiers/<tier_id>/toggle is admin-only and refreshes the cache.
@app.route('/admin/gifts/tiers/<int:tier_id>/toggle', methods=['POST'])
@admin_required
def admin_gift_tier_toggle(tier_id):
    tier = GiftTier.query.get_or_404(tier_id)
    if not tier.is_active:
        if tier.min_amount <= 0 or (tier.max_amount is not None and (tier.max_amount <= 0 or tier.min_amount >= tier.max_amount)):
            flash(f"Cannot activate '{tier.name}': invalid min/max amounts.", "danger")
            return redirect(url_for('admin_gifts'))
        others = GiftTier.query.filter(GiftTier.is_active.is_(True), GiftTier.id != tier.id).all()
        for other in others:
            if _gift_ranges_overlap(tier.min_amount, tier.max_amount, other.min_amount, other.max_amount):
                flash(f"Cannot activate '{tier.name}': range overlaps with active tier '{other.name}'.", "danger")
                return redirect(url_for('admin_gifts'))
        tier.is_active = True
        flash(f"Gift tier '{tier.name}' activated.", "success")
    else:
        tier.is_active = False
        flash(f"Gift tier '{tier.name}' deactivated.", "info")
    db.session.commit()
    clear_gift_tier_cache()
    return redirect(url_for('admin_gifts'))

# Delete a gift tier and its linked items, then clear the cached tier snapshot.
# POST /admin/gifts/tiers/<tier_id>/delete is admin-only.
@app.route('/admin/gifts/tiers/<int:tier_id>/delete', methods=['POST'])
@admin_required
def admin_gift_tier_delete(tier_id):
    tier = GiftTier.query.get_or_404(tier_id)
    name = tier.name
    db.session.delete(tier)
    db.session.commit()
    clear_gift_tier_cache()
    flash(f"Gift tier '{name}' deleted.", "info")
    return redirect(url_for('admin_gifts'))

# Validate and add a fixed or choice-group gift item to a tier.
# POST /admin/gifts/tiers/<tier_id>/items/add is admin-only and refreshes the cache.
@app.route('/admin/gifts/tiers/<int:tier_id>/items/add', methods=['POST'])
@admin_required
def admin_gift_item_add(tier_id):
    tier = GiftTier.query.get_or_404(tier_id)
    name = request.form.get('name', '').strip()
    choice_group = request.form.get('choice_group', '').strip() or None
    stock_raw = request.form.get('stock', '').strip()
    try:
        quantity = int(request.form.get('quantity', 1))
    except (TypeError, ValueError):
        quantity = 0

    if not name:
        flash("Gift item name is required.", "danger")
        return redirect(url_for('admin_gifts'))
    if quantity < 1:
        flash("Gift item quantity must be at least 1.", "danger")
        return redirect(url_for('admin_gifts'))

    stock = None
    if stock_raw != '':
        try:
            stock = int(stock_raw)
        except (TypeError, ValueError):
            flash("Stock must be a non-negative integer or blank for untracked.", "danger")
            return redirect(url_for('admin_gifts'))
        if stock < 0:
            flash("Stock cannot be negative.", "danger")
            return redirect(url_for('admin_gifts'))

    db.session.add(GiftTierItem(
        tier_id=tier.id,
        name=name,
        quantity=quantity,
        choice_group=choice_group,
        stock=stock,
    ))
    db.session.commit()
    clear_gift_tier_cache()
    flash(f"Added '{name}' to '{tier.name}'.", "success")
    return redirect(url_for('admin_gifts'))

# Validate and save an existing gift item's name, quantity, choice group, and stock.
# POST /admin/gifts/items/<item_id>/edit is admin-only.
@app.route('/admin/gifts/items/<int:item_id>/edit', methods=['POST'])
@admin_required
def admin_gift_item_edit(item_id):
    item = GiftTierItem.query.get_or_404(item_id)
    name = request.form.get('name', '').strip()
    choice_group = request.form.get('choice_group', '').strip() or None
    stock_raw = request.form.get('stock', '').strip()
    try:
        quantity = int(request.form.get('quantity', 1))
    except (TypeError, ValueError):
        quantity = 0

    if not name:
        flash("Gift item name is required.", "danger")
        return redirect(url_for('admin_gifts'))
    if quantity < 1:
        flash("Gift item quantity must be at least 1.", "danger")
        return redirect(url_for('admin_gifts'))

    stock = None
    if stock_raw != '':
        try:
            stock = int(stock_raw)
        except (TypeError, ValueError):
            flash("Stock must be a non-negative integer or blank for untracked.", "danger")
            return redirect(url_for('admin_gifts'))
        if stock < 0:
            flash("Stock cannot be negative.", "danger")
            return redirect(url_for('admin_gifts'))

    item.name = name
    item.quantity = quantity
    item.choice_group = choice_group
    item.stock = stock
    db.session.commit()
    clear_gift_tier_cache()
    flash(f"Updated gift item '{item.name}'.", "success")
    return redirect(url_for('admin_gifts'))

# Delete a gift-tier item and invalidate the cached tier data.
# POST /admin/gifts/items/<item_id>/delete is admin-only.
@app.route('/admin/gifts/items/<int:item_id>/delete', methods=['POST'])
@admin_required
def admin_gift_item_delete(item_id):
    item = GiftTierItem.query.get_or_404(item_id)
    name = item.name
    db.session.delete(item)
    db.session.commit()
    clear_gift_tier_cache()
    flash(f"Removed gift item '{name}'.", "info")
    return redirect(url_for('admin_gifts'))

# --- STAFF DASHBOARD & DIRECT PRODUCT MANAGEMENT ---

# Show current order, product, proposal, and feedback counts to store staff.
# GET /staff/dashboard requires staff or admin access.
@app.route('/staff/dashboard')
@staff_required
def staff_dashboard():
    orders_count = Order.query.count()
    pending_orders_count = Order.query.filter_by(status='Pending').count()
    products_count = Product.query.filter(Product.is_active.is_(True)).count()
    pending_proposals_count = PendingProduct.query.filter_by(status='pending').count()
    recent_orders = Order.query.order_by(Order.id.desc()).limit(10).all()
    feedback_page = max(request.args.get('feedback_page', 1, type=int), 1)
    feedback_pagination = Feedback.query.order_by(
        Feedback.created_at.desc(), Feedback.id.desc()
    ).paginate(page=feedback_page, per_page=25, error_out=False)
    unread_feedback_count = Feedback.query.filter_by(status='Unread').count()
    return render_template(
        'staff_dashboard.html',
        orders_count=orders_count,
        pending_orders_count=pending_orders_count,
        products_count=products_count,
        pending_proposals_count=pending_proposals_count,
        recent_orders=recent_orders,
        feedback_entries=feedback_pagination.items,
        feedback_pagination=feedback_pagination,
        unread_feedback_count=unread_feedback_count
    )

# Return feedback entries as JSON for the staff dashboard.
# GET /staff/api/feedback requires staff or admin access.
@app.route('/staff/api/feedback')
@staff_required
def api_staff_feedback():
    entries = Feedback.query.order_by(Feedback.created_at.desc(), Feedback.id.desc()).all()
    return jsonify([
        {
            "id": fb.id,
            "name": fb.name,
            "email": fb.email,
            "message": fb.message,
            "status": fb.status,
            "created_at": fb.created_at.strftime('%Y-%m-%d %H:%M') if fb.created_at else None,
        }
        for fb in entries
    ])

# Mark one feedback entry Reviewed and return to the dashboard section.
# POST /staff/feedback/<feedback_id>/review requires staff or admin access.
@app.route('/staff/feedback/<int:feedback_id>/review', methods=['POST'])
@staff_required
def mark_feedback_reviewed(feedback_id):
    fb = Feedback.query.get_or_404(feedback_id)
    fb.status = 'Reviewed'
    db.session.commit()
    flash(f"Feedback #{fb.id} marked as Reviewed.", "success")
    fallback = url_for('admin_dashboard' if session.get('user_role') == 'admin' else 'staff_dashboard')
    return redirect((request.referrer or fallback) + '#customer-feedback')

# Permanently delete one feedback entry.
# POST /admin/feedback/<feedback_id>/delete is admin-only.
@app.route('/admin/feedback/<int:feedback_id>/delete', methods=['POST'])
@admin_required
def delete_feedback_entry(feedback_id):
    fb = Feedback.query.get_or_404(feedback_id)
    db.session.delete(fb)
    db.session.commit()
    flash(f"Feedback #{feedback_id} deleted.", "success")
    return redirect((request.referrer or url_for('admin_dashboard')) + '#customer-feedback')

# Display the staff product form or validate and publish a new product directly.
# GET and POST /staff/add-product require staff or admin access.
# A successful POST stores the image and product, making the listing active.
@app.route('/staff/add-product', methods=['GET', 'POST'])
@staff_required
def staff_add_product():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        category = request.form.get('category', '').strip()
        brand = request.form.get('brand', '').strip()
        price_str = request.form.get('price', '').strip()
        stock_str = request.form.get('stock', '')
        image = request.files.get('image')

        if not name or not category or not brand or not price_str:
            flash("All product fields are required.", "warning")
            return redirect(url_for('staff_add_product'))

        try:
            price = float(price_str)
            if price <= 0 or math.isnan(price) or math.isinf(price):
                raise ValueError()
        except ValueError:
            flash("Please provide a valid positive price.", "warning")
            return redirect(url_for('staff_add_product'))

        try:
            stock_val = _parse_stock_input(stock_str)
        except ValueError as err:
            flash(str(err), "warning")
            return redirect(url_for('staff_add_product'))

        try:
            _, img_url = save_product_image_to_db(image)
        except ValueError as err:
            flash(str(err), "warning")
            return redirect(url_for('staff_add_product'))

        # Directly insert into Product catalog (immediately live)
        new_product = Product(
            name=name,
            category=category,
            brand=brand,
            price=price,
            img=img_url,
            stock=stock_val,
            is_active=True,
        )
        db.session.add(new_product)
        db.session.commit()

        flash(f"Product '{new_product.name}' was added directly to the catalog and is now live!", "success")
        return redirect(url_for('staff_add_product'))

    # Distinct brands for autocomplete/suggestions
    existing_brands = [
        b[0] for b in db.session.query(Product.brand)
        .filter(Product.is_active.is_(True))
        .distinct()
        .order_by(Product.brand)
        .all()
    ]
    return render_template('staff_add_product.html', existing_brands=existing_brands)

# --- STAFF ORDER MANAGEMENT ---

# List all orders for staff and admin order handling.
# GET /staff/orders requires staff or admin access.
@app.route('/staff/orders')
@staff_required
def staff_orders():
    search = request.args.get('q', '').strip()
    status = request.args.get('status', '').strip()
    valid_statuses = ['Pending', 'Processing', 'Shipped', 'Delivered', 'Cancelled']
    if status not in valid_statuses:
        status = ''
    query = Order.query.options(joinedload(Order.gifts))
    if search:
        pattern = f'%{search}%'
        amount_search = search.replace(',', '')
        amount_match = db.cast(Order.total_amount, db.String).ilike(pattern)
        if amount_search != search:
            amount_match = or_(
                amount_match,
                db.cast(Order.total_amount, db.String).ilike(f'%{amount_search}%'),
            )
        gift_count = db.session.query(db.func.count(OrderGift.id)).filter(
            OrderGift.order_id == Order.id
        ).scalar_subquery()
        query = query.filter(or_(
            Order.customer_name.ilike(pattern),
            Order.customer_email.ilike(pattern),
            Order.customer_phone.ilike(pattern),
            Order.status.ilike(pattern),
            db.cast(Order.created_at, db.String).ilike(pattern),
            amount_match,
            db.and_(
                gift_count > 0,
                db.cast(gift_count, db.String).ilike(pattern),
            ),
            db.cast(Order.id, db.String).ilike(pattern),
        ))
    if status:
        query = query.filter(Order.status == status)
    orders = query.order_by(Order.id.desc()).paginate(
        page=max(request.args.get('page', 1, type=int), 1),
        per_page=25,
        error_out=False,
    )
    return render_template(
        'staff_orders.html', orders=orders, search_query=search, selected_status=status
    )

# Update an order status and record which staff member made the change.
# POST /staff/order/<order_id>/status requires staff or admin access.
# Cancelling restores tracked product and gift stock once.
@app.route('/staff/order/<int:order_id>/status', methods=['POST'])
@staff_required
def staff_update_order_status(order_id):
    order = Order.query.get_or_404(order_id)
    new_status = request.form.get('status')
    valid_statuses = ['Pending', 'Processing', 'Shipped', 'Delivered', 'Cancelled']
    if new_status in valid_statuses:
        order.status = new_status
        if new_status == 'Delivered' and not order.delivered_at:
            order.delivered_at = now_ist()
        restored = False
        if new_status == 'Cancelled':
            restored = restore_order_gift_stock(order)
            restore_order_product_stock(order)
        history = list(order.status_history or [])
        updater = session.get('user_name', 'Staff')
        history.append({
            'status': new_status,
            'timestamp': datetime.datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S UTC'),
            'updated_by': updater
        })
        order.status_history = history
        db.session.commit()
        if restored:
            clear_gift_tier_cache()
        flash(f"Order #{order.id} status updated to {new_status}.", "success")
    else:
        flash("Invalid order status selected.", "danger")
    return redirect(request.referrer or url_for('staff_orders'))

# List exchange requests with optional status and customer/order search filters.
# GET /staff/returns requires staff or admin access.
@app.route('/staff/returns')
@staff_required
def staff_returns():
    status = request.args.get('status', '').strip()
    search = request.args.get('q', '').strip()
    query = ReturnRequest.query.join(Order, ReturnRequest.order_id == Order.id).join(
        User, ReturnRequest.user_id == User.id
    )
    if status in RETURN_STATUSES:
        query = query.filter(ReturnRequest.status == status)
    if search:
        pattern = f'%{search}%'
        query = query.filter(or_(
            db.cast(Order.id, db.String).ilike(pattern),
            User.name.ilike(pattern),
            User.email.ilike(pattern),
            Order.customer_name.ilike(pattern),
            Order.customer_email.ilike(pattern)
        ))
    requested_first = case(
        (ReturnRequest.status == 'Requested', 0),
        else_=1
    )
    returns = query.options(
        joinedload(ReturnRequest.order),
        joinedload(ReturnRequest.user),
        joinedload(ReturnRequest.exchange_product),
    ).order_by(
        requested_first,
        ReturnRequest.created_at.asc()
    ).paginate(
        page=max(request.args.get('page', 1, type=int), 1),
        per_page=25,
        error_out=False,
    )
    return render_template(
        'staff_returns.html', returns=returns, statuses=RETURN_STATUSES,
        transitions=RETURN_STATUS_TRANSITIONS,
        normalize_return_status=normalize_return_status,
        requested_count=ReturnRequest.query.filter_by(status='Requested').count(),
        now=datetime.datetime.utcnow()
    )

# Show one exchange request and the status transitions staff may apply.
# GET /staff/returns/<return_id> requires staff or admin access.
@app.route('/staff/returns/<int:return_id>')
@staff_required
def staff_return_detail(return_id):
    return_request = ReturnRequest.query.get_or_404(return_id)
    current_status = normalize_return_status(return_request.status)
    allowed_set = RETURN_STATUS_TRANSITIONS.get(current_status, {current_status})
    allowed_statuses = [s for s in RETURN_STATUSES if s in allowed_set]
    return render_template(
        'staff_return_detail.html',
        return_request=return_request,
        statuses=RETURN_STATUSES,
        allowed_statuses=allowed_statuses,
        normalize_return_status=normalize_return_status,
        now=datetime.datetime.utcnow()
    )

# Record once that the customer paid an amount due for an exchange replacement.
# POST /staff/returns/<return_id>/difference-paid requires staff or admin access.
@app.route('/staff/returns/<int:return_id>/difference-paid', methods=['POST'])
@staff_required
def mark_exchange_difference_paid(return_id):
    return_request = ReturnRequest.query.get_or_404(return_id)
    due = float(return_request.difference_due or 0)
    if due <= 0:
        flash("No price difference is due on this exchange request.", "info")
        return redirect(url_for('staff_return_detail', return_id=return_request.id))
    if return_request.difference_paid_at is None:
        now_utc = datetime.datetime.utcnow()
        return_request.difference_paid_at = now_utc
        note_history = list(return_request.staff_note_history or [])
        note_history.append({
            'note': f"Recorded difference paid ({currency_filter(due)}).",
            'status': normalize_return_status(return_request.status),
            'updated_by': session.get('user_name', 'Staff'),
            'timestamp': now_utc.strftime('%Y-%m-%d %H:%M:%S UTC')
        })
        return_request.staff_note_history = note_history
        return_request.updated_at = now_utc
        db.session.commit()
        flash("Price difference payment recorded.", "success")
    else:
        flash("Price difference was already marked as paid.", "info")
    return redirect(url_for('staff_return_detail', return_id=return_request.id))

# Validate a forward exchange-status change, notes, dispatch stock, and resellable
# returned stock before saving the staff update.
# POST /staff/returns/<return_id> requires staff or admin access.
@app.route('/staff/returns/<int:return_id>', methods=['POST'])
@staff_required
def update_return_request(return_id):
    return_request = ReturnRequest.query.get_or_404(return_id)
    new_status = request.form.get('status', '').strip()
    staff_note = request.form.get('staff_note', '').strip()
    resellable = request.form.get('resellable', '').strip().lower() in ('1', 'true', 'yes', 'on')

    ref = request.referrer or ''
    redirect_target = (
        url_for('staff_return_detail', return_id=return_request.id)
        if f'/staff/returns/{return_id}' in ref
        else url_for('staff_returns')
    )

    if new_status not in RETURN_STATUSES:
        flash("Invalid exchange request status.", "danger")
        return redirect(redirect_target)
    current_status = normalize_return_status(return_request.status)
    if new_status not in RETURN_STATUS_TRANSITIONS.get(current_status, set()):
        flash("Exchange requests can only move forward through the workflow.", "warning")
        return redirect(redirect_target)
    if len(staff_note) > 2000:
        flash("Staff notes must be 2000 characters or fewer.", "warning")
        return redirect(redirect_target)

    if new_status == 'Completed':
        due = float(return_request.difference_due or 0)
        if due > 0 and return_request.difference_paid_at is None:
            flash("Cannot mark Completed while price difference is unpaid. Record 'Difference paid' first.", "warning")
            return redirect(redirect_target)

    # Atomic replacement stock decrement when moving to Replacement Dispatched
    if new_status == 'Replacement Dispatched' and current_status != 'Replacement Dispatched':
        claimed = (
            db.session.query(ReturnRequest)
            .filter(
                ReturnRequest.id == return_request.id,
                ReturnRequest.status == current_status,
                ReturnRequest.replacement_stock_taken.is_(False),
            )
            .update({ReturnRequest.replacement_stock_taken: True}, synchronize_session=False)
        )
        if claimed != 1:
            db.session.rollback()
            flash("This exchange request was already dispatched or updated.", "warning")
            return redirect(redirect_target)

        rep_pid = return_request.exchange_product_id
        qty = max(1, int(return_request.quantity or 1))
        if rep_pid is not None:
            rep_prod = db.session.get(Product, rep_pid)
            if not rep_prod or not rep_prod.is_active:
                db.session.rollback()
                flash("Cannot dispatch replacement: replacement product is inactive or unavailable.", "danger")
                return redirect(redirect_target)
            if rep_prod.stock is not None:
                prod_updated = (
                    db.session.query(Product)
                    .filter(
                        Product.id == rep_pid,
                        Product.is_active.is_(True),
                        Product.stock.isnot(None),
                        Product.stock >= qty,
                    )
                    .update({Product.stock: Product.stock - qty}, synchronize_session=False)
                )
                if prod_updated != 1:
                    db.session.rollback()
                    flash(
                        f"Cannot dispatch replacement: '{rep_prod.name}' is out of stock ({rep_prod.stock or 0} available, {qty} needed).",
                        "danger",
                    )
                    return redirect(redirect_target)
        return_request.replacement_stock_taken = True

    # Optional resellable restock when status is Received and checkbox is ticked (at most once)
    if new_status == 'Received' and resellable:
        orig_pid = None
        order_items = list(return_request.order.items or [])
        if return_request.order_line_index is not None and 0 <= return_request.order_line_index < len(order_items):
            orig_pid = order_items[return_request.order_line_index].get('id')
        elif len(order_items) == 1:
            orig_pid = order_items[0].get('id')
        qty = max(1, int(return_request.quantity or 1))
        restored_claim = (
            db.session.query(ReturnRequest)
            .filter(
                ReturnRequest.id == return_request.id,
                ReturnRequest.returned_stock_restored.is_(False),
            )
            .update({ReturnRequest.returned_stock_restored: True}, synchronize_session=False)
        )
        if restored_claim == 1:
            if orig_pid is not None:
                db.session.query(Product).filter(
                    Product.id == int(orig_pid),
                    Product.stock.isnot(None),
                ).update({Product.stock: Product.stock + qty}, synchronize_session=False)
            return_request.returned_stock_restored = True

    now_utc = datetime.datetime.utcnow()
    return_request.status = new_status
    note_history = list(return_request.staff_note_history or [])
    if staff_note:
        return_request.staff_note = staff_note
        note_history.append({
            'note': staff_note,
            'status': new_status,
            'updated_by': session.get('user_name', 'Staff'),
            'timestamp': now_utc.strftime('%Y-%m-%d %H:%M:%S UTC')
        })
    return_request.staff_note_history = note_history
    return_request.updated_at = now_utc
    db.session.commit()
    flash(f"Exchange request #{return_request.id} updated.", "success")
    return redirect(redirect_target)

# Search and paginate product reviews and customer feedback for staff.
# GET /staff/feedback requires staff or admin access.
@app.route('/staff/feedback')
@staff_required
def staff_feedback():
    tab = request.args.get('tab', 'reviews')
    review_page = max(request.args.get('review_page', 1, type=int), 1)
    feedback_page = max(request.args.get('feedback_page', 1, type=int), 1)
    rating_filter = request.args.get('rating', type=int)
    product_filter = request.args.get('product', type=int)
    search = request.args.get('q', '').strip()
    review_query = ProductReview.query.join(Product).join(User)
    if rating_filter in range(1, 6):
        review_query = review_query.filter(ProductReview.rating == rating_filter)
    if product_filter:
        review_query = review_query.filter(ProductReview.product_id == product_filter)
    if search:
        pattern = f'%{search}%'
        review_query = review_query.filter(or_(
            Product.name.ilike(pattern), User.name.ilike(pattern),
            User.email.ilike(pattern), ProductReview.comment.ilike(pattern)
        ))
    reviews = review_query.options(
        joinedload(ProductReview.user),
        joinedload(ProductReview.product),
    ).order_by(ProductReview.created_at.desc()).paginate(
        page=review_page, per_page=25, error_out=False
    )
    verified_reviews = verified_review_pairs(reviews.items) if tab == 'reviews' else set()
    thirty_days_ago = datetime.datetime.utcnow() - datetime.timedelta(days=30)
    total_reviews = ProductReview.query.count()
    overall_average = db.session.query(db.func.avg(ProductReview.rating)).scalar()
    recent_low_reviews = ProductReview.query.filter(
        ProductReview.rating <= 2, ProductReview.created_at >= thirty_days_ago
    ).count()
    feedback_query = Feedback.query
    feedback_search = request.args.get('feedback_q', '').strip()
    if feedback_search:
        pattern = f'%{feedback_search}%'
        feedback_query = feedback_query.filter(or_(
            Feedback.name.ilike(pattern), Feedback.email.ilike(pattern),
            Feedback.message.ilike(pattern)
        ))
    feedback_entries = feedback_query.order_by(Feedback.created_at.desc()).paginate(
        page=feedback_page, per_page=25, error_out=False
    )
    return render_template(
        'staff_feedback.html', tab=tab, reviews=reviews,
        feedback_entries=feedback_entries,
        verified_reviews=verified_reviews,
        products=Product.query.order_by(Product.name).all(),
        total_reviews=total_reviews,
        overall_average=round(float(overall_average), 1) if overall_average else 0,
        recent_low_reviews=recent_low_reviews,
        review_filters={'rating': rating_filter, 'product': product_filter, 'q': search}
    )

# Toggle whether one customer review appears publicly on the product page.
# POST /staff/feedback/reviews/<review_id>/visibility requires staff or admin access.
@app.route('/staff/feedback/reviews/<int:review_id>/visibility', methods=['POST'])
@staff_required
def toggle_review_visibility(review_id):
    review = ProductReview.query.get_or_404(review_id)
    review.is_visible = not review.is_visible
    db.session.commit()
    flash("Review visibility updated.", "success")
    return redirect(request.referrer or url_for('staff_feedback'))

# Permanently delete a customer review from the database.
# POST /staff/feedback/reviews/<review_id>/delete is admin-only.
@app.route('/staff/feedback/reviews/<int:review_id>/delete', methods=['POST'])
@admin_required
def delete_product_review(review_id):
    review = ProductReview.query.get_or_404(review_id)
    db.session.delete(review)
    db.session.commit()
    flash("Review permanently deleted.", "success")
    return redirect(request.referrer or url_for('staff_feedback'))

# --- PROPOSAL WORKFLOW (PRESERVED) ---

# Display the staff proposal form or save a product proposal with its image.
# GET and POST /staff/propose-product require staff or admin access.
# A saved proposal waits for an administrator's approval.
@app.route('/staff/propose-product', methods=['GET', 'POST'])
@staff_required
def propose_product():
    if request.method == 'POST':
        name = request.form.get('name')
        category = request.form.get('category')
        brand = request.form.get('brand')
        price = request.form.get('price')
        image = request.files.get('image')
        
        try:
            _, img_url = save_product_image_to_db(image)
        except ValueError as err:
            flash(str(err), "warning")
            return redirect(url_for('propose_product'))

        proposal = PendingProduct(
            name=name, category=category, brand=brand,
            price=float(price), image_filename=img_url,
            proposed_by_id=session['user_id']
        )
        db.session.add(proposal)
        db.session.commit()
        flash("Product proposed successfully! Waiting for Admin approval.", "success")
        return redirect(url_for('propose_product'))
    return render_template('propose_product.html')

# List pending product proposals and deletion requests for an administrator.
# GET /admin/approvals is admin-only.
@app.route('/admin/approvals')
@admin_required
def admin_approvals():
    pending = PendingProduct.query.filter_by(status='pending').all()
    deletion_requests = (
        DeletionRequest.query.filter_by(status='Pending')
        .order_by(DeletionRequest.created_at.desc(), DeletionRequest.id.desc())
        .all()
    )
    return render_template('admin_approvals.html', pending=pending, deletion_requests=deletion_requests)

# Remove a product image only when no active product or pending proposal uses it.
# Database images and legacy local files have separate cleanup paths.
# Deletion and image-replacement helpers call this after changing references.
def _cleanup_unreferenced_product_image(img_filename):
    """Remove a DB ProductImage row or legacy local static file if no Product or PendingProduct references it."""
    if not img_filename:
        return
    still_used_prod = Product.query.filter(Product.img == img_filename).first()
    still_used_pend = PendingProduct.query.filter(
        PendingProduct.image_filename == img_filename,
        PendingProduct.status == 'pending',
    ).first()
    if still_used_prod or still_used_pend:
        return

    if str(img_filename).startswith('/media/product/'):
        try:
            img_id = int(str(img_filename).rsplit('/', 1)[-1])
            ProductImage.query.filter_by(id=img_id).delete(synchronize_session=False)
        except (ValueError, Exception):
            pass
        return

    ref = normalize_product_image_ref(img_filename)
    if not ref or ref[0] != 'local':
        return
    rel_path = ref[1]
    candidate = os.path.join(app.static_folder, 'images', rel_path)
    if os.path.isfile(candidate):
        try:
            os.remove(candidate)
        except OSError:
            pass

# Delete a product and its event/review links, then clean up its unused image.
# The caller commits the database transaction after this helper returns.
def delete_product_safely(product):
    """Delete a Product and its dependent EventProduct/ProductReview rows cleanly."""
    img_name = product.img
    EventProduct.query.filter_by(product_id=product.id).delete(synchronize_session=False)
    ProductReview.query.filter_by(product_id=product.id).delete(synchronize_session=False)
    db.session.delete(product)
    db.session.flush()
    _cleanup_unreferenced_product_image(img_name)

# Delete every product matching a category and brand, returning the deleted count.
# Admin deletion handlers use this to remove related rows and images safely.
def delete_category_safely(category_name, brand_name):
    """Delete all products in a (category, brand) pair cleanly without FK errors."""
    items = Product.query.filter(
        db.func.lower(Product.category) == category_name.strip().lower(),
        db.func.lower(Product.brand) == brand_name.strip().lower(),
    ).all()
    count = len(items)
    for item in items:
        delete_product_safely(item)
    return count

# Show the staff catalog with optional search and category filters.
# GET /staff/catalog and GET /staff/products are aliases for staff and admins.
@app.route('/staff/catalog')
@app.route('/staff/products')
@staff_required
def staff_catalog():
    search_query = request.args.get('q', '').strip()
    selected_category = request.args.get('category', '').strip()

    cat_rows = (
        db.session.query(Product.category, Product.brand, db.func.count(Product.id))
        .filter(Product.is_active.is_(True))
        .group_by(Product.category, Product.brand)
        .order_by(Product.category.asc(), Product.brand.asc())
        .all()
    )
    categories = [
        {"category": c, "brand": b, "count": cnt}
        for c, b, cnt in cat_rows
    ]

    all_categories = [
        c[0] for c in db.session.query(Product.category).distinct().order_by(Product.category.asc()).all()
    ]
    prod_query = Product.query
    if search_query:
        pattern = f"%{search_query}%"
        prod_query = prod_query.filter(
            or_(
                Product.name.ilike(pattern),
                Product.brand.ilike(pattern),
                Product.category.ilike(pattern),
            )
        )
    if selected_category:
        prod_query = prod_query.filter(db.func.lower(Product.category) == selected_category.lower())

    products = prod_query.order_by(
        Product.category.asc(), Product.brand.asc(), Product.id.asc()
    ).paginate(
        page=max(request.args.get('page', 1, type=int), 1),
        per_page=25,
        error_out=False,
    )
    return render_template(
        'staff_catalog.html',
        categories=categories,
        products=products,
        all_categories=all_categories,
        search_query=search_query,
        selected_category=selected_category,
    )

# Display a product-edit form or validate and save its catalog fields and image.
# GET and POST /staff/products/<pid>/edit require staff or admin access.
@app.route('/staff/products/<int:pid>/edit', methods=['GET', 'POST'])
@staff_required
def staff_edit_product(pid):
    product = Product.query.get_or_404(pid)
    existing_brands = [b[0] for b in db.session.query(Product.brand).distinct().order_by(Product.brand.asc()).all()]
    existing_categories = [c[0] for c in db.session.query(Product.category).distinct().order_by(Product.category.asc()).all()]

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        category = request.form.get('category', '').strip()
        brand = request.form.get('brand', '').strip()
        price_str = request.form.get('price', '').strip()
        stock_str = request.form.get('stock', '')
        image = request.files.get('image')

        if not name or not category or not brand or not price_str:
            flash("Name, category, brand, and price are required.", "warning")
            return render_template(
                'staff_product_edit.html',
                product=product,
                existing_brands=existing_brands,
                existing_categories=existing_categories,
            ), 400

        try:
            price = float(price_str)
            if price <= 0 or math.isnan(price) or math.isinf(price):
                raise ValueError()
        except ValueError:
            flash("Price must be a positive number greater than 0.", "warning")
            return render_template(
                'staff_product_edit.html',
                product=product,
                existing_brands=existing_brands,
                existing_categories=existing_categories,
            ), 400

        try:
            stock_val = _parse_stock_input(stock_str)
        except ValueError as err:
            flash(str(err), "warning")
            return render_template(
                'staff_product_edit.html',
                product=product,
                existing_brands=existing_brands,
                existing_categories=existing_categories,
            ), 400

        if image and image.filename:
            try:
                replace_product_image(product, image)
            except ValueError as err:
                db.session.rollback()
                flash(str(err), "warning")
                return render_template(
                    'staff_product_edit.html',
                    product=product,
                    existing_brands=existing_brands,
                    existing_categories=existing_categories,
                ), 400

        product.name = name
        product.category = category
        product.brand = brand
        product.price = price
        product.stock = stock_val
        db.session.commit()
        clear_event_cache()
        flash(f"Product '{product.name}' was updated.", "success")
        return redirect(url_for('staff_catalog'))

    return render_template(
        'staff_product_edit.html',
        product=product,
        existing_brands=existing_brands,
        existing_categories=existing_categories,
    )

# Mark a product inactive so it no longer appears in customer listings.
# POST /staff/products/<pid>/remove requires staff or admin access.
@app.route('/staff/products/<int:pid>/remove', methods=['POST'])
@staff_required
def staff_remove_product(pid):
    product = Product.query.get_or_404(pid)
    product.is_active = False
    db.session.commit()
    clear_event_cache()
    flash(f"Product '{product.name}' was removed from the store.", "info")
    return redirect(request.referrer or url_for('staff_catalog'))

# Restore a previously inactive product to active customer listings.
# POST /staff/products/<pid>/restore requires staff or admin access.
@app.route('/staff/products/<int:pid>/restore', methods=['POST'])
@staff_required
def staff_restore_product(pid):
    product = Product.query.get_or_404(pid)
    product.is_active = True
    db.session.commit()
    clear_event_cache()
    flash(f"Product '{product.name}' was restored to the store.", "success")
    return redirect(request.referrer or url_for('staff_catalog'))

# Permanently delete an active product and approve matching deletion requests.
# POST /admin/delete-product/<pid> is admin-only.
@app.route('/admin/delete-product/<int:pid>', methods=['POST'])
@admin_required
def admin_delete_product(pid):
    product = Product.query.filter(Product.id == pid, Product.is_active.is_(True)).first_or_404()
    name = product.name
    delete_product_safely(product)
    DeletionRequest.query.filter_by(request_type='DELETE_PRODUCT', target_id=pid, status='Pending').update(
        {"status": "Approved"}, synchronize_session=False
    )
    db.session.commit()
    flash(f"Product '{name}' has been permanently deleted.", "success")
    return redirect(request.referrer or url_for('staff_catalog'))

# Permanently delete all products for a submitted category and brand.
# POST /admin/delete-category is admin-only and approves matching requests.
@app.route('/admin/delete-category', methods=['POST'])
@admin_required
def admin_delete_category():
    category_name = request.form.get('category', '').strip()
    brand_name = request.form.get('brand', '').strip()
    if not category_name or not brand_name:
        flash("Invalid category selection.", "warning")
        return redirect(request.referrer or url_for('staff_catalog'))
    deleted_count = delete_category_safely(category_name, brand_name)
    DeletionRequest.query.filter(
        DeletionRequest.request_type == 'DELETE_CATEGORY',
        db.func.lower(DeletionRequest.parent_section) == category_name.lower(),
        db.func.lower(DeletionRequest.target_name) == brand_name.lower(),
        DeletionRequest.status == 'Pending',
    ).update({"status": "Approved"}, synchronize_session=False)
    db.session.commit()
    flash(f"Category '{brand_name}' ({category_name}) and {deleted_count} product(s) deleted.", "success")
    return redirect(request.referrer or url_for('staff_catalog'))

# Create one pending product or category deletion request from a staff submission.
# POST /staff/request-deletion requires staff or admin access.
@app.route('/staff/request-deletion', methods=['POST'])
@staff_required
def staff_request_deletion():
    req_type = request.form.get('request_type', '').strip()
    target_id_raw = request.form.get('target_id', '').strip()
    target_name = request.form.get('target_name', '').strip()
    parent_section = request.form.get('parent_section', '').strip()
    reason = request.form.get('reason', '').strip()[:500] or None

    if req_type not in ('DELETE_PRODUCT', 'DELETE_CATEGORY') or not target_name:
        flash("Invalid deletion request.", "warning")
        return redirect(request.referrer or url_for('staff_catalog'))

    target_id = None
    if req_type == 'DELETE_PRODUCT':
        try:
            target_id = int(target_id_raw)
        except ValueError:
            flash("Invalid product ID.", "warning")
            return redirect(request.referrer or url_for('staff_catalog'))
        existing = DeletionRequest.query.filter_by(
            request_type='DELETE_PRODUCT', target_id=target_id, status='Pending'
        ).first()
    else:
        existing = DeletionRequest.query.filter(
            DeletionRequest.request_type == 'DELETE_CATEGORY',
            db.func.lower(DeletionRequest.parent_section) == parent_section.lower(),
            db.func.lower(DeletionRequest.target_name) == target_name.lower(),
            DeletionRequest.status == 'Pending',
        ).first()

    if existing:
        flash("A deletion request for this item is already pending Admin review.", "info")
        return redirect(request.referrer or url_for('staff_catalog'))

    req = DeletionRequest(
        request_type=req_type,
        target_id=target_id,
        target_name=target_name,
        parent_section=parent_section or None,
        requested_by_id=session['user_id'],
        reason=reason,
        status='Pending',
    )
    db.session.add(req)
    db.session.commit()
    flash(f"Deletion request submitted for '{target_name}'.", "success")
    return redirect(request.referrer or url_for('staff_catalog'))

# Approve a deletion request and remove its target, or mark the request rejected.
# POST /admin/deletion-requests/<req_id>/<action> is admin-only.
@app.route('/admin/deletion-requests/<int:req_id>/<action>', methods=['POST'])
@admin_required
def handle_deletion_request(req_id, action):
    req = DeletionRequest.query.get_or_404(req_id)
    if action == 'approve':
        if req.request_type == 'DELETE_PRODUCT' and req.target_id is not None:
            product = Product.query.get(req.target_id)
            if product:
                delete_product_safely(product)
        elif req.request_type == 'DELETE_CATEGORY' and req.parent_section and req.target_name:
            delete_category_safely(req.parent_section, req.target_name)
        req.status = 'Approved'
        db.session.commit()
        flash(f"Approved and permanently deleted '{req.target_name}'.", "success")
    elif action == 'reject':
        req.status = 'Rejected'
        db.session.commit()
        flash(f"Deletion request for '{req.target_name}' was rejected.", "info")
    return redirect(url_for('admin_approvals'))

# Approve a staff proposal into the catalog or mark it rejected and clean its image.
# POST /admin/approvals/<pid>/<action> is admin-only.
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
        db.session.flush()
        _cleanup_unreferenced_product_image(proposal.image_filename)
        db.session.commit()
        flash("Product rejected.", "warning")
    return redirect(url_for('admin_approvals'))

# Startup Logic
# Startup: create missing tables, add the feedback status column if needed, and
# translate legacy exchange statuses; failures are logged for later diagnosis.
with app.app_context():
    try:
        db.create_all()
        inspector = db.inspect(db.engine)
        if 'feedback' in inspector.get_table_names():
            cols = {c['name'] for c in inspector.get_columns('feedback')}
            if 'status' not in cols:
                db.session.execute(db.text("ALTER TABLE feedback ADD COLUMN status VARCHAR(20) NOT NULL DEFAULT 'Unread'"))
                db.session.commit()
        if 'return_request' in inspector.get_table_names():
            rr_cols = {c['name'] for c in inspector.get_columns('return_request')}
            if {'status'}.issubset(rr_cols):
                map_legacy_return_statuses()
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