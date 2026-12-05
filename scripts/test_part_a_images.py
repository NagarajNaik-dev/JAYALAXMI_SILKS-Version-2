# This standalone suite checks product-image uploads, storage, and serving.
# It imports app.py and models.py and uses an in-memory SQLite database.
# If you only remember one thing: uploaded image bytes are tested without Supabase.
"""
Tests for PART A: Keep Uploaded Product Images Permanently in the Database.
Runs strictly against an isolated in-memory SQLite database.
"""
import io
import os
import sys
import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
os.environ['USE_SUPABASE'] = 'false'
os.environ['DATABASE_URL'] = 'sqlite:///:memory:'

from PIL import Image
from werkzeug.datastructures import FileStorage
import app as app_mod
from models import db, User, Product, PendingProduct, ProductImage, Event, EventProduct

app = app_mod.app
app.config['TESTING'] = True
app.config['WTF_CSRF_ENABLED'] = False
app.config['TERMS_GATE_ENABLED'] = False


# Give a test client the session values used for a signed-in user.
# Inputs are the client and a User row; it updates the session and returns nothing.
# Tests call it before making requests that require a particular role.
def login_as(client, user):
    with client.session_transaction() as sess:
        sess['user_id'] = user.id
        sess['user_name'] = user.name
        sess['user_role'] = user.role


# Build a test image in memory, optionally adding JPEG orientation metadata.
# Inputs select the image format, dimensions, color mode, and optional EXIF value.
# Returns encoded image bytes; upload tests use them without creating files.
def make_image_bytes(fmt='PNG', size=(1600, 900), mode='RGBA', exif_orientation=None):
    img = Image.new(mode, size, color=(128, 0, 0, 255) if 'A' in mode else (128, 0, 0))
    buf = io.BytesIO()
    save_kwargs = {}
    if fmt == 'JPEG' and exif_orientation is not None:
        exif = img.getexif()
        exif[0x0112] = exif_orientation  # Orientation tag
        save_kwargs['exif'] = exif.tobytes()
    img.save(buf, format=fmt, **save_kwargs)
    return buf.getvalue()


# Rebuild the test database and create users plus a legacy catalog product.
# Takes no arguments and returns a dictionary used by the image tests.
# Called once by the script entry point; all data stays in in-memory SQLite.
def setup_data():
    db.drop_all()
    db.create_all()
    app_mod.clear_event_cache()
    app_mod.clear_gift_tier_cache()

    admin = User(name="Admin", email="admin@test.local", role="admin")
    staff = User(name="Staff", email="staff@test.local", role="staff")
    customer = User(name="Customer", email="cust@test.local", role="customer")
    db.session.add_all([admin, staff, customer])

    # Existing legacy static-image product (uses an actual static image file if present, or placeholder fallback)
    legacy_prod = Product(
        name="Legacy Silk Saree",
        category="Womenswear",
        brand="Sarees",
        price=4500.0,
        img="legacy_missing_or_static.jpg",
    )
    db.session.add(legacy_prod)
    db.session.commit()
    return {"admin": admin, "staff": staff, "customer": customer, "legacy_prod": legacy_prod}


# Check ProductImage fields and the configured upload-size limit.
# Takes no arguments, reads app/model settings, and returns nothing.
# Called by the entry point before upload tests.
def test_product_image_model_and_config():
    print("\n[TEST 1] ProductImage Model & MAX_CONTENT_LENGTH")
    assert hasattr(app_mod, 'ProductImage')
    for col in ('id', 'content_type', 'data', 'byte_size', 'created_at'):
        assert hasattr(ProductImage, col), f"ProductImage missing column {col}"
    assert app.config.get('MAX_CONTENT_LENGTH') == 5 * 1024 * 1024
    print("PASS: ProductImage model columns and 5 MB MAX_CONTENT_LENGTH verified.")


