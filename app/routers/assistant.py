import logging
from typing import Optional

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.dependencies import get_current_user
from app.models import AppSettings, Lead, User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/assistant", tags=["Assistant"])


class AssistantChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)

    @field_validator("message")
    @classmethod
    def validate_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message cannot be empty.")
        return cleaned


class AssistantChatResponse(BaseModel):
    reply: str


def _get_lead_stats(db: Session, user_id: int) -> dict:
    """Aggregate live workspace statistics from MySQL leads & app_settings for one user."""
    total_leads = (
        db.scalar(select(func.count(Lead.id)).where(Lead.user_id == user_id)) or 0
    )
    hot_leads = (
        db.scalar(
            select(func.count(Lead.id)).where(Lead.user_id == user_id, Lead.score >= 85)
        )
        or 0
    )
    no_website = (
        db.scalar(
            select(func.count(Lead.id)).where(
                Lead.user_id == user_id, Lead.website.is_(None)
            )
        )
        or 0
    )
    has_website = total_leads - no_website
    emails_found = (
        db.scalar(
            select(func.count(Lead.id)).where(
                Lead.user_id == user_id,
                Lead.email.is_not(None),
                Lead.email != "",
            )
        )
        or 0
    )

    new_count = (
        db.scalar(
            select(func.count(Lead.id)).where(
                Lead.user_id == user_id, Lead.status == "New Lead"
            )
        )
        or 0
    )
    contacted_count = (
        db.scalar(
            select(func.count(Lead.id)).where(
                Lead.user_id == user_id, Lead.status == "Contacted"
            )
        )
        or 0
    )
    follow_up_count = (
        db.scalar(
            select(func.count(Lead.id)).where(
                Lead.user_id == user_id, Lead.status == "Follow Up"
            )
        )
        or 0
    )

    top_categories = db.execute(
        select(Lead.category, func.count(Lead.id).label("cnt"))
        .where(Lead.user_id == user_id)
        .group_by(Lead.category)
        .order_by(func.count(Lead.id).desc())
        .limit(3)
    ).all()

    top_cities = db.execute(
        select(Lead.city, func.count(Lead.id).label("cnt"))
        .where(Lead.user_id == user_id)
        .group_by(Lead.city)
        .order_by(func.count(Lead.id).desc())
        .limit(3)
    ).all()

    app_cfg = db.execute(
        select(AppSettings).where(AppSettings.user_id == user_id)
    ).scalar_one_or_none()
    scoring_mode = app_cfg.scoring_mode if app_cfg else "web_designer"
    credits_left = app_cfg.credits_left if app_cfg else 500
    monthly_credits = app_cfg.monthly_credits if app_cfg else 500

    return {
        "total_leads": total_leads,
        "hot_leads": hot_leads,
        "no_website": no_website,
        "has_website": has_website,
        "emails_found": emails_found,
        "new_count": new_count,
        "contacted_count": contacted_count,
        "follow_up_count": follow_up_count,
        "top_categories": [(row[0], row[1]) for row in top_categories],
        "top_cities": [(row[0], row[1]) for row in top_cities],
        "scoring_mode": scoring_mode,
        "credits_left": credits_left,
        "monthly_credits": monthly_credits,
    }


def _format_stats_context(stats: dict) -> str:
    cats = ", ".join(f"{name} ({cnt})" for name, cnt in stats["top_categories"]) or "None yet"
    cities = ", ".join(f"{name} ({cnt})" for name, cnt in stats["top_cities"]) or "None yet"
    mode_label = (
        "Web Designer Mode (No Website = Hot)"
        if stats["scoring_mode"] == "web_designer"
        else "Agency by SEO Mode (Has Website = Bonus)"
    )
    return (
        f"Total Leads: {stats['total_leads']}\n"
        f"HOT Leads (85+): {stats['hot_leads']}\n"
        f"No-Website Leads: {stats['no_website']}\n"
        f"Has-Website Leads: {stats['has_website']}\n"
        f"Verified Emails Found: {stats['emails_found']}\n"
        f"Pipeline: {stats['new_count']} New Lead, {stats['contacted_count']} Contacted, {stats['follow_up_count']} Follow Up\n"
        f"Top Categories: {cats}\n"
        f"Top Cities: {cities}\n"
        f"Active Scoring Mode: {mode_label}\n"
        f"Monthly Credits Remaining: {stats['credits_left']} / {stats['monthly_credits']}"
    )


async def _call_gemini(message: str, stats_context: str) -> Optional[str]:
    api_key = settings.GEMINI_API_KEY.strip()
    if not api_key:
        return None
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash:generateContent?key={api_key}"
    )
    system_prompt = (
        "You are LeadFinder Assistant, a concise, practical SaaS copilot for local B2B lead "
        "generation and outreach. Use the user's live workspace stats below to answer accurately. "
        "Keep responses clear, structured, and under 180 words unless drafting an email.\n\n"
        f"Workspace Stats:\n{stats_context}"
    )
    payload = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": message}]}],
        "generationConfig": {"temperature": 0.5, "maxOutputTokens": 450},
    }
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code != 200:
                logger.warning("Gemini assistant call returned %s", resp.status_code)
                return None
            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                return None
            parts = candidates[0].get("content", {}).get("parts") or []
            text = "".join(p.get("text", "") for p in parts).strip()
            return text or None
    except Exception as exc:
        logger.warning("Gemini assistant call failed: %s", exc)
        return None


