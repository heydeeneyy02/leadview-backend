from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_super_admin
from app.models import AppSettings, Lead, SearchRun, User
from app.routers.settings import get_or_create_settings

router = APIRouter(
    prefix="/api/admin",
    tags=["Super Admin"],
    dependencies=[Depends(require_super_admin)],
)


class PlatformStatsOut(BaseModel):
    total_users: int
    active_users: int
    total_leads: int
    total_scans: int
    emails_discovered: int
    email_discovery_rate: float
    total_credits_used: int


class AdminUserOut(BaseModel):
    id: int
    name: str
    email: str
    role: str
    is_active: bool
    plan: str
    credits_used: int
    credits_limit: int
    leads_count: int
    created_at: datetime


class UpdateUserCreditsRequest(BaseModel):
    credits_limit: Optional[int] = Field(default=None, ge=0, le=100000)
    reset_used: Optional[bool] = None


class UpdateUserPlanRequest(BaseModel):
    plan: str = Field(min_length=1, max_length=60)


class UpdateUserStatusRequest(BaseModel):
    is_active: bool


class AdminScanLogOut(BaseModel):
    id: int
    user_id: int
    user_email: str
    business_type: str
    cities: list[str]
    results_count: int
    new_count: int
    emails_found_count: int
    status: str
    created_at: datetime


PLAN_DEFAULT_CREDITS = {
    "free": 100,
    "pro": 500,
    "pro plan": 500,
    "agency": 2000,
    "agency unlimited": 2000,
}


@router.get("/stats", response_model=PlatformStatsOut)
def get_platform_stats(db: Session = Depends(get_db)) -> PlatformStatsOut:
    total_users = db.scalar(select(func.count(User.id))) or 0
    active_users = (
        db.scalar(select(func.count(User.id)).where(User.is_active.is_(True))) or 0
    )
    total_leads = db.scalar(select(func.count(Lead.id))) or 0
    total_scans = db.scalar(select(func.count(SearchRun.id))) or 0
    emails_discovered = (
        db.scalar(
            select(func.count(Lead.id)).where(
                Lead.email.is_not(None),
                Lead.email != "",
            )
        )
        or 0
    )
    email_discovery_rate = (
        round((emails_discovered / total_leads) * 100, 1) if total_leads > 0 else 0.0
    )

    all_settings = db.execute(select(AppSettings)).scalars().all()
    total_credits_used = sum(
        max(0, (s.monthly_credits or 0) - (s.credits_left or 0)) for s in all_settings
    )

    return PlatformStatsOut(
        total_users=total_users,
        active_users=active_users,
        total_leads=total_leads,
        total_scans=total_scans,
        emails_discovered=emails_discovered,
        email_discovery_rate=email_discovery_rate,
        total_credits_used=total_credits_used,
    )


@router.get("/users", response_model=list[AdminUserOut])
def list_users(
    search: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
) -> list[AdminUserOut]:
    stmt = select(User)
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(User.name.ilike(pattern), User.email.ilike(pattern))
        )
    users = db.execute(stmt.order_by(User.created_at.desc(), User.id.desc())).scalars().all()

    lead_counts = dict(
        db.execute(
            select(Lead.user_id, func.count(Lead.id)).group_by(Lead.user_id)
        ).all()
    )
    settings_by_user = {
        s.user_id: s for s in db.execute(select(AppSettings)).scalars().all()
    }

    result: list[AdminUserOut] = []
    for u in users:
        cfg = settings_by_user.get(u.id)
        limit = cfg.monthly_credits if cfg else 500
        left = cfg.credits_left if cfg else 500
        used = max(0, limit - left)
        result.append(
            AdminUserOut(
                id=u.id,
                name=u.name,
                email=u.email,
                role=u.role,
                is_active=u.is_active,
                plan=u.plan,
                credits_used=used,
                credits_limit=limit,
                leads_count=lead_counts.get(u.id, 0),
                created_at=u.created_at,
            )
        )
    return result


