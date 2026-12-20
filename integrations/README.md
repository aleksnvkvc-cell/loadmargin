# LoadMargin Pro — load board + TMS pilot

## What works in this branch
- The Fleet Console Load Board & TMS view accepts **authorized** CSV or JSON exports from a load board or TMS. It validates required fields and rejects an entire invalid import; duplicate references update instead of duplicating rows within the source channel.
- The search and equipment/status/source filters operate on snapshots. It ranks complete rows against the selected truck/driver in the existing cost engine using net, margin or profit per truck-day. Missing deadhead is unscored until entered manually. Missing fees and detention are visibly estimated at zero; use actual figures before accepting a load. No driver pay is included if no driver is configured.
- A review action pre-fills Score & Book. The console's "Book" action only changes local records. It does not accept a tender, contact a broker or book on a third-party platform.
- Download a filtered review CSV or an individual dispatch-draft JSON, which a TMS must map/import deliberately. This is not a provider-specific TMS schema.
- Local board/TMS snapshots are saved in the existing browser database and included in backups. No live data, payment or external write is simulated.

## Import contract

Use the console's CSV template or a JSON array / {"loads": [...]}. One record is:
- load_id (or externalRef/id), origin, destination, rate (USD), loaded_mi: required
- equipment, broker (or customer), status, pickup_date (YYYY-MM-DD), currency (USD), deadhead_mi, fees, detention_hrs: optional
- status: available, quoted, planned, dispatched, completed, cancelled or unknown. Do not imply that an unavailable or stale record can be booked. Missing status is unknown.
- Import limit 2 MB / 2,000 rows. Keep external references unique in a source channel; data from different accounts/providers with overlapping file references should be prefixed by the exporter.
- The contract expects already normalized, permitted data. Direct provider schemas are NOT assumed.

## Secure single-operator gateway (optional)

GitHub Pages is static and cannot hold API secrets or run an authenticated backend.
The gateway in integrations/gateway.mjs supplies GET /api/board/loads and
GET /api/tms/loads through an authenticated same-origin reverse proxy. It is deliberately
not enabled in production. Upstream URLs MUST point to a contracted/authorized
normalized HTTPS JSON feed and be configured by the server operator; browsers
cannot choose URLs. No scraping, automated booking, writes, or billing calls.

Run on a Node 22+ server, bind to loopback, with these server-side settings:
- LM_GATEWAY_TOKEN: strong random server-to-server bearer secret of at least 32 characters
- LM_FEED_URL and LM_FEED_TOKEN: optional authorized board feed URL and bearer credential
- LM_TMS_URL and LM_TMS_TOKEN: optional authorized TMS export feed URL and bearer credential
- LM_GATEWAY_PORT: optional, defaults to 8787

Run: node integrations/gateway.mjs

A reverse proxy MUST authenticate the user before routing these two same-origin
endpoints and injecting the server-only Authorization header. Never embed the
gateway or vendor tokens in HTML, JavaScript, URLs, logs, or a Git commit. Keep
the gateway on loopback and behind TLS in deployment. It fails closed without
credentials, an approved upstream URL, or a valid normalized response. API
snapshots replace the previous snapshot from that channel after successful
validation. A failed sync leaves prior snapshots intact. The displayed "stale"
threshold is 30 minutes since retrieval, not a promise that offers remain open.
Manual file data stays separate. Never enable shared credentials for multiple customers.

This is a single-operator integration pilot. A production multi-tenant SaaS still
requires user/tenant authentication, isolated encrypted credential storage,
provider-specific OAuth/contract and data licensing, server-side persistent tenant
data and authorizations, limits/caching, security review, logs without credentials,
reliable hosting, provider-specific TMS mappings and sandbox tests. The browser
preview is deliberately accessible and is NOT a payment entitlement gate.

## Subscription path
- The services page now advertises a clearly labeled software early-access
  inquiry, separate from existing one-time and manual review services.
- No charge, subscription, automatic renewal or checkout is activated.
- Before enabling payment: confirm a payment processor and entity/payment
  eligibility in Serbia, recurring price, currency, tax/invoicing, customer
  consent, cancellation/refund terms, server-side webhook verification and
  entitlement checks. Do not expose licensed provider data before the applicable
  rights and active user permissions are confirmed.
- Suggested plan structure to discuss: owner-operator single-truck plan; small-fleet
  multi-truck plan; third-party data licensing clearly separate. Prices are unconfirmed.

## Provider onboarding
- DAT official API integration: https://www.dat.com/api-integration
- Truckstop official integration overview: https://truckstop.com/product/integrations/
- Truckstop developer agreement requirements: https://developer.truckstop.com/reference/general-overview
- Ask each vendor about carrier vs broker search entitlement, commercial resale,
  per-user licensing, data retention/cache limits, TMS write permission and partner
  approval. Do not treat an ordinary website subscription as API authorization.
- Choose the actual TMS and work from its official schema in a sandbox before implementing writes.

## Test
Run node --test tests/load-board.test.mjs. The gateway tests use an injected mock
fetch and local loopback only. No vendor service is contacted or purchased.
