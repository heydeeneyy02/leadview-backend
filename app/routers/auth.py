import secrets

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import AppSettings, User
from app.services.security import create_access_token, hash_password, verify_password

router = APIRouter(prefix="/api/auth", tags=["Auth"])


class LoginRequest(BaseModel):
    email: str = Field(min_length=1, max_length=160)
    password: str = Field(min_length=1, max_length=256)


class RegisterRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=3, max_length=160)
    password: str = Field(min_length=6, max_length=256)


class LoginResponse(BaseModel):
    email: str
    name: str
    initials: str
    plan: str
    role: str
    token: str


def _compute_initials(name: str) -> str:
    parts = (name or "").strip().split()
    if len(parts) >= 2:
        return (parts[0][0] + parts[-1][0]).upper()
    cleaned = (name or "LF").strip()
    return cleaned[:2].upper() if cleaned else "LF"


@router.post("/register", response_model=LoginResponse, status_code=status.HTTP_201_CREATED)
@router.post("/signup", response_model=LoginResponse, status_code=status.HTTP_201_CREATED)
def register_user(payload: RegisterRequest, db: Session = Depends(get_db)) -> LoginResponse:
    clean_email = payload.email.strip().lower()
    clean_name = payload.name.strip()

    if "@" not in clean_email or "." not in clean_email.split("@")[-1]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a valid email address.",
        )

    existing = db.execute(select(User).where(User.email == clean_email)).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An account with this email already exists.",
        )

    new_user = User(
        email=clean_email,
        password_hash=hash_password(payload.password),
        name=clean_name,
        plan="Pro Plan",
        role="user",
    )
    db.add(new_user)
    db.flush()

    # Initialize fresh isolated workspace settings (0 used / 500 credits, zero leads)
    db.add(
        AppSettings(
            user_id=new_user.id,
            scoring_mode="web_designer",
            monthly_credits=500,
            credits_left=500,
        )
    )
    db.commit()
    db.refresh(new_user)

    token = create_access_token(
        user_id=new_user.id,
        email=new_user.email,
        role=new_user.role,
    )
    return LoginResponse(
        email=new_user.email,
        name=new_user.name,
        initials=_compute_initials(new_user.name),
        plan=new_user.plan,
        role=new_user.role,
        token=token,
    )


@router.post("/login", response_model=LoginResponse)
def login_user(payload: LoginRequest, db: Session = Depends(get_db)) -> LoginResponse:
    incoming_email = payload.email.strip().lower()
    user = db.execute(select(User).where(User.email == incoming_email)).scalar_one_or_none()

    if user is not None:
        if not verify_password(payload.password, user.password_hash):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password.",
            )
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Your account has been suspended. Contact support.",
            )
        token = create_access_token(
            user_id=user.id,
            email=user.email,
            role=user.role,
        )
        return LoginResponse(
            email=user.email,
            name=user.name,
            initials=_compute_initials(user.name),
            plan=user.plan,
            role=user.role,
            token=token,
        )

    # Fallback direct env check if Admin row has not been seeded yet
    configured_email = settings.DEFAULT_ADMIN_EMAIL.strip().lower()
    configured_password = settings.DEFAULT_ADMIN_PASSWORD

    if not configured_email or not configured_password:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    email_ok = secrets.compare_digest(
        incoming_email.encode("utf-8"),
        configured_email.encode("utf-8"),
    )
    password_ok = secrets.compare_digest(
        payload.password.encode("utf-8"),
        configured_password.encode("utf-8"),
    )

    if not (email_ok and password_ok):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    admin_user = User(
        email=configured_email,
        password_hash=hash_password(configured_password),
        name="LeadFinder Admin",
        plan="Pro Plan",
        role="admin",
    )
    db.add(admin_user)
    db.flush()
    db.add(
        AppSettings(
            user_id=admin_user.id,
            scoring_mode="web_designer",
            monthly_credits=500,
            credits_left=500,
        )
    )
    db.commit()
    db.refresh(admin_user)

    token = create_access_token(
        user_id=admin_user.id,
        email=admin_user.email,
        role=admin_user.role,
    )
    return LoginResponse(
        email=admin_user.email,
        name=admin_user.name,
        initials=_compute_initials(admin_user.name),
        plan=admin_user.plan,
        role=admin_user.role,
        token=token,
    )
