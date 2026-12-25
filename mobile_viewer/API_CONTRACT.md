# CrusherOS Mobile Viewer API Contract

Version: 1 (proposed; implement only after checking the latest local desktop source).

Base path: `/api/mobile/v1`

## Authentication

### POST `/auth/login`
Request:
```json
{"email":"user@example.com","password":"..."}
```
Success:
```json
{"access_token":"<short-lived-token>","token_type":"Bearer","expires_in":3600,"user":{"display_name":"...","company_name":"..."}}
```
The backend must authenticate an existing authorised CrusherOS user and bind the token to that user's company. Do not accept a company ID from the client.

### POST `/auth/logout`
Revoke the current viewer token. This is an authentication action, not a business-record mutation.

### GET `/auth/me`
Return the current user's display name, company name, role and token expiry.

## Read-only data endpoints

All endpoints require a valid bearer token and derive company scope from that token.

- `GET /dashboard?from=YYYY-MM-DD&to=YYYY-MM-DD`
- `GET /weighments?query=&from=&to=&page=1&page_size=25`
- `GET /weighments/{id}`
- `GET /deliveries?query=&from=&to=&page=1&page_size=25`
- `GET /deliveries/{id}`
- `GET /invoices?query=&from=&to=&page=1&page_size=25`
- `GET /invoices/{id}`
- `GET /payments?query=&from=&to=&page=1&page_size=25`
- `GET /expenses?query=&from=&to=&page=1&page_size=25`
- `GET /vehicles?query=&page=1&page_size=25`
- `GET /inventory?query=&page=1&page_size=25`
- `GET /reports?from=YYYY-MM-DD&to=YYYY-MM-DD`
- `GET /sync-status`

List responses should use a stable shape:
```json
{"items":[],"page":1,"page_size":25,"total":0}
```

Dashboard and sync status should include `last_synced_at`. The app must make it clear that this is the latest data received by the cloud, not necessarily live data from an offline desktop.

## Data minimisation

Never return password hashes, API-token hashes, OTP hashes, reset tokens, internal storage credentials, or deleted/soft-deleted records. Do not expose receiver phone numbers unless the product owner explicitly decides they are necessary. Do not return private object-storage URLs without short expiry and authorisation.

## Desktop-to-cloud synchronisation (separate implementation)

The desktop sync client should send authenticated, company-scoped, versioned batches to a dedicated ingestion endpoint. The server must validate each record, use stable source IDs, upsert idempotently, reject cross-company IDs, record a sync cursor, and return per-record outcomes. The sync credential must be separate from user login credentials and stored securely. Never upload the SQLite database file wholesale.

The final payload schema must be mapped from the latest local SQLAlchemy models and migrations. This contract intentionally does not guess fields from the older GitHub snapshot.

## Required tests before release

- unauthenticated access returns 401;
- expired/revoked token returns 401;
- user from company A cannot retrieve company B records by changing IDs or query parameters;
- deleted records are excluded;
- no mobile business mutation endpoints exist;
- sensitive fields are absent;
- sync retries do not duplicate records;
- a desktop that is offline leaves the previous cloud sync timestamp visible.
