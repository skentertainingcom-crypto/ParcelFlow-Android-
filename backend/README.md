# ParcelFlow private tracking backend

Single-owner FastAPI service for up to 30 personal AWBs. Carrier credentials stay on the backend. The service supports direct Shiprocket and Blue Dart adapters, with Universal Parcel Scraper as the multi-carrier tracking fallback.

## Tracking architecture

- Auto-detect, Delhivery, DTDC and Other selections use Universal Parcel Scraper.
- Shiprocket and Blue Dart are queried directly first; if the direct response is unavailable or has no verified tracking data, ParcelFlow falls back to Universal Parcel Scraper.
- Tracking results are normalized into the same status and scan-history format for the Android app.
- The scraper detects the carrier and queries its carrier adapter. It covers thousands of carrier services, but results depend on the carrier website and may fail if the site blocks automated requests or changes.
- Only the scraper's default UPU fallback is enabled. Other third-party fallback providers are not enabled; enabling them would also send the tracking number to those providers.

Universal Parcel Scraper is used for personal, non-commercial tracking only. Its core is under PolyForm Noncommercial 1.0.0; its bundled carrier catalog and tracking-number patterns are AGPL-3.0-only. Keep the upstream LICENSE, LICENSES and NOTICE files with the package. Recheck the licence before publishing or using ParcelFlow commercially.

## Configure

1. Copy `.env.example` to `.env`.
2. Set `APP_ACCESS_TOKEN` to a random secret of at least 32 characters.
3. Set `SCRAPER_HOSTPORT` to the scraper service host and port, and set `SCRAPER_TOKEN` to the same secret used by that service.
4. Optionally configure Shiprocket or Blue Dart credentials for their direct adapters. Blue Dart requires the account Login ID and Licence Key in addition to the developer Consumer Key and Secret.
5. Keep `.env` out of Git. Never put carrier credentials in the mobile app.

## Run locally on Windows

Terminal 1 — scraper:
```powershell
cd backend\tracking-engine
npm ci
$env:PORT = "8081"
$env:SCRAPER_TOKEN = "use-the-same-random-secret-as-backend"
npm start
```

Terminal 2 — FastAPI backend:
```powershell
cd backend
# Set SCRAPER_HOSTPORT=127.0.0.1:8081 and the matching SCRAPER_TOKEN in .env
.\.venv312\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

The Node scraper requires Node.js 24 or newer. On Render, `render.yaml` defines the Python API and a separate Node scraper service in the same region, sharing an automatically generated private token.

## Endpoints

- `GET /api/v1/health`
- `GET /api/v1/shipments`
- `POST /api/v1/shipments` with JSON `{"awb":"...","courier":"Auto-detect"}`
- `DELETE /api/v1/shipments/{id}`
- `POST /api/v1/shipments/{id}/refresh`
- `GET /api/v1/shipments/{id}/events`

All shipment routes require `Authorization: Bearer <APP_ACCESS_TOKEN>`. Use HTTPS for remote access. The scraper service has its own bearer token and should only be called by the FastAPI backend.

## Storage and refresh limitations

The scraper answers one lookup at a time; ParcelFlow owns saved AWBs and refresh scheduling. The current free Render SQLite path is ephemeral, so saved server-side shipment records can be lost on service restart. Keep the Android app's local saved list and do not treat free ephemeral storage as a durable archive. Automatic scheduled refresh and Jaipur notifications are not implemented yet.
