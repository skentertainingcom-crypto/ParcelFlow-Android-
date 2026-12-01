# Medkart Track Centre — API integration plan

## Security rules
- Mobile app never receives Shiprocket API secrets or courier credentials.
- Provider credentials belong only in backend environment secrets / managed secret storage.
- Never commit real credentials, customer data, AWBs, webhook secrets, or production logs.
- Follow provider rate limits and cache results; do not poll aggressively.
- Verify webhook authenticity before accepting scan events.
- Show a parcel location only when the provider supplies that verified scan location.

## Proposed mobile-to-backend contract
- GET /api/v1/health — service health.
- GET /api/v1/shipments — list shipments owned by authenticated user.
- POST /api/v1/shipments — add AWB and optional courier override.
- DELETE /api/v1/shipments/{shipment_id} — remove a shipment.
- GET /api/v1/shipments/{shipment_id}/events — verified scan timeline.
- POST /api/v1/webhooks/shiprocket — verify provider authenticity before processing.

All shipment routes require authentication and ownership checks. Enforce the 30-shipment limit server-side.

## Provider adapter boundary
Normalize provider events to provider, provider reference, AWB, canonical and original status, timezone-aware scan timestamp, provider-supplied location, source event ID for idempotency. Mask AWBs in routine logs.

Shiprocket is first priority after authorised API access. Direct Blue Dart integration must not be assumed available; verify the account/provider contract and use an authorised tracking channel.

## Owner approvals required before live integration
1. Authorised Shiprocket API access and permission to use tracking endpoints.
2. Confirmation of the Shiprocket account / organisation to connect.
3. Approval of secure backend hosting and database location before storing real shipment/customer data.
4. Test AWB(s) the owner is authorised to track.
5. Android notification permission when push notifications are implemented.

## Current state
Design contract only. No live provider requests, webhook registration, production database, or customer data storage is enabled.
