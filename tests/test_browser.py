"""Exercise touch and desktop reviews without Discord, DNS, a server or a real save."""

import io
import os
import sqlite3
import unittest
from base64 import b64encode
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from desk import COOKIE, create
from model import digest, now

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

URL = "https://review.example"


@unittest.skipUnless(sync_playwright, "Requires Playwright and Chromium")
class Browser(unittest.TestCase):
    def test_automatic_deployment_settings(self):
        with patch("deployment.configured", return_value=True):
            p = self.page(1440)
        requests = []

        def save(route):
            body = route.request.post_data_json
            requests.append((route.request.method, body))
            result = {"enabled": body["enabled"]}
            if body["enabled"]:
                result.update(workflow="website.yml", name="Website checks and publishing", suggested=True)
            route.fulfill(json=result)

        path = "**/desk/projects/demo/deployment"
        p.route(path, save)
        p.route(path + "/workflows", lambda route: route.fulfill(json={"choices": [
            {"name": "Website checks and publishing", "workflow": "website.yml", "suggested": True},
            {"name": "Publish documentation", "workflow": "docs.yml", "suggested": True},
        ]}))
        settings = p.get_by_role("button", name="Project settings")
        submit = p.get_by_role("button", name="Save settings")
        enabled = p.locator("[name=enabled]")
        settings.click()
        enabled.check()
        self.assertEqual(p.locator("input[name=workflow]").count(), 0)
        submit.click()
        p.locator("#panel").wait_for(state="hidden")
        self.assertIn("website.yml", p.locator("#notice.show").inner_text())
        self.assertEqual(requests, [("PUT", {"enabled": True})])
        settings.click()
        self.assertTrue(enabled.is_checked())
        with p.expect_request(path + "/workflows") as lookup:
            p.get_by_role("button", name="Change workflow").click()
        self.assertEqual(lookup.value.method, "GET")
        p.get_by_text("What are you publishing?", exact=True).wait_for()
        website = p.get_by_role("radio", name="Website", exact=True)
        docs = p.get_by_role("radio", name="Documentation", exact=True)
        self.assertEqual(website.get_attribute("value"), "website.yml")
        self.assertTrue(website.is_checked())
        self.assertEqual(docs.get_attribute("value"), "docs.yml")
        self.assertFalse(docs.is_checked())
        enabled.uncheck()
        submit.click()
        p.locator("#panel").wait_for(state="hidden")
        self.assertEqual(requests, [("PUT", {"enabled": True}), ("PUT", {"enabled": False})])
        self.assertFalse(self.errors)

    def test_deployment_setup_retry_and_choice_on_phone(self):
        with patch("deployment.configured", return_value=True):
            p = self.page(390)
        requests = []
        problem = "Dibble needs permission to see example/demo. Allow access on GitHub, then try again."
        choices = [{"name": "Website checks and publishing", "workflow": "website.yml", "suggested": True},
                   {"name": "Publish documentation", "workflow": "docs.yml", "suggested": True},
                   {"name": "Custom <em>release</em>", "workflow": "custom.yml", "suggested": False}]

        def save(route):
            requests.append(route.request.post_data_json)
            if len(requests) == 1:
                route.fulfill(status=502, json={"detail": problem})
            elif len(requests) == 2:
                route.fulfill(status=409, json={
                    "detail": "Choose what you publish so Dibble can track it after you approve.",
                    "choices": choices})
            else:
                route.fulfill(json={"enabled": True, **choices[0]})

        p.route("**/desk/projects/demo/deployment", save)
        p.locator("header [data-do=drawer]").click()
        p.get_by_role("button", name="Project settings").click()
        p.locator("[name=enabled]").check()
        submit = p.get_by_role("button", name="Save settings")
        submit.click()
        p.get_by_text(problem).wait_for()
        help_links = p.locator(".workflow-help")
        for label, path in [("Allow access on GitHub", "settings/installations"),
                            ("Open GitHub Actions", "example/demo/actions")]:
            link = help_links.get_by_role("link", name=label)
            self.assertEqual(link.get_attribute("href"), "https://github.com/" + path)
            self.assertGreaterEqual(link.bounding_box()["height"], 44)
        p.get_by_role("button", name="Try again").click()
        p.get_by_text("What are you publishing?", exact=True).wait_for()
        self.assertFalse(help_links.is_visible())
        self.assertTrue(submit.is_enabled())
        self.assertEqual(p.locator("input[type=radio][name=workflow]:checked").count(), 0)
        self.assertIn("Custom <em>release</em>", p.locator("#panel").inner_text())
        self.assertEqual(p.locator("#panel em").count(), 0)
        self.assertTrue(p.locator("#panel").evaluate("el => el.scrollWidth <= el.clientWidth"))
        p.get_by_text("Website", exact=True).click()
        self.assertTrue(p.locator('input[type=radio][name=workflow][value="website.yml"]').is_checked())
        self.assertEqual(requests, [{"enabled": True}, {"enabled": True}])
        submit.click()
        p.locator("#panel").wait_for(state="hidden")
        self.assertEqual(requests[2:], [{"enabled": True, "workflow": "website.yml"}])
        self.assertFalse(self.errors)

    def test_deployment_panel(self):
        with sqlite3.connect(self.http.app.state.database) as db:
            db.execute("INSERT INTO deployment_settings VALUES ('demo','example/demo','check.yml')")
        page = self.page(1440)
        self.assertFalse(page.locator("header .share").is_visible())
        page.get_by_role("button", name="Project settings").click()
        self.assertTrue(page.locator('[name="enabled"]').is_checked())
        page.get_by_role("button", name="Cancel").click()
        for fid in (1, 2):
            self.http.post(f"/desk/features/{fid}/decision", headers={"X-Review": "1"},
                           json={"status": "approved", "revision": "e"*40}).raise_for_status()
        for width in (390, 1440):
            page = self.page(width)
            self.assertFalse(page.locator("header [data-do=handoff]").is_visible())
            page.get_by_role("button", name="Approve & deploy").click()
            page.get_by_text("Configure the deployment GitHub App first.").wait_for()
            page.locator("#panel").get_by_text("Share feedback").click()
            page.locator(".share-summary").wait_for()
            page.close()
        self.assertFalse(self.errors)

    def test_legacy_merge_evidence_only_filters_confirmed_reviews(self):
        self.prepare_agent_review()
        with sqlite3.connect(self.http.app.state.database) as db:
            db.execute("INSERT INTO deployment_settings VALUES ('demo','example/demo','check.yml')")
        p = self.page(1440)
        p.route("**/desk/projects/demo/merged-reviews", lambda route: route.fulfill(
            json={"reviews": [{"id": 1, "number": 7}]}))
        with patch("deployment.configured", return_value=True):
            p.reload()
            p.locator("#side").wait_for()
            queue = p.locator("#side [data-do=inbox]")
            queue.click()
            self.assert_caught_up(p)
            p.reload()
            self.assert_caught_up(p)
            self.assertEqual(p.locator("#side .queue-count").count(), 0)
            p.locator("#side [data-do=history]").click()
            p.locator("#panel a.choice").get_by_text("PR #7 merged").wait_for()
            p.route("**/desk/projects/demo/merged-reviews", lambda route: route.fulfill(
                status=502, json={"detail": "GitHub unavailable"}))
            queue.click()
            p.locator("#panel a.choice").get_by_text("Ready to share").wait_for()
            self.assertEqual(p.locator("#side .queue-count").all_inner_texts(), ["1", "1"])
        self.assertFalse(self.errors)

    def test_merge_only_clears_queue_after_confirmation(self):
        with sqlite3.connect(self.http.app.state.database) as db:
            db.execute("INSERT INTO deployment_settings VALUES ('demo','example/demo','check.yml')")
        p = self.page(1440)
        requests = []
        info = dict(repo="example/demo", number=1, snapshot="s", sha="a"*40, revision="e"*40, workflow="check.yml")

        def merge(route):
            requests.append(route.request.method)
            if route.request.method == "POST":
                with sqlite3.connect(self.http.app.state.database) as db:
                    db.execute("INSERT INTO deployment_merges VALUES (1,'example/demo','check.yml',1,?,?)",
                               (info["sha"], now()))
            route.fulfill(json=info)

        p.route("**/desk/builds/1/deployment", merge)
        for title in ("A feature", "A second feature"):
            p.get_by_role("heading", name=title, exact=True).wait_for()
            p.locator(".decision [data-value=approved]").click()
            p.locator("#fields button[type=submit]").click()
        p.locator("#confirm-merge").wait_for()
        self.assertEqual(requests, ["GET"])
        p.keyboard.press("Escape")
        p.locator("#side [data-do=inbox]").click()
        p.locator("#panel a.choice").get_by_text("Ready to deploy").wait_for()
        p.keyboard.press("Escape")
        p.get_by_role("button", name="Approve & deploy").click()
        p.locator("#confirm-merge").wait_for()
        self.assertEqual(p.locator("#side .queue-count").all_text_contents(), ["1", "1"])
        p.locator("#confirm-merge").click()
        p.get_by_text("Merged PR #1 into main").wait_for()
        self.assertEqual(p.locator("#side .queue-count").count(), 0)
        self.assertTrue(p.get_by_role("button", name="Deployment status").is_visible())
        self.assertEqual(p.locator("[data-do=decide]").count(), 0)
        p.keyboard.press("Escape")
        self.assert_caught_up(p)
        p.locator("main [data-do=history]").click()
        p.locator('#panel a[href="?build=1"]').click()
        p.get_by_role("button", name="Deployment status").wait_for()
        self.assertFalse(self.errors)

    def setUp(self):
        env = {
            "REVIEW_URL": URL,
            "GITHUB_CLIENT_ID": "test", "GITHUB_CLIENT_SECRET": "test", "GITHUB_OWNERS": "2",
            "GOOGLE_CLIENT_ID": "test", "GOOGLE_CLIENT_SECRET": "test", "GOOGLE_OWNERS": "a@example.org",
            "REVIEW_GITHUB_TOKEN": "fake",
            "DISCORD_OWNERS": "1",
            "DISCORD_CLIENT_ID": "unit",
            "DISCORD_CLIENT_SECRET": "test",
        }
        app = create(self.enterContext(TemporaryDirectory()), settings=env)
        self.http = self.enterContext(TestClient(app, base_url=URL))
        with sqlite3.connect(app.state.database) as db:
            db.execute(
                "INSERT INTO sessions VALUES (?,?,?)", (digest("browser-test"), now() + 60, "owner:discord:1")
            )
        self.http.cookies.set(COOKIE, "browser-test")
        headers = {"X-Review": "1"}
        self.http.post(
            "/desk/projects", json={"slug": "demo", "name": "Demo", "repo": "example/demo"}, headers=headers
        ).raise_for_status()
        images = []
        for label, size in [("Mobile", (390, 1250)), ("Desktop", (1440, 900))]:
            for prior in [False, True]:
                buf = io.BytesIO()
                Image.new("RGB", size, "white" if prior else "grey").save(buf, "PNG")
                images.append(dict(label=label, prior=prior, data=b64encode(buf.getvalue()).decode()))
        item = dict(
            project="demo",
            revision="e" * 40,
            version="v1",
            title="Beta",
            features=[
                dict(title="A feature", images=images, target="https://test.example"),
                dict(title="A second feature", summary="Use just the description"),
            ],
        )
        self.http.post("/desk/builds", json=item, headers=headers).raise_for_status()
        tool = self.enterContext(sync_playwright())
        self.browser = tool.chromium.launch(headless=True, executable_path=os.getenv("CHROMIUM"))
        self.addCleanup(self.browser.close)
        self.errors = []

    def test_connected_agents_settings(self):
        self.http.post("/desk/projects", json={"slug": "second", "name": "Second Project"},
                       headers={"X-Review": "1"}).raise_for_status()
        with sqlite3.connect(self.http.app.state.database) as db:
            db.execute("INSERT INTO agent_clients VALUES ('demo','{}',?)", (now(),))
            db.execute("""INSERT INTO agent_connections
                (project,client,label,callback,publish,created,access,expiry,refresh_expiry)
                VALUES ('demo','demo','Codex','client.example',0,?,'fake',?,?)""",
                       (now(), now()+600, now()+600))
        for width in (320, 810, 1440):
            page = self.page(width, ".dashboard", "")
            page.get_by_role("link", name="Connected Agents").click()
            page.locator(".agent-card form").wait_for()
            self.assertEqual(page.evaluate("document.documentElement.scrollWidth"), width)
            page.locator('[value="demo"]').uncheck()
            page.get_by_text("Save changes").click()
            page.get_by_text("Select at least one", exact=False).wait_for()
            page.locator('[value="second"]').check()
            page.locator('[name="publish"]').check()
            page.get_by_text("Save changes").click()
            page.get_by_text("1 project · Read and submit").wait_for()
            page.locator('[value="all"]').check()
            page.get_by_text("Save changes").click()
            page.locator(".agent-summary").get_by_text("All current", exact=False).wait_for()
            page.reload()
            page.locator('[value="all"]:checked').wait_for()
            page.locator('[value="selected"]').check()
            page.locator('[value="demo"]').check()
            page.locator('[name="publish"]').uncheck()
            page.get_by_text("Save changes").click()
            page.get_by_text("1 project · Read only").wait_for()
            if width == 1440:
                page.locator('[name="disconnect"]').click()
                page.locator('[name="revoke"]').click()
                page.get_by_text("No connected agents").wait_for()
            page.close()
        self.assertFalse(self.errors)

    def test_sign_in(self):
        self.http.cookies.clear()
        for width in (320, 768, 1440):
            page = self.page(width, ".signin")
            for label in ("Discord", "GitHub", "Google"):
                link = page.get_by_role("link", name="Sign in with " + label)
                self.assertTrue(link.is_visible())
                self.assertEqual(link.get_attribute("href"), "/auth/" + label.lower())
            page.close()

    def page(self, width, target="#paper img", path="?build=1"):
        page = self.browser.new_page(
            viewport={"width": width, "height": 844}, has_touch=True, is_mobile=width < 700
        )
        page.set_default_timeout(6000)

        def intercept(route):
            req = route.request
            if not req.url.startswith(URL + "/"):
                return route.abort()
            headers = {
                k: v for k, v in req.headers.items() if k in ["x-review", "content-type", "origin"]
            }
            reply = self.http.request(req.method, req.url, headers=headers, content=req.post_data_buffer)
            route.fulfill(status=reply.status_code, headers=dict(reply.headers), body=reply.content)

        page.route("**/*", intercept)
        page.on("pageerror", lambda err: self.errors.append(str(err)))
        page.goto(URL + "/review/" + path)
        page.locator(target).wait_for()
        self.assertEqual(page.evaluate("document.documentElement.scrollWidth"), width)
        return page

    def assert_caught_up(self, page):
        heading = page.locator("main .caught-up h1")
        heading.wait_for()
        self.assertIn("All caught up", heading.inner_text())
        page.locator(".caught-up img").evaluate("img => img.decode()")
        self.assertTrue(page.locator("main").get_by_role("button", name="View build history").is_visible())
        self.assertEqual(page.locator(".intro, #rail, .mobileDock, #side [data-do=feature]").count(), 0)

    def test_review_round_trip(self):
        for w in (320, 768, 1024):
            small = self.page(w)
            small.close()
        p = self.page(390)
        overlay = p.locator("#paper")
        p.locator("[data-do=prior]").tap()
        self.assertEqual(overlay.locator("img").get_attribute("src"), "/desk/images/2")
        p.locator("[data-do=after]").tap()
        overlay.tap(position=dict(x=90, y=72))
        p.locator("#comment").fill("Raise the button")
        p.locator(".send").tap()
        p.locator("article.note").wait_for()
        p.locator("[data-do=doneFeedback]").tap()
        p.locator(".mobileDock [data-do=decide]").tap()
        p.locator("#panel [data-value=changes]").tap()
        p.locator("#fields button[type=submit]").tap()
        p.get_by_role("heading", name="A second feature").wait_for()
        self.assertTrue(p.url.endswith("?build=1&feature=2"))
        self.assertTrue(p.locator(".mobileDock [data-do=decide]").is_visible())
        p.close()
        p = self.page(1440)
        self.assertIn("Raise the button", p.locator(".note").inner_text())
        self.assertEqual(p.locator("#paper img").get_attribute("src"), "/desk/images/3")
        p.locator("[data-do=jump]").click()
        p.locator(".pin").wait_for()
        p.locator("[data-do=resolve]").click()
        p.locator("article.resolved").wait_for()
        p.locator("[data-do=image]").nth(1).click()
        for i, shape in enumerate(["circle", "arrow", "highlight", "rectangle"]):
            p.locator(f'[data-tool="{shape}"]').click()
            box = p.locator("#paper").bounding_box()
            x, y = box["x"] + 80, box["y"] + 50 + i * 60
            p.mouse.move(x, y)
            p.mouse.down()
            p.mouse.move(x + 50, y + 30, steps=5)
            p.mouse.up()
            p.locator("#comment").fill(f"Check the {shape}")
            p.locator(".send").click()
            p.locator("article.note").nth(i + 1).wait_for()
        p.reload()
        p.locator(".shape").first.wait_for()
        self.assertEqual(p.locator(".shape").count(), 4)
        self.assertEqual(p.locator('.shape rect[fill="none"]').count(), 1)
        p.locator("[data-tool=arrow]").click()
        p.locator("[data-do=image]").first.click()
        self.assertEqual(p.locator("[data-tool=arrow]").get_attribute("aria-pressed"), "true")
        p.locator("[data-do=next]").click()
        p.locator("[data-do=previous]").click()
        self.assertEqual(p.locator("[data-tool=arrow]").get_attribute("aria-pressed"), "true")
        self.assertFalse(self.errors)
        self.assertEqual(self.http.get("/desk/builds/1").json()["status"], "changes")

    def test_connect_and_copy_on_phone_tablet_and_desktop(self):
        for width in (320, 390, 810, 1440):
            p = self.page(width)
            p.evaluate(
                """Object.defineProperty(navigator,'clipboard',{value:{writeText:async(text)=>{window.copied=text}}})"""
            )
            if width < 1041:
                p.locator("header [data-do=drawer]").tap()
            p.locator("footer [data-do=connect]").tap()
            picker = p.locator("#agent-type")
            p.get_by_role("button", name="Change project").click()
            p.locator("#project-menu").wait_for()
            p.keyboard.press("Escape")
            picker.select_option("claude")
            p.locator("[data-do=copySetup]").tap()
            p.get_by_text("Prompt copied", exact=True).wait_for()
            text = p.evaluate("window.copied")
            self.assertIn("CLAUDE.md", text)
            self.assertIn("draft pull request", text)
            self.assertIn("Would you like to review this change in Dibble?", text)
            self.assertIn("clickable “Yes” and “No”", text)
            self.assertIn("demo", text)
            self.assertIn(URL + "/mcp", text)
            self.assertNotIn("browser-test", text)
            self.assertEqual(
                p.locator(".downloads a").last.get_attribute("href"),
                "/desk/projects/demo/setup/claude.zip",
            )
            self.assertTrue(p.locator("#panel").evaluate("el=>el.scrollWidth<=el.clientWidth"))
            picker.select_option("chat")
            self.assertEqual(p.locator(".downloads a").count(), 0)
            p.locator("[data-do=copySetup]").tap()
            self.assertIn("list_projects", p.evaluate("window.copied"))
            self.assertIn("Would you like to review this change in Dibble?", p.evaluate("window.copied"))
            self.assertIn("clickable “Yes” and “No”", p.evaluate("window.copied"))
            p.locator("#panel [data-do=close]").tap()
            self.assertFalse(p.locator("#panel").is_visible())
            p.close()
        self.assertFalse(self.errors)

    def test_navigation_panel_and_theme(self):
        for width in (320, 1100, 1440):
            page = self.page(width, ".dashboard", "")
            page.get_by_role("button", name="Dark mode").click()
            page.locator(".project-open").click()
            page.locator("#paper img").wait_for()
            self.assertEqual(page.locator("html").get_attribute("data-theme"), "dark")
            for prop in ("--surface", "--sidebar", "--canvas", "--bg", "--toolbar"):
                shade = page.evaluate("p => getComputedStyle(document.documentElement).getPropertyValue(p).trim()", prop)
                self.assertEqual(len({shade[1:3], shade[3:5], shade[5:7]}), 1)
            for action, title in [("inbox", "Review queue"), ("history", "Build history"), ("newBuild", "New review")]:
                if width == 320:
                    page.locator("header [data-do=drawer]").click()
                trigger = page.locator(f"#side [data-do={action}]")
                trigger.click()
                page.get_by_role("heading", name=title, exact=True).wait_for()
                self.assertEqual(page.locator("#panel-title").inner_text(), title)
                panel = page.locator("#panel")
                self.assertTrue(panel.evaluate("el => el.scrollWidth <= el.clientWidth"))
                if width > 1040:
                    self.assertEqual(panel.bounding_box()["x"], page.locator("#side").bounding_box()["width"])
                if action == "newBuild":
                    panel.locator("input[name=title]").fill("Sample")
                else:
                    href = "?build=1&next=1" if action == "inbox" else "?build=1"
                    self.assertEqual(panel.locator("a.choice").first.get_attribute("href"), href)
                page.keyboard.press("Escape")
                self.assertFalse(panel.is_visible())
            if width == 320:
                page.locator("header [data-do=drawer]").click()
            page.get_by_role("button", name="Light mode").click()
            page.reload()
            self.assertEqual(page.locator("html").get_attribute("data-theme"), "light")
            page.close()
        self.assertFalse(self.errors)

    def test_compact_sidebar(self):
        p = self.page(1440)
        side = p.locator("#side")
        work = p.locator("#work")
        width = side.bounding_box()["width"]
        available = work.bounding_box()["width"]
        collapse = p.get_by_role("button", name="Collapse sidebar")
        expand = p.get_by_role("button", name="Expand sidebar")
        brand = side.locator(".brand")
        brand_x = brand.bounding_box()["x"]
        toggle_x = collapse.bounding_box()["x"]
        queue = side.get_by_role("button", name="Review queue")
        feature = side.get_by_role("button", name="A second feature")
        feature_label = side.get_by_text("A second feature", exact=True)
        readable = """label => label.checkVisibility({opacityProperty: true, visibilityProperty: true})
            && label.getBoundingClientRect().width > 1 && parseFloat(getComputedStyle(label).fontSize) > 0"""

        def wait_for_width(wide):
            p.wait_for_function("""([wide, normal]) => {
                const menu = document.querySelector("#side.compact .sideMenu") || document.querySelector("#side");
                if (!menu || menu.getAnimations().length) return false;
                const width = menu.getBoundingClientRect().width;
                return wide ? width >= normal * 0.95 : width >= 48 && width <= 80;
            }""", arg=[wide, width])

        # Check the menu width on the click itself, before any further pointer events.
        side.evaluate("""el => window.addEventListener("click", () => {
            window.widthOnCollapse = el.querySelector(".sideMenu").getBoundingClientRect().width;
        }, {once: true})""")
        collapse.click()
        self.assertEqual(expand.get_attribute("aria-expanded"), "false")
        wait_for_width(False)
        compact = side.bounding_box()["width"]
        self.assertEqual(p.evaluate("window.widthOnCollapse"), compact)
        toggle = expand.bounding_box()
        self.assertAlmostEqual(toggle["x"] + toggle["width"] / 2, compact / 2, delta=1)
        folded_work = work.bounding_box()
        self.assertGreater(folded_work["width"], available)
        self.assertTrue(side.evaluate("el => el.scrollWidth <= el.clientWidth"))
        self.assertEqual(side.locator(".queue-count:visible").all_inner_texts(), ["1", "1"])
        self.assertTrue(side.get_by_role("link", name="All projects").is_visible())
        self.assertTrue(queue.locator("svg").is_visible())
        self.assertTrue(feature.locator("svg").is_visible())
        self.assertFalse(feature_label.evaluate(readable))

        # Approaching the folded toggle directly must not slide the logo under the pointer.
        centre = (compact / 2, toggle["y"] + toggle["height"] / 2)
        p.mouse.move(*centre)
        wait_for_width(False)
        p.mouse.click(*centre)
        self.assertTrue(collapse.is_visible())
        self.assertEqual(brand.bounding_box()["x"], brand_x)
        self.assertEqual(collapse.bounding_box()["x"], toggle_x)
        collapse.click()
        wait_for_width(False)
        # Hovering the menu reveals its labels without moving the header.
        p.mouse.move(24, 200)
        wait_for_width(True)
        self.assertEqual(expand.bounding_box(), toggle)
        self.assertFalse(brand.is_visible())
        self.assertEqual(work.bounding_box(), folded_work)
        self.assertTrue(feature_label.evaluate(readable))
        self.assertIn(feature_label.evaluate("el => getComputedStyle(el).textAlign"), ("left", "start"))
        # Click the same coordinates from below so the test can't follow a moving button.
        p.mouse.move(*centre, steps=8)
        wait_for_width(False)
        self.assertEqual(expand.bounding_box(), toggle)
        p.mouse.click(*centre)
        self.assertTrue(collapse.is_visible())
        collapse.click()
        p.mouse.move(24, 200)
        wait_for_width(True)
        queue.click()
        panel = p.locator("#panel")
        panel.wait_for()
        p.mouse.move(900, 200)
        wait_for_width(False)
        queue_bounds = panel.bounding_box()
        review_bounds = work.bounding_box()
        p.mouse.move(24, 200)
        wait_for_width(True)
        self.assertEqual(panel.bounding_box(), queue_bounds)
        self.assertEqual(work.bounding_box(), review_bounds)
        p.keyboard.press("Escape")
        feature.click()
        self.assertEqual(p.locator(".intro h1").inner_text(), "A second feature")
        p.mouse.move(900, 200)
        wait_for_width(False)
        self.assertEqual(side.bounding_box()["width"], compact)
        p.reload()
        wait_for_width(False)
        self.assertEqual(side.bounding_box()["width"], compact)
        p.keyboard.press("Tab")
        wait_for_width(False)
        self.assertTrue(expand.evaluate("el => el === document.activeElement"))
        self.assertEqual(expand.bounding_box(), toggle)
        p.keyboard.press("Tab")
        wait_for_width(True)
        self.assertEqual(expand.bounding_box(), toggle)
        self.assertTrue(side.evaluate("el => el.contains(document.activeElement)"))
        self.assertEqual(work.bounding_box(), folded_work)
        expand.press("Enter")
        collapse.press("Enter")
        wait_for_width(False)
        self.assertTrue(expand.evaluate("el => el === document.activeElement"))
        p.keyboard.press("Tab")
        wait_for_width(True)
        p.set_viewport_size({"width": 1040, "height": 844})
        p.locator("header [data-do=drawer]").tap()
        self.assertGreater(side.bounding_box()["width"], compact * 2)
        self.assertFalse(expand.is_visible() or collapse.is_visible())
        p.keyboard.press("Escape")
        p.set_viewport_size({"width": 1440, "height": 844})
        p.mouse.move(24, 200)
        wait_for_width(True)
        expand.click()
        self.assertEqual(collapse.get_attribute("aria-expanded"), "true")
        p.mouse.move(900, 200)
        p.reload()
        wait_for_width(True)
        self.assertEqual(side.bounding_box()["width"], width)
        self.assertFalse(self.errors)

    def test_project_dropdown(self):
        self.http.post("/desk/projects", json={"slug": "second", "name": "Second Project"},
                       headers={"X-Review": "1"}).raise_for_status()
        for width in (320, 1440):
            page = self.page(width)
            if width == 320:
                page.locator("header [data-do=drawer]").click()
            trigger = page.locator(".switcher")
            trigger.click()
            menu = page.locator("#project-menu")
            self.assertTrue(menu.is_visible())
            self.assertFalse(page.locator("#panel").is_visible())
            box = trigger.bounding_box()
            self.assertAlmostEqual(menu.bounding_box()["y"], box["y"] + box["height"] + 6, delta=1)
            self.assertEqual(menu.locator(".avatar").count(), 2)
            for avatar in menu.locator(".avatar").all():
                bounds = avatar.bounding_box()
                self.assertEqual(bounds["width"], bounds["height"])
            page.keyboard.press("Escape")
            self.assertFalse(menu.is_visible())
            trigger.click()
            menu.get_by_text("Second Project").click()
            page.wait_for_url("**/?project=second")
            if width == 1440:
                self.assertEqual(page.get_by_role("link", name="All projects").locator(".count").inner_text(), "1")
                self.assertFalse(page.locator("[data-do=inbox] .count").is_visible())
                page.get_by_role("button", name="Dark mode").click()
            button = page.locator(".signin").get_by_role("button", name="New review")
            text = button.evaluate("el => getComputedStyle(el).color")
            self.assertEqual(text, "rgb(55, 25, 22)")
            self.assertEqual(button.locator("svg").evaluate("el => getComputedStyle(el).stroke"), text)
            page.close()
        self.assertFalse(self.errors)

    def test_repository_picker(self):
        for width in (320, 810, 1440):
            p = self.page(width)
            p.locator("header [data-do=projects]").tap()
            p.locator("#project-menu [data-do=newProject]").tap()
            p.get_by_text("Connect GitHub", exact=True).wait_for()
            p.get_by_text("Enter manually").tap()
            p.locator("[name=name]").fill("Sample")
            self.assertEqual(p.locator("[name=slug]").input_value(), "sample")
            p.route("**/desk/github/repos*", lambda route: route.fulfill(json={
                "connected": True, "login": "alex", "private": True, "more": False,
                "repos": [{"name": "alex/demo", "private": True},
                          {"name": "team/my-project", "private": False}]}))
            p.get_by_text("Choose from GitHub").tap()
            p.locator("#repo-search").fill("team")
            self.assertEqual(p.locator(".repo-item").count(), 1)
            self.assertTrue(p.locator("#panel").evaluate("el=>el.scrollWidth<=el.clientWidth"))
            p.locator("#repo-search").fill("demo")
            p.locator(".repo-item").tap()
            self.assertEqual(p.locator("[name=slug]").input_value(), "demo-2")
            self.assertEqual(p.locator("[name=repo]").input_value(), "alex/demo")
            if width == 1440:
                p.get_by_text("Create project", exact=True).tap()
                p.locator("#agent-type").wait_for()
                self.assertIn("project=demo-2", p.url)
            p.close()
        self.assertFalse(self.errors)

    def test_project_queue_and_comment_sidebar(self):
        headers = {"X-Review": "1"}
        self.http.post("/desk/projects", headers=headers, json=dict(slug="second", name="Second")).raise_for_status()
        self.http.post("/desk/builds", headers=headers, json=dict(
            project="second", title="Other build", version="v2", revision="a"*40,
            features=[dict(title="Layout", summary="Check spacing")])).raise_for_status()
        self.http.post("/desk/features/1/comments", headers=headers, json={"message": "Original"}).raise_for_status()
        p = self.page(1440, ".dashboard", "")
        queue = p.locator("[data-do=inbox]")
        self.assertEqual(queue.locator(".count").inner_text(), "2")
        queue.click()
        p.locator("#panel a.choice").first.wait_for()
        self.assertEqual(p.locator("#panel a.choice").count(), 2)
        p.locator('#panel a[href="?build=1&next=1"]').click()
        p.locator("#paper img").wait_for()
        self.assertEqual(p.get_by_role("link", name="All projects").locator(".count").inner_text(), "2")
        self.assertEqual(queue.locator(".count").inner_text(), "1")
        queue.click()
        p.locator("#panel a.choice").first.wait_for()
        self.assertEqual(p.locator("#panel a.choice").count(), 1)
        self.assertNotIn("Other build", p.locator("#panel").inner_text())
        self.assertNotIn("Second", p.locator("#panel").inner_text())
        p.keyboard.press("Escape")
        p.locator("#comment").fill("Draft")
        for width, selector in [(1440, ".edit-link"), (810, ".noteLabel b")]:
            p.set_viewport_size({"width": width, "height": 844})
            box = p.locator("#rail").bounding_box()
            work = p.locator("#work").bounding_box()
            p.locator(selector).click()
            self.assertEqual(p.locator("#panel").bounding_box(), box)
            self.assertEqual(p.locator("#work").bounding_box(), work)
            self.assertEqual(p.locator("#fields textarea").input_value(), "Original")
            p.keyboard.press("Escape")
            self.assertEqual(p.locator("#comment").input_value(), "Draft")
        self.assertFalse(self.errors)

    def test_queue_refreshes_for_decisions_and_sharing_in_another_tab(self):
        p = self.page(1440, ".dashboard", "")
        queue = p.locator("[data-do=inbox]")
        headers = {"X-Review": "1"}
        self.http.post("/desk/features/1/decision", headers=headers, json=dict(
            status="changes", message="Check spacing", revision="e"*40)).raise_for_status()
        queue.click()
        choice = p.locator("#panel a.choice")
        self.assertEqual(choice.get_attribute("href"), "?build=1&next=1")
        self.assertIn("1 feature left", choice.inner_text())
        self.assertIn("Needs review", choice.inner_text())
        self.assertEqual(queue.locator(".count").inner_text(), "1")
        choice.click()
        self.assertEqual(p.locator(".intro h1").inner_text(), "A second feature")
        self.assertFalse(p.locator("header .share").is_visible())
        p.locator("#comment").fill("Keep this draft")

        self.connect_agent()
        with sqlite3.connect(self.http.app.state.database) as db:
            db.execute("INSERT INTO deployment_settings VALUES ('demo','example/demo','check.yml')")
        other = self.page(390, ".intro h1", "?build=1&feature=2")
        other.locator(".mobileDock [data-do=decide]").tap()
        other.locator("#panel [data-value=approved]").tap()
        other.locator("#fields button[type=submit]").tap()
        # The first feature needs changes, so even with deployment enabled this is a share.
        other.get_by_role("button", name="Share with Codex").wait_for()
        queue.click()
        choice.get_by_text("Ready to share").wait_for()
        self.assertEqual(p.locator("#side .queue-count").all_inner_texts(), ["1", "1"])
        p.keyboard.press("Escape")
        self.assertEqual(p.locator("#comment").input_value(), "Keep this draft")

        other.get_by_role("button", name="Share with Codex").click()
        other.locator(".receipt").wait_for()
        queue.click()
        p.locator("#panel").get_by_text("No reviews waiting.").wait_for()
        self.assertEqual(p.locator("#side .queue-count").count(), 0)
        p.keyboard.press("Escape")
        self.assertEqual(p.locator("#comment").input_value(), "Keep this draft")
        p.locator("#side [data-do=history]").click()
        choice.get_by_text("Shared").wait_for()
        self.assertFalse(self.errors)

    def test_dashboard_to_comment_editor(self):
        for width in [320, 810, 1440]:
            p = self.page(width, ".project-card", "")
            self.assertEqual(p.locator("[data-do=inbox] .count").inner_text(), "1")
            self.assertEqual(p.locator(".project-open").get_attribute("href"), "?build=1&next=1")
            p.locator(".project-open").tap()
            p.locator("#paper img").wait_for()
            p.close()
        p = self.page(390)
        p.locator("#paper").tap(position={"x": 90, "y": 100})
        p.locator("#comment").fill("First wording")
        p.locator(".send").tap()
        p.locator(".noteLabel b").tap()
        p.locator("textarea[name=message]").fill("Second wording")
        p.get_by_text("Save changes", exact=True).tap()
        p.get_by_text("Second wording", exact=True).wait_for()
        p.locator("[data-do=doneFeedback]").tap()
        p.locator(".pin").tap()
        self.assertEqual(p.locator("textarea[name=message]").input_value(), "Second wording")
        p.locator("#prior-text summary").tap()
        p.get_by_text("First wording").wait_for()
        p.get_by_text("Cancel", exact=True).tap()
        self.assertEqual(p.locator(".note").count(), 1)
        self.assertFalse(self.errors)

    def test_dashboard_selects_pending_feature_and_respects_links(self):
        self.http.post("/desk/features/1/decision", headers={"X-Review": "1"},
                       json={"status": "approved", "revision": "e"*40}).raise_for_status()
        page = self.page(390, ".project-card", "")
        page.get_by_text("Start reviewing").tap()
        page.locator(".intro h1").wait_for()
        self.assertEqual(page.locator(".intro h1").inner_text(), "A second feature")
        page.goto(URL + "/review/?build=1&feature=1")
        page.locator("#paper img").wait_for()
        self.assertEqual(page.locator(".intro h1").inner_text(), "A feature")
        page.close()

    def test_project_skips_newer_closed_build(self):
        headers = {"X-Review": "1"}
        revision = "b"*40
        self.http.post("/desk/builds", headers=headers, json=dict(
            project="demo", title="Released", version="v2", revision=revision,
            features=[dict(title="Published feature", summary="Check spacing")])).raise_for_status()
        self.http.post("/desk/features/3/decision", headers=headers,
                       json=dict(status="approved", revision=revision)).raise_for_status()
        self.http.post("/desk/builds/2/released", headers=headers, json=dict(revision=revision)).raise_for_status()
        p = self.page(1440, ".intro h1", "?project=demo")
        self.assertEqual(p.locator(".intro h1").inner_text(), "A feature")
        self.assertEqual(p.locator("#side .queue-count").all_inner_texts(), ["1", "1"])
        p.goto(URL + "/review/?build=2&next=1")
        self.assertEqual(p.locator(".intro h1").inner_text(), "A feature")
        self.assertTrue(p.url.endswith("?build=1&next=1"))
        p.locator("#side [data-do=history]").click()
        p.locator('#panel a[href="?build=2"]').click()
        p.get_by_role("heading", name="Published feature").wait_for()
        self.assertTrue(p.get_by_role("button", name="View history", exact=True).is_visible())
        self.assertEqual(p.locator("[data-do=decide]").count(), 0)
        self.assertFalse(self.errors)

    def test_last_release_clears_only_this_project(self):
        headers = {"X-Review": "1"}
        self.http.post("/desk/projects", headers=headers, json=dict(slug="other", name="Other")).raise_for_status()
        self.http.post("/desk/builds", headers=headers, json=dict(
            project="other", title="Other build", version="v1", revision="c"*40,
            features=[dict(title="Other feature", summary="Check the layout")])).raise_for_status()
        for fid in (1, 2):
            self.http.post(f"/desk/features/{fid}/decision", headers=headers,
                           json=dict(status="approved", revision="e"*40)).raise_for_status()
        p = self.page(1440)
        p.get_by_role("button", name="Decision history", exact=True).click()
        p.locator("#panel [data-do=released]").click()
        p.locator("#fields button[type=submit]").click()
        self.assert_caught_up(p)
        self.assertEqual(p.locator("#side .all-projects .count").inner_text(), "1")
        self.assertEqual(p.locator("#side [data-do=inbox] .count").count(), 0)
        p.reload()
        self.assert_caught_up(p)
        p.goto(URL + "/review/?build=1&next=1")
        self.assert_caught_up(p)
        self.assertTrue(p.url.endswith("?project=demo"))
        self.assertFalse(self.errors)

    def test_fullscreen_exit_stays_clear(self):
        for width in (320, 810, 1440):
            page = self.page(width)
            enlarge = page.get_by_role("button", name="Enlarge preview")
            leave = page.get_by_role("button", name="Exit fullscreen")
            enlarge.tap()
            self.assertFalse(page.locator("#rail").is_visible())
            page.locator("[data-do=plus]").tap()
            self.assertTrue(leave.evaluate("""b => {
                const r = b.getBoundingClientRect();
                return b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
            }"""))
            leave.tap()
            enlarge.tap()
            if width > 780:
                page.locator("#paper").tap(position={"x": 80, "y": 90})
                page.locator("#comment").wait_for()
                self.assertLessEqual(page.locator("#canvas").bounding_box()["width"],
                                     page.locator("#rail").bounding_box()["x"])
                leave.tap()
                enlarge.tap()
            page.keyboard.press("Escape")
            enlarge.wait_for()
            page.close()
        self.assertFalse(self.errors)

    def test_decisions_replace_feedback(self):
        p = self.page(1440)
        p.locator("#comment").fill("Keep this draft")
        for width, status in [(1440, "approved"), (1200, "changes"), (810, "rejected"), (390, "approved")]:
            p.set_viewport_size({"width": width, "height": 844})
            if width < 781:
                p.locator(".mobileDock [data-do=feedback]").click()
            rail = p.locator("#rail")
            box = rail.bounding_box()
            work = p.locator("#work").bounding_box()
            rail.locator(f"[data-value={status}]").click()
            self.assertFalse(rail.is_visible())
            panel = p.locator("#panel")
            if width >= 781:
                self.assertEqual(panel.bounding_box(), box)
                self.assertEqual(p.locator("#work").bounding_box(), work)
            self.assertTrue(panel.evaluate("el=>el.scrollWidth<=el.clientWidth"))
            self.assertTrue(panel.evaluate("""el => Math.abs(el.getBoundingClientRect().bottom -
                el.querySelector(".foot").getBoundingClientRect().bottom -
                parseFloat(getComputedStyle(el).paddingBottom)) < 2"""))
            p.get_by_role("button", name="Cancel").click()
            self.assertTrue(rail.is_visible())
            self.assertEqual(p.locator("#comment").input_value(), "Keep this draft")
        self.assertFalse(self.errors)

    def test_decisions_skip_reviewed_features_and_wrap_after_a_successful_save(self):
        headers = {"X-Review": "1"}
        revision = "b"*40
        self.http.post("/desk/builds", headers=headers, json=dict(
            project="demo", title="Pages", version="v2", revision=revision,
            features=[dict(title=name, summary="Check layout")
                      for name in ("Home", "Search", "Account", "Help")])).raise_for_status()
        self.http.post("/desk/features/5/decision", headers=headers,
                       json=dict(status="approved", revision=revision)).raise_for_status()
        p = self.page(1440, ".intro h1", "?build=2&feature=4")
        p.locator(".decision [data-value=rejected]").click()
        submit = p.locator("#fields button[type=submit]")
        submit.click()
        p.locator("#fields").get_by_text("Leave a note or a pin", exact=False).wait_for()
        self.assertEqual(p.locator(".intro h1").inner_text(), "Search")
        p.locator("#fields textarea").fill("Fix the filters")
        submit.click()
        p.get_by_role("heading", name="Help", exact=True).wait_for()
        p.locator(".decision [data-value=approved]").click()
        submit.click()
        p.get_by_role("heading", name="Home", exact=True).wait_for()
        self.assertFalse(p.locator("header .share").is_visible())
        self.assertFalse(self.errors)

    def test_share_requires_a_decision_for_every_feature(self):
        p = self.page(1440)
        share = p.get_by_role("button", name="Share review", exact=True)

        def decide(status, *, complete=True):
            p.locator(f".decision [data-value={status}]").click()
            p.locator("#fields textarea").fill("Review decision")
            p.locator("#fields button[type=submit]").click()
            if complete:
                p.locator(f".share-summary .{status}").first.wait_for()
                p.keyboard.press("Escape")

        self.assertFalse(share.is_visible())
        decide("changes", complete=False)
        p.get_by_role("heading", name="A second feature").wait_for()
        self.assertFalse(share.is_visible())
        queue = p.locator("#side [data-do=inbox]")
        self.assertEqual(queue.locator(".count").inner_text(), "1")
        decide("changes")
        self.assertEqual(p.locator("#side .queue-count").all_inner_texts(), ["1", "1"])
        self.assertTrue(share.is_enabled())
        self.assertEqual(share.evaluate("el => getComputedStyle(el).backgroundColor"), "rgb(0, 121, 112)")
        self.assertIn("2 / 2", p.locator("#side .caps").inner_text())
        decide("approved")
        self.assertTrue(share.is_enabled())
        decide("rejected")
        self.assertTrue(share.is_enabled())
        self.assertEqual(share.evaluate("el => getComputedStyle(el).backgroundColor"), "rgb(0, 121, 112)")
        share.click()
        p.get_by_text("No agent is connected to this project yet.").wait_for()
        p.keyboard.press("Escape")
        self.assertEqual(queue.locator(".count").inner_text(), "1")
        queue.click()
        p.locator("#panel a.choice").get_by_text("Ready to share").wait_for()
        p.keyboard.press("Escape")
        p.set_viewport_size({"width": 390, "height": 844})
        p.locator(".mobileDock [data-do=decide]").tap()
        p.locator("#panel [data-value=pending]").tap()
        p.locator("#fields button[type=submit]").tap()
        p.locator("#panel").wait_for(state="hidden")
        self.assertEqual(p.locator(".intro h1").inner_text(), "A second feature")
        self.assertFalse(share.is_visible())
        self.assertFalse(self.errors)

    def connect_agent(self):
        with sqlite3.connect(self.http.app.state.database) as db:
            db.execute("INSERT INTO agent_clients VALUES ('demo','{}',?)", (now(),))
            db.execute("""INSERT INTO agent_connections
                (project,client,label,callback,publish,created,access,expiry,refresh_expiry)
                VALUES ('demo','demo','Codex','client.example',0,?,'fake',?,?)""",
                       (now(), now()+600, now()+600))

    def prepare_agent_review(self):
        self.connect_agent()
        for fid in (1, 2):
            self.http.post(f"/desk/features/{fid}/decision", headers={"X-Review": "1"},
                           json={"status": "changes", "message": "Check spacing", "revision": "e"*40}).raise_for_status()

    def test_share_to_connected_agent(self):
        self.prepare_agent_review()
        p = self.page(1440)
        p.evaluate("""() => {
            window.writes = [];
            Object.defineProperty(navigator, "clipboard", {value: {writeText: async text => writes.push(text)}});
        }""")
        rail = p.locator("#rail")
        panel = p.locator("#panel")
        rail.locator("[data-do=buildInfo]").first.click()
        box = panel.bounding_box()
        self.assertAlmostEqual(box["x"] + box["width"], rail.bounding_box()["x"])
        p.keyboard.press("Escape")
        p.locator("#comment").fill("Unsent note")
        requests = []
        p.on("request", lambda req: requests.append(req.url))
        for width in (1440, 810):
            p.set_viewport_size({"width": width, "height": 844})
            box = rail.bounding_box()
            work = p.locator("#work").bounding_box()
            p.locator(".share").click()
            p.locator(".recipient").wait_for()
            self.assertFalse(rail.is_visible())
            self.assertEqual(panel.bounding_box(), box)
            self.assertEqual(p.locator("#work").bounding_box(), work)
            self.assertTrue(panel.evaluate("el=>el.scrollWidth<=el.clientWidth"))
            p.keyboard.press("Escape")
            self.assertEqual(p.locator("#comment").input_value(), "Unsent note")
        p.set_viewport_size({"width": 390, "height": 844})
        p.locator(".share").click()
        p.locator(".recipient").wait_for()
        self.assertNotIn("Connected agents", p.locator("#panel").inner_text())
        self.assertNotIn("Choose an agent", p.locator("#panel").inner_text())
        self.assertEqual(p.locator("#panel a[href='?agents=1']").count(), 0)
        send = p.get_by_role("button", name="Share with Codex")
        p.route("**/desk/builds/1/share/*/*", lambda r: r.fulfill(status=409, json={"detail": "Review changed"}), times=1)
        send.click()
        panel.get_by_text("Review changed", exact=True).wait_for()
        self.assertEqual(p.evaluate("writes"), [])
        send.click()
        panel.get_by_text("Prompt in clipboard", exact=True).wait_for()
        self.assertEqual(p.evaluate("writes"), ["Feedback shared in Dibble for review #1."])
        p.locator(".receipt").wait_for()
        self.assertFalse(any("/pulls" in url or "/github" in url for url in requests))
        self.assertEqual(panel.locator("[role=alert]").inner_text(), "")
        self.assertNotIn("GitHub", p.locator("#panel").inner_text())
        self.assertNotIn("Copy", p.locator("#panel").inner_text())
        self.assertTrue(p.locator("#panel").evaluate("el=>el.scrollWidth<=el.clientWidth"))
        self.assertEqual(p.evaluate("writes.length"), 1)
        p.keyboard.press("Escape")
        self.assert_caught_up(p)
        self.assertFalse(self.errors)

    def test_submitted_review_queue_and_history(self):
        self.prepare_agent_review()
        p = self.page(390)
        panel = p.locator("#panel")
        share = p.get_by_role("button", name="Share review", exact=True)
        share.tap()
        panel.get_by_role("button", name="Share with Codex").tap()
        panel.locator(".receipt").wait_for()
        panel.get_by_role("button", name="Close", exact=True).tap()
        self.assert_caught_up(p)
        p.locator("header [data-do=drawer]").tap()
        all_projects = p.get_by_role("link", name="All projects")
        queue = p.locator("[data-do=inbox]")
        self.assertFalse(all_projects.locator(".count").is_visible())
        self.assertFalse(queue.locator(".count").is_visible())
        queue.tap()
        panel.get_by_text("No reviews waiting.").wait_for()
        p.keyboard.press("Escape")
        p.locator("main [data-do=history]").tap()
        panel.locator('a[href="?build=1"]').tap()
        p.locator("#paper img").wait_for()
        self.assertTrue(p.locator(".mobileDock [data-do=buildInfo]").is_visible())
        p.set_viewport_size({"width": 1440, "height": 844})
        rail = p.locator("#rail")
        self.assertIn("Check spacing", rail.locator(".decision").inner_text())
        self.assertEqual(rail.locator("[data-do=decide]:enabled").count(), 0)
        self.assertEqual(share.and_(p.locator(":enabled")).count(), 0)
        reopen = rail.locator(".decision").get_by_role("button", name="Reopen review")
        history = rail.get_by_role("button", name="View history")
        self.assertGreater(reopen.bounding_box()["y"], history.bounding_box()["y"])
        reopen.click()
        panel.get_by_role("button", name="Cancel").click()
        self.assertTrue(reopen.is_visible())
        self.assertFalse(queue.locator(".count").is_visible())
        p.get_by_role("button", name="View sharing receipt").click()
        panel.locator(".receipt").wait_for()
        self.assertEqual(panel.locator("[data-do=shareAgent], #agent-prompt").count(), 0)
        p.keyboard.press("Escape")
        self.assertTrue(history.is_visible())
        self.assertEqual(p.locator(".caught-up").count(), 0)
        queue.click()
        self.assert_caught_up(p)
        all_projects.click()
        p.locator(".dashboard").wait_for()
        self.assertFalse(queue.locator(".count").is_visible())
        queue.click()
        panel.get_by_text("No reviews waiting.").wait_for()
        p.keyboard.press("Escape")
        self.assertEqual(p.locator(".project-open").get_attribute("href"), "?project=demo")
        self.assertIn("All caught up", p.locator(".project-open").inner_text())
        p.locator(".project-open").click()
        self.assert_caught_up(p)
        p.locator("main [data-do=history]").click()
        panel.locator('a[href="?build=1"]').click()
        p.get_by_role("button", name="Decision history").click()
        self.assertTrue(panel.get_by_role("button", name="Reopen review").is_visible())
        p.keyboard.press("Escape")
        reopen.click()
        panel.locator("#fields button[type=submit]").click()
        rail.locator("[data-value=approved]").wait_for()
        self.assertEqual(queue.locator(".count").inner_text(), "1")
        self.assertEqual(all_projects.locator(".count").inner_text(), "1")
        self.assertTrue(share.is_enabled())
        self.assertIn("Check spacing", rail.locator(".decision").inner_text())
        self.assertFalse(self.errors)

    def test_finalised_shared_reviews_cannot_reopen(self):
        self.prepare_agent_review()
        p = self.page(1440)
        review = self.http.get("/desk/builds/1").json()
        review["submitted"] = "agent"
        p.route("**/desk/builds/1", lambda route: route.fulfill(json=review))
        for state in ("released", "archived", "merged"):
            with self.subTest(state=state), patch.dict(review, {state: True}):
                p.reload()
                p.get_by_role("button", name="View history").click()
                self.assertEqual(p.get_by_role("button", name="Reopen review").count(), 0)
        self.assertFalse(self.errors)

    def test_share_prompt_uses_reviewed_pr(self):
        self.prepare_agent_review()
        for version, title, notes in [
            ("PR #13 · abc", "Beta", ""),
            ("v1", "PR #13 · Beta", ""),
            ("v1", "Beta", "See https://github.com/Example/Demo/pull/13 for details."),
        ]:
            with self.subTest(version=version, title=title, notes=notes):
                with sqlite3.connect(self.http.app.state.database) as db:
                    db.execute("UPDATE builds SET version=?, title=?, notes=? WHERE id=1", (version, title, notes))
                p = self.page(1440)
                p.evaluate("""Object.defineProperty(navigator, "clipboard",
                    {value: {writeText: async text => {window.copied = text}}})""")
                p.get_by_role("button", name="Share review", exact=True).click()
                p.get_by_role("button", name="Share with Codex").click()
                p.get_by_text("Prompt in clipboard", exact=True).wait_for()
                self.assertEqual(p.evaluate("window.copied"), "PR #13 feedback shared in Dibble.")
                p.close()
                self.http.post("/desk/builds/1/reopen", headers={"X-Review": "1"},
                               json={"revision": "e"*40}).raise_for_status()
        self.assertFalse(self.errors)

    def test_share_prompt_without_clipboard_permission(self):
        self.prepare_agent_review()
        with sqlite3.connect(self.http.app.state.database) as db:
            db.execute("UPDATE builds SET notes='https://github.com/other/demo/pull/13' WHERE id=1")
        p = self.page(390)
        p.evaluate("""Object.defineProperty(navigator, "clipboard",
            {value: {writeText: async () => {throw new Error("Blocked")}}})""")
        p.get_by_role("button", name="Share review", exact=True).tap()
        p.get_by_role("button", name="Share with Codex").tap()
        panel = p.locator("#panel")
        panel.get_by_text("Feedback shared in Dibble for review #1.", exact=True).wait_for()
        panel.get_by_role("button", name="Copy prompt").tap()
        panel.get_by_text("Select the prompt above and copy it manually.", exact=True).wait_for()
        self.assertTrue(panel.locator(".receipt").is_visible())
        self.assertEqual(panel.locator("[data-do=shareAgent]").count(), 0)
        self.assertFalse(self.errors)

    def test_mobile_screenshot_uses_full_content_height(self):
        for width in (390, 1440):
            with self.subTest(width=width):
                p = self.page(width)
                p.get_by_role("button", name="Mobile", exact=True).click()
                paper = p.locator("#paper")
                viewport = p.locator("#viewport")
                height = paper.bounding_box()["height"]
                self.assertGreater(height, 844)
                self.assertGreaterEqual(viewport.evaluate("v => v.clientHeight"), height)
                self.assertTrue(viewport.evaluate("v => v.scrollHeight === v.clientHeight"))
                p.locator("#work").evaluate("w => w.scrollTop = w.scrollHeight")
                bottom = paper.evaluate("el => el.getBoundingClientRect().bottom")
                limit = p.locator(".mobileDock").bounding_box()["y"] if width == 390 else 844
                self.assertLessEqual(bottom, limit)
                self.assertEqual(p.locator(".bar").bounding_box()["y"], p.locator("#work").bounding_box()["y"])
                p.get_by_role("button", name="Zoom in").click()
                self.assertGreater(paper.bounding_box()["height"], height)
                self.assertTrue(viewport.evaluate("v => v.scrollHeight === v.clientHeight"))
                p.close()
        self.assertFalse(self.errors)

    def test_mobile_rectangle(self):
        p = self.page(320)
        p.get_by_role("button", name="Rectangle", exact=True).tap()
        self.assertTrue(p.locator(".bar").evaluate("el => el.scrollWidth <= el.clientWidth"))
        box = p.locator("#paper").bounding_box()
        x, y = box["x"] + 170, box["y"] + 140
        touch = p.context.new_cdp_session(p)
        for event, points in [("touchStart", [{"x": x, "y": y}]),
                              ("touchMove", [{"x": x - 90, "y": y - 55}]),
                              ("touchEnd", [])]:
            touch.send("Input.dispatchTouchEvent", {"type": event, "touchPoints": points})
        p.locator(".anchor").wait_for()
        p.locator("#comment").tap()
        p.locator("#comment").fill("Check spacing")
        touch.detach()
        p.locator(".send").tap()
        p.locator(".note").wait_for()
        p.locator("[data-do=doneFeedback]").tap()
        self.assertEqual(p.locator("[data-tool=rectangle]").get_attribute("aria-pressed"), "true")
        p.reload()
        self.assertEqual(p.locator("[data-tool=rectangle]").get_attribute("aria-pressed"), "true")
        rect = p.locator('.shape rect[fill="none"]')
        rect.wait_for()
        self.assertGreater(float(rect.get_attribute("width")), 0)
        self.assertGreater(float(rect.get_attribute("height")), 0)
        p.locator(".pin").tap()
        self.assertEqual(p.locator("textarea[name=message]").input_value(), "Check spacing")
        self.assertFalse(self.errors)
