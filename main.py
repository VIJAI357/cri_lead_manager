"""
Smart Customer Enquiry & Lead Management System
Backend API for Chennai Rice Industries.

Architecture:
- Single-service FastAPI app serving both the REST API (/api/v1/...)
  and the static dashboard UI (GET / -> static/index.html).
- Neon PostgreSQL via SQLAlchemy 2.x + psycopg v3 using parameterized text() SQL.
- Optional Google Gemini AI follow-up generator with automatic local fallback templates.
"""

from contextlib import asynccontextmanager
from datetime import datetime
import logging
import os
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import quote

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import create_engine, text

# ---------------------------------------------------------------------------
# 1. Logging & Environment Setup
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger("cri_lead_manager")

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
INDEX_HTML = BASE_DIR / "static" / "index.html"

ALL_SOURCES = ("Website", "WhatsApp", "Meta Ads")
ALL_STATUSES = ("New", "Contacted", "Converted", "Lost")

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"


def normalize_database_url(raw_url: Optional[str]) -> str:
    """
    Clean DATABASE_URL and ensure it uses the psycopg v3 SQLAlchemy driver.
    Neon/Render URLs often start with `postgres://` or `postgresql://`,
    while SQLAlchemy + psycopg v3 works best with `postgresql+psycopg://`.
    """
    if not raw_url:
        raise RuntimeError(
            "DATABASE_URL is not set. Add your Neon PostgreSQL connection string "
            "to a local .env file (see .env.example) or Render environment variables."
        )

    cleaned = raw_url.strip().strip('"').strip("'")
    if cleaned.startswith("postgres://"):
        cleaned = "postgresql+psycopg://" + cleaned[len("postgres://") :]
    elif cleaned.startswith("postgresql://"):
        cleaned = "postgresql+psycopg://" + cleaned[len("postgresql://") :]

    return cleaned


DATABASE_URL = normalize_database_url(os.getenv("DATABASE_URL"))
GEMINI_API_KEY = (os.getenv("GEMINI_API_KEY") or "").strip()
GEMINI_MODEL = (os.getenv("GEMINI_MODEL") or "").strip() or DEFAULT_GEMINI_MODEL

# Create SQLAlchemy engine with pre-ping to recover cleanly from idle Neon connections
engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    connect_args={"connect_timeout": 10},
)


