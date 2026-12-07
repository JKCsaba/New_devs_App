# Property revenue dashboard debugging

## Run

```bash
docker compose up --build -d
```

Frontend: http://localhost:3000. API docs: http://localhost:8000/docs.
The dashboard opens on March 2024, the reporting period in the supplied seed data.
Use the two client accounts from [ASSIGNMENT.md](ASSIGNMENT.md).

## Findings and fixes

| Problem | Cause | Change |
| --- | --- | --- |
| Another client's revenue appears after refresh | Redis used only `property_id`, which is shared between tenants | Versioned cache keys include authenticated tenant, property, month and year; legacy entries are ignored |
| Missing or incorrect March revenue | The monthly service was a placeholder with naive dates; the API only returned all-time totals | Query real reservations in a half-open interval from local month start to next local month start, converted to UTC using the property's IANA timezone |
| Cent differences | Decimal totals became Python floats, then JavaScript rounded them again | Sum PostgreSQL `NUMERIC` values, round the aggregate once with `Decimal`/`ROUND_HALF_UP`, serialize a decimal string, and display that string |
| Database failures look like successful reports | The pool referenced missing settings, used a synchronous pool with an async engine, and exposed an async session factory incorrectly; the service caught all errors and returned hardcoded figures | Use `DATABASE_URL`, the async SQLAlchemy pool, one shared pool and proper session lifecycle; return 503 for unavailable data |
| Tenant authorization can fall back to another client | Unknown identities defaulted to tenant-a; fallback login did not verify passwords; fallback JWT parsing skipped signatures; cached authentication outlived token expiry | Use verified server-controlled tenant claims, reject missing tenants, verify passwords/signatures and check cached-token expiry |
| Wrong property names and stale dashboard data | Selector listed all clients' properties; old async responses could overwrite a later selection or refill a cleared cache | Fetch tenant-scoped properties, reset dashboard state per identity, ignore obsolete responses and invalidate requests across session changes |
| Login errors and rapid logout/login resets | Local auth responses did not match their callers; local mode dereferenced missing Supabase configuration; logout scheduled a later redirect | Preserve the existing response fields while adding the expected `data` shape, support local session keys, and navigate immediately on logout |
| Other tabs retain a previous account, or a successful token refresh aborts its request | In-memory sessions ignored shared-storage changes; request cancellation treated every token rotation as an account change | Synchronize existing auth subscribers through storage events; allow same-context token renewal while preserving logout/account/authorization-change cancellation |

The fake 12% revenue trend was also removed: it was not calculated from reservations.

Cross-tab testing also exposed a startup migration that preserved Supabase keys but discarded the local auth key. Migration now removes nonessential entries individually while leaving active authentication untouched.

## Reporting rules

- Revenue uses the reservation's **check-in month in the property's timezone**, matching the existing query's intended basis. It is not prorated across occupied nights.
- Sum stored sub-cent values first; round the final total to two decimal places, half up. For example, `333.333 + 333.333 + 333.334 = 1000.00`, while `1.005` reports as `1.01`. This is an explicit reporting policy for the supplied USD data and the EUR regression fixture.
- A nonempty report preserves its reservation currency. Mixed currencies return 409 rather than an invented combined total. No currency conversion is attempted. Empty reports use the schema's USD default.
- `GET /api/v1/dashboard/summary?property_id=prop-001&month=3&year=2024` selects a month. Omit both period fields for the existing all-time report. Supply both together; supported years are 2–9998 so timezone conversion stays representable.
- `total_revenue` is now a **string**, such as `"2250.00"`. The dashboard consumer was updated with this intentional precision-preserving API change.
- Dashboard queries always scope property and reservation access by the authenticated tenant. Missing and foreign properties both return 404.
- Redis remains a five-minute cache. If unavailable, reports query PostgreSQL; an uncached database failure returns 503. Existing cached reports can remain available until their TTL expires.

## Expected March 2024 results

| Client | Property | Revenue | Bookings |
| --- | --- | ---: | ---: |
| Sunset Properties | Beach House Alpha (`prop-001`) | USD 2250.00 | 4 |
| Sunset Properties | City Apartment Downtown (`prop-002`) | USD 4975.50 | 4 |
| Sunset Properties | Country Villa Estate (`prop-003`) | USD 6100.50 | 2 |
| Ocean Rentals | Mountain Lodge Beta (`prop-001`) | USD 0.00 | 0 |
| Ocean Rentals | Lakeside Cottage (`prop-004`) | USD 1776.50 | 4 |
| Ocean Rentals | Urban Loft Modern (`prop-005`) | USD 3256.00 | 3 |

The first Sunset reservation checks in at `2024-02-29 23:30 UTC`, which is March 1 in Paris. It belongs in March. Ocean's shared `prop-001` has no seeded reservations and must not inherit Sunset's cached result.

## Verification

Backend integration and cache regressions (running stack required):

```bash
docker compose exec -T backend python -m unittest discover -s tests -v
```

The integration tests log in through HTTP with both provided accounts and use real PostgreSQL and Redis. They create uniquely named fixtures and remove them after the suite. Coverage includes Paris/New York boundaries and DST, December rollover, round-after-sum and negative half cents, currency handling, tenant/property isolation, invalid inputs, password/signature rejection and token expiration. Separate unit tests exercise corrupt/unavailable cache handling and propagation of database errors. Expected: **28 tests pass**.

Frontend request/session regression tests:

```bash
cd frontend
npm ci
npm test
npm run build
```

These **16 tests** bundle the real TypeScript clients, session validator and session/storage managers with Vite, using controlled auth, network and storage dependencies. They cover A → B → A response/cache races, normal caching/deduplication, login response shape, stale validation, emergency clearing, same-account refresh with and without provider notifications, account/logout changes during refresh, and shared-storage changes/clearing/corruption without event write-back. Delayed logout checks ensure an observed logout or an older provider response cannot erase a newer login. Startup migration checks ensure the local auth entry is preserved without clearing or rewriting it.

Browser checks against the running stack, with Playwright/Chromium installed:

```bash
cd frontend
python -m pip install playwright
python -m playwright install --with-deps chromium
python tests/dashboard_browser.py -v
```

Expected: **8 tests pass**, covering both accounts, property names/totals, reporting month, refresh, logout/login and late property responses. Two-tab checks also cover logout/login with an old response still pending, storage clearing, direct account replacement without reloading the first tab, and a delayed logout response arriving after the other tab's new login. `CHROMIUM_PATH` optionally selects an existing Chromium executable.

Also verified manually by stopping and restarting only the challenge's Redis and PostgreSQL services: Redis outage returns the correct total; an uncached PostgreSQL outage returns 503; reports recover after restart.

## Limits and follow-up

This remains the provided local debugging challenge. Its known client credentials and development secret are not a production authentication design. The real Supabase login path and unrelated legacy administration/city endpoints were not comprehensively integration-tested. Production work should replace demo authentication, enforce database roles/RLS policies and review those endpoints separately.

The two dashboard components pass lint. The touched legacy auth/API utilities already contain many lint errors; the full legacy lint surface is not clean. Production builds and the tests above pass. No broad lint cleanup, dependency upgrade, schema rewrite or redesign was included.
