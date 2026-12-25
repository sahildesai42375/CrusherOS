# CrusherOS Mobile Viewer (read-only)

This is an isolated progressive web app (PWA) workspace for the CrusherOS phone/tablet viewer. It is intentionally separate from the existing Windows desktop interface.

## Current status

- Responsive PWA shell: included.
- Read-only navigation and record search UI: included.
- API contract: documented in `API_CONTRACT.md`.
- Live backend and desktop-to-cloud synchronisation: **not connected yet**. They must be integrated and tested against the latest local desktop source before deployment.
- No desktop files, database files, secrets, or customer data are changed by this folder.

## Local preview

Serve this folder with any static HTTP server. For example, from the repository root:

```bash
python -m http.server 8080 --directory mobile_viewer
```

Open `http://localhost:8080`.

The preview will show the interface shell. Live sign-in and records require the API described in `API_CONTRACT.md`.

## Safety requirements for the eventual backend

1. HTTPS only in production.
2. Authenticate every request; never expose public record endpoints.
3. Derive the company scope from the authenticated identity on the server. Never trust a client-supplied company ID.
4. Only GET endpoints may return business records. No mobile create, update, delete, payment, gate-exit, or OTP-verification actions.
5. Exclude deleted records and sensitive fields such as password hashes, API token hashes, OTP hashes, and unnecessary personal phone numbers.
6. Add rate limits, audit logging, session expiry, and company-isolation tests.
7. Desktop sync must be idempotent and resumable. A desktop that is offline cannot send new records until it reconnects; the viewer shows the latest successful cloud sync time.
