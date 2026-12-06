from __future__ import annotations

import hmac
import json
import os
import re
from html import unescape
from html.parser import HTMLParser
import sqlite3
import time
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, status
from pydantic import BaseModel, Field

load_dotenv()
# Neon CLI writes project credentials to the repository-root .env.local file.
# Load it for local development without overriding explicit process/backend env vars.
for _env_parent in Path(__file__).resolve().parents:
    _neon_env_file = _env_parent / ".env.local"
    if _neon_env_file.is_file():
        load_dotenv(_neon_env_file, override=False)
        break

APP_ENV = os.getenv("APP_ENV", "development").lower()
ACCESS_TOKEN = os.getenv("APP_ACCESS_TOKEN", "")
DB_PATH = Path(os.getenv("DATABASE_PATH", "./data/parcelflow.db"))
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
SHIPROCKET_BASE = os.getenv("SHIPROCKET_BASE_URL", "https://apiv2.shiprocket.in/v1/external").rstrip("/")
SHIPROCKET_EMAIL = os.getenv("SHIPROCKET_EMAIL", "")
SHIPROCKET_PASSWORD = os.getenv("SHIPROCKET_PASSWORD", "")
SHIPROCKET_TIMEOUT = float(os.getenv("SHIPROCKET_TIMEOUT_SECONDS", "20"))
TOKEN_CACHE: dict[str, Any] = {"token": None, "expires_at": 0.0}
BLUE_DART_CLIENT_ID = os.getenv("BLUE_DART_CONSUMER_KEY", "")
BLUE_DART_CLIENT_SECRET = os.getenv("BLUE_DART_CONSUMER_SECRET", "")
BLUE_DART_LOGIN_ID = os.getenv("BLUE_DART_LOGIN_ID", "")
BLUE_DART_LICENCE_KEY = os.getenv("BLUE_DART_LICENCE_KEY", "")
BLUE_DART_TOKEN_URL = os.getenv("BLUE_DART_TOKEN_URL", "https://apigateway.bluedart.com/in/transportation/token/v1/login")
BLUE_DART_TRACKING_URL = os.getenv("BLUE_DART_TRACKING_URL", "https://apigateway.bluedart.com/in/transportation/tracking/v1/shipment")
BLUE_DART_TOKEN_CACHE: dict[str, Any] = {"token": None, "expires_at": 0.0}
SCRAPER_HOSTPORT = os.getenv("SCRAPER_HOSTPORT", "").strip()
SCRAPER_TOKEN = os.getenv("SCRAPER_TOKEN", "")
SCRAPER_TIMEOUT = min(max(float(os.getenv("SCRAPER_TIMEOUT_SECONDS", "120")), 5.0), 125.0)

app = FastAPI(title="ParcelFlow Private Tracking API", version="1.1.0")


class _SQLiteCompatConnection:
    """Keep the same parameter style for SQLite development and PostgreSQL production."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def execute(self, query: str, params: tuple[Any, ...] = ()):
        return self._connection.execute(query.replace("%s", "?"), params)


@contextmanager
def db():
    if DATABASE_URL:
        import psycopg
        from psycopg.rows import dict_row

        conn = psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=10, prepare_threshold=None)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    sqlite_conn = sqlite3.connect(DB_PATH)
    sqlite_conn.row_factory = sqlite3.Row
    try:
        yield _SQLiteCompatConnection(sqlite_conn)
        sqlite_conn.commit()
    finally:
        sqlite_conn.close()


def init_db() -> None:
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS shipments (
                id TEXT PRIMARY KEY,
                awb TEXT NOT NULL UNIQUE,
                courier TEXT NOT NULL DEFAULT 'Auto-detect',
                created_at TEXT NOT NULL,
                last_checked_at TEXT,
                tracking_json TEXT
            )
        """)


@app.on_event("startup")
def startup() -> None:
    init_db()


def require_access(authorization: str | None = Header(default=None)) -> None:
    if not ACCESS_TOKEN or len(ACCESS_TOKEN) < 32:
        raise HTTPException(status_code=503, detail="Backend access token is not configured securely.")
    expected = f"Bearer {ACCESS_TOKEN}"
    if not authorization or not hmac.compare_digest(authorization, expected):
        raise HTTPException(status_code=401, detail="Authentication required.")


