"""WRC browser-level regression tests: real DOM, JS and responsive navigation."""
from datetime import date, datetime, timedelta
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import re
import unittest

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


class WRCBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), partial(QuietHandler, directory=str(ROOT))
        )
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:" + str(cls.server.server_address[1])
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def setUp(self):
        self.context = self.browser.new_context(
            viewport={"width": 390, "height": 844}, device_scale_factor=1
        )
        # Local functional tests must not need third-party images, analytics or CDNs.
        self.context.route("**/*", lambda route: route.continue_()
                           if route.request.url.startswith(self.base)
                           else route.abort())
        self.page = self.context.new_page()
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))

    def tearDown(self):
        self.assertEqual(self.errors, [], "Unexpected JavaScript page errors")
        self.context.close()

    def visit(self, path):
        response = self.page.goto(self.base + path, wait_until="domcontentloaded")
        self.assertEqual(response.status, 200, path)
        return self.page

    def test_navigation_mobile_and_sticky(self):
        page = self.visit("/calendar/")
        menu = page.locator(".wrc-nav-menu")
        self.assertTrue(menu.locator("summary").is_visible())
        menu.locator("summary").click()
        self.assertTrue(menu.evaluate("(node) => node.open"))
        self.assertTrue(page.locator(".wrc-nav-links--mobile a[href='/runlab/']").is_visible())
        page.evaluate("window.scrollTo(0, 600)")
        page.wait_for_timeout(100)
        y = page.locator(".wrc-global-nav").bounding_box()["y"]
        self.assertLess(abs(y), 5, "Mobile header should remain sticky")

    def test_calendar_archives_and_ios_downloads(self):
        page = self.visit("/calendar/")
        section_titles = page.locator(".section-head h2").all_inner_texts()
        self.assertIn("Club Events", section_titles)
        self.assertIn("Race Calendar", section_titles)
        self.assertEqual(len(section_titles), len(set(section_titles)))
        for details in page.locator("details.past-events").all():
            details.locator("summary").click()
            self.assertTrue(details.evaluate("(node) => node.open"))
            self.assertGreater(details.locator("article.card").count(), 0)
            # Archived events remain readable without active calendar links.
            self.assertTrue(details.locator(".date").first.is_visible())
            self.assertEqual(details.locator("a.cal-os[href]").count(), 0)

    def test_club_archive_month_rollover(self):
        # Exercise the production script with date-independent fixture cards.
        # UTC crosses into January five hours before Jamaica.
        source = (ROOT / "calendar/index.html").read_text(encoding="utf-8")
        script = re.search(r"<script>\s*(.*?)\s*</script>", source, re.S).group(1)

        def card(id, end):
            return (f'<article class="card" id="{id}" data-event-end="{end}">'
                    '<div class="date">Date</div>'
                    '<a class="btn" href="/register/">REGISTER</a>'
                    '<div class="cal-actions"><a class="cal-os" href="/event.ics">iOS</a></div>'
                    '</article>')

        fixture = (
            '<main><div class="section-head"><h2>Club Events</h2></div>'
            + card("old", "2026-11-30T23:59:59-05:00")
            + card("last-day", "2026-12-31T20:00:00-05:00")
            + card("future", "2027-01-02T23:59:59-05:00")
            + '<div class="section-head"><h2>Race Calendar</h2></div>'
            + card("old-race", "2026-11-30T23:59:59-05:00")
            + '<div class="section-head"><h2>Other Community Runs</h2></div>'
            + card("old-community", "2026-11-30T23:59:59-05:00")
            + "</main><script>" + script + "</script>"
        )
        page = self.page
        for instant, expected in [
            ("2027-01-01T04:59:59+00:00", 1),
            ("2027-01-01T05:00:00+00:00", 0),
        ]:
            with self.subTest(instant=instant):
                page.clock.set_fixed_time(datetime.fromisoformat(instant))
                page.set_content(fixture)
                club = page.locator("details.past-events").filter(has_text="Past club events")
                self.assertEqual(club.count(), expected)
                self.assertEqual(page.locator("#old").count(), 0)
                self.assertEqual(page.locator("#last-day").count(), expected)
                self.assertEqual(page.locator("#future .cal-os[href]").count(), 1)
                self.assertEqual(page.locator("details #old-race").count(), 1)
                self.assertEqual(page.locator("details #old-community").count(), 1)
                if expected:
                    self.assertEqual(club.locator(".past-events-count").inner_text(), "1 event")
                    self.assertEqual(club.locator("#last-day").count(), 1)
                    self.assertEqual(club.locator("a[href]").count(), 0)

    def test_runlab_shared_navigation_and_footer(self):
        paths = [
            "/runlab/",
            "/runlab/training-plan/",
            "/runlab/hr-zone-setup/",
            "/runlab/fuel-calculator/",
            "/runlab/fuel-calculator/daily-fuel.html",
            "/runlab/fuel-calculator/run-fuel.html",
        ]
        for path in paths:
            with self.subTest(path=path):
                page = self.visit(path)
                self.assertEqual(page.locator(".wrc-global-nav.wrc-is-runlab").count(), 1)
                self.assertEqual(page.locator(".wrc-legal-disclosure").count(), 1)
                self.assertTrue(page.locator(".wrc-legal-copy").is_visible())
                page.locator(".wrc-legal-disclosure summary").click()
                self.assertTrue(page.locator(".wrc-legal-links a[href='/policies/privacy/']").is_visible())

    def test_runlab_header_stays_at_top_on_desktop(self):
        self.page.set_viewport_size({"width": 1440, "height": 850})
        page = self.visit("/runlab/hr-zone-setup/")
        self.assertEqual(page.locator(".wrc-global-nav").evaluate(
            "(el) => getComputedStyle(el).position"), "sticky")
        page.evaluate("window.scrollTo(0, 600)")
        page.wait_for_timeout(100)
        self.assertLess(abs(page.locator(".wrc-global-nav").bounding_box()["y"]), 5)

    def test_hr_zone_calculator(self):
        page = self.visit("/runlab/hr-zone-setup/")
        page.locator("#rest").fill("55")
        page.locator("#max").fill("195")
        page.locator("#calcZones").click()
        self.assertTrue(page.locator("#res").evaluate(
            "(el) => el.classList.contains('on')"))
        self.assertIn("ZONE", page.locator("#res").inner_text().upper())
        self.assertTrue(page.locator("#copyZones").is_visible())

    def test_daily_fuel_calculator(self):
        page = self.visit("/runlab/fuel-calculator/daily-fuel.html")
        page.get_by_role("button", name="CALCULATE DAILY FUEL").click()
        self.assertTrue(page.locator("#res").evaluate(
            "(el) => el.classList.contains('on')"))
        self.assertIn("DAILY TARGET", page.locator("#res").inner_text())

    def test_run_fuel_calculator(self):
        page = self.visit("/runlab/fuel-calculator/run-fuel.html")
        page.locator("#rh").select_option("1")
        page.locator("#rm").select_option("30")
        page.get_by_role("button", name="BUILD FUEL PLAN").click()
        self.assertTrue(page.locator("#res").evaluate(
            "(el) => el.classList.contains('on')"))
        self.assertIn("YOUR RUN FUEL TIMELINE", page.locator("#res").inner_text())

    def test_training_plan_and_export_controls(self):
        page = self.visit("/runlab/training-plan/")
        race_date = (date.today() + timedelta(days=140)).isoformat()
        page.locator("#date").fill(race_date)
        page.locator("#buildPlanBtn").click()
        self.assertGreater(len(page.locator("#res").inner_text()), 250)
        self.assertTrue(page.locator("#downloadPlanPdf").is_visible())
        self.assertTrue(page.locator("#printPlan").is_visible())

    def test_race_day_carousel_layout_and_navigation(self):
        for width in (390, 768, 1440):
            with self.subTest(width=width):
                self.page.set_viewport_size({"width": width, "height": 844})
                page = self.visit("/race-day/reggae-marathon-2026/")
                gallery = page.locator(".race-carousel")
                track = gallery.locator(".carousel-track")
                track.scroll_into_view_if_needed()
                slides = gallery.locator(".carousel-slide")
                self.assertEqual(slides.count(), 8)
                self.assertEqual(gallery.locator(".carousel-dot").count(), 8)

                def check_slide(index):
                    self.assertEqual(gallery.locator(".carousel-slide.active").count(), 1)
                    self.assertEqual(gallery.locator(".carousel-count").inner_text(), f"{index + 1} of 8")
                    self.assertEqual(slides.nth(index).get_attribute("aria-hidden"), "false")
                    self.assertEqual(gallery.locator(".carousel-dot.active").count(), 1)
                    self.assertTrue(gallery.locator(".carousel-dot").nth(index).evaluate(
                        "(el) => el.classList.contains('active')"))
                    photo = slides.nth(index).locator(".photo-slot")
                    bounds = photo.bounding_box()
                    frame = track.bounding_box()
                    self.assertIsNotNone(bounds)
                    for key in ("x", "y"):
                        self.assertLessEqual(abs(bounds[key] - frame[key] - 1), 1)
                    for key in ("width", "height"):
                        self.assertLessEqual(abs(bounds[key] - frame[key] + 2), 1)
                    image = photo.locator("img")
                    self.assertEqual(image.evaluate("(el) => getComputedStyle(el).objectFit"), "contain")
                    image.scroll_into_view_if_needed()
                    page.wait_for_function(
                        "(i) => { const img = document.querySelectorAll('.carousel-slide img')[i]; return img.complete && img.naturalWidth > 0; }",
                        arg=index)
                    for selector in (".prev", ".next"):
                        arrow = gallery.locator(selector).bounding_box()
                        frame = track.bounding_box()
                        self.assertLessEqual(abs(
                            arrow["y"] + arrow["height"] / 2
                            - frame["y"] - frame["height"] / 2), 1)

                check_slide(0)
                gallery.locator(".prev").click()
                check_slide(7)
                gallery.locator(".next").click()
                check_slide(0)
                gallery.locator(".carousel-dot").nth(3).click()
                check_slide(3)
                gallery.locator(".next").press("ArrowRight")
                check_slide(4)
                gallery.locator(".prev").press("ArrowLeft")
                check_slide(3)
                self.assertLessEqual(page.evaluate(
                    "() => document.documentElement.scrollWidth - innerWidth"), 1)

    def test_standalone_report_charts_render(self):
        page = self.visit("/events/2026-11-05-speedwork/")
        self.assertEqual(page.locator(".wrc-global-nav").count(), 0)
        self.assertGreaterEqual(page.locator("#repTable tr").count(), 9)
        self.assertGreater(len(page.locator("#hrChart").inner_html()), 50)
        self.assertGreater(len(page.locator("#zones").inner_html()), 50)


if __name__ == "__main__":
    unittest.main()
