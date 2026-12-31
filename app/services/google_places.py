from typing import Any, Optional
import httpx

from app.config import settings

PLACES_TEXT_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"

FIELD_MASK = ",".join([
    "places.id",
    "places.displayName",
    "places.formattedAddress",
    "places.nationalPhoneNumber",
    "places.internationalPhoneNumber",
    "places.rating",
    "places.userRatingCount",
    "places.websiteUri",
    "places.regularOpeningHours",
])


class GooglePlacesError(Exception):
    """Structured error raised for Google Places API failures."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _extract_area_and_city(formatted_address: str, query_city: str) -> tuple[str, str]:
    """Derive a clean neighborhood/area and city from formattedAddress."""
    parts = [p.strip() for p in (formatted_address or "").split(",") if p.strip()]
    city = query_city.strip() if query_city else "India"
    area = ""

    if len(parts) >= 3:
        # Typical Indian formattedAddress: "12, Street, Area, City, State PIN, Country"
        # Look for query_city in parts to pick the segment right before it as area
        city_lower = city.lower()
        matched_idx = next((i for i, p in enumerate(parts) if city_lower in p.lower()), None)
        if matched_idx is not None and matched_idx > 0:
            area = parts[matched_idx - 1]
        else:
            area = parts[1] if len(parts) > 1 else parts[0]
    elif parts:
        area = parts[0]

    return area[:120], city[:80]


def _is_open_24x7(place: dict[str, Any]) -> bool:
    hours = place.get("regularOpeningHours") or {}
    weekday_desc = hours.get("weekdayDescriptions") or []
    if weekday_desc and all("open 24 hours" in day.lower() for day in weekday_desc):
        return True

    periods = hours.get("periods") or []
    # Google Places represents 24/7 as a single period starting Sunday 00:00 with no close
    if len(periods) == 1:
        open_info = periods[0].get("open") or {}
        if open_info.get("day") == 0 and open_info.get("hour") == 0 and "close" not in periods[0]:
            return True

    return False


def search_google_places(
    business_type: str = "All",
    cities: list[str] | None = None,
    min_reviews: int = 0,
    max_reviews: Optional[int] = None,
    min_rating: float = 0.0,
    website_filter: str = "all",
) -> tuple[list[dict[str, Any]], int]:
    """
    Query Google Places API (New) POST places:searchText.
    Honesty rule: owner and email are always None from Places; email discovery runs afterward.
    """
    if not settings.GOOGLE_PLACES_API_KEY:
        raise GooglePlacesError(400, "GOOGLE_PLACES_API_KEY is not configured in .env")

    target_cities = [c.strip() for c in (cities or []) if c.strip()] or ["Chennai"]
    category_label = "local businesses" if business_type == "All" else business_type

    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": settings.GOOGLE_PLACES_API_KEY,
        "X-Goog-FieldMask": FIELD_MASK,
    }

    seen_ids: set[str] = set()
    checked_count = 0
    matched: list[dict[str, Any]] = []

    try:
        with httpx.Client(timeout=15.0) as client:
            for city_name in target_cities:
                payload: dict[str, Any] = {
                    "textQuery": f"{category_label} in {city_name}, India",
                    "maxResultCount": 20,
                }
                if min_rating > 0:
                    payload["minRating"] = min_rating

                resp = client.post(PLACES_TEXT_SEARCH_URL, headers=headers, json=payload)

                if resp.status_code in (400, 401, 403):
                    msg = resp.json().get("error", {}).get("message", "Invalid or unauthorized Google Places API key.")
                    raise GooglePlacesError(400, f"Google Places API auth error: {msg}")
                if resp.status_code == 429:
                    raise GooglePlacesError(429, "Google Places API quota exceeded (429). Please retry later.")
                if resp.status_code >= 400:
                    raise GooglePlacesError(502, f"Google Places API error ({resp.status_code}).")

                places = resp.json().get("places") or []
                checked_count += len(places)

                for raw in places:
                    place_id = raw.get("id")
                    if not place_id or place_id in seen_ids:
                        continue
                    seen_ids.add(place_id)

                    reviews = int(raw.get("userRatingCount") or 0)
                    rating = float(raw.get("rating") or 0.0)
                    website = raw.get("websiteUri") or None

                    if reviews < min_reviews or (
                        max_reviews is not None and max_reviews > 0 and reviews > max_reviews
                    ):
                        continue
                    if min_rating > 0 and rating < min_rating:
                        continue
                    if website_filter == "no_website" and website is not None:
                        continue
                    if website_filter == "has_website" and website is None:
                        continue

                    formatted_addr = raw.get("formattedAddress") or ""
                    area, resolved_city = _extract_area_and_city(formatted_addr, city_name)
                    display_name = (raw.get("displayName") or {}).get("text") or "Unnamed Business"
                    phone = raw.get("internationalPhoneNumber") or raw.get("nationalPhoneNumber") or None

                    matched.append({
                        "google_place_id": place_id,
                        "company": display_name[:200],
                        "category": business_type if business_type != "All" else "Local Business",
                        "city": resolved_city,
                        "area": area,
                        "owner": None,
                        "phone": phone[:40] if phone else None,
                        "email": None,
                        "email_source": "not_found",
                        "reviews": reviews,
                        "rating": rating,
                        "is_24x7": _is_open_24x7(raw),
                        "website": website[:255] if website else None,
                    })
    except GooglePlacesError:
        raise
    except httpx.TimeoutException as exc:
        raise GooglePlacesError(504, "Google Places API request timed out.") from exc
    except httpx.HTTPError as exc:
        raise GooglePlacesError(502, f"Google Places network error: {exc}") from exc

    return matched, checked_count
