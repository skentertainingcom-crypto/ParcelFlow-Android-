# ParcelFlow private tracking backend

Single-owner FastAPI service. It keeps Shiprocket credentials on the server, stores up to 30 AWBs in SQLite, and proxies authenticated tracking requests to Shiprocket.

## Configure
1. Copy `.env.example` to `.env`.
2. Set `APP_ACCESS_TOKEN` to a random secret of at least 32 characters.
3. Set `SHIPROCKET_EMAIL` and `SHIPROCKET_PASSWORD` to a dedicated Shiprocket API user, not your normal account password.
4. Keep `.env` out of Git. Never put Shiprocket credentials in the mobile app.
5. Use HTTPS before exposing this service outside a trusted development network.

## Run locally
```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Health: `GET /api/v1/health` (no credentials disclosed). All shipment routes require `Authorization: Bearer <APP_ACCESS_TOKEN>`.

## Endpoints
- `GET /api/v1/shipments`
- `POST /api/v1/shipments` with JSON `{"awb":"...","courier":"Auto-detect"}`
- `DELETE /api/v1/shipments/{id}`
- `POST /api/v1/shipments/{id}/refresh`
- `GET /api/v1/shipments/{id}/events`

The first version intentionally supports Shiprocket only. Other courier adapters must be based on separately authorised provider access. No order creation, cancellation, NDR action, or other account-changing Shiprocket operation is implemented.