class ShipmentCreate(BaseModel):
    awb: str = Field(min_length=4, max_length=64, pattern=r"^[A-Za-z0-9-]+$")
    courier: str = Field(default="Auto-detect", max_length=40)


def shiprocket_token() -> str:
    now = time.time()
    cached = TOKEN_CACHE.get("token")
    if cached and now < float(TOKEN_CACHE.get("expires_at", 0)):
        return str(cached)
    if not SHIPROCKET_EMAIL or not SHIPROCKET_PASSWORD:
        raise HTTPException(status_code=503, detail="Shiprocket API user is not configured on the backend.")
    try:
        response = httpx.post(
            f"{SHIPROCKET_BASE}/auth/login",
            json={"email": SHIPROCKET_EMAIL, "password": SHIPROCKET_PASSWORD},
            timeout=SHIPROCKET_TIMEOUT,
        )
        response.raise_for_status()
        token = response.json().get("token")
        if not token:
            raise ValueError("Authentication response did not include a token.")
    except (httpx.HTTPError, ValueError, json.JSONDecodeError):
        raise HTTPException(status_code=502, detail="Shiprocket authentication failed. Check backend configuration.")
    TOKEN_CACHE.update(token=token, expires_at=now + 9 * 24 * 60 * 60)
    return str(token)


def fetch_tracking(awb: str) -> dict[str, Any]:
    token = shiprocket_token()
    try:
        response = httpx.get(
            f"{SHIPROCKET_BASE}/courier/track/awb/{awb}",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=SHIPROCKET_TIMEOUT,
        )
        if response.status_code == 401:
            TOKEN_CACHE.update(token=None, expires_at=0)
            token = shiprocket_token()
            response = httpx.get(
                f"{SHIPROCKET_BASE}/courier/track/awb/{awb}",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                timeout=SHIPROCKET_TIMEOUT,
            )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Unexpected tracking response.")
        return payload
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            raise HTTPException(status_code=404, detail="AWB was not found by Shiprocket.")
        raise HTTPException(status_code=502, detail="Shiprocket tracking request failed.")
    except (httpx.HTTPError, ValueError, json.JSONDecodeError):
        raise HTTPException(status_code=502, detail="Could not retrieve a valid Shiprocket tracking response.")


def bluedart_token() -> str:
    now = time.time()
    cached = BLUE_DART_TOKEN_CACHE.get("token")
    if cached and now < float(BLUE_DART_TOKEN_CACHE.get("expires_at", 0)):
        return str(cached)
    if not BLUE_DART_CLIENT_ID or not BLUE_DART_CLIENT_SECRET:
        raise HTTPException(status_code=503, detail="Blue Dart consumer credentials are not configured.")
    try:
        response = httpx.get(
            BLUE_DART_TOKEN_URL,
            headers={"ClientID": BLUE_DART_CLIENT_ID, "clientSecret": BLUE_DART_CLIENT_SECRET},
            timeout=SHIPROCKET_TIMEOUT,
        )
        response.raise_for_status()
        token = response.json().get("JWTToken")
        if not token:
            raise ValueError("Missing JWTToken.")
    except (httpx.HTTPError, ValueError, json.JSONDecodeError):
        raise HTTPException(status_code=502, detail="Blue Dart authentication failed. Check API approval and credentials.")
    BLUE_DART_TOKEN_CACHE.update(token=token, expires_at=now + 23 * 60 * 60)
    return str(token)


