"""Integration regressions against the running challenge stack.

Run: docker compose exec backend python -m unittest discover -s tests -v
Uses real PostgreSQL, Redis and HTTP login; fixtures are removed after the suite.
"""
import os
import time
import unittest
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import psycopg2
import requests
from jose import jwt


BASE_URL = os.getenv("TEST_API_URL", "http://localhost:8000") + "/api/v1"


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Compose starts processes before they are ready to accept requests.
        for attempt in range(30):
            try:
                ready = requests.get(BASE_URL.removesuffix("/api/v1") + "/openapi.json", timeout=1)
                ready.raise_for_status()
                cls.db = psycopg2.connect(os.environ["DATABASE_URL"], connect_timeout=2)
                break
            except (requests.RequestException, psycopg2.OperationalError):
                time.sleep(0.5)
        else:
            raise RuntimeError("The challenge API/database did not become ready")
        cls.prefix = "test-revenue-" + uuid4().hex[:8]
        cls.tokens = {}
        for tenant, email, password in [
            ("tenant-a", "sunset@propertyflow.com", "client_a_2024"),
            ("tenant-b", "ocean@propertyflow.com", "client_b_2024"),
        ]:
            response = requests.post(BASE_URL + "/auth/login", json={"email": email, "password": password}, timeout=15)
            response.raise_for_status()
            cls.tokens[tenant] = response.json()["access_token"]

        with cls.db.cursor() as cur:
            for suffix, tenant, zone in [
                ("paris", "tenant-a", "Europe/Paris"),
                ("paris", "tenant-b", "America/New_York"),
                ("ny", "tenant-b", "America/New_York"),
                ("round", "tenant-a", "UTC"),
                ("mixed", "tenant-a", "UTC"),
                ("eur", "tenant-a", "UTC"),
            ]:
                cur.execute("INSERT INTO properties (id, tenant_id, name, timezone) VALUES (%s, %s, %s, %s)",
                            (cls.prefix + suffix, tenant, "Revenue regression " + suffix, zone))

            cls.fixtures = [
                # Paris: March starts at Feb 29 23:00Z; April starts at March 31 22:00Z (DST).
                ("paris", "tenant-a", "2024-02-29T22:59:59Z", "900.000", "USD"),
                ("paris", "tenant-a", "2024-02-29T23:00:00Z", "1.000", "USD"),
                ("paris", "tenant-a", "2024-03-31T21:59:59Z", "2.000", "USD"),
                ("paris", "tenant-a", "2024-03-31T22:00:00Z", "800.000", "USD"),
                ("paris", "tenant-b", "2024-03-15T12:00:00Z", "77.000", "USD"),
                # New York: UTC March 1 can still be February locally.
                ("ny", "tenant-b", "2024-03-01T04:59:59Z", "700.000", "USD"),
                ("ny", "tenant-b", "2024-03-01T05:00:00Z", "3.000", "USD"),
                ("ny", "tenant-b", "2024-04-01T03:59:59Z", "4.000", "USD"),
                ("ny", "tenant-b", "2024-04-01T04:00:00Z", "600.000", "USD"),
                # Round once after summing, including half-cent and negative cases.
                ("round", "tenant-a", "2024-03-01T12:00:00Z", "333.333", "USD"),
                ("round", "tenant-a", "2024-03-02T12:00:00Z", "333.333", "USD"),
                ("round", "tenant-a", "2024-03-03T12:00:00Z", "333.334", "USD"),
                ("round", "tenant-a", "2024-04-01T12:00:00Z", "1.005", "USD"),
                ("round", "tenant-a", "2024-05-01T12:00:00Z", "-1.005", "USD"),
                ("round", "tenant-a", "2024-12-31T23:59:59Z", "5.000", "USD"),
                ("round", "tenant-a", "2025-01-01T00:00:00Z", "6.000", "USD"),
                ("mixed", "tenant-a", "2024-03-01T12:00:00Z", "10.000", "USD"),
                ("mixed", "tenant-a", "2024-03-02T12:00:00Z", "20.000", "EUR"),
                ("eur", "tenant-a", "2024-03-01T12:00:00Z", "12.345", "EUR"),
            ]
            for i, (suffix, tenant, checkin, amount, currency) in enumerate(cls.fixtures):
                start = datetime.fromisoformat(checkin.replace("Z", "+00:00"))
                cur.execute("""INSERT INTO reservations
                    (id, property_id, tenant_id, check_in_date, check_out_date, total_amount, currency)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                    (cls.prefix + str(i), cls.prefix + suffix, tenant, start, start + timedelta(days=2), amount, currency))
        cls.db.commit()

    @classmethod
    def tearDownClass(cls):
        with cls.db.cursor() as cur:
            cur.execute("DELETE FROM reservations WHERE id LIKE %s", (cls.prefix + "%",))
            cur.execute("DELETE FROM properties WHERE id LIKE %s", (cls.prefix + "%",))
        cls.db.commit()
        cls.db.close()

    def get_summary(self, tenant="tenant-a", property_id="prop-001", **params):
        return requests.get(BASE_URL + "/dashboard/summary", params={"property_id": property_id, **params},
                            headers={"Authorization": "Bearer " + self.tokens[tenant]}, timeout=15)

    def assert_total(self, tenant, suffix, total, count, month=3, year=2024):
        response = self.get_summary(tenant, self.prefix + suffix, month=month, year=year)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["total_revenue"], total)
        self.assertEqual(data["reservations_count"], count)
        return data

    def test_seed_march_includes_paris_checkin_in_february_utc(self):
        response = self.get_summary(month=3, year=2024)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["total_revenue"], "2250.00")
        self.assertEqual(response.json()["reservations_count"], 4)

    def test_shared_property_id_never_reuses_other_tenant_cache(self):
        for tenant, expected in [("tenant-a", "2250.00"), ("tenant-b", "0.00"),
                                 ("tenant-a", "2250.00"), ("tenant-b", "0.00")]:
            response = self.get_summary(tenant, month=3, year=2024)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["total_revenue"], expected)

    def test_nonzero_shared_id_isolated_in_both_cache_orders(self):
        self.assert_total("tenant-b", "paris", "77.00", 1)
        self.assert_total("tenant-a", "paris", "3.00", 2)
        self.assert_total("tenant-b", "paris", "77.00", 1)

    def test_paris_half_open_boundaries_and_dst(self):
        self.assert_total("tenant-a", "paris", "3.00", 2)
        self.assert_total("tenant-a", "paris", "900.00", 1, month=2)
        self.assert_total("tenant-a", "paris", "800.00", 1, month=4)

    def test_new_york_half_open_boundaries_and_dst(self):
        self.assert_total("tenant-b", "ny", "7.00", 2)
        self.assert_total("tenant-b", "ny", "700.00", 1, month=2)
        self.assert_total("tenant-b", "ny", "600.00", 1, month=4)

    def test_precision_sum_before_rounding(self):
        self.assert_total("tenant-a", "round", "1000.00", 3)

    def test_half_cent_rounds_half_up(self):
        self.assert_total("tenant-a", "round", "1.01", 1, month=4)

    def test_negative_half_cent_rounds_half_up(self):
        self.assert_total("tenant-a", "round", "-1.01", 1, month=5)

    def test_december_rollover(self):
        self.assert_total("tenant-a", "round", "5.00", 1, month=12)
        self.assert_total("tenant-a", "round", "6.00", 1, month=1, year=2025)

    def test_empty_month_is_exact_zero(self):
        self.assert_total("tenant-a", "round", "0.00", 0, month=6)

    def test_currency_is_preserved(self):
        self.assertEqual(self.assert_total("tenant-a", "eur", "12.35", 1)["currency"], "EUR")

    def test_mixed_currencies_are_not_silently_added(self):
        self.assertEqual(self.get_summary("tenant-a", self.prefix + "mixed", month=3, year=2024).status_code, 409)

    def test_other_tenant_and_unknown_property_are_not_found(self):
        for tenant, property_id in [("tenant-b", "prop-002"), ("tenant-a", "prop-004"),
                                    ("tenant-a", "does-not-exist")]:
            with self.subTest(tenant=tenant, property=property_id):
                self.assertEqual(self.get_summary(tenant, property_id).status_code, 404)

    def test_invalid_period_rejected(self):
        for params in [{"month": 0, "year": 2024}, {"month": 13, "year": 2024},
                       {"month": 3}, {"year": 2024}, {"month": 3, "year": 0},
                       {"month": "bad", "year": 2024}, {"month": 1, "year": 1},
                       {"month": 12, "year": 9999}]:
            with self.subTest(params=params):
                self.assertEqual(self.get_summary(**params).status_code, 422)

    def test_all_time_remains_available(self):
        response = self.get_summary()
        self.assertEqual(response.json()["total_revenue"], "2250.00")

    def test_property_selector_only_lists_own_properties(self):
        for tenant, expected, excluded in [("tenant-a", "Beach House Alpha", "Mountain Lodge Beta"),
                                            ("tenant-b", "Mountain Lodge Beta", "Beach House Alpha")]:
            response = requests.get(BASE_URL + "/dashboard/properties",
                                    headers={"Authorization": "Bearer " + self.tokens[tenant]}, timeout=15)
            self.assertEqual(response.status_code, 200, response.text)
            names = [row["name"] for row in response.json()]
            self.assertIn(expected, names)
            self.assertNotIn(excluded, names)

    def test_missing_and_invalid_token_rejected(self):
        for headers in [{}, {"Authorization": "Bearer invalid"}]:
            response = requests.get(BASE_URL + "/dashboard/summary", params={"property_id": "prop-001"},
                                    headers=headers, timeout=15)
            self.assertEqual(response.status_code, 401)

    def test_invalid_password_and_legacy_admin_login_rejected(self):
        for email in ["sunset@propertyflow.com", "ocean@propertyflow.com", "candidate@propertyflow.com"]:
            response = requests.post(BASE_URL + "/auth/login", json={"email": email, "password": "wrong"}, timeout=15)
            self.assertEqual(response.status_code, 401, response.text)

    def signed_token(self, **overrides):
        payload = {"id": "regression-user", "email": "regression@example.com", "aud": "authenticated",
                   "app_metadata": {"tenant_id": "tenant-b"}, "exp": int(time.time()) + 60, **overrides}
        return jwt.encode(payload, os.environ["SECRET_KEY"], algorithm="HS256")

    def token_summary(self, token):
        return requests.get(BASE_URL + "/dashboard/summary", params={"property_id": "prop-001"},
                            headers={"Authorization": "Bearer " + token}, timeout=15)

    def test_tenant_claim_used_instead_of_default_tenant_a(self):
        response = self.token_summary(self.signed_token(user_metadata={"tenant_id": "tenant-a"}))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["total_revenue"], "0.00")

    def test_missing_trusted_tenant_fails_closed(self):
        self.assertEqual(self.token_summary(self.signed_token(app_metadata={}, user_metadata={"tenant_id": "tenant-a"})).status_code, 403)

    def test_city_access_uses_authenticated_tenant_for_unlisted_email(self):
        response = requests.get(BASE_URL + "/fast/city-access", headers={"Authorization": "Bearer " + self.signed_token()}, timeout=15)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotEqual(response.json().get("error"), "tenant_resolution_failed")

    def test_forged_legacy_admin_token_rejected(self):
        token = jwt.encode({"id": "attacker", "email": "candidate@propertyflow.com", "aud": "authenticated",
                            "exp": int(time.time()) + 60}, "wrong-secret", algorithm="HS256")
        self.assertEqual(self.token_summary(token).status_code, 401)

    def test_cached_auth_still_checks_token_expiration(self):
        token = self.signed_token(exp=int(time.time()) + 2)
        self.assertEqual(self.token_summary(token).status_code, 200)
        time.sleep(3)
        self.assertEqual(self.token_summary(token).status_code, 401)


if __name__ == "__main__":
    unittest.main()
