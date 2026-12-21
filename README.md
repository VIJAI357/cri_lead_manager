# Smart Customer Enquiry & Lead Management System

A clean, single-service web application built for **Chennai Rice Industries** to capture, track, filter, analyze, and follow up on wholesale and retail rice enquiries.

- **Live Dashboard:** `https://YOUR_RENDER_URL/`
- **Interactive API Docs:** `https://YOUR_RENDER_URL/docs`

## Tech Stack

- **Backend:** Python 3.13, FastAPI, Uvicorn, Pydantic v2, SQLAlchemy 2.1, `psycopg[binary]` v3, `python-dotenv`
- **Database:** Neon PostgreSQL (`DATABASE_URL`)
- **Frontend:** Single responsive `static/index.html` (pure HTML + CSS + vanilla JS `fetch()`) served directly by FastAPI
- **AI Bonus:** Official `google-genai` SDK (`GEMINI_API_KEY`, optional `GEMINI_MODEL`) with automatic English & Tamil local fallback templates

## Features

- Idempotent database table creation, indexes, and 4 realistic demo rows seeded automatically only when the table is empty
- Full CRUD workflow with server-side search (`ILIKE`), source filter, status filter, and inline lead status updates
- Live SQL analytics (`COUNT(*)`, `FILTER (WHERE ...)`, `GROUP BY source`) for KPIs, conversion rate, and channel breakdown
- AI WhatsApp follow-up generator with tone (`Friendly`, `Professional`, `Short WhatsApp`), language (`English`, `Tamil`), live-editable text, copy button, and direct `wa.me` link

## REST API Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/` | Serve responsive dashboard UI (`static/index.html`) |
| `GET` | `/health` | Check PostgreSQL connection (`SELECT 1`) and AI mode |
| `POST` | `/api/v1/enquiries` | Create a new customer enquiry (`201`) |
| `GET` | `/api/v1/enquiries` | List enquiries with `search`, `source`, `status`, `limit`, `offset` |
| `GET` | `/api/v1/enquiries/{id}` | Fetch a single enquiry (`200` / `404`) |
| `PATCH` | `/api/v1/enquiries/{id}/status` | Update lead status and `updated_at` |
| `DELETE` | `/api/v1/enquiries/{id}` | Delete an enquiry (`204` / `404`) |
| `GET` | `/api/v1/analytics` | Return KPI totals, conversion rate, `by_source`, and `by_status` |
| `POST` | `/api/v1/enquiries/{id}/followup` | Generate Gemini AI or fallback WhatsApp follow-up message |

## Local Setup

### 1. Copy Environment Template

Create `.env` from `.env.example` and add your Neon PostgreSQL `DATABASE_URL` (and optional `GEMINI_API_KEY` / `GEMINI_MODEL`).

### 2. Run on Windows (PowerShell)

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn main:app --reload
```

### 3. Run on macOS / Linux

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload
```

Open `http://127.0.0.1:8000/` for the dashboard and `http://127.0.0.1:8000/docs` for Swagger UI.

## Neon + Render Deployment

1. Create a free PostgreSQL database on **Neon** and copy the connection string (`DATABASE_URL`).
2. Push this repository to **GitHub** (ensure `.env` is ignored by `.gitignore`).
3. Create a new **Web Service** on **Render** (Python 3.13 via `.python-version`):
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `uvicorn main:app --host 0.0.0.0 --port $PORT`
4. Add environment variables in Render:
   - `DATABASE_URL` (required)
   - `GEMINI_API_KEY` (optional)
   - `GEMINI_MODEL` (optional, defaults to `gemini-3.5-flash-lite`)
5. Open your deployed URL `https://YOUR_RENDER_URL/`.