def fetch_bluedart_tracking(awb: str) -> dict[str, Any]:
    if not BLUE_DART_LOGIN_ID or not BLUE_DART_LICENCE_KEY:
        raise HTTPException(status_code=503, detail="Blue Dart Login ID and Licence Key are required for tracking.")
    token = bluedart_token()
    try:
        response = httpx.get(
            BLUE_DART_TRACKING_URL,
            params={
                "handler": "tnt", "action": "custawbquery", "loginid": BLUE_DART_LOGIN_ID,
                "awb": "awb", "numbers": awb, "format": "xml", "lickey": BLUE_DART_LICENCE_KEY,
                "verno": "1", "scan": "1",
            },
            headers={"JWTToken": token, "Accept": "application/xml"},
            timeout=SHIPROCKET_TIMEOUT,
        )
        response.raise_for_status()
        root = ET.fromstring(response.text)
    except httpx.HTTPStatusError:
        raise HTTPException(status_code=502, detail="Blue Dart tracking request was rejected.")
    except (httpx.HTTPError, ET.ParseError):
        raise HTTPException(status_code=502, detail="Could not retrieve a valid Blue Dart tracking response.")

    def local_name(element: ET.Element) -> str:
        return element.tag.rsplit("}", 1)[-1].lower()

    def child_text(element: ET.Element, *names: str) -> str:
        wanted = {name.lower() for name in names}
        for node in element.iter():
            if local_name(node) in wanted and node.text and node.text.strip():
                return node.text.strip()
        return ""

    provider_error = child_text(root, "Error", "ErrorMessage")
    if provider_error:
        raise HTTPException(status_code=502, detail="Blue Dart returned a tracking error. Verify API approval and account access.")
    shipment = next((node for node in root.iter() if local_name(node) == "shipment"), None)
    if shipment is None:
        raise HTTPException(status_code=404, detail="Blue Dart did not return this waybill.")

    scans: list[dict[str, str]] = []
    for node in shipment.iter():
        if local_name(node) != "scandetail":
            continue
        scan = {
            "activity": child_text(node, "Scan"),
            "status": child_text(node, "ScanCode"),
            "date": child_text(node, "ScanDate"),
            "time": child_text(node, "ScanTime"),
            "location": child_text(node, "ScannedLocation"),
        }
        scans.append({key: value for key, value in scan.items() if value})
    current_status = child_text(shipment, "Status")
    eta = child_text(shipment, "ExpectedDeliveryDate", "ExpectedDateDelivery")
    return {
        "awb": awb, "courier": "Blue Dart",
        "status": current_status or (scans[0].get("activity") if scans else "No verified scan yet"),
        "destination": child_text(shipment, "Destination") or "Not supplied by provider",
        "origin": child_text(shipment, "Origin") or "Not supplied by provider",
        "eta": eta or "Not supplied by provider", "estimated_delivery": eta or "Not supplied by provider",
        "verified": bool(current_status or scans),
        "last_updated": datetime.now(timezone.utc).isoformat(), "scans": scans,
    }


class _BlueDartPageParser(HTMLParser):
    """Extract public TrackDart scan rows without depending on page styling."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "tr":
            self._row = []
        elif tag.lower() in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            value = " ".join(" ".join(self._cell).split())
            self._row.append(value)
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None
            self._cell = None


def _bluedart_table_value(page: str, label: str) -> str:
    pattern = rf"<tr[^>]*>\s*<th[^>]*>\s*{re.escape(label)}\s*</th>\s*<td[^>]*>(.*?)</td>"
    match = re.search(pattern, page, re.IGNORECASE | re.DOTALL)
    if not match:
        return ""
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", match.group(1))).split())


def fetch_bluedart_public_tracking(awb: str) -> dict[str, Any]:
    """Use Blue Dart's public TrackDart result page; no CAPTCHA or access-control bypass."""
    url = "https://www.bluedart.com/web/guest/trackdartresultthirdparty"
    try:
        response = httpx.get(
            url,
            params={"trackFor": "0", "trackNo": awb},
            headers={
                "User-Agent": "Mozilla/5.0 (compatible; ParcelFlowPersonalTracker/1.0)",
                "Accept": "text/html,application/xhtml+xml",
            },
            timeout=min(SHIPROCKET_TIMEOUT, 25.0),
            follow_redirects=True,
        )
        if response.status_code in (403, 429):
            raise HTTPException(status_code=503, detail="Blue Dart public tracking is temporarily blocking automated requests. Try again later.")
        response.raise_for_status()
        page = response.text
    except HTTPException:
        raise
    except httpx.HTTPStatusError:
        raise HTTPException(status_code=502, detail="Blue Dart public tracking page rejected the request.")
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Blue Dart public tracking page could not be reached.")

    page_lower = page.lower()
    if any(marker in page_lower for marker in ("captcha", "access denied", "verify you are human")):
        raise HTTPException(status_code=503, detail="Blue Dart requires a browser verification step; automated tracking was not bypassed.")

    parser = _BlueDartPageParser()
    parser.feed(page)
    scans: list[dict[str, str]] = []
    date_pattern = re.compile(r"^\d{1,2}\s+[A-Za-z]{3}\s+\d{4}$")
    time_pattern = re.compile(r"^\d{1,2}:\d{2}$")
    for cells in parser.rows:
        if len(cells) < 4 or not date_pattern.match(cells[2]) or not time_pattern.match(cells[3]):
            continue
        location, activity, scan_date, scan_time = cells[:4]
        if not location or not activity:
            continue
        scans.append({
            "location": location,
            "activity": activity,
            "date": f"{scan_date} {scan_time}",
            "time": scan_time,
        })

    status_match = re.search(
        r"<label[^>]*>\s*Status\s*</label>\s*<p[^>]*>(.*?)</p>",
        page,
        re.IGNORECASE | re.DOTALL,
    )
    current_status = " ".join(unescape(re.sub(r"<[^>]+>", " ", status_match.group(1))).split()) if status_match else ""
    eta_match = re.search(
        r"Expected Date of Delivery\s*(?:&nbsp;|\s|&#160;)*</label>\s*([^<]+)",
        page,
        re.IGNORECASE,
    )
    eta = unescape(eta_match.group(1)).strip() if eta_match else ""
    if not scans and not current_status:
        if "records not found" in page_lower or "there is no information" in page_lower:
            raise HTTPException(status_code=404, detail="Blue Dart has no public tracking record for this waybill yet.")
        raise HTTPException(status_code=502, detail="Blue Dart returned a page without a recognisable shipment record.")

    return {
        "awb": awb,
        "courier": "Blue Dart",
        "source": "Blue Dart public TrackDart",
        "status": current_status or scans[0]["activity"],
        "destination": _bluedart_table_value(page, "To") or "Not supplied by provider",
        "origin": _bluedart_table_value(page, "From") or "Not supplied by provider",
        "pickup_date": _bluedart_table_value(page, "Pickup Date") or "Not supplied by provider",
        "eta": eta or "Not supplied by provider",
        "estimated_delivery": eta or "Not supplied by provider",
        "verified": bool(scans or current_status),
        "last_updated": datetime.now(timezone.utc).isoformat(),
        "scans": scans,
    }


