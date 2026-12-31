from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_user
from app.models import AppSettings, Lead, User
from app.schemas import SettingsOut, SettingsUpdate
from app.services.scoring import calculate_lead_score

router = APIRouter(prefix="/api/settings", tags=["Settings"])


def get_or_create_settings(db: Session, user_id: int) -> AppSettings:
    row = db.execute(
        select(AppSettings).where(AppSettings.user_id == user_id)
    ).scalar_one_or_none()
    if row is None:
        row = AppSettings(
            user_id=user_id,
            scoring_mode="web_designer",
            monthly_credits=500,
            credits_left=500,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


@router.get("", response_model=SettingsOut)
def read_settings(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AppSettings:
    return get_or_create_settings(db, current_user.id)


@router.patch("", response_model=SettingsOut)
def update_settings(
    payload: SettingsUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AppSettings:
    row = get_or_create_settings(db, current_user.id)

    mode_updated = False
    if payload.scoring_mode is not None and payload.scoring_mode != row.scoring_mode:
        row.scoring_mode = payload.scoring_mode
        mode_updated = True

    if payload.monthly_credits is not None:
        row.monthly_credits = payload.monthly_credits
        if row.credits_left > row.monthly_credits:
            row.credits_left = row.monthly_credits

    if payload.credits_left is not None:
        row.credits_left = max(0, min(row.monthly_credits, payload.credits_left))

    if mode_updated:
        user_leads = (
            db.execute(select(Lead).where(Lead.user_id == current_user.id)).scalars().all()
        )
        for lead in user_leads:
            lead.score = calculate_lead_score(
                {
                    "rating": lead.rating,
                    "reviews": lead.reviews,
                    "phone": lead.phone,
                    "owner": lead.owner,
                    "is_24x7": lead.is_24x7,
                    "website": lead.website,
                },
                mode=row.scoring_mode,
            )

    db.commit()
    db.refresh(row)
    return row