async def _call_openai(message: str, stats_context: str) -> Optional[str]:
    api_key = settings.OPENAI_API_KEY.strip()
    if not api_key:
        return None
    url = "https://api.openai.com/v1/chat/completions"
    system_prompt = (
        "You are LeadFinder Assistant, a concise, practical SaaS copilot for local B2B lead "
        "generation and outreach. Use the user's live workspace stats below to answer accurately. "
        "Keep responses clear, structured, and under 180 words unless drafting an email.\n\n"
        f"Workspace Stats:\n{stats_context}"
    )
    payload = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": message},
        ],
        "temperature": 0.5,
        "max_tokens": 450,
    }
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code != 200:
                logger.warning("OpenAI assistant call returned %s", resp.status_code)
                return None
            data = resp.json()
            choices = data.get("choices") or []
            if not choices:
                return None
            text = (choices[0].get("message", {}).get("content") or "").strip()
            return text or None
    except Exception as exc:
        logger.warning("OpenAI assistant call failed: %s", exc)
        return None


def _build_rule_based_reply(message: str, stats: dict) -> str:
    q = message.lower()
    top_cat = stats["top_categories"][0][0] if stats["top_categories"] else "local businesses"
    top_city = stats["top_cities"][0][0] if stats["top_cities"] else "your area"
    cats_text = (
        ", ".join(f"{name} ({cnt})" for name, cnt in stats["top_categories"])
        or "No categories saved yet"
    )
    cities_text = (
        ", ".join(f"{name} ({cnt})" for name, cnt in stats["top_cities"])
        or "No cities saved yet"
    )

    if any(k in q for k in ("summar", "stat", "overview", "how many", "report", "pipeline")):
        if stats["total_leads"] == 0:
            return (
                "Your Leads workspace is currently empty (0 saved leads). "
                "Head to Search, enter a Business Type and City, and click Fetch into Leads "
                "after reviewing the preview results."
            )
        return (
            f"Here is your live LeadFinder snapshot:\n\n"
            f"- Total Saved Leads: {stats['total_leads']} ({stats['hot_leads']} HOT scored 85+)\n"
            f"- Website Breakdown: {stats['no_website']} without a website, {stats['has_website']} with a website\n"
            f"- Verified Emails: {stats['emails_found']} discovered\n"
            f"- Pipeline: {stats['new_count']} New Lead | {stats['contacted_count']} Contacted | {stats['follow_up_count']} Follow Up\n"
            f"- Top Categories: {cats_text}\n"
            f"- Top Cities: {cities_text}\n"
            f"- Credits Remaining: {stats['credits_left']} / {stats['monthly_credits']}"
        )

    if any(k in q for k in ("email", "pitch", "cold", "outreach", "template", "draft", "message")):
        if stats["scoring_mode"] == "web_designer":
            return (
                f"Here is a high-converting cold email tailored for {top_cat} in {top_city} "
                f"(Web Designer Mode):\n\n"
                f"Subject: Quick idea for [Company Name]'s local visibility in {top_city}\n\n"
                f"Hi [Owner Name],\n\n"
                f"I noticed [Company Name] has great customer reviews in {top_city}, "
                f"but I couldn't find an official website when searching on Google.\n\n"
                f"Local customers often compare 2-3 {top_cat.lower()} online before calling. "
                f"I'd love to build a fast, mobile-ready landing page with click-to-call and "
                f"Google Maps integration so you capture more of those inquiries.\n\n"
                f"Would you be open to a 5-minute preview mockup this week?\n\n"
                f"Best,\n[Your Name]"
            )
        return (
            f"Here is a cold email tailored for {top_cat} in {top_city} "
            f"(Agency by SEO Mode):\n\n"
            f"Subject: Helping [Company Name] rank higher in {top_city}\n\n"
            f"Hi [Owner Name],\n\n"
            f"I saw [Company Name] already has a solid reputation in {top_city}. "
            f"While reviewing local search results for {top_cat.lower()}, I spotted 2 quick "
            f"on-page and Google Business Profile improvements that can bring in more calls.\n\n"
            f"Happy to send over a 60-second audit video with zero obligation. Interested?\n\n"
            f"Best,\n[Your Name]"
        )

    if any(k in q for k in ("web designer", "mode", "score", "scoring", "tip", "seo")):
        return (
            "Tips for getting the best results with Scoring Modes:\n\n"
            "1. Web Designer Mode (No Website = Hot): Awards +28 pts to businesses missing a website. "
            "Pair it with the 'No Website' filter and 4.0+ rating to find established offline businesses.\n"
            "2. Agency by SEO Mode (Has Website = Bonus): Awards +26 pts to businesses that already have "
            "a site, ideal for local SEO, speed optimization, and CRO retainers.\n"
            "3. Pro Tip: Keep Reviews Range on '0 - Unlimited' for high-volume niches like Hotels or Restaurants."
        )

    if any(k in q for k in ("credit", "export", "csv", "discover", "scrape")):
        return (
            f"You currently have {stats['credits_left']} of {stats['monthly_credits']} monthly credits remaining. "
            "Every Search run automatically runs our 3-tier Email Discovery pipeline on matched leads, "
            "and you can export any filtered category or selection cleanly from Leads or CSV Exports."
        )

    return (
        f"You have {stats['total_leads']} saved leads ({stats['hot_leads']} HOT, "
        f"{stats['emails_found']} with verified emails). Ask me to:\n"
        "- Summarize your leads & pipeline\n"
        "- Draft a cold email pitch\n"
        "- Share tips for Web Designer or Agency by SEO Mode"
    )


@router.post("/chat", response_model=AssistantChatResponse)
async def assistant_chat(
    payload: AssistantChatRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AssistantChatResponse:
    stats = _get_lead_stats(db, current_user.id)
    stats_context = _format_stats_context(stats)

    reply = await _call_gemini(payload.message, stats_context)
    if not reply:
        reply = await _call_openai(payload.message, stats_context)
    if not reply:
        reply = _build_rule_based_reply(payload.message, stats)

    return AssistantChatResponse(reply=reply)