class _ShiprocketPublicPageParser(HTMLParser):
    """Extract the public Shiprocket tracking timeline without reading buyer details."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.events: list[dict[str, str]] = []
        self._event: dict[str, Any] | None = None
        self._active: tuple[str, int | None] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag == "li":
            self._event = {"activities": [], "date": [], "time": []}
            self._active = None
        elif self._event is not None and tag == "activity":
            self._event["activities"].append([])
            self._active = ("activities", len(self._event["activities"]) - 1)
        elif self._event is not None and tag == "span":
            classes = dict(attrs).get("class") or ""
            if "date" in classes.split():
                self._active = ("date", None)
            elif "time" in classes.split():
                self._active = ("time", None)

    def handle_data(self, data: str) -> None:
        if self._event is None or self._active is None:
            return
        key, index = self._active
        if key == "activities" and index is not None:
            self._event[key][index].append(data)
        else:
            self._event[key].append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in ("activity", "span"):
            self._active = None
        elif tag == "li" and self._event is not None:
            activities = [" ".join(parts).strip() for parts in self._event["activities"]]
            if len(activities) >= 2 and activities[0] and activities[1]:
                self.events.append({
                    "activity": activities[0],
                    "location": activities[1],
                    "date_label": " ".join(self._event["date"]).strip(),
                    "time_label": " ".join(self._event["time"]).strip(),
                })
            self._event = None
            self._active = None


def fetch_shiprocket_public_tracking(awb: str, courier: str = "Auto-detect") -> dict[str, Any]:
    """Read scan events from the shipment's public Shiprocket tracking page."""
    url = f"https://shiprocket.co/tracking/{awb}"
    try:
        response = httpx.get(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (compatible; ParcelFlowPersonalTracker/1.0)",
                "Accept": "text/html,application/xhtml+xml",
            },
            timeout=min(SHIPROCKET_TIMEOUT, 25.0),
            follow_redirects=True,
        )
        if response.status_code in (403, 429):
            raise HTTPException(status_code=503, detail="Shiprocket public tracking is temporarily unavailable.")
        response.raise_for_status()
        page = response.text
    except HTTPException:
        raise
    except httpx.HTTPStatusError:
        raise HTTPException(status_code=502, detail="Shiprocket public tracking page rejected the request.")
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Shiprocket public tracking page could not be reached.")

    page_lower = page.lower()
    if any(marker in page_lower for marker in ("access denied", "verify you are human")):
        raise HTTPException(status_code=503, detail="Shiprocket requires browser verification; automated tracking was not bypassed.")

    parser = _ShiprocketPublicPageParser()
    parser.feed(page)
    now_year = datetime.now().year
    scans_with_dates: list[tuple[datetime, dict[str, str]]] = []
    for event in parser.events:
        date_label = event.get("date_label", "")
        time_label = event.get("time_label", "")
        parsed_at: datetime | None = None
        if date_label and time_label:
            date_with_year = date_label if re.search(r"\b\d{4}\b", date_label) else f"{date_label} {now_year}"
            try:
                parsed_at = datetime.strptime(f"{date_with_year} {time_label}", "%d %b %Y %I:%M %p")
            except ValueError:
                parsed_at = None
        scan_date = parsed_at.strftime("%Y-%m-%d %H:%M") if parsed_at else " ".join((date_label, time_label)).strip()
        scans_with_dates.append((parsed_at or datetime.min, {
            "activity": event["activity"],
            "location": event["location"],
            "date": scan_date or "Date not supplied",
            "time": time_label,
        }))

    if not scans_with_dates:
        raise HTTPException(status_code=404, detail="Shiprocket public page contains no recognisable scan events.")

    scans_with_dates.sort(key=lambda item: item[0], reverse=True)
    scans = [item[1] for item in scans_with_dates]
    return {
        "awb": awb,
        "courier": courier if courier != "Auto-detect" else "Shiprocket",
        "source": "Shiprocket public tracking page",
        "status": scans[0]["activity"],
        "origin": "Not supplied by provider",
        "destination": "Not supplied by provider",
        "eta": "Not supplied by provider",
        "estimated_delivery": "Not supplied by provider",
        "verified": True,
        "last_updated": datetime.now(timezone.utc).isoformat(),
        "scans": scans,
    }


