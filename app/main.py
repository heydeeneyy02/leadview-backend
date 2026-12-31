import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import inspect, select, text

from app.config import settings
from app.database import Base, SessionLocal, engine
from app.models import AppSettings, User
from app.routers import admin, assistant, auth, leads, lists, search, settings as settings_router
from app.services.security import hash_password

logger = logging.getLogger(__name__)


def _ensure_admin_user(db) -> User:
    """Return the Admin user, creating or promoting one if needed."""
    admin_email = settings.DEFAULT_ADMIN_EMAIL.strip().lower()
    admin_password = settings.DEFAULT_ADMIN_PASSWORD

    if admin_email:
        admin_user = db.execute(
            select(User).where(User.email == admin_email)
        ).scalar_one_or_none()
        if admin_user is not None:
            if admin_user.role != "admin":
                admin_user.role = "admin"
                db.commit()
            return admin_user
        if admin_password:
            admin_user = User(
                email=admin_email,
                password_hash=hash_password(admin_password),
                name="LeadFinder Admin",
                plan="Pro Plan",
                role="admin",
            )
            db.add(admin_user)
            db.commit()
            db.refresh(admin_user)
            logger.info("Seeded default admin user: %s", admin_email)
            return admin_user

    first_admin = db.execute(
        select(User).where(User.role == "admin").order_by(User.id.asc())
    ).scalars().first()
    if first_admin is not None:
        return first_admin

    first_user = db.execute(select(User).order_by(User.id.asc())).scalars().first()
    if first_user is not None:
        first_user.role = "admin"
        db.commit()
        return first_user

    fallback_user = User(
        email=admin_email or "admin@leadfinder.local",
        password_hash=hash_password(admin_password or "LeadFinderAdmin!2026"),
        name="LeadFinder Admin",
        plan="Pro Plan",
        role="admin",
    )
    db.add(fallback_user)
    db.commit()
    db.refresh(fallback_user)
    return fallback_user


