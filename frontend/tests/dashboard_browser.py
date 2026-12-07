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

    def login(self, email="sunset@propertyflow.com", password="client_a_2024", page=None):
        page = page or self.page
        page.locator("#email").fill(email)
        page.locator("#password").fill(password)
        page.get_by_role("button", name="Sign in", exact=True).click()
        expect(page).to_have_url(re.compile(r"/dashboard$"))

    def other_tab(self):
        page = self.context.new_page()
        page.on("pageerror", lambda error: self.errors.append(str(error)))
        page.goto(os.getenv("TEST_FRONTEND_URL", "http://localhost:3000") + "/dashboard")
        return page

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

    def test_other_tab_logout_login_discards_old_identity_and_pending_revenue(self):
        self.login()
        expect(self.page.get_by_text("USD 2,250.00", exact=True)).to_be_visible()
        other = self.other_tab()
        expect(other.get_by_text("USD 2,250.00", exact=True)).to_be_visible()
        held = []
        def intercept(route):
            held.append((route, route.fetch()))
        self.page.route("**/dashboard/summary?property_id=prop-002&*", intercept)
        self.page.locator("#revenue-property").select_option("prop-002")
        for _ in range(50):
            if held:
                break
            self.page.wait_for_timeout(100)
        self.assertTrue(held, "Revenue request was not intercepted")
        other.get_by_role("button", name="User menu").click()
        other.get_by_role("button", name="Sign out", exact=True).click()
        expect(other.locator("#email")).to_be_visible()
        expect(self.page.locator("#email")).to_be_visible()
        expect(self.page.get_by_text("USD 2,250.00", exact=True)).to_have_count(0)
        self.login("ocean@propertyflow.com", "client_b_2024", page=other)
        expect(self.page.get_by_text("USD 1,776.50", exact=True)).to_be_visible()
        for route, response in held:
            with self.page.expect_response(lambda result: "property_id=prop-002" in result.url) as received:
                route.fulfill(response=response)
            received.value.finished()
        self.page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
        expect(self.page.get_by_text("USD 4,975.50", exact=True)).to_have_count(0)
        self.page.locator("#revenue-property").select_option("prop-001")
        expect(self.page.get_by_text("USD 0.00", exact=True)).to_be_visible()
        self.assertEqual(self.page.locator("#revenue-property option").all_text_contents(),
                         ["Lakeside Cottage", "Mountain Lodge Beta", "Urban Loft Modern"])

    def test_other_tab_storage_clear_removes_displayed_revenue(self):
        self.login()
        expect(self.page.get_by_text("USD 2,250.00", exact=True)).to_be_visible()
        other = self.other_tab()
        expect(other.get_by_text("USD 2,250.00", exact=True)).to_be_visible()
        other.evaluate("localStorage.clear()")
        expect(self.page.locator("#email")).to_be_visible()
        expect(self.page.get_by_text("USD 2,250.00", exact=True)).to_have_count(0)

    def test_other_tab_account_replacement_updates_without_reload(self):
        self.login()
        expect(self.page.get_by_text("USD 2,250.00", exact=True)).to_be_visible()
        other = self.other_tab()
        expect(other.get_by_text("USD 2,250.00", exact=True)).to_be_visible()
        other.evaluate("""async () => {
            const response = await fetch('http://localhost:8000/api/v1/auth/login', {
                method: 'POST', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({email: 'ocean@propertyflow.com', password: 'client_b_2024'})
            });
            if (!response.ok) throw new Error('Second account login failed');
            const session = await response.json();
            localStorage.setItem('base360-auth-token', JSON.stringify(session));
        }""")
        expect(self.page.get_by_text("USD 1,776.50", exact=True)).to_be_visible()
        expect(self.page.get_by_text("USD 2,250.00", exact=True)).to_have_count(0)
        self.page.locator("#revenue-property").select_option("prop-001")
        expect(self.page.get_by_text("USD 0.00", exact=True)).to_be_visible()

    def test_pending_logout_response_preserves_the_other_tabs_new_login(self):
        self.login()
        expect(self.page.get_by_text("USD 2,250.00", exact=True)).to_be_visible()
        other = self.other_tab()
        expect(other.get_by_text("USD 2,250.00", exact=True)).to_be_visible()
        held = []
        self.page.route("**/api/v1/auth/logout", lambda route: held.append(route))
        self.page.get_by_role("button", name="User menu").click()
        self.page.get_by_role("button", name="Sign out", exact=True).click()
        expect(other.locator("#email")).to_be_visible()
        self.assertTrue(held, "Logout request was not intercepted")
        self.login("ocean@propertyflow.com", "client_b_2024", page=other)
        expect(other.get_by_text("USD 1,776.50", exact=True)).to_be_visible()
        with self.page.expect_navigation(wait_until="domcontentloaded"):
            held[0].fulfill(status=200, json={"message": "Logged out successfully"})
        expect(self.page.get_by_text("USD 1,776.50", exact=True)).to_be_visible()
        expect(other.get_by_text("USD 1,776.50", exact=True)).to_be_visible()
        self.assertEqual(other.evaluate("JSON.parse(localStorage.getItem('base360-auth-token')).user.tenant_id"), "tenant-b")


if __name__ == "__main__":
    unittest.main()