def normalize_tracking(awb: str, payload: dict[str, Any]) -> dict[str, Any]:
    data = payload.get("tracking_data") or payload
    if not isinstance(data, dict):
        data = {}
    raw_scans = data.get("shipment_track_activities") or data.get("track_activities") or []
    if not isinstance(raw_scans, list):
        raw_scans = []
    scans = [
        {key: event[key] for key in ("date", "activity", "location", "status", "sr-status", "sr_status") if event.get(key) is not None}
        for event in raw_scans if isinstance(event, dict)
    ]
    track = data.get("shipment_track") or []
    latest = track[0] if isinstance(track, list) and track and isinstance(track[0], dict) else {}
    provider_error = str(data.get("error") or "").strip()
    track_status_value = str(data.get("track_status", "")).strip().lower()
    track_status_ok = track_status_value not in ("", "0", "false", "none", "no")
    meaningful_track = any(latest.get(key) for key in ("current_status", "shipment_status", "courier_name", "origin", "destination"))
    verified = track_status_ok or bool(scans) or meaningful_track
    estimated_delivery = data.get("etd") or latest.get("edd") or "Not supplied by provider"
    if provider_error:
        normalized_status = "Tracking permission denied" if "permission" in provider_error.lower() else "Tracking unavailable"
    else:
        normalized_status = data.get("shipment_status") or data.get("current_status") or latest.get("current_status") or ("Tracking update received" if verified else "No verified scan yet")
    return {
        "awb": awb,
        "courier": data.get("courier_name") or latest.get("courier_name") or "Shiprocket",
        "status": normalized_status,
        "destination": latest.get("destination") or data.get("destination") or "Not supplied by provider",
        "origin": latest.get("origin") or data.get("origin") or "Not supplied by provider",
        "eta": estimated_delivery,
        "estimated_delivery": estimated_delivery,
        "verified": verified,
        "last_updated": datetime.now(timezone.utc).isoformat(),
        "scans": scans,
    }