def _run_idempotent_multi_tenant_migration() -> None:
    """Safely add role & user_id columns to existing MySQL tables without losing data."""
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())

    # 1. Ensure users.role and users.is_active exist BEFORE querying User ORM
    if "users" in existing_tables:
        user_cols = {col["name"] for col in inspector.get_columns("users")}
        if "role" not in user_cols:
            with engine.begin() as conn:
                conn.execute(
                    text("ALTER TABLE users ADD COLUMN role VARCHAR(30) NOT NULL DEFAULT 'user'")
                )
            logger.info("Added users.role column.")
        if "is_active" not in user_cols:
            with engine.begin() as conn:
                conn.execute(
                    text("ALTER TABLE users ADD COLUMN is_active TINYINT(1) NOT NULL DEFAULT 1")
                )
            logger.info("Added users.is_active column.")

    # 2. Ensure all tables exist
    Base.metadata.create_all(bind=engine)

    # 3. Resolve Admin user id for backfilling any legacy/orphaned rows
    with SessionLocal() as db:
        admin_user = _ensure_admin_user(db)
        admin_id = admin_user.id

    # 4. Backfill user_id on all user-owned tables if missing
    inspector = inspect(engine)
    user_owned_tables = ["app_settings", "search_runs", "leads", "saved_lists", "csv_exports"]
    for table_name in user_owned_tables:
        if table_name not in inspector.get_table_names():
            continue
        cols = {col["name"] for col in inspector.get_columns(table_name)}
        with engine.begin() as conn:
            if "user_id" not in cols:
                conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN user_id INT NULL"))
                conn.execute(
                    text(f"UPDATE {table_name} SET user_id = :admin_id WHERE user_id IS NULL"),
                    {"admin_id": admin_id},
                )
                conn.execute(text(f"ALTER TABLE {table_name} MODIFY COLUMN user_id INT NOT NULL"))
                conn.execute(
                    text(f"CREATE INDEX ix_{table_name}_user_id ON {table_name} (user_id)")
                )
                conn.execute(
                    text(
                        f"ALTER TABLE {table_name} ADD CONSTRAINT fk_{table_name}_user_id "
                        f"FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE"
                    )
                )
                logger.info("Migrated %s.user_id and assigned existing rows to admin.", table_name)
            else:
                conn.execute(
                    text(f"UPDATE {table_name} SET user_id = :admin_id WHERE user_id IS NULL"),
                    {"admin_id": admin_id},
                )

    # 5. Replace legacy global unique index on leads.google_place_id with (user_id, google_place_id)
    inspector = inspect(engine)
    if "leads" in inspector.get_table_names():
        indexes = inspector.get_indexes("leads")
        uniques = inspector.get_unique_constraints("leads")
        legacy_unique_names = [
            idx["name"]
            for idx in indexes
            if idx.get("unique") and idx.get("column_names") == ["google_place_id"]
        ] + [
            uq["name"]
            for uq in uniques
            if uq.get("column_names") == ["google_place_id"]
        ]
        has_composite = any(
            uq.get("column_names") == ["user_id", "google_place_id"] for uq in uniques
        ) or any(
            idx.get("unique") and idx.get("column_names") == ["user_id", "google_place_id"]
            for idx in indexes
        )
        with engine.begin() as conn:
            for idx_name in set(legacy_unique_names):
                if idx_name:
                    conn.execute(text(f"ALTER TABLE leads DROP INDEX `{idx_name}`"))
                    logger.info("Dropped legacy global unique index %s on leads.", idx_name)
            if not has_composite:
                conn.execute(
                    text(
                        "ALTER TABLE leads ADD CONSTRAINT uq_leads_user_place "
                        "UNIQUE (user_id, google_place_id)"
                    )
                )
                logger.info("Added composite unique constraint uq_leads_user_place on leads.")

    # 6. Ensure Admin has an app_settings row & seed Super Admin if configured
    with SessionLocal() as db:
        existing_admin_settings = db.execute(
            select(AppSettings).where(AppSettings.user_id == admin_id)
        ).scalar_one_or_none()
        if existing_admin_settings is None:
            db.add(
                AppSettings(
                    user_id=admin_id,
                    scoring_mode="web_designer",
                    monthly_credits=500,
                    credits_left=500,
                )
            )
            db.commit()
            logger.info("Seeded default app_settings row for admin user.")

        super_email = settings.SUPER_ADMIN_EMAIL.strip().lower()
        super_password = settings.SUPER_ADMIN_PASSWORD
        super_name = (settings.SUPER_ADMIN_NAME or "Super Admin").strip()
        if super_email and super_password:
            super_user = db.execute(
                select(User).where(User.email == super_email)
            ).scalar_one_or_none()
            if super_user is None:
                super_user = User(
                    email=super_email,
                    password_hash=hash_password(super_password),
                    name=super_name,
                    plan="Super Admin",
                    role="super_admin",
                )
                db.add(super_user)
                db.flush()
                db.add(
                    AppSettings(
                        user_id=super_user.id,
                        scoring_mode="web_designer",
                        monthly_credits=500,
                        credits_left=500,
                    )
                )
                db.commit()
                logger.info("Seeded super_admin user: %s", super_email)
            else:
                changed = False
                if super_user.role != "super_admin":
                    super_user.role = "super_admin"
                    changed = True
                if super_user.name != super_name:
                    super_user.name = super_name
                    changed = True
                existing_super_settings = db.execute(
                    select(AppSettings).where(AppSettings.user_id == super_user.id)
                ).scalar_one_or_none()
                if existing_super_settings is None:
                    db.add(
                        AppSettings(
                            user_id=super_user.id,
                            scoring_mode="web_designer",
                            monthly_credits=500,
                            credits_left=500,
                        )
                    )
                    changed = True
                if changed:
                    db.commit()


def init_db_and_seed() -> None:
    """Idempotently migrate tables and seed default admin account on startup."""
    _run_idempotent_multi_tenant_migration()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db_and_seed()
    yield


app = FastAPI(
    title="Lead Finder API",
    version="1.0.0",
    description="FastAPI + MySQL backend for Lead Finder SaaS dashboard.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health", tags=["Health"])
def railway_health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/health", tags=["Health"])
def health_check() -> dict[str, str]:
    return {
        "status": "ok",
        "data_source": settings.DATA_SOURCE,
    }


app.include_router(auth.router)
app.include_router(search.router)
app.include_router(leads.router)
app.include_router(lists.router)
app.include_router(settings_router.router)
app.include_router(assistant.router)
app.include_router(admin.router)