# Upload image formats, then verify processing and the public media response.
# Input is the fixture dictionary; it creates rows and returns the PNG product.
# Called by the entry point; its output is passed to the next two tests.
def test_upload_processing_and_serving(data):
    print("\n[TEST 2] Upload Validation, Pillow Processing, and /media/product/<id>")
    client = app.test_client()
    login_as(client, data["staff"])

    # 1. Valid large PNG (1600x900 RGBA) -> resized <= 1000, RGB, stored in DB
    png_bytes = make_image_bytes(fmt='PNG', size=(1600, 900), mode='RGBA')
    resp = client.post(
        '/staff/add-product',
        data={
            'name': 'Uploaded Kanchipuram PNG',
            'category': 'Womenswear',
            'brand': 'Sarees',
            'price': '8500',
            'image': (io.BytesIO(png_bytes), 'saree.png', 'image/png'),
        },
        content_type='multipart/form-data',
        follow_redirects=True,
    )
    assert resp.status_code == 200
    prod_png = Product.query.filter_by(name='Uploaded Kanchipuram PNG').first()
    assert prod_png is not None
    assert prod_png.img.startswith('/media/product/')
    img_id = int(prod_png.img.rsplit('/', 1)[-1])
    img_row = ProductImage.query.get(img_id)
    assert img_row is not None
    assert img_row.byte_size == len(img_row.data)
    assert img_row.content_type in ('image/webp', 'image/jpeg')

    with Image.open(io.BytesIO(img_row.data)) as processed:
        w, h = processed.size
        assert max(w, h) <= 1000, f"Expected max dimension <= 1000, got {(w, h)}"
        assert processed.mode == 'RGB', f"Expected RGB, got {processed.mode}"

    # 2. Valid JPEG with EXIF Orientation=6 (90 deg rotation swaps 800x1200 -> 1200x800, then resizes <= 1000)
    jpg_bytes = make_image_bytes(fmt='JPEG', size=(800, 1200), mode='RGB', exif_orientation=6)
    resp_jpg = client.post(
        '/staff/add-product',
        data={
            'name': 'Uploaded Kurta EXIF',
            'category': 'Menswear',
            'brand': 'Royal',
            'price': '2400',
            'image': (io.BytesIO(jpg_bytes), 'kurta.jpg', 'image/jpeg'),
        },
        content_type='multipart/form-data',
        follow_redirects=True,
    )
    assert resp_jpg.status_code == 200
    prod_jpg = Product.query.filter_by(name='Uploaded Kurta EXIF').first()
    assert prod_jpg is not None and prod_jpg.img.startswith('/media/product/')
    img_jpg_row = ProductImage.query.get(int(prod_jpg.img.rsplit('/', 1)[-1]))
    with Image.open(io.BytesIO(img_jpg_row.data)) as processed_jpg:
        pw, ph = processed_jpg.size
        assert pw > ph and max(pw, ph) <= 1000, f"EXIF orientation & resize failed: {(pw, ph)}"

    # 3. Valid WebP upload
    webp_bytes = make_image_bytes(fmt='WEBP', size=(600, 600), mode='RGB')
    resp_webp = client.post(
        '/staff/add-product',
        data={
            'name': 'Uploaded Watch WebP',
            'category': 'Watches',
            'brand': 'Titan',
            'price': '3999',
            'image': (io.BytesIO(webp_bytes), 'watch.webp', 'image/webp'),
        },
        content_type='multipart/form-data',
        follow_redirects=True,
    )
    assert resp_webp.status_code == 200
    prod_webp = Product.query.filter_by(name='Uploaded Watch WebP').first()
    assert prod_webp is not None and prod_webp.img.startswith('/media/product/')

    # 4. Serve route headers, bytes, ETag, 304, 404
    anon = app.test_client()
    r_serve = anon.get(prod_png.img)
    assert r_serve.status_code == 200
    assert r_serve.data == img_row.data
    assert r_serve.mimetype == img_row.content_type
    cc = r_serve.headers.get('Cache-Control', '')
    assert 'public' in cc and 'max-age=31536000' in cc and 'immutable' in cc
    etag = r_serve.headers.get('ETag')
    assert etag
    r_304 = anon.get(prod_png.img, headers={'If-None-Match': etag})
    assert r_304.status_code == 304
    assert anon.get('/media/product/999999').status_code == 404

    print("PASS: PNG/JPEG(EXIF)/WebP uploaded to DB, resized <=1000px, and served with immutable + ETag.")
    return prod_png