# ---------------------------------------------------------------------------
# 2. Database Initialization & One-Time Demo Seed
# ---------------------------------------------------------------------------
CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS enquiries (
    id SERIAL PRIMARY KEY,
    customer_name VARCHAR(120) NOT NULL,
    phone VARCHAR(15) NOT NULL,
    location VARCHAR(120) NOT NULL,
    rice_product VARCHAR(120) NOT NULL,
    source VARCHAR(20) NOT NULL CHECK (source IN ('Website', 'WhatsApp', 'Meta Ads')),
    status VARCHAR(20) NOT NULL DEFAULT 'New' CHECK (status IN ('New', 'Contacted', 'Converted', 'Lost')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""

CREATE_STATUS_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_enquiries_status ON enquiries(status);
"""

CREATE_SOURCE_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_enquiries_source ON enquiries(source);
"""

SEED_ROWS = [
    {
        "customer_name": "Lakshmi Provision Stores",
        "phone": "9840112233",
        "location": "T. Nagar, Chennai",
        "rice_product": "Special Idly Rice (26 kg)",
        "source": "Website",
        "status": "New",
        "notes": "Looking for regular weekly wholesale supply for retail shop.",
    },
    {
        "customer_name": "Murugan Hotel & Catering",
        "phone": "9840223344",
        "location": "Velachery, Chennai",
        "rice_product": "Kitchidi Ponni (10 kg)",
        "source": "WhatsApp",
        "status": "Contacted",
        "notes": "Requested sample bag before confirming monthly bulk order.",
    },
    {
        "customer_name": "Anbu Supermarket",
        "phone": "9840334455",
        "location": "Tambaram, Chennai",
        "rice_product": "Special Rajabhogam (5 kg)",
        "source": "Meta Ads",
        "status": "Converted",
        "notes": "First order dispatched; happy with grain quality and aroma.",
    },
    {
        "customer_name": "Sri Balaji Mess",
        "phone": "9840445566",
        "location": "Anna Nagar, Chennai",
        "rice_product": "Sona Masoori (25 kg)",
        "source": "WhatsApp",
        "status": "Lost",
        "notes": "Already locked in with another supplier for this quarter.",
    },
]


def init_db() -> None:
    """Create table/indexes if missing and seed 4 demo rows when table is empty."""
    with engine.begin() as conn:
        conn.execute(text(CREATE_TABLE_SQL))
        conn.execute(text(CREATE_STATUS_INDEX_SQL))
        conn.execute(text(CREATE_SOURCE_INDEX_SQL))

        count = conn.execute(text("SELECT COUNT(*) FROM enquiries")).scalar_one()
        if count == 0:
            insert_sql = text(
                """
                INSERT INTO enquiries
                    (customer_name, phone, location, rice_product, source, status, notes)
                VALUES
                    (:customer_name, :phone, :location, :rice_product, :source, :status, :notes)
                """
            )
            conn.execute(insert_sql, SEED_ROWS)
            logger.info("Seeded %d demo enquiries for Chennai Rice Industries.", len(SEED_ROWS))
        else:
            logger.info("Database already contains %d enquiries; skipping seed.", count)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Run idempotent schema setup once when FastAPI starts."""
    init_db()
    logger.info("AI follow-up mode: %s", "gemini" if GEMINI_API_KEY else "fallback_template")
    yield
    engine.dispose()


# ---------------------------------------------------------------------------
# 3. FastAPI App & CORS
# ---------------------------------------------------------------------------
app = FastAPI(
    title="Chennai Rice Industries — Lead Manager API",
    description="Smart Customer Enquiry & Lead Management System backed by Neon PostgreSQL.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# 4. Pydantic v2 Request / Response Models
# ---------------------------------------------------------------------------
SourceType = Literal["Website", "WhatsApp", "Meta Ads"]
StatusType = Literal["New", "Contacted", "Converted", "Lost"]
ToneType = Literal["Friendly", "Professional", "Short WhatsApp"]
LanguageType = Literal["English", "Tamil"]


class EnquiryCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    customer_name: str = Field(..., min_length=2, max_length=120)
    phone: str = Field(..., pattern=r"^\d{10}$", description="10-digit Indian mobile number")
    location: str = Field(..., min_length=2, max_length=120)
    rice_product: str = Field(..., min_length=2, max_length=120)
    source: SourceType
    notes: str = Field(default="", max_length=500)


class StatusUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    status: StatusType


class FollowUpRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    tone: ToneType = "Friendly"
    language: LanguageType = "English"


class EnquiryOut(BaseModel):
    id: int
    customer_name: str
    phone: str
    location: str
    rice_product: str
    source: str
    status: str
    notes: str
    created_at: str
    updated_at: str


class EnquiryListOut(BaseModel):
    count: int
    items: list[EnquiryOut]


class SourceBreakdown(BaseModel):
    source: str
    total: int
    converted: int


class StatusBreakdown(BaseModel):
    status: str
    total: int


class AnalyticsOut(BaseModel):
    total_enquiries: int
    new_leads: int
    contacted_leads: int
    converted_leads: int
    lost_leads: int
    conversion_rate_pct: float
    by_source: list[SourceBreakdown]
    by_status: list[StatusBreakdown]


class FollowUpOut(BaseModel):
    enquiry_id: int
    customer_name: str
    phone: str
    tone: str
    language: str
    generator: Literal["gemini", "fallback_template"]
    model: str
    message: str
    whatsapp_url: str


# ---------------------------------------------------------------------------
# 5. Helper Functions
# ---------------------------------------------------------------------------
def serialize_row(row) -> dict:
    """Convert a SQLAlchemy RowMapping into a JSON-safe dict with ISO timestamps."""
    created_at = row["created_at"]
    updated_at = row["updated_at"]
    return {
        "id": row["id"],
        "customer_name": row["customer_name"],
        "phone": row["phone"],
        "location": row["location"],
        "rice_product": row["rice_product"],
        "source": row["source"],
        "status": row["status"],
        "notes": row["notes"] or "",
        "created_at": created_at.isoformat() if isinstance(created_at, datetime) else str(created_at),
        "updated_at": updated_at.isoformat() if isinstance(updated_at, datetime) else str(updated_at),
    }


def fetch_enquiry_by_id(enquiry_id: int) -> dict:
    """Fetch a single enquiry row or raise HTTP 404."""
    sql = text("SELECT * FROM enquiries WHERE id = :enquiry_id")
    with engine.connect() as conn:
        row = conn.execute(sql, {"enquiry_id": enquiry_id}).mappings().first()
    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Enquiry with id {enquiry_id} not found.",
        )
    return serialize_row(row)


def build_fallback_followup(enquiry: dict, tone: str, language: str) -> str:
    """
    Generate a clean, personalized WhatsApp follow-up message locally
    when GEMINI_API_KEY is not configured or the Gemini API call fails.
    Never invents prices, discounts, or delivery dates.
    """
    name = enquiry["customer_name"]
    product = enquiry["rice_product"]
    location = enquiry["location"]
    source = enquiry["source"]
    lead_status = enquiry["status"]

    if language == "Tamil":
        if tone == "Short WhatsApp":
            return (
                f"வணக்கம் {name}! சென்னை ரைஸ் இண்டஸ்ட்ரீஸ் (Chennai Rice Industries) சார்பாக தொடர்பு கொள்கிறோம். "
                f"{location} பகுதிக்கு நீங்கள் கேட்ட {product} தொடர்பாக உதவ தயாராக உள்ளோம். "
                "தேவையான அளவை தெரியப்படுத்தினால் அடுத்தகட்ட விவரங்களை உடனே பகிர்கிறோம்."
            )
        if tone == "Professional":
            return (
                f"வணக்கம் {name}, சென்னை ரைஸ் இண்டஸ்ட்ரீஸ் நிறுவனத்திலிருந்து தொடர்பு கொள்கிறோம். "
                f"{source} வழியாக {product} குறித்த உங்கள் விசாரணைக்கு நன்றி ({location}). "
                f"தற்போதைய நிலை: {lead_status}. உங்களின் தேவை அளவு மற்றும் விருப்பங்களைப் பகிர்ந்தால், "
                "எங்கள் குழு உங்களுக்கு விரைவில் உதவும்."
            )
        return (
            f"வணக்கம் {name}! சென்னை ரைஸ் இண்டஸ்ட்ரீஸ் நிறுவனத்திலிருந்து நலமுடன் தொடர்பு கொள்கிறோம். "
            f"{product} குறித்த உங்கள் {source} விசாரணைக்கு மிக்க நன்றி ({location}). "
            "உங்கள் தேவைக்கான விவரங்கள் அல்லது மாதிரி (sample) தேவைப்பட்டால் தயங்காமல் இங்கே பதில் அனுப்புங்கள்!"
        )

    # English templates
    if tone == "Short WhatsApp":
        return (
            f"Hi {name}, greetings from Chennai Rice Industries! "
            f"Following up on your enquiry for {product} ({location}). "
            "Please share your required quantity and we will be happy to assist you right away."
        )
    if tone == "Professional":
        return (
            f"Dear {name}, thank you for contacting Chennai Rice Industries via {source} "
            f"regarding {product} for {location}. Your enquiry is currently marked as '{lead_status}'. "
            "Please let us know your expected requirement or preferred callback time so our sales team can assist you further."
        )
    return (
        f"Hello {name}! Warm greetings from Chennai Rice Industries. "
        f"Thanks so much for reaching out via {source} about {product} in {location}. "
        "We would love to help with your requirement—just reply here whenever convenient and we'll take it from there!"
    )


def generate_gemini_followup(enquiry: dict, tone: str, language: str) -> str:
    """Call the official google-genai SDK to craft a short WhatsApp follow-up."""
    from google import genai  # Imported lazily so app starts quickly even without key

    prompt = (
        "You are a helpful sales coordinator at Chennai Rice Industries.\n"
        f"Write a {tone} follow-up message in {language} for this customer lead:\n"
        f"- Customer Name: {enquiry['customer_name']}\n"
        f"- Location: {enquiry['location']}\n"
        f"- Required Rice Product: {enquiry['rice_product']}\n"
        f"- Enquiry Source: {enquiry['source']}\n"
        f"- Current Lead Status: {enquiry['status']}\n"
        f"- Notes: {enquiry['notes'] or 'None'}\n\n"
        "Strict rules:\n"
        "1. Keep it under 80 words.\n"
        "2. Warm, practical, and ready to send on WhatsApp.\n"
        "3. Output ONLY the message text with no quotes, labels, or explanation.\n"
        "4. NEVER invent prices, discounts, stock numbers, or delivery dates."
    )

    client = genai.Client(api_key=GEMINI_API_KEY)
    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
    )
    generated = (response.text or "").strip()
    if not generated:
        raise ValueError("Gemini returned an empty response.")
    return generated


# ---------------------------------------------------------------------------
# 6. Routes / REST API Endpoints
# ---------------------------------------------------------------------------
@app.get("/", include_in_schema=False)
def serve_dashboard():
    """Serve the single-file responsive dashboard directly from FastAPI."""
    return FileResponse(INDEX_HTML)


@app.get("/health", tags=["System"])
def health_check():
    """Verify PostgreSQL connectivity and report active AI follow-up mode."""
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {
        "status": "healthy",
        "database": "connected",
        "ai_mode": "gemini" if GEMINI_API_KEY else "fallback_template",
    }


@app.post(
    "/api/v1/enquiries",
    response_model=EnquiryOut,
    status_code=status.HTTP_201_CREATED,
    tags=["Enquiries"],
)
def create_enquiry(payload: EnquiryCreate):
    """Create a new customer enquiry and return the persisted record."""
    sql = text(
        """
        INSERT INTO enquiries
            (customer_name, phone, location, rice_product, source, notes)
        VALUES
            (:customer_name, :phone, :location, :rice_product, :source, :notes)
        RETURNING *
        """
    )
    with engine.begin() as conn:
        row = conn.execute(sql, payload.model_dump()).mappings().one()
    return serialize_row(row)


@app.get(
    "/api/v1/enquiries",
    response_model=EnquiryListOut,
    tags=["Enquiries"],
)
def list_enquiries(
    search: Optional[str] = Query(default=None, max_length=120),
    source: Optional[SourceType] = Query(default=None),
    lead_status: Optional[StatusType] = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """List enquiries with optional search, source filter, status filter, and pagination."""
    conditions: list[str] = []
    params: dict = {"limit": limit, "offset": offset}

    if search and search.strip():
        conditions.append(
            "(customer_name ILIKE :search OR phone ILIKE :search "
            "OR location ILIKE :search OR rice_product ILIKE :search)"
        )
        params["search"] = f"%{search.strip()}%"

    if source:
        conditions.append("source = :source")
        params["source"] = source

    if lead_status:
        conditions.append("status = :status")
        params["status"] = lead_status

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    count_sql = text(f"SELECT COUNT(*) FROM enquiries {where_clause}")
    list_sql = text(
        f"""
        SELECT * FROM enquiries
        {where_clause}
        ORDER BY id DESC
        LIMIT :limit OFFSET :offset
        """
    )

    with engine.connect() as conn:
        total = conn.execute(count_sql, params).scalar_one()
        rows = conn.execute(list_sql, params).mappings().all()

    return {"count": total, "items": [serialize_row(r) for r in rows]}


@app.get(
    "/api/v1/enquiries/{enquiry_id}",
    response_model=EnquiryOut,
    tags=["Enquiries"],
)
def get_enquiry(enquiry_id: int):
    """Fetch a single enquiry by ID."""
    return fetch_enquiry_by_id(enquiry_id)


@app.patch(
    "/api/v1/enquiries/{enquiry_id}/status",
    response_model=EnquiryOut,
    tags=["Enquiries"],
)
def update_enquiry_status(enquiry_id: int, payload: StatusUpdate):
    """Update lead status and refresh updated_at timestamp."""
    sql = text(
        """
        UPDATE enquiries
        SET status = :status,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = :enquiry_id
        RETURNING *
        """
    )
    with engine.begin() as conn:
        row = conn.execute(
            sql,
            {"status": payload.status, "enquiry_id": enquiry_id},
        ).mappings().first()

    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Enquiry with id {enquiry_id} not found.",
        )
    return serialize_row(row)


@app.delete(
    "/api/v1/enquiries/{enquiry_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["Enquiries"],
)
def delete_enquiry(enquiry_id: int):
    """Delete an enquiry by ID."""
    sql = text("DELETE FROM enquiries WHERE id = :enquiry_id RETURNING id")
    with engine.begin() as conn:
        deleted = conn.execute(sql, {"enquiry_id": enquiry_id}).first()

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Enquiry with id {enquiry_id} not found.",
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.get(
    "/api/v1/analytics",
    response_model=AnalyticsOut,
    tags=["Analytics"],
)
def get_analytics():
    """Return KPI counts, conversion rate, and breakdowns by source and status."""
    summary_sql = text(
        """
        SELECT
            COUNT(*) AS total_enquiries,
            COUNT(*) FILTER (WHERE status = 'New') AS new_leads,
            COUNT(*) FILTER (WHERE status = 'Contacted') AS contacted_leads,
            COUNT(*) FILTER (WHERE status = 'Converted') AS converted_leads,
            COUNT(*) FILTER (WHERE status = 'Lost') AS lost_leads
        FROM enquiries
        """
    )
    source_sql = text(
        """
        SELECT
            source,
            COUNT(*) AS total,
            COUNT(*) FILTER (WHERE status = 'Converted') AS converted
        FROM enquiries
        GROUP BY source
        """
    )

    with engine.connect() as conn:
        summary = conn.execute(summary_sql).mappings().one()
        source_rows = conn.execute(source_sql).mappings().all()

    total = int(summary["total_enquiries"] or 0)
    new_leads = int(summary["new_leads"] or 0)
    contacted_leads = int(summary["contacted_leads"] or 0)
    converted_leads = int(summary["converted_leads"] or 0)
    lost_leads = int(summary["lost_leads"] or 0)

    conversion_rate = round((converted_leads / total) * 100, 1) if total > 0 else 0.0

    source_map = {
        row["source"]: {"total": int(row["total"]), "converted": int(row["converted"])}
        for row in source_rows
    }
    by_source = [
        {
            "source": src,
            "total": source_map.get(src, {}).get("total", 0),
            "converted": source_map.get(src, {}).get("converted", 0),
        }
        for src in ALL_SOURCES
    ]

    status_counts = {
        "New": new_leads,
        "Contacted": contacted_leads,
        "Converted": converted_leads,
        "Lost": lost_leads,
    }
    by_status = [{"status": st, "total": status_counts[st]} for st in ALL_STATUSES]

    return {
        "total_enquiries": total,
        "new_leads": new_leads,
        "contacted_leads": contacted_leads,
        "converted_leads": converted_leads,
        "lost_leads": lost_leads,
        "conversion_rate_pct": conversion_rate,
        "by_source": by_source,
        "by_status": by_status,
    }


@app.post(
    "/api/v1/enquiries/{enquiry_id}/followup",
    response_model=FollowUpOut,
    tags=["AI Follow-Up"],
)
def generate_followup(enquiry_id: int, payload: FollowUpRequest):
    """Generate a ready-to-send WhatsApp follow-up message using Gemini or local fallback."""
    enquiry = fetch_enquiry_by_id(enquiry_id)

    generator_used: Literal["gemini", "fallback_template"] = "fallback_template"
    model_used = "local-template"

    if GEMINI_API_KEY:
        try:
            message = generate_gemini_followup(enquiry, payload.tone, payload.language)
            generator_used = "gemini"
            model_used = GEMINI_MODEL
        except Exception as exc:
            logger.warning("Gemini API failed (%s); using local fallback template.", exc)
            message = build_fallback_followup(enquiry, payload.tone, payload.language)
    else:
        message = build_fallback_followup(enquiry, payload.tone, payload.language)

    whatsapp_url = f"https://wa.me/91{enquiry['phone']}?text={quote(message)}"

    return {
        "enquiry_id": enquiry["id"],
        "customer_name": enquiry["customer_name"],
        "phone": enquiry["phone"],
        "tone": payload.tone,
        "language": payload.language,
        "generator": generator_used,
        "model": model_used,
        "message": message,
        "whatsapp_url": whatsapp_url,
    }
