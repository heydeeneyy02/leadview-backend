import csv
import io
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_user
from app.models import CsvExport, Lead, User
from app.routers.settings import get_or_create_settings
from app.schemas import (
    BulkImportRequest,
    BulkImportResponse,
    CsvExportOut,
    EmailFilter,
    LeadOut,
    LeadStatus,
    LeadUpdate,
    WebsiteFilter,
)
from app.services.email_discovery import discover_email_for_lead
from app.services.scoring import calculate_lead_score

router = APIRouter(tags=["Leads & Exports"])


def _apply_lead_filters(
    stmt,
    business_type: Optional[str] = None,
    cities: Optional[str] = None,
    min_reviews: Optional[int] = None,
    max_reviews: Optional[int] = None,
    min_rating: Optional[float] = None,
    website_filter: WebsiteFilter = "all",
    email_filter: EmailFilter = "all",
    lead_status: Optional[LeadStatus] = None,
    q: Optional[str] = None,
):
    if business_type and business_type != "All":
        stmt = stmt.where(Lead.category == business_type)

    if cities:
        city_list = [c.strip() for c in cities.split(",") if c.strip()]
        if city_list:
            stmt = stmt.where(Lead.city.in_(city_list))

    if min_reviews is not None:
        stmt = stmt.where(Lead.reviews >= min_reviews)

    if max_reviews is not None:
        stmt = stmt.where(Lead.reviews <= max_reviews)

    if min_rating is not None and min_rating > 0:
        stmt = stmt.where(Lead.rating >= min_rating)

    if website_filter == "no_website":
        stmt = stmt.where(Lead.website.is_(None))
    elif website_filter == "has_website":
        stmt = stmt.where(Lead.website.is_not(None))

    if email_filter == "has_email":
        stmt = stmt.where(Lead.email.is_not(None), Lead.email != "")
    elif email_filter == "missing_email":
        stmt = stmt.where(or_(Lead.email.is_(None), Lead.email == ""))

    if lead_status:
        stmt = stmt.where(Lead.status == lead_status)

    if q and q.strip():
        pattern = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Lead.company.ilike(pattern),
                Lead.category.ilike(pattern),
                Lead.city.ilike(pattern),
                Lead.area.ilike(pattern),
                Lead.owner.ilike(pattern),
                Lead.phone.ilike(pattern),
                Lead.email.ilike(pattern),
            )
        )

    return stmt


