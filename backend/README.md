# ParcelFlow private tracking backend

Single-owner FastAPI service. It keeps carrier credentials on the server, stores up to 30 AWBs in SQLite, and proxies authenticated tracking requests to Shiprocket or Blue Dart.

## Configure
1. Copy `.env.example` to `.env`.
2. Set `APP_ACCESS_TOKEN` to a random secret of at least 32 characters.
3. Set `SHIPROCKET_EMAIL` and `SHIPROCKET_PASSWORD` for Shiprocket, or set `BLUE_DART_CONSUMER_KEY`, `BLUE_DART_CONSUMER_SECRET`, `BLUE_DART_LOGIN_ID` and `BLUE_DART_LICENCE_KEY` for Blue Dart. Blue Dart issues the Login ID and Licence Key separately from the developer-app Consumer Key and Secret.
4. Keep `.env` out of Git. Never put carrier credentials in the mobile app.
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

Live tracking adapters are available for Shiprocket and Blue Dart. Blue Dart uses the official JWT authentication endpoint and shipment tracking endpoint; its token is cached for less than 24 hours. Blue Dart tracking also requires the account Login ID and Licence Key. Delhivery, DTDC and other courier adapters are not connected. No order creation, cancellation, NDR action, or other account-changing carrier operation is implemented.
