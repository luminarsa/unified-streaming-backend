from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.core.config import settings

engine = create_engine(settings.database_url, pool_pre_ping=True)


@event.listens_for(engine, "connect")
def set_database_timezone(dbapi_connection, connection_record):
    """Set every physical PostgreSQL connection to South African time."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute(
            "SELECT set_config('TimeZone', %s, false)",
            (settings.timezone,),
        )
    finally:
        cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
