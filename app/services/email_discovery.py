import asyncio
import html
import re
from abc import ABC, abstractmethod
from typing import Optional
from urllib.parse import urljoin, urlparse

import httpx

from app.config import settings

EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
MAILTO_REGEX = re.compile(r'href=["\']mailto:([^"\'?]+)', re.IGNORECASE)

NOISE_DOMAINS = {
    "example.com",
    "example.org",
    "example.net",
    "sentry.io",
    "wixpress.com",
    "squarespace.com",
    "wordpress.com",
    "cloudflare.com",
    "googleapis.com",
    "w3.org",
    "schema.org",
    "yourdomain.com",
    "domain.com",
    "email.com",
}

NOISE_PREFIXES = (
    "noreply@",
    "no-reply@",
    "donotreply@",
    "do-not-reply@",
    "mailer-daemon@",
    "postmaster@",
    "privacy@",
    "abuse@",
    "webmaster@",
)

NOISE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js", ".woff", ".woff2")

PREFERRED_PREFIXES = ("info@", "contact@", "hello@", "sales@", "support@", "enquiry@", "inquiries@", "admin@")

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def _extract_domain(website: Optional[str]) -> str:
    if not website:
        return ""
    parsed = urlparse(website if "://" in website else f"https://{website}")
    host = (parsed.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host.split(":")[0]


def _is_valid_business_email(email: str) -> bool:
    lower = email.strip().lower()
    if not lower or len(lower) > 160:
        return False
    if any(lower.endswith(ext) for ext in NOISE_EXTENSIONS):
        return False
    if any(lower.startswith(prefix) for prefix in NOISE_PREFIXES):
        return False
    if "@" not in lower:
        return False
    _, domain = lower.rsplit("@", 1)
    if domain in NOISE_DOMAINS or any(domain.endswith(f".{nd}") for nd in NOISE_DOMAINS):
        return False
    return True


def _pick_best_email(candidates: list[str], site_domain: str) -> Optional[str]:
    valid = []
    seen: set[str] = set()
    for raw in candidates:
        cleaned = html.unescape(raw).strip().rstrip(".,;:)")
        lower = cleaned.lower()
        if lower not in seen and _is_valid_business_email(cleaned):
            seen.add(lower)
            valid.append(cleaned)

    if not valid:
        return None

    def score_candidate(addr: str) -> tuple[int, int]:
        lower = addr.lower()
        _, domain = lower.rsplit("@", 1)
        domain_match = 1 if (site_domain and (domain == site_domain or domain.endswith(f".{site_domain}"))) else 0
        prefix_match = 1 if lower.startswith(PREFERRED_PREFIXES) else 0
        return (domain_match, prefix_match)

    valid.sort(key=score_candidate, reverse=True)
    return valid[0][:160]


async def _fetch_page_text(client: httpx.AsyncClient, url: str) -> str:
    try:
        resp = await client.get(url, follow_redirects=True)
        if resp.status_code < 400 and "text" in resp.headers.get("content-type", "").lower():
            return resp.text
    except Exception:
        return ""
    return ""


async def extract_email_from_website(website: str) -> Optional[str]:
    """
    Tier 1: Fetch homepage, /contact, /contact-us, and /about concurrently
    with a strict 5s timeout per page and extract verified public emails.
    """
    base_url = website if "://" in website else f"https://{website}"
    site_domain = _extract_domain(base_url)
    target_paths = ["", "/contact", "/contact-us", "/about"]
    urls = [urljoin(base_url.rstrip("/") + "/", path.lstrip("/")) if path else base_url for path in target_paths]

    async with httpx.AsyncClient(timeout=5.0, headers=BROWSER_HEADERS, verify=False) as client:
        pages = await asyncio.gather(*[_fetch_page_text(client, u) for u in urls], return_exceptions=True)

    candidates: list[str] = []
    for content in pages:
        if not isinstance(content, str) or not content:
            continue
        candidates.extend(MAILTO_REGEX.findall(content))
        candidates.extend(EMAIL_REGEX.findall(content))

    return _pick_best_email(candidates, site_domain)


# --- Tier 2: Pluggable Enrichment Provider Adapter ---
class BaseEnrichmentProvider(ABC):
    @abstractmethod
    async def find_email(
        self,
        company: str,
        website: Optional[str] = None,
        city: Optional[str] = None,
    ) -> Optional[str]:
        ...


class NoneEnrichmentProvider(BaseEnrichmentProvider):
    async def find_email(
        self,
        company: str,
        website: Optional[str] = None,
        city: Optional[str] = None,
    ) -> Optional[str]:
        return None


class HunterEnrichmentProvider(BaseEnrichmentProvider):
    def __init__(self, api_key: str):
        self.api_key = api_key

    async def find_email(
        self,
        company: str,
        website: Optional[str] = None,
        city: Optional[str] = None,
    ) -> Optional[str]:
        domain = _extract_domain(website)
        if not self.api_key or not domain:
            return None
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                resp = await client.get(
                    "https://api.hunter.io/v2/domain-search",
                    params={"domain": domain, "api_key": self.api_key, "limit": 5},
                )
                if resp.status_code >= 400:
                    return None
                emails = (resp.json().get("data") or {}).get("emails") or []
                values = [e.get("value") for e in emails if e.get("value")]
                return _pick_best_email(values, domain)
        except Exception:
            return None


class ApolloEnrichmentProvider(BaseEnrichmentProvider):
    def __init__(self, api_key: str):
        self.api_key = api_key

    async def find_email(
        self,
        company: str,
        website: Optional[str] = None,
        city: Optional[str] = None,
    ) -> Optional[str]:
        domain = _extract_domain(website)
        if not self.api_key or not (domain or company):
            return None
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                payload: dict[str, object] = {"per_page": 3}
                if domain:
                    payload["q_organization_domains"] = domain
                else:
                    payload["q_keywords"] = f"{company} {city or ''}".strip()
                resp = await client.post(
                    "https://api.apollo.io/v1/mixed_people/search",
                    headers={"X-Api-Key": self.api_key, "Content-Type": "application/json"},
                    json=payload,
                )
                if resp.status_code >= 400:
                    return None
                people = resp.json().get("people") or []
                values = [p.get("email") for p in people if p.get("email") and "email_not_unlocked" not in p.get("email", "")]
                return _pick_best_email(values, domain)
        except Exception:
            return None


def get_enrichment_provider() -> BaseEnrichmentProvider:
    provider = settings.EMAIL_ENRICHMENT_PROVIDER
    api_key = settings.EMAIL_ENRICHMENT_API_KEY
    if provider == "hunter" and api_key:
        return HunterEnrichmentProvider(api_key)
    if provider == "apollo" and api_key:
        return ApolloEnrichmentProvider(api_key)
    return NoneEnrichmentProvider()


async def discover_email_for_lead(
    website: Optional[str],
    company: str,
    city: Optional[str] = None,
) -> tuple[Optional[str], str]:
    """
    3-Tier Automatic Email Discovery Pipeline:
      Tier 1: Website crawl (/, /contact, /contact-us, /about) -> "website"
      Tier 2: Pluggable Enrichment API (Hunter / Apollo) -> "enrichment_api"
      Tier 3: Honest fallback -> (None, "not_found")
    """
    if website:
        found = await extract_email_from_website(website)
        if found:
            return found, "website"

    provider = get_enrichment_provider()
    enriched = await provider.find_email(company=company, website=website, city=city)
    if enriched:
        return enriched, "enrichment_api"

    return None, "not_found"


async def discover_emails_for_places(places: list[dict]) -> list[dict]:
    """Run email discovery concurrently for every matched lead missing an email."""
    semaphore = asyncio.Semaphore(6)

    async def process_one(place: dict) -> dict:
        if place.get("email"):
            place.setdefault("email_source", "website")
            return place
        async with semaphore:
            email, source = await discover_email_for_lead(
                website=place.get("website"),
                company=place.get("company", ""),
                city=place.get("city"),
            )
        place["email"] = email
        place["email_source"] = source
        return place

    return await asyncio.gather(*[process_one(p) for p in places])
