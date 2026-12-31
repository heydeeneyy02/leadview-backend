import asyncio
import hashlib
import random
import re
import sys
from typing import Any, Optional
from urllib.parse import quote_plus

from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from playwright.async_api import async_playwright

from app.config import settings

REALISTIC_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


class MapsScraperError(Exception):
    """Structured error raised for Playwright Google Maps scraper failures."""

    def __init__(self, status_code: int = 503, detail: str = "Google Maps scraper failed."):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _extract_place_id(maps_url: str, company: str, city: str, area: str) -> str:
    chij_match = re.search(r"(ChIJ[A-Za-z0-9_-]{10,})", maps_url or "")
    if chij_match:
        return chij_match.group(1)[:128]

    hex_match = re.search(r"!1s(0x[0-9a-fA-F]+:0x[0-9a-fA-F]+)", maps_url or "")
    if hex_match:
        return f"gmaps_{hex_match.group(1)}"[:128]

    digest = hashlib.sha1(f"{company}|{city}|{area}".lower().encode("utf-8")).hexdigest()[:24]
    return f"gmaps_{digest}"


def _extract_area_from_address(address: str, city: str) -> str:
    parts = [p.strip() for p in (address or "").split(",") if p.strip()]
    if len(parts) >= 3:
        city_lower = (city or "").lower()
        idx = next((i for i, p in enumerate(parts) if city_lower and city_lower in p.lower()), None)
        if idx is not None and idx > 0:
            return parts[idx - 1][:120]
        return parts[1][:120]
    if parts:
        return parts[0][:120]
    return ""


def _parse_rating_and_reviews(text: str) -> tuple[float, int]:
    rating = 0.0
    reviews = 0
    rating_match = re.search(r"(\d\.\d)", text or "")
    if rating_match:
        rating = float(rating_match.group(1))

    reviews_match = re.search(r"\(([\d,]+)\)", text or "")
    if reviews_match:
        reviews = int(reviews_match.group(1).replace(",", ""))
    else:
        alt_match = re.search(r"([\d,]+)\s+reviews?", text or "", re.IGNORECASE)
        if alt_match:
            reviews = int(alt_match.group(1).replace(",", ""))

    return rating, reviews


async def _check_for_block(page) -> None:
    url_lower = (page.url or "").lower()
    if "/sorry/" in url_lower or "consent.google.com" in url_lower:
        raise MapsScraperError(
            503,
            "Google Maps returned a consent or anti-bot verification page. Try again later or switch DATA_SOURCE.",
        )
    try:
        body_text = (await page.locator("body").inner_text(timeout=3000)).lower()
        if "unusual traffic" in body_text or "verify you are human" in body_text:
            raise MapsScraperError(
                503,
                "Google Maps detected unusual traffic / CAPTCHA. Scraper paused safely.",
            )
    except MapsScraperError:
        raise
    except Exception:
        pass


async def _safe_inner_text(locator, timeout: int = 2500) -> str:
    try:
        if await locator.count() > 0:
            return (await locator.first.inner_text(timeout=timeout)).strip()
    except Exception:
        return ""
    return ""


async def _safe_attr(locator, attr: str, timeout: int = 2500) -> Optional[str]:
    try:
        if await locator.count() > 0:
            val = await locator.first.get_attribute(attr, timeout=timeout)
            return val.strip() if val else None
    except Exception:
        return None
    return None


