from typing import Any


def calculate_lead_score(lead_data: dict[str, Any], mode: str = "web_designer") -> int:
    """
    Calculate a 0..100 lead opportunity score.

    - web_designer: rewards high rating, strong review count, phone availability,
      24/7 operation, and gives a large bonus (+28) when website is None.
    - agency_seo: rewards high rating, reviews, phone, 24/7 operation, and gives
      a large bonus (+26) when website is present.
    """
    score = 0

    rating = float(lead_data.get("rating") or 0.0)
    if rating >= 4.8:
        score += 28
    elif rating >= 4.5:
        score += 24
    elif rating >= 4.2:
        score += 19
    elif rating >= 3.8:
        score += 14
    else:
        score += 8

    reviews = int(lead_data.get("reviews") or 0)
    if reviews >= 200:
        score += 26
    elif reviews >= 140:
        score += 22
    elif reviews >= 90:
        score += 17
    elif reviews >= 50:
        score += 12
    else:
        score += 7

    if lead_data.get("phone"):
        score += 6
    if lead_data.get("owner"):
        score += 4

    if lead_data.get("is_24x7"):
        score += 8

    has_website = bool(lead_data.get("website"))
    if mode == "agency_seo":
        score += 26 if has_website else 3
    else:
        score += 4 if has_website else 28

    return max(0, min(100, round(score)))