def fetch_universal_tracking(awb: str, courier: str = "Auto-detect") -> dict[str, Any]:
    if not SCRAPER_HOSTPORT or not SCRAPER_TOKEN:
        raise HTTPException(status_code=503, detail="Universal tracking engine is not configured on the backend.")
    tracking_request: dict[str, Any] = {
        "number": awb,
        "budgetMs": min(110_000, int((SCRAPER_TIMEOUT - 5) * 1000)),
    }
    carrier_ids = {
        "Shiprocket": "shiprocket",
        "Blue Dart": "blue-dart",
        "Delhivery": "delhivery",
        "DTDC": "dtdc",
    }
    if courier in carrier_ids:
        tracking_request["carrier"] = carrier_ids[courier]
    scraper_address = SCRAPER_HOSTPORT.strip().rstrip("/")
    if scraper_address.startswith(("http://", "https://")):
        scraper_base_url = scraper_address
    else:
        scraper_scheme = "https://" if scraper_address.lower().endswith(".onrender.com") else "http://"
        scraper_base_url = scraper_scheme + scraper_address
    try:
        response = httpx.post(
            f"{scraper_base_url}/v1/track",
            headers={"Authorization": f"Bearer {SCRAPER_TOKEN}", "Accept": "application/json"},
            json=tracking_request,
            timeout=SCRAPER_TIMEOUT,
            follow_redirects=True,
        )
        response.raise_for_status()
        payload = response.json()
        result = payload.get("result") if isinstance(payload, dict) else None
        if not isinstance(result, dict):
            raise ValueError("Unexpected universal tracking response.")
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if code == 404:
            raise HTTPException(status_code=404, detail="No carrier returned tracking history for this number.")
        if code == 429:
            raise HTTPException(status_code=429, detail="Tracking service is busy or rate-limited. Try again later.")
        if code == 400:
            raise HTTPException(status_code=400, detail="The carrier requires additional tracking information or a valid number.")
        raise HTTPException(status_code=502, detail="Universal tracking service could not retrieve this shipment.")
    except (httpx.HTTPError, ValueError, json.JSONDecodeError):
        raise HTTPException(status_code=502, detail="Universal tracking service returned an invalid or unavailable response.")

    scans = []
    for event in result.get("events") or []:
        if not isinstance(event, dict):
            continue
        scan = {
            "date": event.get("time") or event.get("instant") or event.get("local_time"),
            "activity": event.get("description") or event.get("original_description") or event.get("stage"),
            "location": event.get("location"),
            "status": event.get("stage"),
            "stage_source": event.get("stage_source"),
        }
        scans.append({key: value for key, value in scan.items() if value not in (None, "")})

    current_status = result.get("status") or result.get("current_stage") or "No verified scan yet"
    return {
        "awb": awb,
        "courier": payload.get("carrier") or "Unknown courier",
        "source": payload.get("source") or "Universal Parcel Scraper",
        "status": current_status,
        "destination": "Not supplied by carrier",
        "origin": "Not supplied by carrier",
        "eta": result.get("expected_delivery") or "Not supplied by carrier",
        "estimated_delivery": result.get("expected_delivery") or "Not supplied by carrier",
        "verified": bool(scans or result.get("status") or result.get("current_stage")),
        "last_updated": result.get("last_update") or datetime.now(timezone.utc).isoformat(),
        "scans": scans,
    }


@app.get("/api/v1/health")
def health():
    shiprocket_configured = bool(SHIPROCKET_EMAIL and SHIPROCKET_PASSWORD)
    blue_dart_configured = bool(
        BLUE_DART_CLIENT_ID and BLUE_DART_CLIENT_SECRET and BLUE_DART_LOGIN_ID and BLUE_DART_LICENCE_KEY
    )
    return {
        "status": "ok",
        "provider_configured": shiprocket_configured or blue_dart_configured or bool(SCRAPER_HOSTPORT and SCRAPER_TOKEN),
        "shiprocket_configured": shiprocket_configured,
        "blue_dart_configured": blue_dart_configured,
        "universal_scraper_configured": bool(SCRAPER_HOSTPORT and SCRAPER_TOKEN),
        "access_configured": bool(ACCESS_TOKEN and len(ACCESS_TOKEN) >= 32),
        "environment": APP_ENV,
    }


@app.get("/api/v1/shipments", dependencies=[Depends(require_access)])
def list_shipments():
    with db() as conn:
        rows = conn.execute("SELECT * FROM shipments ORDER BY created_at DESC").fetchall()
    return {"items": [shipment_record(row) for row in rows], "limit": 30}


def shipment_record(row: Any) -> dict[str, Any]:
    normalized = json.loads(row["tracking_json"]) if row["tracking_json"] else None
    return {
        "id": row["id"], "awb": row["awb"], "courier": row["courier"],
        "created_at": row["created_at"], "last_checked_at": row["last_checked_at"],
        "tracking": normalized,
    }