# Check invalid uploads are rejected and replacing an image removes its old row.
# Inputs are the fixture and uploaded product; it changes test rows and returns nothing.
# Called after the valid-upload test.
def test_rejections_and_replacement(data, prod_png):
    print("\n[TEST 3] Reject Non-Image, Spoofed Magic Bytes, Oversized, & Image Replacement")
    client = app.test_client()
    login_as(client, data["staff"])
    initial_img_count = ProductImage.query.count()

    # Non-image file
    client.post(
        '/staff/add-product',
        data={
            'name': 'Bad Text File',
            'category': 'Menswear',
            'brand': 'Royal',
            'price': '1000',
            'image': (io.BytesIO(b'hello world'), 'bad.jpg', 'image/jpeg'),
        },
        content_type='multipart/form-data',
        follow_redirects=True,
    )
    assert Product.query.filter_by(name='Bad Text File').first() is None
    assert ProductImage.query.count() == initial_img_count

    # Wrong content_type even with PNG bytes
    png_bytes = make_image_bytes(fmt='PNG', size=(200, 200), mode='RGB')
    client.post(
        '/staff/add-product',
        data={
            'name': 'Bad Content Type',
            'category': 'Menswear',
            'brand': 'Royal',
            'price': '1000',
            'image': (io.BytesIO(png_bytes), 'good.png', 'text/plain'),
        },
        content_type='multipart/form-data',
        follow_redirects=True,
    )
    assert Product.query.filter_by(name='Bad Content Type').first() is None
    assert ProductImage.query.count() == initial_img_count

    # Oversized (> 5 MB)
    oversized = b'\x89PNG\r\n\x1a\n' + (b'0' * (5 * 1024 * 1024 + 1024))
    r_over = client.post(
        '/staff/add-product',
        data={
            'name': 'Oversized File',
            'category': 'Menswear',
            'brand': 'Royal',
            'price': '1000',
            'image': (io.BytesIO(oversized), 'big.png', 'image/png'),
        },
        content_type='multipart/form-data',
    )
    assert r_over.status_code in (302, 400, 413)
    assert Product.query.filter_by(name='Oversized File').first() is None
    assert ProductImage.query.count() == initial_img_count

    # Replace image helper: creates new row, updates Product.img, deletes old row
    old_img_url = prod_png.img
    old_img_id = int(old_img_url.rsplit('/', 1)[-1])
    new_fs = FileStorage(
        stream=io.BytesIO(make_image_bytes(fmt='JPEG', size=(400, 400), mode='RGB')),
        filename='replacement.jpg',
        content_type='image/jpeg',
    )
    app_mod.replace_product_image(prod_png, new_fs)
    db.session.commit()
    assert prod_png.img != old_img_url
    assert prod_png.img.startswith('/media/product/')
    assert ProductImage.query.get(old_img_id) is None, "Old ProductImage row should be deleted on replacement"
    new_img_id = int(prod_png.img.rsplit('/', 1)[-1])
    assert ProductImage.query.get(new_img_id) is not None

    print("PASS: Invalid/oversized uploads rejected; image replacement cleans up old DB row.")


