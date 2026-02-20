import os
from datetime import datetime, timedelta
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

# Use DATABASE_URL (Postgres on Railway) if available; otherwise fall back to local SQLite file
DB_PATH = os.path.join(os.path.dirname(__file__), 'analytics.db')
DATABASE_URL = os.environ.get('DATABASE_URL')

if DATABASE_URL:
    # PostgreSQL
    engine = create_engine(DATABASE_URL, future=True)
    # PostgreSQL-compatible SQL
    CREATE_SQL = '''
    CREATE TABLE IF NOT EXISTS events (
        id SERIAL PRIMARY KEY,
        slug TEXT NOT NULL,
        type TEXT NOT NULL,
        item_index INTEGER,
        ts TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    '''
else:
    # SQLite
    engine = create_engine(f"sqlite:///{DB_PATH}", future=True, connect_args={"check_same_thread": False})
    # SQLite-specific SQL
    CREATE_SQL = '''
    CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        slug TEXT NOT NULL,
        type TEXT NOT NULL,
        item_index INTEGER,
        ts TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    '''


def init_db():
    """Create the events table if it does not exist."""
    try:
        with engine.begin() as conn:
            conn.execute(text(CREATE_SQL))
    except SQLAlchemyError as e:
        # Log the error for debugging on PythonAnywhere
        import logging
        logging.error(f"Database initialization error: {e}")
        raise


def record_event(slug, etype, item_index=None):
    init_db()
    try:
        with engine.begin() as conn:
            conn.execute(
                text('INSERT INTO events (slug, type, item_index) VALUES (:slug, :type, :item_index)'),
                {'slug': slug, 'type': etype, 'item_index': item_index}
            )
    except SQLAlchemyError as e:
        import logging
        logging.error(f"Error recording event: {e}")
        raise


def record_scan(slug):
    record_event(slug, 'scan')


def record_click(slug, item_index=None):
    record_event(slug, 'click', item_index)


def get_monthly_summary(slug, year=None, month=None):
    init_db()
    now = datetime.utcnow()
    if year is None:
        year = now.year
    if month is None:
        month = now.month

    start = datetime(year, month, 1)
    if month == 12:
        end = datetime(year + 1, 1, 1)
    else:
        end = datetime(year, month + 1, 1)

    try:
        with engine.connect() as conn:
            # Use scalar() for single value results
            scans_result = conn.execute(
                text('SELECT COUNT(*) as cnt FROM events WHERE slug=:slug AND type=:type AND ts>=:start AND ts<:end'),
                {'slug': slug, 'type': 'scan', 'start': start, 'end': end}
            )
            scans = scans_result.scalar() or 0

            clicks_result = conn.execute(
                text('SELECT COUNT(*) as cnt FROM events WHERE slug=:slug AND type=:type AND ts>=:start AND ts<:end'),
                {'slug': slug, 'type': 'click', 'start': start, 'end': end}
            )
            clicks = clicks_result.scalar() or 0

            # Fetch top items with proper result handling
            top_items_res = conn.execute(
                text('SELECT item_index, COUNT(*) as cnt FROM events WHERE slug=:slug AND type=:type AND ts>=:start AND ts<:end GROUP BY item_index ORDER BY cnt DESC LIMIT 10'),
                {'slug': slug, 'type': 'click', 'start': start, 'end': end}
            )

            # Handle both PostgreSQL and SQLite result formats
            top_items = []
            for row in top_items_res:
                # Handle both dict-like and tuple-like access
                if hasattr(row, '_mapping'):
                    item_idx = row._mapping['item_index']
                    cnt = row._mapping['cnt']
                elif hasattr(row, 'keys'):
                    item_idx = row['item_index']
                    cnt = row['cnt']
                else:
                    item_idx = row[0]
                    cnt = row[1]
                top_items.append({'index': item_idx, 'clicks': cnt})

        return {
            'year': year,
            'month': month,
            'scans': int(scans),
            'clicks': int(clicks),
            'top_items': top_items
        }
    except SQLAlchemyError as e:
        import logging
        logging.error(f"Error in get_monthly_summary: {e}")
        raise


def get_top_items(slug, since_days=30):
    init_db()
    since = datetime.utcnow() - timedelta(days=since_days)

    try:
        with engine.connect() as conn:
            res = conn.execute(
                text('SELECT item_index, COUNT(*) as cnt FROM events WHERE slug=:slug AND type=:type AND ts>=:since GROUP BY item_index ORDER BY cnt DESC LIMIT 20'),
                {'slug': slug, 'type': 'click', 'since': since}
            )

            # Handle both PostgreSQL and SQLite result formats
            items = []
            for row in res:
                if hasattr(row, '_mapping'):
                    item_idx = row._mapping['item_index']
                    cnt = row._mapping['cnt']
                elif hasattr(row, 'keys'):
                    item_idx = row['item_index']
                    cnt = row['cnt']
                else:
                    item_idx = row[0]
                    cnt = row[1]
                items.append({'index': item_idx, 'clicks': cnt})

            return items
    except SQLAlchemyError as e:
        import logging
        logging.error(f"Error in get_top_items: {e}")
        raise


# Initialize on module import (but don't fail if DB is unavailable)
try:
    init_db()
except Exception as e:
    import logging
    logging.warning(f"Could not initialize DB on import: {e}")


if __name__ == '__main__':
    init_db()
    print('Initialized analytics DB at', DATABASE_URL if DATABASE_URL else DB_PATH)