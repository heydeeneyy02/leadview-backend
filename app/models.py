from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum as SAEnum,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(160), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False, default="LeadFinder Admin")
    plan: Mapped[str] = mapped_column(String(60), nullable=False, default="Pro Plan")
    role: Mapped[str] = mapped_column(String(30), nullable=False, default="user")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )


class AppSettings(Base):
    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    scoring_mode: Mapped[str] = mapped_column(
        SAEnum("web_designer", "agency_seo", name="scoring_mode_enum"),
        nullable=False,
        default="web_designer",
    )
    monthly_credits: Mapped[int] = mapped_column(Integer, nullable=False, default=500)
    credits_left: Mapped[int] = mapped_column(Integer, nullable=False, default=500)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class SearchRun(Base):
    __tablename__ = "search_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    business_type: Mapped[str] = mapped_column(String(80), nullable=False, default="All")
    cities_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    min_reviews: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_reviews: Mapped[int] = mapped_column(Integer, nullable=False, default=300)
    min_rating: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    website_filter: Mapped[str] = mapped_column(
        SAEnum("all", "no_website", "has_website", name="website_filter_enum"),
        nullable=False,
        default="all",
    )
    checked_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    matched_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    new_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    emails_found_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="completed")
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )

    leads: Mapped[list["Lead"]] = relationship("Lead", back_populates="last_search_run")


class Lead(Base):
    __tablename__ = "leads"
    __table_args__ = (
        UniqueConstraint("user_id", "google_place_id", name="uq_leads_user_place"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    google_place_id: Mapped[str] = mapped_column(String(128), nullable=False)
    company: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(80), nullable=False)
    city: Mapped[str] = mapped_column(String(80), nullable=False)
    area: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    owner: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    email_source: Mapped[str] = mapped_column(
        SAEnum("website", "enrichment_api", "manual", "not_found", name="email_source_enum"),
        nullable=False,
        default="not_found",
    )
    reviews: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rating: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    is_24x7: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    website: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(
        SAEnum("New Lead", "Contacted", "Follow Up", name="lead_status_enum"),
        nullable=False,
        default="New Lead",
    )
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_search_run_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("search_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    last_search_run: Mapped[Optional["SearchRun"]] = relationship(
        "SearchRun",
        back_populates="leads",
    )
    list_items: Mapped[list["SavedListItem"]] = relationship(
        "SavedListItem",
        back_populates="lead",
        cascade="all, delete-orphan",
    )


class SavedList(Base):
    __tablename__ = "saved_lists"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )

    items: Mapped[list["SavedListItem"]] = relationship(
        "SavedListItem",
        back_populates="saved_list",
        cascade="all, delete-orphan",
    )


class SavedListItem(Base):
    __tablename__ = "saved_list_items"

    list_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("saved_lists.id", ondelete="CASCADE"),
        primary_key=True,
    )
    lead_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("leads.id", ondelete="CASCADE"),
        primary_key=True,
    )

    saved_list: Mapped["SavedList"] = relationship("SavedList", back_populates="items")
    lead: Mapped["Lead"] = relationship("Lead", back_populates="list_items")


class CsvExport(Base):
    __tablename__ = "csv_exports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    filename: Mapped[str] = mapped_column(String(200), nullable=False)
    scope_label: Mapped[str] = mapped_column(String(160), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )
