# Web authentication and CSRF boundary

Costruct2 does not use an ambient session cookie for normal application, admin,
agent or MCP requests. The short-lived access token is sent explicitly in the
`Authorization` header, so another site cannot cause an authenticated request
with a form, image, or ordinary cross-origin fetch.

The rotating refresh token is the exception. It is stored in an `HttpOnly`
cookie scoped to `/api/v1/auth`, uses `SameSite=Lax`, and is required only by
`POST /api/v1/auth/refresh` and optionally consumed by
`POST /api/v1/auth/logout`. When either route receives that cookie, the API:

- rejects an `Origin` other than the configured `FRONTEND_ORIGIN`;
- rejects an origin-less request explicitly marked `Sec-Fetch-Site: cross-site`;
- retains support for non-browser clients that do not send browser origin or
  fetch-metadata headers; and
- returns the same request ID and security headers as other API responses.

CORS permits credentials only for the configured frontend origin. Production
configuration requires an HTTPS frontend origin and secure cookies. The web
client keeps the access token in per-tab session storage, rotates the refresh
token after use, and clears the cookie on logout.

This boundary should be retested whenever cookie scope, `SameSite`, frontend
origin, reverse-proxy routing, authentication endpoints, or cross-origin
deployment topology changes. Do not add cookie authentication to new mutation
routes without extending the explicit CSRF control and its tests.
