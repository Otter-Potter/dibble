"""Exercise touch and desktop reviews without Discord, DNS, a server or a real save."""

import io
import os
import sqlite3
import unittest
from base64 import b64encode
from tempfile import TemporaryDirectory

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
    def setUp(self):
        env = {
            "REVIEW_URL": URL,
            "GITHUB_CLIENT_ID": "test", "GITHUB_CLIENT_SECRET": "test", "GITHUB_OWNERS": "2",
            "GOOGLE_CLIENT_ID": "test", "GOOGLE_CLIENT_SECRET": "test", "GOOGLE_OWNERS": "a@example.org",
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
            "/desk/projects", json={"slug": "demo", "name": "Demo"}, headers=headers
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

    def test_sign_in(self):
        self.http.cookies.clear()
        for width in (320, 768, 1440):
            page = self.page(width, ".signin")
            for label in ("Discord", "GitHub", "Google"):
                link = page.get_by_role("link", name="Sign in with " + label)
                self.assertTrue(link.is_visible())
                self.assertEqual(link.get_attribute("href"), "/auth/" + label.lower())
            page.close()

    def page(self, width, target="#paper img"):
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
        page.goto(URL + "/review/")
        page.locator(target).wait_for()
        self.assertEqual(page.evaluate("document.documentElement.scrollWidth"), width)
        return page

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
        p.locator("#modal [data-value=changes]").tap()
        p.locator("#fields button[type=submit]").tap()
        p.locator(".decision .changes").wait_for(state="attached")
        p.close()
        p = self.page(1440)
        self.assertIn("Raise the button", p.locator(".note").inner_text())
        self.assertEqual(p.locator("#paper img").get_attribute("src"), "/desk/images/3")
        p.locator("[data-do=jump]").click()
        p.locator(".pin").wait_for()
        p.locator("[data-do=resolve]").click()
        p.locator("article.resolved").wait_for()
        p.locator("[data-do=image]").nth(1).click()
        for i, shape in enumerate(["circle", "arrow", "highlight"]):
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
        self.assertEqual(p.locator(".shape").count(), 3)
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
            picker.select_option("claude")
            p.locator("[data-do=copySetup]").tap()
            p.get_by_text("Prompt copied", exact=True).wait_for()
            text = p.evaluate("window.copied")
            self.assertIn("CLAUDE.md", text)
            self.assertIn("demo", text)
            self.assertIn(URL + "/mcp", text)
            self.assertNotIn("browser-test", text)
            self.assertEqual(
                p.locator(".downloads a").last.get_attribute("href"),
                "/desk/projects/demo/setup/claude.zip",
            )
            self.assertTrue(p.locator("dialog").evaluate("el=>el.scrollWidth<=el.clientWidth"))
            picker.select_option("chat")
            self.assertEqual(p.locator(".downloads a").count(), 0)
            p.locator("[data-do=copySetup]").tap()
            self.assertIn("Copy feedback", p.evaluate("window.copied"))
            p.locator("#modal [data-do=close]").tap()
            self.assertFalse(p.locator("dialog").is_visible())
            p.close()
        self.assertFalse(self.errors)
