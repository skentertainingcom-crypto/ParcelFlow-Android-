# Medkart Track Centre (ParcelFlow Android)

Private Android shipment-tracking app foundation.

## Product scope
- Track up to 30 AWB / tracking numbers in one dashboard.
- Automatic courier detection with manual courier override.
- Shiprocket-first integration, with Blue Dart as a priority courier; allow other courier adapters.
- Shipment status, scan history, verified location, ETA and notifications.
- Premium midnight-navy UI with cyan/violet accents and route-oriented visuals.

## Current implementation
The `app/` directory contains an Expo / React Native TypeScript Android application. The first UI foundation includes:
- Dark mobile dashboard and 30-shipment counter.
- AWB entry, device-local persistence, duplicate and capacity checks, and shipment removal.
- Courier selector (Auto-detect, Shiprocket, Blue Dart, Delhivery, DTDC, Other).
- Searchable shipment cards.
- Explicit demo labels; sample cards are not real shipments and added AWBs are not live-tracked yet.

## Run locally
```powershell
cd app
npm install
npx expo start
```

Open the development session with Expo Go on an Android device. A cloud APK preview profile is prepared in `app/eas.json`; it still requires an Expo account login and EAS project linking before `eas build --platform android --profile preview` can run.

## Genuine tracking integration

The `backend/` directory now contains a single-owner FastAPI service with SQLite persistence, a 30-AWB server-side limit, bearer-token protection, Shiprocket token caching, and the official AWB tracking endpoint. The Android app can connect to this service from Settings; its backend access token is stored with Expo SecureStore, not AsyncStorage. Shiprocket credentials remain on the backend.

Live tracking adapters are available for Shiprocket and Blue Dart. Blue Dart uses the official JWT token endpoint and shipment tracking API; the backend requires the developer Consumer Key/Secret plus the account Login ID and Licence Key. Delhivery, DTDC and other courier choices remain inactive until separately authorised adapters are implemented. Tracking cards are marked LIVE only when the provider returns a verified tracking signal or scan data. A local-only AWB is never labelled live.

## Backend setup

See [backend/README.md](backend/README.md). Configure a random `APP_ACCESS_TOKEN` (at least 32 characters) and the credentials for the carrier you are authorised to use. Blue Dart requires the Consumer Key/Secret and the separate account Login ID/Licence Key. Keep the real `.env` private and uncommitted. Deploy the backend behind HTTPS with persistent storage before storing real AWBs. The current free Render preview uses ephemeral SQLite storage and is not suitable for production shipment data.

## Android build

The Expo SDK 58 app includes SecureStore. Run static checks from `app/`:
```powershell
npx expo lint
npx tsc --noEmit
npx expo export --platform android
```
A cloud APK preview profile is configured in `app/eas.json`. EAS account login and project linking are still required to create a signed APK.

## Remaining approvals and validation

1. Blue Dart API approval, plus the account Login ID and Licence Key; the Consumer Key/Secret remain server-side only.
2. Persistent HTTPS backend storage before any real AWBs or customer data are stored remotely.
3. A test AWB authorised for the connected carrier and a successful live tracking response.
4. Final Android cloud build and installation verification.

No real shipment lookup has been verified. No credentials or customer data are committed to Git. The free Render preview must remain test-only until persistent storage is configured.
