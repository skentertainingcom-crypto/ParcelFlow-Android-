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

The live adapter is Shiprocket only. Blue Dart, Delhivery, DTDC and other courier choices are not connected and are rejected by the backend rather than being falsely shown as tracked. Tracking cards are marked LIVE only when Shiprocket returns a provider tracking signal or scan data. A local-only AWB is never labelled live.

## Backend setup

See [backend/README.md](backend/README.md). Copy `backend/.env.example` to `backend/.env`, configure a random `APP_ACCESS_TOKEN` (at least 32 characters) and a dedicated authorised Shiprocket API user. Keep the real `.env` private and uncommitted. Deploy the backend behind HTTPS with persistent storage before connecting the Android app. The backend currently uses SQLite for a private single-owner deployment; production multi-user use would require a stronger identity model and managed database.

## Android build

The Expo SDK 58 app includes SecureStore. Run static checks from `app/`:
```powershell
npx expo lint
npx tsc --noEmit
npx expo export --platform android
```
A cloud APK preview profile is configured in `app/eas.json`. EAS account login and project linking are still required to create a signed APK.

## Remaining approvals and validation

1. Authorised Shiprocket API user credentials configured locally on the backend (never pasted into chat).
2. Approval of a private HTTPS backend host and persistent storage location before any real AWBs or customer data are stored remotely.
3. EAS account login / project linking before cloud APK build.
4. Test AWB(s) the owner is authorised to track.
5. Live-provider verification against the actual Shiprocket account before release.

No live provider request has been made yet. No credentials, AWBs, customer data, production notifications or signed APK are configured.