@router.patch("/users/{user_id}/credits", response_model=AdminUserOut)
def update_user_credits(
    user_id: int,
    payload: UpdateUserCreditsRequest,
    db: Session = Depends(get_db),
) -> AdminUserOut:
    user = db.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    cfg = get_or_create_settings(db, user.id)
    used_before = max(0, cfg.monthly_credits - cfg.credits_left)

    if payload.credits_limit is not None:
        cfg.monthly_credits = payload.credits_limit
        if payload.reset_used:
            cfg.credits_left = payload.credits_limit
        else:
            cfg.credits_left = max(0, payload.credits_limit - used_before)
    elif payload.reset_used:
        cfg.credits_left = cfg.monthly_credits

    db.commit()
    db.refresh(cfg)

    leads_count = db.scalar(select(func.count(Lead.id)).where(Lead.user_id == user.id)) or 0
    return AdminUserOut(
        id=user.id,
        name=user.name,
        email=user.email,
        role=user.role,
        is_active=user.is_active,
        plan=user.plan,
        credits_used=max(0, cfg.monthly_credits - cfg.credits_left),
        credits_limit=cfg.monthly_credits,
        leads_count=leads_count,
        created_at=user.created_at,
    )


@router.patch("/users/{user_id}/plan", response_model=AdminUserOut)
def update_user_plan(
    user_id: int,
    payload: UpdateUserPlanRequest,
    db: Session = Depends(get_db),
) -> AdminUserOut:
    user = db.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    clean_plan = payload.plan.strip()
    user.plan = clean_plan

    cfg = get_or_create_settings(db, user.id)
    default_limit = PLAN_DEFAULT_CREDITS.get(clean_plan.lower())
    if default_limit is not None:
        used_before = max(0, cfg.monthly_credits - cfg.credits_left)
        cfg.monthly_credits = default_limit
        cfg.credits_left = max(0, default_limit - used_before)

    db.commit()
    db.refresh(user)
    db.refresh(cfg)

    leads_count = db.scalar(select(func.count(Lead.id)).where(Lead.user_id == user.id)) or 0
    return AdminUserOut(
        id=user.id,
        name=user.name,
        email=user.email,
        role=user.role,
        is_active=user.is_active,
        plan=user.plan,
        credits_used=max(0, cfg.monthly_credits - cfg.credits_left),
        credits_limit=cfg.monthly_credits,
        leads_count=leads_count,
        created_at=user.created_at,
    )


@router.patch("/users/{user_id}/status", response_model=AdminUserOut)
def update_user_status(
    user_id: int,
    payload: UpdateUserStatusRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_super_admin),
) -> AdminUserOut:
    if user_id == current_user.id and not payload.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot suspend your own Super Admin account.",
        )

    user = db.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    user.is_active = payload.is_active
    db.commit()
    db.refresh(user)

    cfg = get_or_create_settings(db, user.id)
    leads_count = db.scalar(select(func.count(Lead.id)).where(Lead.user_id == user.id)) or 0
    return AdminUserOut(
        id=user.id,
        name=user.name,
        email=user.email,
        role=user.role,
        is_active=user.is_active,
        plan=user.plan,
        credits_used=max(0, cfg.monthly_credits - cfg.credits_left),
        credits_limit=cfg.monthly_credits,
        leads_count=leads_count,
        created_at=user.created_at,
    )


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_super_admin),
) -> Response:
    if user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot delete your own Super Admin account.",
        )

    user = db.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    db.delete(user)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/scans", response_model=list[AdminScanLogOut])
def list_recent_scans(db: Session = Depends(get_db)) -> list[AdminScanLogOut]:
    rows = db.execute(
        select(SearchRun, User.email)
        .join(User, SearchRun.user_id == User.id)
        .order_by(SearchRun.created_at.desc(), SearchRun.id.desc())
        .limit(50)
    ).all()

    return [
        AdminScanLogOut(
            id=run.id,
            user_id=run.user_id,
            user_email=user_email,
            business_type=run.business_type,
            cities=run.cities_json or [],
            results_count=run.matched_count,
            new_count=run.new_count,
            emails_found_count=run.emails_found_count,
            status=run.status,
            created_at=run.created_at,
        )
        for run, user_email in rows
    ]
