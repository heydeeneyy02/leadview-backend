from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings as app_config
from app.database import get_db
from app.dependencies import get_current_user
from app.models import Lead, SearchRun, User
from app.routers.settings import get_or_create_settings
from app.schemas import LeadOut, SearchRunCreate, SearchRunDetailOut, SearchRunOut
from app.services.email_discovery import discover_emails_for_places
from app.services.google_places import GooglePlacesError, search_google_places
from app.services.maps_scraper import MapsScraperError, search_google_maps_multi
from app.services.mock_provider import search_mock_places
from app.services.scoring import calculate_lead_score

router = APIRouter(prefix="/api/search-runs", tags=["Search Runs"])


@router.post("", response_model=SearchRunDetailOut, status_code=status.HTTP_201_CREATED)
async def create_search_run(
    payload: SearchRunCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SearchRunDetailOut:
    cleaned_business_type = (payload.business_type or "").strip()
    cleaned_cities = [c.strip() for c in (payload.cities or []) if c and c.strip()]
    if not cleaned_business_type or cleaned_business_type.lower() == "all" or not cleaned_cities:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Business Type and City/Area are required to start a search.",
        )

    app_settings = get_or_create_settings(db, current_user.id)

    if app_config.DATA_SOURCE == "google_places":
        try:
            matched_places, checked_count = search_google_places(
                business_type=payload.business_type,
                cities=payload.cities,
                min_reviews=payload.min_reviews,
                max_reviews=payload.max_reviews,
                min_rating=payload.min_rating,
                website_filter=payload.website_filter,
            )
        except GooglePlacesError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    elif app_config.DATA_SOURCE == "playwright_scraper":
        try:
            matched_places, checked_count = await search_google_maps_multi(
                business_type=payload.business_type,
                cities=payload.cities,
                min_reviews=payload.min_reviews,
                max_reviews=payload.max_reviews,
                min_rating=payload.min_rating,
                website_filter=payload.website_filter,
            )
        except MapsScraperError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    else:
        matched_places, checked_count = search_mock_places(
            business_type=payload.business_type,
            cities=payload.cities,
            min_reviews=payload.min_reviews,
            max_reviews=payload.max_reviews,
            min_rating=payload.min_rating,
            website_filter=payload.website_filter,
        )

    # Mandatory automatic 3-tier email discovery for any matched lead missing an email
    matched_places = await discover_emails_for_places(matched_places)

    search_run = SearchRun(
        user_id=current_user.id,
        business_type=payload.business_type,
        cities_json=payload.cities,
        min_reviews=payload.min_reviews,
        max_reviews=payload.max_reviews if payload.max_reviews is not None else 0,
        min_rating=payload.min_rating,
        website_filter=payload.website_filter,
        checked_count=checked_count,
        matched_count=len(matched_places),
        new_count=0,
        emails_found_count=0,
        status="completed",
    )
    db.add(search_run)
    db.flush()

    new_count = 0
    resulting_leads: list[Lead | LeadOut] = []

    if not payload.save_leads:
        # Preview-only mode: do NOT insert or update rows in `leads`
        now_utc = datetime.now(timezone.utc)
        for idx, place in enumerate(matched_places, start=1):
            existing = db.execute(
                select(Lead).where(
                    Lead.user_id == current_user.id,
                    Lead.google_place_id == place["google_place_id"],
                )
            ).scalar_one_or_none()
            if existing is None:
                new_count += 1

            score = calculate_lead_score(place, mode=app_settings.scoring_mode)
            found_email = place.get("email")
            email_source = place.get("email_source") or ("website" if found_email else "not_found")
            resulting_leads.append(
                LeadOut(
                    id=-idx,
                    google_place_id=place["google_place_id"],
                    company=place["company"],
                    category=place["category"],
                    city=place["city"],
                    area=place.get("area") or "",
                    owner=place.get("owner"),
                    phone=place.get("phone"),
                    email=found_email,
                    email_source=email_source,
                    reviews=place["reviews"],
                    rating=place["rating"],
                    is_24x7=place["is_24x7"],
                    website=place.get("website"),
                    status="New Lead",
                    notes=None,
                    score=score,
                    last_search_run_id=search_run.id,
                    created_at=now_utc,
                    updated_at=now_utc,
                )
            )
    else:
        for place in matched_places:
            existing = db.execute(
                select(Lead).where(
                    Lead.user_id == current_user.id,
                    Lead.google_place_id == place["google_place_id"],
                )
            ).scalar_one_or_none()

            if existing is not None:
                # Update fresh place metrics WITHOUT overwriting user-edited status, owner, email, or notes
                existing.company = place["company"]
                existing.category = place["category"]
                existing.city = place["city"]
                existing.area = place["area"]
                existing.phone = place.get("phone") or existing.phone
                existing.reviews = place["reviews"]
                existing.rating = place["rating"]
                existing.is_24x7 = place["is_24x7"]
                existing.website = place.get("website")
                existing.last_search_run_id = search_run.id

                if existing.owner is None and place.get("owner"):
                    existing.owner = place["owner"]
                if existing.email is None and place.get("email"):
                    existing.email = place["email"]
                    existing.email_source = place.get("email_source", "website")

                existing.score = calculate_lead_score(
                    {
                        "rating": existing.rating,
                        "reviews": existing.reviews,
                        "phone": existing.phone,
                        "owner": existing.owner,
                        "is_24x7": existing.is_24x7,
                        "website": existing.website,
                    },
                    mode=app_settings.scoring_mode,
                )
                resulting_leads.append(existing)
            else:
                score = calculate_lead_score(place, mode=app_settings.scoring_mode)
                found_email = place.get("email")
                email_source = place.get("email_source") or ("website" if found_email else "not_found")
                new_lead = Lead(
                    user_id=current_user.id,
                    google_place_id=place["google_place_id"],
                    company=place["company"],
                    category=place["category"],
                    city=place["city"],
                    area=place["area"],
                    owner=place.get("owner"),
                    phone=place.get("phone"),
                    email=found_email,
                    email_source=email_source,
                    reviews=place["reviews"],
                    rating=place["rating"],
                    is_24x7=place["is_24x7"],
                    website=place.get("website"),
                    status="New Lead",
                    notes=None,
                    score=score,
                    last_search_run_id=search_run.id,
                )
                db.add(new_lead)
                resulting_leads.append(new_lead)
                new_count += 1

    search_run.new_count = new_count
    search_run.emails_found_count = sum(1 for item in resulting_leads if item.email)

    # Deduct credits cleanly (clamped >= 0)
    credit_cost = max(1, min(10, len(matched_places) or 2))
    app_settings.credits_left = max(0, app_settings.credits_left - credit_cost)

    db.commit()
    db.refresh(search_run)
    if payload.save_leads:
        for lead in resulting_leads:
            db.refresh(lead)

    resulting_leads.sort(key=lambda item: item.score, reverse=True)

    return SearchRunDetailOut(
        id=search_run.id,
        business_type=search_run.business_type,
        cities_json=search_run.cities_json,
        min_reviews=search_run.min_reviews,
        max_reviews=search_run.max_reviews,
        min_rating=search_run.min_rating,
        website_filter=search_run.website_filter,
        checked_count=search_run.checked_count,
        matched_count=search_run.matched_count,
        new_count=search_run.new_count,
        emails_found_count=search_run.emails_found_count,
        status=search_run.status,
        created_at=search_run.created_at,
        leads=[LeadOut.model_validate(l) for l in resulting_leads],
        credits_left=app_settings.credits_left,
    )