# Check staff proposals, admin decisions, and image links on rendered pages.
# Inputs are the fixture and uploaded product; it sends requests and returns nothing.
# Called by the entry point after image upload tests.
def test_proposal_flow_and_template_rendering(data, prod_png):
    print("\n[TEST 4] PendingProduct Proposal Flow & product_img_url Everywhere")
    client = app.test_client()
    login_as(client, data["staff"])

    webp_bytes = make_image_bytes(fmt='WEBP', size=(900, 900), mode='RGB')
    r_prop = client.post(
        '/staff/propose-product',
        data={
            'name': 'Proposed Silk Dhoti',
            'category': 'Menswear',
            'brand': 'Royal',
            'price': '3200',
            'image': (io.BytesIO(webp_bytes), 'dhoti.webp', 'image/webp'),
        },
        content_type='multipart/form-data',
        follow_redirects=True,
    )
    assert r_prop.status_code == 200
    prop = PendingProduct.query.filter_by(name='Proposed Silk Dhoti').first()
    assert prop is not None
    assert prop.image_filename.startswith('/media/product/')

    # Admin approvals renders the DB image
    login_as(client, data["admin"])
    approvals_html = client.get('/admin/approvals').get_data(as_text=True)
    assert prop.image_filename in approvals_html

    # Approve proposal -> Product.img keeps '/media/product/<id>'
    client.post(f'/admin/approvals/{prop.id}/approve', follow_redirects=True)
    approved_prod = Product.query.filter_by(name='Proposed Silk Dhoti').first()
    assert approved_prod is not None
    assert approved_prod.img == prop.image_filename

    # Rejected proposal cleans up unreferenced ProductImage
    r_prop2 = client.post(
        '/staff/propose-product',
        data={
            'name': 'Rejected Item',
            'category': 'Menswear',
            'brand': 'Royal',
            'price': '1200',
            'image': (io.BytesIO(webp_bytes), 'rej.webp', 'image/webp'),
        },
        content_type='multipart/form-data',
        follow_redirects=True,
    )
    assert r_prop2.status_code == 200
    prop2 = PendingProduct.query.filter_by(name='Rejected Item').first()
    prop2_img_id = int(prop2.image_filename.rsplit('/', 1)[-1])
    client.post(f'/admin/approvals/{prop2.id}/reject', follow_redirects=True)
    assert ProductImage.query.get(prop2_img_id) is None

    # Link prod_png to a live event so /offers also renders it
    today = app_mod.now_ist().date()
    ev = Event(
        name='Image Test Event',
        starts_on=today - datetime.timedelta(days=1),
        ends_on=today + datetime.timedelta(days=3),
        web_discount_percent=5.0,
        is_active=True,
    )
    db.session.add(ev)
    db.session.flush()
    db.session.add(EventProduct(event_id=ev.id, product_id=prod_png.id))
    db.session.commit()

    # Verify product_img_url helper behavior directly
    assert app_mod.product_img_url('/media/product/42') == '/media/product/42'
    assert app_mod.product_img_url('https://cdn.example.com/x.jpg') == 'https://cdn.example.com/x.jpg'
    assert app_mod.product_img_url('http://cdn.example.com/x.jpg') == 'http://cdn.example.com/x.jpg'

    # Check rendered pages contain uploaded DB image URL AND legacy product still displays
    assert prod_png.img in client.get('/category/Womenswear').get_data(as_text=True)
    assert prod_png.img in client.get(f'/product/{prod_png.id}').get_data(as_text=True)
    assert prod_png.img in client.get('/offers').get_data(as_text=True)
    assert prod_png.img in client.get('/staff/catalog').get_data(as_text=True)
    assert prod_png.img in client.get(f'/admin/events/{ev.id}/products').get_data(as_text=True)
    assert approved_prod.img in client.get('/menswear/Royal').get_data(as_text=True)

    # Legacy static product renders without error
    legacy_detail = client.get(f"/product/{data['legacy_prod'].id}")
    assert legacy_detail.status_code == 200
    assert 'product-placeholder.svg' in legacy_detail.get_data(as_text=True) or 'static/images/' in legacy_detail.get_data(as_text=True)

    print("PASS: Proposal flow, approvals, and product_img_url across all templates verified.")


if __name__ == '__main__':
    with app.app_context():
        data = setup_data()
        test_product_image_model_and_config()
        prod_png = test_upload_processing_and_serving(data)
        test_rejections_and_replacement(data, prod_png)
        test_proposal_flow_and_template_rendering(data, prod_png)
        print("\n==================================================")
        print("ALL PART A IMAGE STORAGE TESTS PASSED!")
        print("==================================================")
