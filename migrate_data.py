# This standalone script copies selected rows from the local SQLite database
# into the configured Supabase PostgreSQL database. An operator runs it manually;
# no Flask route calls it. If you only remember one thing: it inserts data remotely.
"""
migrate_data.py — One-off data migration: SQLite → Supabase (Postgres)

Usage:
    1. Set SUPABASE_DB_URL in your .env file
    2. Run:  python migrate_data.py

This script reads all rows from the local SQLite database (instance/shop.db)
and inserts them into the Supabase Postgres database, table by table, in
foreign-key-safe order:

    1. user           (no FK dependencies)
    2. feedback        (no FK dependencies)
    3. order           (FK → user.id)
    4. pending_product (FK → user.id)

The script:
- Does NOT modify the local SQLite database (read-only)
- Preserves original primary key IDs
- Handles JSON columns (Order.items, Order.status_history)
- Reports row counts per table
- Is idempotent-safe: will error on duplicate PKs if run twice
  (clear the Supabase tables first if you need to re-run)
"""

import os
import sys
import json
from dotenv import load_dotenv
from sqlalchemy import create_engine, MetaData, text

# Load .env
load_dotenv()

# --- Source: Local SQLite ---
SQLITE_PATH = os.path.join(os.path.dirname(__file__), 'instance', 'shop.db')
if not os.path.exists(SQLITE_PATH):
    print(f"ERROR: SQLite database not found at {SQLITE_PATH}")
    sys.exit(1)

sqlite_uri = f"sqlite:///{SQLITE_PATH}"
sqlite_engine = create_engine(sqlite_uri, echo=False)

# --- Target: Supabase Postgres ---
supabase_url = os.environ.get('SUPABASE_DB_URL', '')
if not supabase_url:
    print("ERROR: SUPABASE_DB_URL is not set in your .env or environment.")
    print("Add it to .env and try again.")
    sys.exit(1)

# Normalize postgres:// → postgresql://
if supabase_url.startswith("postgres://"):
    supabase_url = supabase_url.replace("postgres://", "postgresql://", 1)

pg_engine = create_engine(supabase_url, echo=False)

# --- Table migration order (respects foreign keys) ---
# user, feedback, and product have no FK dependencies → migrate first
# order and pending_product FK → user.id → migrate after user
TABLE_ORDER = ['user', 'feedback', 'product', 'order', 'pending_product']


# Copy one reflected source table into its matching destination table.
# Inputs are the table name and both database engines; returns rows inserted.
# Called by main() in foreign-key order and writes rows to the destination.
def migrate_table(table_name, src_engine, dst_engine):
    """Read all rows from source and insert into destination."""
    
    # Reflect table structure from source
    src_meta = MetaData()
    src_meta.reflect(bind=src_engine, only=[table_name])
    
    if table_name not in src_meta.tables:
        print(f"  ⚠ Table '{table_name}' not found in source DB — skipping.")
        return 0
    
    src_table = src_meta.tables[table_name]
    
    # Read all rows from source
    with src_engine.connect() as src_conn:
        rows = src_conn.execute(src_table.select()).fetchall()
    
    if not rows:
        print(f"  ℹ Table '{table_name}' is empty — nothing to migrate.")
        return 0
    
    # Get column names
    columns = [col.name for col in src_table.columns]
    
    # Convert rows to list of dicts
    row_dicts = []
    for row in rows:
        row_dict = {}
        for i, col_name in enumerate(columns):
            value = row[i]
            # Handle JSON columns stored as strings in SQLite
            if col_name in ('items', 'status_history') and isinstance(value, str):
                try:
                    value = json.loads(value)
                except (json.JSONDecodeError, TypeError):
                    pass
            row_dict[col_name] = value
        row_dicts.append(row_dict)
    
    # Reflect target table (it must already exist — run flask db upgrade first)
    dst_meta = MetaData()
    dst_meta.reflect(bind=dst_engine, only=[table_name])
    
    if table_name not in dst_meta.tables:
        print(f"  ✗ Table '{table_name}' not found in destination DB!")
        print(f"    Run 'flask db upgrade' first to create the schema on Supabase.")
        return 0
    
    dst_table = dst_meta.tables[table_name]
    
    # Insert rows into destination
    with dst_engine.begin() as dst_conn:
        for row_dict in row_dicts:
            dst_conn.execute(dst_table.insert().values(**row_dict))
    
    # Reset Postgres sequence to max(id) + 1 so new inserts don't collide
    try:
        with dst_engine.begin() as dst_conn:
            # Find the sequence name (typically tablename_id_seq)
            seq_name = f"{table_name}_id_seq"
            max_id = max(r['id'] for r in row_dicts)
            dst_conn.execute(text(f"SELECT setval('{seq_name}', {max_id}, true)"))
    except Exception as e:
        print(f"  ⚠ Could not reset sequence for '{table_name}': {e}")
    
    return len(row_dicts)


# Run the configured migration table by table and print its progress and totals.
# It reads the module-level engines and table order; called by the script entry point.
# Returns nothing and can insert data into Supabase.
def main():
    print("=" * 60)
    print("Jayalaxmi Silks — Data Migration: SQLite → Supabase")
    print("=" * 60)
    print(f"\nSource:  {SQLITE_PATH}")
    print(f"Target:  {supabase_url[:50]}...")
    print()
    
    total = 0
    for table_name in TABLE_ORDER:
        print(f"→ Migrating '{table_name}'...")
        count = migrate_table(table_name, sqlite_engine, pg_engine)
        print(f"  ✓ {count} row(s) migrated.")
        total += count
    
    print(f"\n{'=' * 60}")
    print(f"Migration complete! {total} total row(s) migrated across {len(TABLE_ORDER)} tables.")
    print(f"{'=' * 60}")
    print("\nNext steps:")
    print("  1. Set USE_SUPABASE=true in .env")
    print("  2. Run the app: python app.py")
    print("  3. Verify all pages work correctly")


if __name__ == '__main__':
    main()
