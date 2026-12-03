# ParcelFlow

Personal Android shipment tracker with a FastAPI backend and a multi-carrier tracking engine.

## App scope

- Save up to 30 AWB / tracking numbers.
- Auto-detect courier or select Shiprocket, Blue Dart, Delhivery, DTDC or Other.
- View normalized shipment status and carrier scan history.
- Keep carrier credentials on the backend; the Android app stores only its private backend access token in secure storage.
- Personal-use project only.

## Architecture

- `app/`: Expo / React Native Android application.
- `backend/`: FastAPI API, SQLite shipment list and direct Shiprocket / Blue Dart adapters.
- `backend/tracking-engine/`: Node.js 24+ service using Universal Parcel Scraper for broad carrier detection and tracking.
- `render.yaml`: Render Blueprint for the Python API and Node tracking service.

The tracking flow is:
1. Auto-detect the carrier from the tracking number.
2. Query the detected carrier's adapter.
3. For Shiprocket and Blue Dart, try the official integration first, then use the universal engine if no verified tracking data is returned.
4. Normalize events into one timeline for the Android app.

The scraper supports thousands of carrier services, but this is website-based tracking rather than guaranteed official API access. Carrier websites can block automated requests or change. No universal tracker can guarantee every AWB will return scans.

## Privacy and licensing

The project is configured for personal, non-commercial use. Universal Parcel Scraper's core uses PolyForm Noncommercial 1.0.0; its bundled carrier catalog and tracking-number patterns are AGPL-3.0-only. The upstream licence and NOTICE files are retained with the package. Reassess licensing before publishing or commercializing the app.

Only the default UPU fallback is enabled. Additional fallback aggregators are not enabled because they would also receive tracking numbers. The tracking engine does not store shipment history or poll automatically; ParcelFlow's backend stores its own tracking responses.

## Development

### Backend
See [backend/README.md](backend/README.md) for local setup, environment variables and API endpoints.

### Android
```powershell
cd app
npm ci
npx expo lint
npx tsc --noEmit
npx expo export --platform android
```

## Current limitations

- Live carrier results still need validation with real AWBs from the user's shipments.
- Shiprocket may reject AWB lookups unless its account has the required tracking permission.
- Blue Dart direct tracking requires its account Login ID and Licence Key as well as the developer credentials.
- Render's free SQLite path is ephemeral; server-side shipment records can be lost on restart.
- Automatic scheduled refresh and Jaipur-hub notifications are not implemented yet.
- The APK must be rebuilt after the final app and backend configuration changes.
