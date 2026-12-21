import base64
import io
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from desk import COOKIE, FLOW, create
from model import digest, now

URL = "https://reviews.example"
OWNER = "123456"
PUBLISHER = "a" * 40
SETTINGS = dict(
    REVIEW_URL=URL,
    DISCORD_CLIENT_ID="app",
    DISCORD_CLIENT_SECRET="fake",
    DISCORD_OWNERS=OWNER,
    PUBLISHER_TOKEN=PUBLISHER,
    REVIEW_GITHUB_TOKEN="fake",
)
WRITE = {"X-Review": "1", "Origin": URL}
PROJ = {"slug": "north", "name": "North", "repo": "example/north"}


def png():
    out = io.BytesIO()
    Image.new("RGB", (24, 40), "green").save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


def payload(project="north", revision="c" * 40):
    return dict(
        project=project,
        version="v1",
        title="Onboarding",
        revision=revision,
        features=[
            dict(title="Filters", images=[dict(label="Mobile", data=png())]),
            dict(title="Navigation", target="https://test.example/page"),
        ],
    )


class Desk(unittest.TestCase):
    def setUp(self):
        self.folder = self.enterContext(TemporaryDirectory())
        self.app = create(self.folder, settings=SETTINGS)
        self.anonymous = TestClient(self.app, base_url=URL)
        self.addCleanup(self.anonymous.close)
        self.client = self.enterContext(TestClient(self.app, base_url=URL, headers=WRITE))
        with sqlite3.connect(self.app.state.database) as db:
            db.execute(
                "INSERT INTO sessions VALUES (?,?,?)", (digest("test-owner"), now() + 300, "owner:discord:123456")
            )
        self.client.cookies.set(COOKIE, "test-owner")
        self.post("/desk/projects", PROJ)
        self.post("/desk/builds", payload())

    def post(self, path, obj, code=200):
        res = self.client.post(path, json=obj)
        self.assertEqual(res.status_code, code, res.text[:300])
        return res.json()

    def test_no_access_without_login(self):
        for path in ["/desk/projects", "/desk/images/1", "/desk/builds/1"]:
            self.assertEqual(self.anonymous.get(path).status_code, 401)
        self.assertIn("Sign in with Discord", self.anonymous.get("/review/").text)
        self.assertEqual(
            self.client.post("/desk/projects", headers={"X-Review": ""}, json=PROJ).status_code, 403
        )
        self.assertEqual(
            self.client.post("/logout", headers={"Origin": "https://other.example"}).status_code, 403
        )
        self.post("/logout", {})
        self.assertEqual(self.client.get("/desk/projects").status_code, 401)

    def test_requires_explicit_owner(self):
        with self.assertRaises(RuntimeError):
            create(self.folder, settings={"REVIEW_URL": URL})

    def test_discord_state_and_owner(self):
        c = self.anonymous
        self.assertEqual(c.get("/auth/return?state=bad&code=test").status_code, 403)
        with patch("desk.httpx.post") as post, patch("desk.httpx.get") as get:
            post.return_value.raise_for_status.return_value.json.return_value = {"access_token": "fake"}
            for uid, status in [("9876", 403), (OWNER, 307)]:
                get.return_value.raise_for_status.return_value.json.return_value = {"id": uid}
                result = c.get("/auth/discord", follow_redirects=False)
                self.assertIn("scope=identify", result.headers["location"])
                path = "/auth/return?code=test&state=" + c.cookies[FLOW]
                self.assertEqual(c.get(path, follow_redirects=False).status_code, status)
                self.assertEqual(c.get(path, follow_redirects=False).status_code, 403)
            self.assertEqual(c.get("/desk/projects").status_code, 200)

    def test_cross_project_and_role_boundaries(self):
        self.post("/desk/projects", dict(slug="south", name="South"))
        self.post("/desk/builds", payload("south"))
        token = self.post("/desk/projects/north/key", {})["token"]
        auth = {**WRITE, "Authorization": "Bearer " + token}
        c = self.anonymous
        data = c.get("/desk/projects", headers=auth).json()
        self.assertEqual([p["slug"] for p in data["projects"]], ["north"])
        self.assertNotIn(token, str(data))
        self.assertEqual(c.get("/desk/images/1", headers=auth).status_code, 200)
        for path in ["/desk/images/2", "/desk/builds/2"]:
            self.assertEqual(c.get(path, headers=auth).status_code, 403)
        for path, body in [
            ("/desk/projects", PROJ),
            ("/desk/projects/south/key", {}),
            ("/desk/builds", payload("south")),
            ("/desk/features/1/comments", dict(message="Test")),
            ("/desk/features/1/decision", dict(status="approved", revision="c" * 40)),
        ]:
            self.assertEqual(c.post(path, json=body, headers=auth).status_code, 403)
        self.assertEqual(
            c.post("/desk/builds", json=payload(revision="d" * 40), headers=auth).status_code, 200
        )
        self.assertEqual(self.client.delete("/desk/projects/north/key").status_code, 200)
        self.assertEqual(c.get("/desk/images/1", headers=auth).status_code, 401)

    def test_publisher_cannot_approve_or_administer(self):
        auth = {**WRITE, "Authorization": "Bearer " + PUBLISHER}
        for path, body in [
            ("/desk/features/1/decision", dict(status="approved", revision="c" * 40)),
            ("/desk/projects/north/key", {}),
            ("/desk/builds/1/released", dict(revision="c" * 40)),
        ]:
            self.assertEqual(self.anonymous.post(path, headers=auth, json=body).status_code, 403)

    def test_revision_history_and_release(self):
        release = "/desk/builds/1/released"
        self.post("/desk/builds", payload(), 409)
        self.post("/desk/features/1/decision", dict(status="approved", revision="d" * 40), 409)
        self.post("/desk/features/1/decision", dict(status="changes", revision="c" * 40), 422)
        self.post(
            "/desk/features/1/decision", dict(status="changes", message="Revisit", revision="c" * 40)
        )
        self.post("/desk/features/1/decision", dict(status="approved", revision="c" * 40))
        self.post(release, dict(revision="c" * 40), 409)
        self.post("/desk/features/2/decision", dict(status="approved", revision="c" * 40))
        self.post(release, dict(revision="d" * 40), 409)
        self.post(release, dict(revision="c" * 40))
        self.post("/desk/features/1/comments", dict(message="late"), 409)
        self.post("/desk/builds", payload(revision="d" * 40))
        self.assertEqual(self.client.get("/desk/builds/2").json()["status"], "pending")
        reopened = create(self.folder, settings=SETTINGS)
        with TestClient(reopened, base_url=URL) as c:
            c.cookies.set(COOKIE, "test-owner")
            previous = c.get("/desk/builds/1").json()
            self.assertEqual(previous["status"], "released")
            self.assertEqual(len(previous["features"][0]["decisions"]), 2)

    def test_marks_retain_positions(self):
        mark = dict(kind="arrow", x=0.3, y=0.21, endX=0.5, endY=0.8)
        info = dict(image=1, message="Move title", mark=mark)
        self.post("/desk/features/2/comments", info, 404)
        self.post("/desk/features/1/comments", {**info, "mark": dict(mark, x=1.01)}, 422)
        self.post("/desk/features/1/comments", info)
        self.post("/desk/comments/1", {"resolved": True})
        item = self.client.get("/desk/builds/1").json()
        self.assertEqual(item["features"][0]["comments"][0]["mark"], mark)
        self.assertIn("[x] 1.", item["report"])
        self.assertIn("&comment=1", item["report"])

    def test_invalid_images_or_links_do_not_create_partial_build(self):
        data = payload(revision="b" * 40)
        data["features"][0]["images"][0]["data"] = "Zm9v"
        self.post("/desk/builds", data, 422)
        for url in ["javascript:alert(1)", "http://test.example", "https://user:pwd@example.org"]:
            self.post("/desk/projects", dict(slug="new", name="New", target=url), 422)
        self.assertEqual(len(self.client.get("/desk/projects").json()["projects"][0]["builds"]), 1)

    def test_concurrent_reads(self):
        def get(i):
            return self.client.get("/desk/builds/1").status_code

        with ThreadPoolExecutor(6) as workers:
            self.assertEqual(list(workers.map(get, range(28))), [200] * 28)

    def test_private_pull_submission(self):
        path = "/desk/builds/1/pulls"
        revision = "c" * 40
        self.assertEqual(self.client.get(path).status_code, 409)
        self.post("/desk/features/1/comments", dict(message="Change this @agent <img>"))
        for fid in (1, 2):
            self.post(f"/desk/features/{fid}/decision", dict(status="changes", message="Revise", revision=revision))
        repo = dict(private=True, full_name="example/north")
        pr = dict(number=8, title="Demo", state="open", head=dict(sha=revision), base=dict(repo=repo))
        stale = dict(pr, head=dict(sha="a" * 40))
        with patch("desk.httpx.Client") as api:
            c = api.return_value.__enter__.return_value
            get = c.get.return_value.raise_for_status.return_value.json
            get.side_effect = [repo, [stale, pr], dict(repo, private=False), repo, stale, repo, pr]
            preview = self.client.get(path).json()
            self.assertEqual(preview["targets"], [{"number": 8, "title": "Demo"}])
            submit = path + "/8/" + preview["snapshot"]
            self.post(submit, {}, 403)
            self.post(submit, {}, 409)
            self.assertFalse(c.post.called)
            c.post.return_value.raise_for_status.return_value.json.return_value = {"id": 42}
            for _ in range(2):
                self.assertEqual(self.post(submit, {})["url"],
                                 "https://github.com/example/north/pull/8#issuecomment-42")
            self.assertEqual(c.post.call_count, 1)
            self.assertEqual(c.post.call_args.args[0], "https://api.github.com/repos/example/north/issues/8/comments")
            body = c.post.call_args.kwargs["json"]["body"]
            self.assertIn("Change this", body)
            self.assertNotIn("@agent", body)
            self.assertNotIn("<img>", body)
            # Legacy exports survive later edits. Upgrade only a matching report.
            with sqlite3.connect(self.app.state.database) as db:
                db.execute("DELETE FROM review_submissions")
            create(self.folder, settings=SETTINGS)
            self.assertEqual(self.client.get("/desk/builds/1").json()["submitted"], "pull")
            self.post("/desk/features/1/comments", dict(message="Late change"), 409)
            self.post("/desk/builds/1/reopen", dict(revision=revision))
            create(self.folder, settings=SETTINGS)
            self.assertIsNone(self.client.get("/desk/builds/1").json()["submitted"])
            self.post("/desk/features/1/comments", dict(message="Additional note"))
            with sqlite3.connect(self.app.state.database) as db:
                db.execute("DELETE FROM review_submissions")
            create(self.folder, settings=SETTINGS)
            self.assertIsNone(self.client.get("/desk/builds/1").json()["submitted"])
            self.post(submit, {}, 409)
            self.assertEqual(c.post.call_count, 1)

    def test_private_export_only_and_no_automatic_posts(self):
        with patch("desk.httpx.Client") as api:
            c = api.return_value.__enter__.return_value
            ret = c.get.return_value.raise_for_status.return_value.json
            self.post("/desk/features/1/comments", dict(message="Change this"))
            self.assertFalse(api.called)
            ret.return_value = dict(private=False, full_name="example/north")
            self.post("/desk/builds/1/github", dict(revision="c" * 40), 403)
            self.assertFalse(c.post.called)
            ret.return_value = dict(private=True, full_name="example/north")
            c.post.return_value.raise_for_status.return_value.json.return_value = {"number": 2}
            self.post("/desk/builds/1/github", dict(revision="c" * 40))
            self.post("/desk/builds/1/github", dict(revision="c" * 40), 409)
            self.assertEqual(c.post.call_count, 1)

    def test_edit_comment_history_and_locks(self):
        mark = dict(kind="pin", x=0.3, y=0.2, endX=0.3, endY=0.2)
        self.post("/desk/features/1/comments", dict(image=1, message="Original", mark=mark))
        path = "/desk/comments/1"
        self.post(path, {"resolved": True})
        before = self.client.get("/desk/builds/1").json()["features"][0]["comments"][0]
        edit = dict(message="Revised", version=0)
        headers = {**WRITE, "Authorization": "Bearer " + PUBLISHER}
        self.assertEqual(self.anonymous.patch(path, json=edit, headers=headers).status_code, 403)
        self.assertEqual(self.anonymous.get(path + "/history", headers=headers).status_code, 403)
        self.assertEqual(self.client.patch(path, json=dict(edit, message=" ")).status_code, 422)
        self.assertEqual(self.client.patch(path, json=edit).status_code, 200)
        self.assertEqual(self.client.patch(path, json=edit).status_code, 409)
        data = self.client.get("/desk/builds/1").json()
        self.assertEqual(data["features"][0]["comments"][0], dict(before, message="Revised", version=1))
        self.assertIn("Revised", data["report"])
        self.assertNotIn("Original", data["report"])
        self.assertEqual(self.client.get(path + "/history").json()[0]["message"], "Original")
        for fid in [1, 2]:
            self.post(f"/desk/features/{fid}/decision", dict(status="approved", revision="c" * 40))
        self.post("/desk/builds/1/released", dict(revision="c" * 40))
        self.assertEqual(self.client.patch(path, json=dict(message="Late", version=1)).status_code, 409)
