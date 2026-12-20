import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
from test_reviews import SETTINGS, URL

from desk import COOKIE, FLOW, VERIFIER, create

ALL = dict(SETTINGS, GITHUB_CLIENT_ID="gh", GITHUB_CLIENT_SECRET="fake",
           GITHUB_OWNERS="42", GOOGLE_CLIENT_ID="google", GOOGLE_CLIENT_SECRET="fake",
           GOOGLE_OWNERS="owner@example.org")


class SignIn(unittest.TestCase):
    def setUp(self):
        self.folder = self.enterContext(TemporaryDirectory())
        self.client = self.open(ALL)
        self.post = self.enterContext(patch("reviewer_auth.httpx.post"))
        self.get = self.enterContext(patch("reviewer_auth.httpx.get"))
        self.post.return_value.raise_for_status.return_value.json.return_value = {"access_token": "test"}

    def open(self, settings):
        app = create(self.folder, settings=settings)
        return self.enterContext(TestClient(app, base_url=URL, follow_redirects=False))

    def begin(self, provider):
        response = self.client.get("/auth/" + provider + "?agent=" + "a" * 48)
        query = parse_qs(urlsplit(response.headers["location"]).query)
        self.assertEqual(query["code_challenge_method"], ["S256"])
        path = "/auth/" + provider + "/return"
        self.assertEqual(query["redirect_uri"], [URL + path])
        return path + "?code=unit&state=" + self.client.cookies[FLOW]

    def profile(self, data):
        self.get.return_value.raise_for_status.return_value.json.return_value = data

    def test_github_state_and_consent(self):
        c = self.client
        page = c.get("/connect/allow?ticket=" + "a" * 48)
        for name in ("github", "google", "discord"):
            self.assertIn("/auth/" + name + "?agent=" + "a" * 48, page.text)
        self.profile({"id": 42})
        path = self.begin("github")
        state = c.cookies[FLOW]
        verifier = c.cookies[VERIFIER]
        self.assertEqual(c.get(path.replace("github", "google")).status_code, 403)
        self.post.assert_not_called()
        result = c.get(path)
        self.assertEqual(result.headers["location"], "/connect/allow?ticket=" + "a" * 48)
        self.assertEqual(self.get.call_args.args[0], "https://api.github.com/user")
        self.assertIn("code_verifier", self.post.call_args.kwargs["data"])
        self.assertEqual(c.get("/desk/projects").status_code, 200)
        other = self.open(SETTINGS)
        other.cookies.set(COOKIE, c.cookies[COOKIE])
        self.assertEqual(other.get("/desk/projects").status_code, 401)
        c.cookies.set(FLOW, state)
        c.cookies.set(VERIFIER, verifier)
        self.assertEqual(c.get(path).status_code, 403)

    def test_verified_google_only(self):
        for verified, email, status in [(False, "owner@example.org", 403),
                                        ("true", "owner@example.org", 403),
                                        (True, "other@example.org", 403),
                                        (True, "Owner@example.org", 307)]:
            self.profile({"email_verified": verified, "email": email})
            self.assertEqual(self.client.get(self.begin("google")).status_code, status)
        self.assertEqual(self.client.get("/desk/projects").status_code, 200)

    def test_no_cross_provider_access(self):
        self.profile({"id": int(SETTINGS["DISCORD_OWNERS"])})
        self.assertEqual(self.client.get(self.begin("github")).status_code, 403)
        self.assertNotIn(COOKIE, self.client.cookies)

    def test_configuration(self):
        for config in [dict(REVIEW_URL=URL), dict(ALL, GOOGLE_CLIENT_SECRET="")]:
            with self.assertRaises(RuntimeError):
                self.open(config)
        for name in ("github", "google"):
            c = self.open({k: v for k, v in ALL.items() if k == "REVIEW_URL" or k.startswith(name.upper())})
            self.assertIn("/auth/" + name, c.get("/review/").text)
            self.assertEqual(c.get("/auth/discord").status_code, 404)

    def test_repository_link_preserves_google_owner(self):
        c = self.client
        self.profile({"email": "owner@example.org", "email_verified": True})
        self.assertEqual(c.get(self.begin("google")).status_code, 307)
        original = c.cookies[COOKIE]
        self.assertFalse(c.get("/desk/github/repos").json()["connected"])
        self.assertEqual(c.post("/desk/github/connect").status_code, 403)
        headers = {"X-Review": "1"}
        link = c.post("/desk/github/connect?private=true", headers=headers)
        params = parse_qs(urlsplit(link.json()["url"]).query)
        self.assertEqual(params["scope"], ["repo"])
        self.assertEqual(params["redirect_uri"], [URL + "/auth/github/return"])
        path = "/auth/github/return?code=sample&state=" + c.cookies[FLOW]
        other = TestClient(c.app, base_url=URL, follow_redirects=False)
        self.addCleanup(other.close)
        for cookie in (FLOW, VERIFIER):
            other.cookies.set(cookie, c.cookies[cookie])
        self.assertEqual(other.get(path).status_code, 403)
        self.profile({"id": 777, "login": "alex"})
        self.post.return_value.raise_for_status.return_value.json.return_value = {
            "access_token": "never-send-this", "scope": "repo"
        }
        result = c.get(path)
        self.assertEqual(result.headers["location"], "/review/?add=github")
        self.assertEqual(original, c.cookies[COOKIE])
        self.assertEqual(c.get(path).status_code, 403)
        response = self.get.return_value
        response.links = {"next": {"url": "https://untrusted.example"}}
        self.profile([{"full_name": "team/demo", "private": True, "secret": "ignored"}])
        page = c.get("/desk/github/repos?page=2")
        self.assertEqual(page.json(), {"connected": True, "login": "alex", "private": True,
                         "more": True, "repos": [{"name": "team/demo", "private": True}]})
        self.assertEqual(self.get.call_args.kwargs["params"]["page"], 2)
        self.assertEqual(self.get.call_args.args[0], "https://api.github.com/user/repos")
        self.assertEqual(other.get("/desk/github/repos").status_code, 401)
        self.assertEqual(c.get("/desk/github/repos", headers={
            "Authorization": "Bearer " + SETTINGS["PUBLISHER_TOKEN"]}).status_code, 403)
        c.delete("/desk/github/connect", headers=headers).raise_for_status()
        self.assertFalse(c.get("/desk/github/repos").json()["connected"])
        self.assertEqual(c.get("/desk/projects").status_code, 200)

    def test_github_signin_browses_public_only(self):
        c = self.client
        self.profile({"id": 42, "login": "alex"})
        c.get(self.begin("github"))
        self.get.return_value.links = {}
        self.profile([{"full_name": "alex/demo", "private": False},
                      {"full_name": "alex/hidden", "private": True}])
        result = c.get("/desk/github/repos").json()
        self.assertEqual(result["repos"], [{"name": "alex/demo", "private": False}])
        self.assertEqual(self.get.call_args.kwargs["params"]["visibility"], "public")
        self.get.return_value.status_code = 401
        self.assertFalse(c.get("/desk/github/repos").json()["connected"])
        self.assertEqual(c.get("/desk/projects").status_code, 200)

    def test_link_only_discord_and_cancel(self):
        c = self.open(dict(ALL, GITHUB_OWNERS=""))
        self.assertNotIn("Sign in with GitHub", c.get("/review/").text)
        self.assertEqual(c.get("/auth/github").status_code, 404)
        c.get("/auth/discord")
        self.profile({"id": SETTINGS["DISCORD_OWNERS"]})
        c.get("/auth/return?code=ok&state=" + c.cookies[FLOW])
        link = c.post("/desk/github/connect", headers={"X-Review": "1"})
        self.assertNotIn("scope=repo", link.json()["url"])
        result = c.get("/auth/github/return?error=access_denied&state=" + c.cookies[FLOW])
        self.assertEqual(result.headers["location"], "/review/?add=cancelled")
        self.assertEqual(c.get("/desk/projects").status_code, 200)
