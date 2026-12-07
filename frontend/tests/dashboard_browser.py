"""Browser checks against docker compose up --build.

Install Playwright + Chromium, then run: python tests/dashboard_browser.py -v
Optional: TEST_FRONTEND_URL and CHROMIUM_PATH for local browser installations.
"""
import os
import re
import unittest

from playwright.sync_api import sync_playwright, expect


class DashboardBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        options = {"headless": True}
        if os.getenv("CHROMIUM_PATH"):
            options["executable_path"] = os.environ["CHROMIUM_PATH"]
        cls.browser = cls.playwright.chromium.launch(**options)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.context = self.browser.new_context(viewport={"width": 1360, "height": 1000})
        self.page = self.context.new_page()
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.goto(os.getenv("TEST_FRONTEND_URL", "http://localhost:3000"))

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.errors, [])

    def login(self, email="sunset@propertyflow.com", password="client_a_2024"):
        self.page.locator("#email").fill(email)
        self.page.locator("#password").fill(password)
        self.page.get_by_role("button", name="Sign in", exact=True).click()
        expect(self.page).to_have_url(re.compile(r"/dashboard$"))

    def test_sunset_month_property_and_refresh(self):
        self.login()
        expect(self.page.get_by_text("USD 2,250.00", exact=True)).to_be_visible()
        options = self.page.locator("#revenue-property option").all_text_contents()
        self.assertEqual(options, ["Beach House Alpha", "City Apartment Downtown", "Country Villa Estate"])
        self.page.locator("#revenue-property").select_option("prop-002")
        expect(self.page.get_by_text("USD 4,975.50", exact=True)).to_be_visible()
        self.page.locator("#reporting-month").fill("2024-04")
        expect(self.page.get_by_text("USD 0.00", exact=True)).to_be_visible()
        self.page.reload()
        expect(self.page.get_by_text("USD 2,250.00", exact=True)).to_be_visible()

    def test_ocean_has_own_property_names_and_empty_shared_property(self):
        self.login("ocean@propertyflow.com", "client_b_2024")
        expect(self.page.get_by_text("USD 1,776.50", exact=True)).to_be_visible()
        options = self.page.locator("#revenue-property option").all_text_contents()
        self.assertEqual(options, ["Lakeside Cottage", "Mountain Lodge Beta", "Urban Loft Modern"])
        self.page.locator("#revenue-property").select_option("prop-001")
        expect(self.page.get_by_text("USD 0.00", exact=True)).to_be_visible()
        self.page.locator("#revenue-property").select_option("prop-005")
        expect(self.page.get_by_text("USD 3,256.00", exact=True)).to_be_visible()
        self.page.reload()
        expect(self.page.get_by_text("USD 1,776.50", exact=True)).to_be_visible()

    def test_logout_then_other_account_keeps_tenants_separate(self):
        self.login()
        expect(self.page.get_by_text("USD 2,250.00", exact=True)).to_be_visible()
        self.page.get_by_role("button", name="User menu").click()
        self.page.get_by_role("button", name="Sign out", exact=True).click()
        expect(self.page).to_have_url(re.compile(r"/login$"))
        self.login("ocean@propertyflow.com", "client_b_2024")
        expect(self.page.get_by_text("USD 1,776.50", exact=True)).to_be_visible()
        expect(self.page.get_by_text("USD 2,250.00", exact=True)).to_have_count(0)
        self.page.locator("#revenue-property").select_option("prop-001")
        expect(self.page.get_by_text("USD 0.00", exact=True)).to_be_visible()

    def test_late_property_response_cannot_replace_current_selection(self):
        self.login()
        expect(self.page.get_by_text("USD 2,250.00", exact=True)).to_be_visible()
        # Hold a real response for one property while the user selects another.
        held = []
        def intercept(route):
            if "property_id=prop-002" in route.request.url:
                held.append((route, route.fetch()))
            else:
                route.continue_()
        self.page.route("**/dashboard/summary?*", intercept)
        self.page.locator("#revenue-property").select_option("prop-002")
        expect(self.page.get_by_text("USD 2,250.00", exact=True)).to_have_count(0)
        self.page.wait_for_function("document.querySelector('#revenue-property').value === 'prop-002'")
        # Pump the event loop until the intercepted request has been captured.
        for _ in range(50):
            if held:
                break
            self.page.wait_for_timeout(100)
        self.assertTrue(held, "Property request was not intercepted")
        self.page.locator("#revenue-property").select_option("prop-003")
        expect(self.page.get_by_text("USD 6,100.50", exact=True)).to_be_visible()
        for route, response in held:
            with self.page.expect_response(lambda result: "property_id=prop-002" in result.url) as received:
                route.fulfill(response=response)
            received.value.finished()
        self.page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
        expect(self.page.get_by_text("USD 4,975.50", exact=True)).to_have_count(0)
        expect(self.page.get_by_text("USD 6,100.50", exact=True)).to_be_visible()


if __name__ == "__main__":
    unittest.main()
