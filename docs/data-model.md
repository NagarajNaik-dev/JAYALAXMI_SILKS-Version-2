# Data model

This reference reflects the SQLAlchemy models in [`models.py`](../models.py). The ER diagram uses database foreign keys, including some whose models do not define an ORM relationship property.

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

`USER o|--o{ ORDER` reflects nullable `Order.user_id`; a guest/legacy order can have no linked user. `ReturnRequest.exchange_product_id` and `OrderGift.gift_tier_item_id` are also nullable. The notation describes foreign-key cardinality; it does not imply that every edge has an ORM relationship property.

## Tables and columns

Types below use the SQLAlchemy column types declared in the models. `PK` is a primary key; `FK` identifies the referenced table. `NULL` marks nullable fields. For columns without an explicit `nullable` setting, SQLAlchemy's default applies; this reference does not infer a `NOT NULL` constraint. The table records model declarations, not a live database inspection.

| SQL table / model | Columns |
|---|---|
| `user` / `User` | `id` (Integer, PK); `name` (String 120); `email` (String 120, unique); `google_id` (String 100, unique, NULL); `password_hash` (String 256, NULL, legacy compatibility); `role` (String 20, default `customer`, indexed); `created_at` (DateTime). |
| `feedback` / `Feedback` | `id` (Integer, PK); `name` (String 120); `email` (String 120); `message` (Text); `status` (String 20, default `Unread`, indexed); `created_at` (DateTime). |
| `product` / `Product` | `id` (Integer, PK); `name` (String 150); `category` (String 100); `brand` (String 100); `price` (Float); `img` (String 200); `stock` (Integer, NULL; `NULL` means untracked); `is_active` (Boolean, default `true`); `is_premium` (Boolean, default `false`); `created_at` (DateTime). |
| `order` / `Order` | `id` (Integer, PK); `user_id` (Integer, FK -> `user.id`, NULL); `customer_name` (String 120); `customer_email` (String 120); `customer_phone` (String 20, NULL); `shipping_address` (Text, NULL); `total_amount` (Float); `status` (String 20, default `Pending`); `items` (JSON); `status_history` (JSON); `delivered_at` (DateTime, NULL); `product_stock_restored` (Boolean, default `false`); `created_at` (DateTime). |
| `return_request` / `ReturnRequest` | `id` (Integer, PK); `order_id` (Integer, FK -> `order.id`, indexed); `user_id` (Integer, FK -> `user.id`, indexed); `order_line_index` (Integer, NULL); `quantity` (Integer, default `1`); `exchange_product_id` (Integer, FK -> `product.id`, NULL, indexed); `exchange_note` (Text, NULL); `original_amount` (Numeric 10,2, NULL); `replacement_amount` (Numeric 10,2, NULL); `difference_due` (Numeric 10,2, default `0`); `difference_paid_at` (DateTime, NULL); `replacement_stock_taken` (Boolean, default `false`); `returned_stock_restored` (Boolean, default `false`); `reason` (String 40); `details` (Text, NULL); `status` (String 30, default `Requested`, indexed); `staff_note` (Text, NULL); `staff_note_history` (JSON); `created_at` (DateTime); `updated_at` (DateTime). |
| `return_photo` / `ReturnPhoto` | `id` (Integer, PK); `return_request_id` (Integer, FK -> `return_request.id`, indexed); `content_type` (String 50); `data` (LargeBinary); `byte_size` (Integer); `created_at` (DateTime). |
| `product_review` / `ProductReview` | `id` (Integer, PK); `product_id` (Integer, FK -> `product.id`, indexed); `user_id` (Integer, FK -> `user.id`, indexed); `rating` (Integer); `comment` (String 1000, NULL); `is_visible` (Boolean, default `true`, indexed); `created_at` (DateTime); `updated_at` (DateTime). Unique constraint on `(user_id, product_id)`; check constraint `rating >= 1 AND rating <= 5`. |
| `pending_product` / `PendingProduct` | `id` (Integer, PK); `name` (String 150); `category` (String 100); `brand` (String 100); `price` (Float); `image_filename` (String 200); `proposed_by_id` (Integer, FK -> `user.id`); `status` (String 20, default `pending`); `created_at` (DateTime). |
| `product_image` / `ProductImage` | `id` (Integer, PK); `content_type` (String 50); `data` (LargeBinary); `byte_size` (Integer); `created_at` (DateTime). No product FK: `Product.img` stores the media URL/reference. |
| `event` / `Event` | `id` (Integer, PK); `name` (String 120); `event_type` (String 20, default `festival`); `theme` (String 30, default `generic`); `headline` (String 200, NULL); `subtext` (String 500, NULL); `starts_on` (Date, NULL); `ends_on` (Date, NULL); `festival_date` (Date, NULL); `repeat_yearly` (Boolean, default `false`); `priority` (Integer, default `0`); `web_discount_percent` (Float, default `0.0`); `store_offer_text` (String 200, NULL); `is_active` (Boolean, default `false`); `created_at` (DateTime); `updated_at` (DateTime). |
| `event_product` / `EventProduct` | `id` (Integer, PK); `event_id` (Integer, FK -> `event.id`, indexed); `product_id` (Integer, FK -> `product.id`, indexed). Unique constraint on `(event_id, product_id)`. |
| `deletion_request` / `DeletionRequest` | `id` (Integer, PK); `request_type` (String 30); `target_id` (Integer, NULL); `target_name` (String 200); `parent_section` (String 100, NULL); `requested_by_id` (Integer, FK -> `user.id`); `reason` (String 500, NULL); `status` (String 20, default `Pending`, indexed); `created_at` (DateTime). |
| `gift_tier` / `GiftTier` | `id` (Integer, PK); `name` (String 120); `min_amount` (Integer); `max_amount` (Integer, NULL); `is_active` (Boolean, default `false`); `valid_from` (Date, NULL); `valid_to` (Date, NULL); `sort_order` (Integer, default `0`); `created_at` (DateTime); `updated_at` (DateTime). |
| `gift_tier_item` / `GiftTierItem` | `id` (Integer, PK); `tier_id` (Integer, FK -> `gift_tier.id`, `ON DELETE CASCADE`, indexed); `name` (String 120); `quantity` (Integer, default `1`); `choice_group` (String 80, NULL); `stock` (Integer, NULL; `NULL` means untracked). |
| `order_gift` / `OrderGift` | `id` (Integer, PK); `order_id` (Integer, FK -> `order.id`, `ON DELETE CASCADE`, indexed); `gift_tier_item_id` (Integer, FK -> `gift_tier_item.id`, NULL, `ON DELETE SET NULL`); `tier_name` (String 120); `item_name` (String 120); `quantity` (Integer, default `1`); `stock_restored` (Boolean, default `false`). |

## Relationships and implicit structure

- `Event` to `Product` is represented by the explicit `event_product` join table.
- `Order.items` stores order lines as JSON (including price snapshots and quantity); there is no `OrderItem` table. `Order.status_history` is also JSON.
- `Product.img` is a string reference, not a foreign key to `product_image`; processed bytes live in `product_image`.
- `Feedback.email` is a text column without a `user_id` foreign key.
- `Order.user_id`, `PendingProduct.proposed_by_id`, `DeletionRequest.requested_by_id`, and `OrderGift.gift_tier_item_id` have database foreign keys but no corresponding explicit relationship property on that model.
- ORM relationships explicitly declared include `Order.gifts`; `ReturnRequest.order`, `.user`, `.exchange_product`, and `.photos`; `ReturnPhoto.return_request`; `ProductReview.product` and `.user`; `Event.products`; `EventProduct.product`; `DeletionRequest.requested_by`; and `GiftTier.items` (which provides the `GiftTierItem.tier` back-reference).
- `ReturnRequest.difference_due` has a non-negative check constraint. `ProductReview.rating` is constrained to 1-5, and a user can have at most one review per product.