@app.post("/api/v1/shipments", dependencies=[Depends(require_access)], status_code=status.HTTP_201_CREATED)
def add_shipment(item: ShipmentCreate):
    awb = item.awb.strip()
    courier = item.courier.strip()
    if courier not in ("Auto-detect", "Shiprocket", "Blue Dart", "Delhivery", "DTDC", "Other"):
        raise HTTPException(status_code=400, detail="Unsupported courier selection.")
    with db() as conn:
        count = conn.execute("SELECT COUNT(*) AS count FROM shipments").fetchone()["count"]
        if count >= 30:
            raise HTTPException(status_code=409, detail="The 30-shipment account limit has been reached.")
        if conn.execute("SELECT 1 FROM shipments WHERE lower(awb)=lower(%s)", (awb,)).fetchone():
            raise HTTPException(status_code=409, detail="This AWB is already saved.")
        shipment_id = str(uuid4())
        conn.execute(
            "INSERT INTO shipments(id, awb, courier, created_at) VALUES(%s,%s,%s,%s)",
            (shipment_id, awb, courier, datetime.now(timezone.utc).isoformat()),
        )
    return {"id": shipment_id, "awb": awb, "courier": courier, "status": "saved", "tracking": None}


@app.delete("/api/v1/shipments/{shipment_id}", dependencies=[Depends(require_access)])
def delete_shipment(shipment_id: str):
    with db() as conn:
        cursor = conn.execute("DELETE FROM shipments WHERE id=%s", (shipment_id,))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Shipment not found.")
    return {"deleted": True}


@app.post("/api/v1/shipments/{shipment_id}/refresh", dependencies=[Depends(require_access)])
def refresh_shipment(shipment_id: str):
    with db() as conn:
        row = conn.execute("SELECT * FROM shipments WHERE id=%s", (shipment_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Shipment not found.")
    normalized = None
    if row["courier"] == "Blue Dart":
        try:
            normalized = fetch_bluedart_tracking(row["awb"])
        except HTTPException:
            normalized = None
        # Medkart may have booked Blue Dart through Shiprocket. Try the authenticated
        # Shiprocket lookup before falling back to the public tracking timeline.
        if not normalized or not normalized.get("verified"):
            try:
                shiprocket_payload = fetch_tracking(row["awb"])
                shiprocket_result = normalize_tracking(row["awb"], shiprocket_payload)
                if shiprocket_result.get("verified"):
                    normalized = shiprocket_result
            except HTTPException:
                pass
    elif row["courier"] == "Shiprocket":
        try:
            payload = fetch_tracking(row["awb"])
            normalized = normalize_tracking(row["awb"], payload)
        except HTTPException:
            normalized = None

    # Public Shiprocket tracking is a read-only fallback when API permissions
    # are unavailable. It exposes scan events but not buyer account details.
    if not normalized or not normalized.get("verified"):
        try:
            normalized = fetch_shiprocket_public_tracking(row["awb"], row["courier"])
        except HTTPException:
            normalized = None
    if (not normalized or not normalized.get("verified")) and row["courier"] == "Blue Dart":
        try:
            normalized = fetch_bluedart_public_tracking(row["awb"])
        except HTTPException:
            normalized = None
    if not normalized or not normalized.get("verified"):
        normalized = fetch_universal_tracking(row["awb"], row["courier"])

    # Preserve metadata from a prior verified result if the public timeline does
    # not publish origin, destination, or estimated delivery.
    if row["tracking_json"]:
        previous = json.loads(row["tracking_json"])
        for field in ("origin", "destination", "eta", "estimated_delivery"):
            if normalized.get(field) == "Not supplied by provider" and previous.get(field):
                normalized[field] = previous[field]
    with db() as conn:
        conn.execute(
            "UPDATE shipments SET tracking_json=%s, last_checked_at=%s WHERE id=%s",
            (json.dumps(normalized), datetime.now(timezone.utc).isoformat(), shipment_id),
        )
    return {"id": shipment_id, **normalized}


@app.get("/api/v1/shipments/{shipment_id}/events", dependencies=[Depends(require_access)])
def shipment_events(shipment_id: str):
    with db() as conn:
        row = conn.execute("SELECT awb, tracking_json FROM shipments WHERE id=%s", (shipment_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Shipment not found.")
    if not row["tracking_json"]:
        return {"items": [], "message": "Refresh tracking to request provider events."}
    normalized = json.loads(row["tracking_json"])
    return {"items": normalized.get("scans", [])}
