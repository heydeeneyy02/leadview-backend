import re
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


ScoringMode = Literal["web_designer", "agency_seo"]
WebsiteFilter = Literal["all", "no_website", "has_website"]
EmailFilter = Literal["all", "has_email", "missing_email"]
EmailSource = Literal["website", "enrichment_api", "manual", "not_found"]
LeadStatus = Literal["New Lead", "Contacted", "Follow Up"]


# --- Settings ---
class SettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    scoring_mode: ScoringMode
    monthly_credits: int
    credits_left: int
    updated_at: datetime


class SettingsUpdate(BaseModel):
    scoring_mode: Optional[ScoringMode] = None
    monthly_credits: Optional[int] = Field(default=None, ge=1)
    credits_left: Optional[int] = Field(default=None, ge=0)


# --- Leads ---
class LeadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    google_place_id: str
    company: str
    category: str
    city: str
    area: str
    owner: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    email_source: EmailSource = "not_found"
    reviews: int
    rating: float
    is_24x7: bool
    website: Optional[str] = None
    status: LeadStatus
    notes: Optional[str] = None
    score: int
    last_search_run_id: Optional[int] = None
    created_at: datetime
    updated_at: datetime


class LeadUpdate(BaseModel):
    status: Optional[LeadStatus] = None
    owner: Optional[str] = Field(default=None, max_length=120)
    email: Optional[str] = Field(default=None, max_length=160)
    notes: Optional[str] = None

    @field_validator("owner")
    @classmethod
    def validate_owner(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return ""
        if not re.fullmatch(r"[A-Za-z][A-Za-z\s.'-]{1,79}", cleaned):
            raise ValueError("Please enter a valid owner name.")
        return cleaned

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return ""
        if not re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", cleaned):
            raise ValueError("Please enter a valid email address.")
        return cleaned


class BulkLeadItem(BaseModel):
    google_place_id: str = Field(min_length=1, max_length=128)
    company: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=80)
    city: str = Field(min_length=1, max_length=80)
    area: str = Field(default="", max_length=120)
    owner: Optional[str] = Field(default=None, max_length=120)
    phone: Optional[str] = Field(default=None, max_length=40)
    email: Optional[str] = Field(default=None, max_length=160)
    email_source: EmailSource = "not_found"
    reviews: int = Field(default=0, ge=0)
    rating: float = Field(default=0.0, ge=0.0, le=5.0)
    is_24x7: bool = False
    website: Optional[str] = Field(default=None, max_length=255)
    last_search_run_id: Optional[int] = None


class BulkImportRequest(BaseModel):
    leads: list[BulkLeadItem] = Field(default_factory=list)


class BulkImportResponse(BaseModel):
    imported_count: int
    skipped_count: int
    leads: list[LeadOut] = Field(default_factory=list)


# --- Search Runs ---
class SearchRunCreate(BaseModel):
    business_type: str = Field(min_length=1, max_length=80)
    cities: list[str] = Field(min_length=1)
    min_reviews: int = Field(default=0, ge=0)
    max_reviews: Optional[int] = Field(default=None, ge=0)
    min_rating: float = Field(default=0.0, ge=0.0, le=5.0)
    website_filter: WebsiteFilter = "all"
    save_leads: bool = False

    @field_validator("business_type")
    @classmethod
    def validate_business_type(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned or cleaned.lower() == "all":
            raise ValueError("Business Type and City/Area are required to start a search.")
        return cleaned

    @field_validator("cities")
    @classmethod
    def validate_cities(cls, value: list[str]) -> list[str]:
        cleaned = [c.strip() for c in (value or []) if c and c.strip()]
        if not cleaned:
            raise ValueError("Business Type and City/Area are required to start a search.")
        return cleaned


class SearchRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    business_type: str
    cities_json: list[str]
    min_reviews: int
    max_reviews: Optional[int] = None
    min_rating: float
    website_filter: WebsiteFilter
    checked_count: int
    matched_count: int
    new_count: int
    emails_found_count: int = 0
    status: str
    created_at: datetime


class SearchRunDetailOut(SearchRunOut):
    leads: list[LeadOut] = Field(default_factory=list)
    credits_left: Optional[int] = None


# --- Saved Lists ---
class SavedListCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: Optional[str] = Field(default=None, max_length=255)


class SavedListOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: Optional[str] = None
    lead_ids: list[int] = Field(default_factory=list)
    created_at: datetime


class SavedListItemAdd(BaseModel):
    lead_id: int


# --- CSV Exports ---
class CsvExportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    filename: str
    scope_label: str
    row_count: int
    created_at: datetime