async def search_google_maps(
    business_type: str,
    city: str,
    max_results: int = 20,
) -> list[dict[str, Any]]:
    """
    Scrape Google Maps search results locally using Playwright Chromium.
    Always closes browser cleanly in a finally block.
    """
    category_label = "local businesses" if business_type == "All" else business_type
    query = f"{category_label} in {city}"
    search_url = f"https://www.google.com/maps/search/{quote_plus(query)}?hl=en"

    browser = None
    results: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=settings.SCRAPER_HEADLESS,
                args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
            )
            context = await browser.new_context(
                viewport={"width": 1366, "height": 860},
                user_agent=REALISTIC_USER_AGENT,
                locale="en-IN",
            )
            page = await context.new_page()
            page.set_default_timeout(18000)

            await page.goto(search_url, wait_until="domcontentloaded", timeout=25000)
            await _check_for_block(page)

            feed = page.locator('div[role="feed"]')
            try:
                await feed.wait_for(state="visible", timeout=15000)
            except PlaywrightTimeoutError as exc:
                await _check_for_block(page)
                raise MapsScraperError(
                    503,
                    f"Google Maps results feed did not load for '{query}'.",
                ) from exc

            # Gently scroll feed until max_results cards load or end-of-list
            for _ in range(12):
                cards_count = await page.locator("a.hfpxzc").count()
                if cards_count >= max_results:
                    break
                end_marker = page.locator("text=You've reached the end of the list")
                if await end_marker.count() > 0:
                    break
                await feed.evaluate("(el) => { el.scrollBy(0, el.scrollHeight); }")
                await asyncio.sleep(random.uniform(1.0, 2.0))

            cards = page.locator("a.hfpxzc")
            total_cards = min(max_results, await cards.count())

            for idx in range(total_cards):
                try:
                    card = cards.nth(idx)
                    await card.scroll_into_view_if_needed(timeout=5000)
                    prev_title = await _safe_inner_text(page.locator("h1.DUwDvf"), timeout=1000)
                    await card.click(timeout=6000)

                    # Wait briefly for detail pane title to update
                    for _ in range(10):
                        curr_title = await _safe_inner_text(page.locator("h1.DUwDvf"), timeout=1000)
                        if curr_title and curr_title != prev_title:
                            break
                        await asyncio.sleep(0.25)

                    company_name = await _safe_inner_text(page.locator("h1.DUwDvf"), timeout=3000)
                    if not company_name:
                        continue

                    rating_block = await _safe_inner_text(page.locator("div.F7nice"), timeout=2000)
                    rating, reviews_count = _parse_rating_and_reviews(rating_block)

                    address_raw = await _safe_inner_text(
                        page.locator('button[data-item-id="address"]'),
                        timeout=2000,
                    )
                    phone_raw = await _safe_inner_text(
                        page.locator('button[data-item-id^="phone:"]'),
                        timeout=2000,
                    )
                    website_url = await _safe_attr(
                        page.locator('a[data-item-id="authority"]'),
                        "href",
                        timeout=2000,
                    )
                    hours_text = await _safe_inner_text(
                        page.locator('[data-item-id="oh"], .ZDu9vd'),
                        timeout=1500,
                    )

                    clean_phone = re.sub(r"[^\d+\-\s()]", "", phone_raw).strip() if phone_raw else None
                    clean_address = re.sub(r"^[^\w\d]+", "", address_raw).strip()
                    area = _extract_area_from_address(clean_address, city)
                    maps_url = page.url
                    place_id = _extract_place_id(maps_url, company_name, city, area)

                    if place_id in seen_ids:
                        continue
                    seen_ids.add(place_id)

                    results.append({
                        "google_place_id": place_id,
                        "company": company_name[:200],
                        "category": business_type if business_type != "All" else "Local Business",
                        "city": city[:80],
                        "area": area,
                        "owner": None,
                        "phone": clean_phone[:40] if clean_phone else None,
                        "email": None,
                        "email_source": "not_found",
                        "reviews": reviews_count,
                        "rating": rating,
                        "is_24x7": "open 24 hours" in hours_text.lower(),
                        "website": website_url[:255] if website_url else None,
                        "google_maps_url": maps_url,
                    })

                    await asyncio.sleep(random.uniform(0.3, 0.7))
                except MapsScraperError:
                    raise
                except Exception:
                    continue
    except MapsScraperError:
        raise
    except PlaywrightTimeoutError as exc:
        raise MapsScraperError(504, "Google Maps scraper timed out while loading results.") from exc
    except Exception as exc:
        raise MapsScraperError(503, f"Playwright Google Maps scraper error: {exc}") from exc
    finally:
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass

    return results


def _run_in_proactor_loop(coro_fn, *args, **kwargs):
    """Run an async Playwright coroutine inside a fresh Windows ProactorEventLoop."""
    loop = asyncio.ProactorEventLoop()
    try:
        return loop.run_until_complete(coro_fn(*args, **kwargs))
    finally:
        loop.close()


async def search_google_maps_multi(
    business_type: str = "All",
    cities: list[str] | None = None,
    min_reviews: int = 0,
    max_reviews: Optional[int] = None,
    min_rating: float = 0.0,
    website_filter: str = "all",
    max_results_per_city: int = 20,
) -> tuple[list[dict[str, Any]], int]:
    """Run Playwright Google Maps scraping across target cities and apply Lead Finder filters."""
    if sys.platform == "win32" and not isinstance(
        asyncio.get_running_loop(), asyncio.ProactorEventLoop
    ):
        return await asyncio.to_thread(
            _run_in_proactor_loop,
            _search_google_maps_multi_impl,
            business_type,
            cities,
            min_reviews,
            max_reviews,
            min_rating,
            website_filter,
            max_results_per_city,
        )

    return await _search_google_maps_multi_impl(
        business_type=business_type,
        cities=cities,
        min_reviews=min_reviews,
        max_reviews=max_reviews,
        min_rating=min_rating,
        website_filter=website_filter,
        max_results_per_city=max_results_per_city,
    )


async def _search_google_maps_multi_impl(
    business_type: str = "All",
    cities: list[str] | None = None,
    min_reviews: int = 0,
    max_reviews: Optional[int] = None,
    min_rating: float = 0.0,
    website_filter: str = "all",
    max_results_per_city: int = 20,
) -> tuple[list[dict[str, Any]], int]:
    target_cities = [c.strip() for c in (cities or []) if c.strip()] or ["Chennai"]
    seen_ids: set[str] = set()
    checked_count = 0
    matched: list[dict[str, Any]] = []

    for city_name in target_cities:
        raw_leads = await search_google_maps(
            business_type=business_type,
            city=city_name,
            max_results=max_results_per_city,
        )
        checked_count += len(raw_leads)

        for item in raw_leads:
            if item["google_place_id"] in seen_ids:
                continue
            seen_ids.add(item["google_place_id"])

            if item["reviews"] < min_reviews or (
                max_reviews is not None and max_reviews > 0 and item["reviews"] > max_reviews
            ):
                continue
            if min_rating > 0 and item["rating"] < min_rating:
                continue
            if website_filter == "no_website" and item["website"] is not None:
                continue
            if website_filter == "has_website" and item["website"] is None:
                continue

            matched.append(item)

    return matched, checked_count
