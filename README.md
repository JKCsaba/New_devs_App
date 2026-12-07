# Property revenue dashboard

## Run

```bash
docker compose up --build -d
```

Open http://localhost:3000 and use the two accounts in [ASSIGNMENT.md](ASSIGNMENT.md).
The dashboard starts on March 2024 to match the supplied data.

## What was fixed

- **Client privacy:** revenue cache keys now include the authenticated tenant, property and month. Authentication uses verified tenant claims instead of defaulting unknown users to another client.
- **Monthly totals:** reports now query real reservations for the selected month, using each property's timezone, including daylight saving changes.
- **Money:** amounts stay decimal, are summed before rounding, and are returned as strings. Reports preserve their currency and reject mixed currencies.
- **Database and cache failures:** the existing async database connection was repaired. Database failures return an error instead of hardcoded revenue; Redis failures fall back to PostgreSQL.
- **Dashboard and login:** the property list belongs to the current client. Old responses cannot restore a previous account's data. Local login, session recovery, logout and account changes across tabs were corrected.
- **Misleading display:** the hardcoded 12% revenue increase was removed.

Revenue belongs to the reservation's check-in month in the property's timezone; it is not split across nights. Totals are rounded once to two decimal places, half up. Empty reports use USD, the schema default. These are the reporting rules used for this assignment.

## Check the dashboard

Select March 2024:

| Account | Property | Revenue | Bookings |
| --- | --- | ---: | ---: |
| Sunset | Beach House Alpha | USD 2,250.00 | 4 |
| Sunset | City Apartment Downtown | USD 4,975.50 | 4 |
| Sunset | Country Villa Estate | USD 6,100.50 | 2 |
| Ocean | Mountain Lodge Beta | USD 0.00 | 0 |
| Ocean | Lakeside Cottage | USD 1,776.50 | 4 |
| Ocean | Urban Loft Modern | USD 3,256.00 | 3 |

Beach House Alpha and Mountain Lodge Beta share `prop-001`, but belong to different clients. Switching accounts and refreshing must keep their totals separate.

One Sunset booking starts at February 29, 23:30 UTC, which is March 1 in Paris. It must count toward March. Selecting April shows zero for the supplied data.

## Tests

With the stack running:

```bash
docker compose exec -T backend python -m unittest discover -s tests -v
```

Frontend checks:

```bash
cd frontend
npm ci
npm test
npm run build
```

Browser checks, after installing Playwright and Chromium:

```bash
python -m pip install playwright
python -m playwright install --with-deps chromium
python tests/dashboard_browser.py -v
```

Verified: 28 backend tests, 16 frontend tests, 8 browser tests and the production build. Coverage includes tenant isolation, timezone boundaries, rounding, authentication and delayed responses. Isolated connection-failure checks also verified Redis fallback and database 503 responses.

## API and scope

`GET /api/v1/dashboard/summary?property_id=prop-001&month=3&year=2024` selects a month. Omit both period fields for all-time totals. `total_revenue` is now a decimal string, such as `"2250.00"`; the dashboard was updated accordingly. Redis keeps reports for five minutes.

This keeps the existing architecture and demo accounts. Real Supabase deployments and unrelated legacy endpoints were not comprehensively tested. Existing legacy lint errors remain; the two dashboard components pass lint.