@router.get("", response_model=list[SearchRunOut])
def list_search_runs(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[SearchRun]:
    return (
        db.execute(
            select(SearchRun)
            .where(SearchRun.user_id == current_user.id)
            .order_by(SearchRun.created_at.desc(), SearchRun.id.desc())
        )
        .scalars()
        .all()
    )


@router.get("/{run_id}", response_model=SearchRunDetailOut)
def get_search_run(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SearchRunDetailOut:
    search_run = db.execute(
        select(SearchRun).where(
            SearchRun.id == run_id,
            SearchRun.user_id == current_user.id,
        )
    ).scalar_one_or_none()
    if search_run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Search run not found")

    leads = (
        db.execute(
            select(Lead)
            .where(
                Lead.last_search_run_id == run_id,
                Lead.user_id == current_user.id,
            )
            .order_by(Lead.score.desc(), Lead.id.asc())
        )
        .scalars()
        .all()
    )

    return SearchRunDetailOut(
        id=search_run.id,
        business_type=search_run.business_type,
        cities_json=search_run.cities_json,
        min_reviews=search_run.min_reviews,
        max_reviews=search_run.max_reviews,
        min_rating=search_run.min_rating,
        website_filter=search_run.website_filter,
        checked_count=search_run.checked_count,
        matched_count=search_run.matched_count,
        new_count=search_run.new_count,
        emails_found_count=search_run.emails_found_count,
        status=search_run.status,
        created_at=search_run.created_at,
        leads=[LeadOut.model_validate(l) for l in leads],
    )