@router.get("/api/leads", response_model=list[LeadOut])
def list_leads(
    business_type: Optional[str] = Query(default=None),
    cities: Optional[str] = Query(default=None, description="Comma-separated city names"),
    min_reviews: Optional[int] = Query(default=None, ge=0),
    max_reviews: Optional[int] = Query(default=None, ge=0),
    min_rating: Optional[float] = Query(default=None, ge=0.0, le=5.0),
    website_filter: WebsiteFilter = Query(default="all"),
    email_filter: EmailFilter = Query(default="all"),
    status_filter: Optional[LeadStatus] = Query(default=None, alias="status"),
    q: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[Lead]:
    stmt = select(Lead).where(Lead.user_id == current_user.id)
    stmt = _apply_lead_filters(
        stmt,
        business_type=business_type,
        cities=cities,
        min_reviews=min_reviews,
        max_reviews=max_reviews,
        min_rating=min_rating,
        website_filter=website_filter,
        email_filter=email_filter,
        lead_status=status_filter,
        q=q,
    )
    stmt = stmt.order_by(Lead.score.desc(), Lead.id.asc())
    return db.execute(stmt).scalars().all()


@router.post("/api/leads/bulk-import", response_model=BulkImportResponse, status_code=status.HTTP_201_CREATED)
def bulk_import_leads(
    payload: BulkImportRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BulkImportResponse:
    app_settings = get_or_create_settings(db, current_user.id)
    imported_leads: list[Lead] = []
    skipped_count = 0

    for item in payload.leads:
        dup_conditions = [Lead.google_place_id == item.google_place_id]
        if item.phone and item.phone.strip():
            dup_conditions.append(Lead.phone == item.phone.strip())

        existing = db.execute(
            select(Lead).where(Lead.user_id == current_user.id, or_(*dup_conditions))
        ).scalar_one_or_none()

        if existing is None:
            existing = db.execute(
                select(Lead).where(
                    Lead.user_id == current_user.id,
                    Lead.company == item.company,
                    Lead.city == item.city,
                )
            ).scalar_one_or_none()

        if existing is not None:
            skipped_count += 1
            continue

        score = calculate_lead_score(
            {
                "rating": item.rating,
                "reviews": item.reviews,
                "phone": item.phone,
                "owner": item.owner,
                "is_24x7": item.is_24x7,
                "website": item.website,
            },
            mode=app_settings.scoring_mode,
        )
        new_lead = Lead(
            user_id=current_user.id,
            google_place_id=item.google_place_id,
            company=item.company,
            category=item.category,
            city=item.city,
            area=item.area,
            owner=item.owner,
            phone=item.phone,
            email=item.email,
            email_source=item.email_source,
            reviews=item.reviews,
            rating=item.rating,
            is_24x7=item.is_24x7,
            website=item.website,
            status="New Lead",
            notes=None,
            score=score,
            last_search_run_id=item.last_search_run_id,
        )
        db.add(new_lead)
        imported_leads.append(new_lead)

    db.commit()
    for lead in imported_leads:
        db.refresh(lead)

    return BulkImportResponse(
        imported_count=len(imported_leads),
        skipped_count=skipped_count,
        leads=imported_leads,
    )


@router.patch("/api/leads/{lead_id}", response_model=LeadOut)
def update_lead(
    lead_id: int,
    payload: LeadUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Lead:
    lead = db.execute(
        select(Lead).where(Lead.id == lead_id, Lead.user_id == current_user.id)
    ).scalar_one_or_none()
    if lead is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")

    fields_set = payload.model_fields_set

    if "status" in fields_set and payload.status is not None:
        lead.status = payload.status

    if "owner" in fields_set:
        cleaned_owner = (payload.owner or "").strip()
        lead.owner = cleaned_owner if cleaned_owner else None

    if "email" in fields_set:
        cleaned_email = (payload.email or "").strip()
        if cleaned_email:
            lead.email = cleaned_email
            lead.email_source = "manual"
        else:
            lead.email = None
            lead.email_source = "not_found"

    if "notes" in fields_set:
        lead.notes = payload.notes

    db.commit()
    db.refresh(lead)
    return lead


@router.post("/api/leads/{lead_id}/retry-email", response_model=LeadOut)
async def retry_lead_email(
    lead_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Lead:
    """Re-run Tier 1 (website) + Tier 2 (enrichment API) email discovery for a lead."""
    lead = db.execute(
        select(Lead).where(Lead.id == lead_id, Lead.user_id == current_user.id)
    ).scalar_one_or_none()
    if lead is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")

    found_email, source = await discover_email_for_lead(
        website=lead.website,
        company=lead.company,
        city=lead.city,
    )
    if found_email:
        lead.email = found_email
        lead.email_source = source
    elif not lead.email:
        lead.email = None
        lead.email_source = "not_found"

    db.commit()
    db.refresh(lead)
    return lead


@router.get("/api/leads/export")
def export_leads_csv(
    business_type: Optional[str] = Query(default=None),
    cities: Optional[str] = Query(default=None, description="Comma-separated city names"),
    min_reviews: Optional[int] = Query(default=None, ge=0),
    max_reviews: Optional[int] = Query(default=None, ge=0),
    min_rating: Optional[float] = Query(default=None, ge=0.0, le=5.0),
    website_filter: WebsiteFilter = Query(default="all"),
    email_filter: EmailFilter = Query(default="all"),
    status_filter: Optional[LeadStatus] = Query(default=None, alias="status"),
    q: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    stmt = select(Lead).where(Lead.user_id == current_user.id)
    stmt = _apply_lead_filters(
        stmt,
        business_type=business_type,
        cities=cities,
        min_reviews=min_reviews,
        max_reviews=max_reviews,
        min_rating=min_rating,
        website_filter=website_filter,
        email_filter=email_filter,
        lead_status=status_filter,
        q=q,
    )
    stmt = stmt.order_by(Lead.score.desc(), Lead.id.asc())
    leads = db.execute(stmt).scalars().all()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Score",
        "Company",
        "Category",
        "City",
        "Area",
        "Owner",
        "Phone",
        "Email",
        "Email Source",
        "Reviews",
        "Rating",
        "24/7",
        "Website",
        "Status",
        "Notes",
    ])

    for lead in leads:
        writer.writerow([
            lead.score,
            lead.company,
            lead.category,
            lead.city,
            lead.area,
            lead.owner or "Not listed",
            lead.phone or "",
            lead.email or "Not listed",
            lead.email_source,
            lead.reviews,
            lead.rating,
            "Yes" if lead.is_24x7 else "No",
            lead.website or "No Website",
            lead.status,
            lead.notes or "",
        ])

    date_stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    filename = f"leadfinder-export-{date_stamp}.csv"

    scope_parts = []
    if business_type and business_type != "All":
        scope_parts.append(business_type)
    if cities:
        scope_parts.append(cities)
    if website_filter != "all":
        scope_parts.append(website_filter)
    if email_filter != "all":
        scope_parts.append(email_filter)
    if status_filter:
        scope_parts.append(status_filter)
    scope_label = " • ".join(scope_parts) if scope_parts else "All Leads"

    export_log = CsvExport(
        user_id=current_user.id,
        filename=filename,
        scope_label=scope_label[:160],
        row_count=len(leads),
    )
    db.add(export_log)
    db.commit()

    csv_bytes = output.getvalue().encode("utf-8")
    return StreamingResponse(
        iter([csv_bytes]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/api/exports", response_model=list[CsvExportOut])
def list_exports(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[CsvExport]:
    return (
        db.execute(
            select(CsvExport)
            .where(CsvExport.user_id == current_user.id)
            .order_by(CsvExport.created_at.desc(), CsvExport.id.desc())
        )
        .scalars()
        .all()
    )
