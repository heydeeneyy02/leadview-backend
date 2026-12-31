# Lead Finder — Backend (FastAPI + SQLAlchemy + MySQL)

Phase 1 REST API for the Lead Finder SaaS dashboard, supporting both **free local mock discovery** (`DATA_SOURCE=mock`) and **Google Places API (New)** (`DATA_SOURCE=google_places`).

---

## 1. Prerequisites

- Python 3.11+
- MySQL 8.0+ (running locally or accessible via TCP)

---

## 2. Create the MySQL Database & Tables

Run `schema.sql` using your MySQL client:

```bash
mysql -u root -p < schema.sql
```

This creates:
- Database `lead_finder`
- All 6 tables: `app_settings`, `search_runs`, `leads`, `saved_lists`, `saved_list_items`, `csv_exports`
- Default `app_settings` seed row (`scoring_mode = 'web_designer'`, `monthly_credits = 500`, `credits_left = 500`)

---

## 3. Configure `.env`

Copy `.env.example` to `.env` inside `backend/` and update your MySQL credentials:

```bash
cp .env.example .env
```

Example `.env`:

```env
DATABASE_URL=mysql+pymysql://root:your_password@localhost:3306/lead_finder
DATA_SOURCE=mock
GOOGLE_PLACES_API_KEY=
CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
```

> Leave `DATA_SOURCE=mock` to test all endpoints, deduplication, scoring, credits, and CSV export completely free without a Google Places API key. Switch to `DATA_SOURCE=google_places` and add `GOOGLE_PLACES_API_KEY` when ready for live searches.

---

## 4. Install Dependencies & Start the Server

```bash
cd backend
python -m venv .venv

# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

- Health check: `GET http://localhost:8000/api/health`
- Swagger UI: `http://localhost:8000/docs`

---

## 5. Key Endpoints

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Health & active `data_source` |
| `POST` | `/api/search-runs` | Run discovery (`mock` or `google_places`), deduplicate by `google_place_id`, score leads, deduct credits |
| `GET` | `/api/search-runs` | List past search runs |
| `GET` | `/api/search-runs/{id}` | Get search run details + matched leads |
| `GET` | `/api/leads` | Filter leads (`business_type`, `cities`, `min_reviews`, `max_reviews`, `min_rating`, `website_filter`, `status`, `q`) |
| `PATCH` | `/api/leads/{id}` | Update `status`, `owner`, `email`, `notes` |
| `GET` | `/api/leads/export` | Stream UTF-8 CSV and log to `csv_exports` |
| `GET` | `/api/exports` | List CSV export history |
| `GET` / `POST` / `DELETE` | `/api/lists` | Manage saved lead lists |
| `POST` / `DELETE` | `/api/lists/{id}/items` | Add/remove leads in a saved list |
| `GET` / `PATCH` | `/api/settings` | Read/update `scoring_mode` (recalculates all lead scores) & credits |
