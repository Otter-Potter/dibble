"""Exercise OAuth discovery, consent, tool calls, revocation and portable setup."""

import base64
import hashlib
import io
import json
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

from fastapi.testclient import TestClient
from test_reviews import PROJ, SETTINGS, URL, WRITE, payload

import review
from backup import backup
from desk import COOKIE, create
from model import digest, now

CALLBACK = "https://client.example/return"


class Agents(unittest.TestCase):
    def setUp(self):
        self.folder = self.enterContext(TemporaryDirectory())
        self.app = create(self.folder, settings=SETTINGS)
        self.client = self.enterContext(TestClient(self.app, base_url=URL))
        self.owner = TestClient(self.app, base_url=URL, headers=WRITE)
        self.addCleanup(self.owner.close)
        with sqlite3.connect(self.app.state.database) as db:
            db.execute("INSERT INTO sessions VALUES (?,?,?)", (digest("login"), now() + 3600, "owner:discord:123456"))
        self.owner.cookies.set(COOKIE, "login")
        for project in [PROJ, dict(slug="other", name="Other")]:
            self.owner.post("/desk/projects", json=project).raise_for_status()
            self.owner.post("/desk/builds", json=payload(project["slug"])).raise_for_status()

    def request_access(self):
        register = (
            self.client.post(
                "/register",
                json=dict(
                    client_name="Sample assistant",
                    redirect_uris=[CALLBACK],
                    token_endpoint_auth_method="none",
                ),
            )
            .raise_for_status()
            .json()
        )
        self.cid = register["client_id"]
        verifier = "v" * 50
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        )
        params = dict(
            response_type="code",
            redirect_uri=CALLBACK,
            client_id=self.cid,
            state="client-state",
            resource=URL + "/mcp",
            code_challenge=challenge,
            code_challenge_method="S256",
        )
        self.exchange = dict(
            client_id=self.cid,
            grant_type="authorization_code",
            redirect_uri=CALLBACK,
            code_verifier=verifier,
            resource=URL + "/mcp",
        )
        result = self.client.get("/authorize", params=params, follow_redirects=False)
        self.assertTrue(result.is_redirect, result.text)
        return result.headers["location"]

    def authorise(self, permission="read", **scope):
        location = self.request_access()
        self.assertTrue(
            self.client.get(location, follow_redirects=False)
            .headers["location"]
            .startswith("/auth/discord?")
        )
        self.assertIn("Sample assistant", self.owner.get(location).text)
        consent = dict(
            ticket=parse_qs(urlsplit(location).query)["ticket"][0],
            permission=permission,
            **(scope or {"project": "north"}),
        )
        self.assertEqual(self.client.post("/desk/consent", json=consent, headers=WRITE).status_code, 401)
        url = self.owner.post("/desk/consent", json=consent).raise_for_status().json()["redirect"]
        self.assertEqual(self.owner.post("/desk/consent", json=consent).status_code, 404)
        self.assertTrue(url.startswith(CALLBACK + "?"))
        response = parse_qs(urlsplit(url).query)
        self.assertEqual(response["state"], ["client-state"])
        if permission == "deny":
            self.assertNotIn("code", response)
            self.assertEqual(response["error"], ["access_denied"])
            return
        self.exchange.update(code=response["code"][0])
        for wrong in [{"resource": "https://other.example/mcp"}, {"code_verifier": "invalid"}]:
            self.assertEqual(
                self.client.post("/token", data={**self.exchange, **wrong}).status_code, 400
            )
        result = self.client.post("/token", data=self.exchange).raise_for_status().json()
        self.assertEqual(self.client.post("/token", data=self.exchange).status_code, 400)
        return result

    def rpc(self, token, method, params):
        return self.client.post(
            "/mcp",
            headers={
                "Authorization": "Bearer " + token,
                "Accept": "application/json, text/event-stream",
            },
            json=dict(jsonrpc="2.0", id=1, method=method, params=params),
        )

    def tool(self, token, name, **kw):
        result = self.rpc(token, "tools/call", {"name": name, "arguments": kw}).raise_for_status().json()
        self.assertIn("result", result)
        return result["result"]

    def test_discovery_and_consent(self):
        challenge = self.owner.post("/mcp", json={})
        self.assertEqual(challenge.status_code, 401)
        self.assertIn("resource_metadata", challenge.headers["www-authenticate"])
        metadata = self.client.get("/.well-known/oauth-protected-resource/mcp").raise_for_status().json()
        self.assertEqual(metadata["resource"], URL + "/mcp")
        self.assertIn(
            "registration_endpoint", self.client.get("/.well-known/oauth-authorization-server").json()
        )
        for address in [
            "http://client.example/oauth",
            "javascript:alert(1)",
            "https://user@other.example/",
        ]:
            self.assertEqual(
                self.client.post("/register", json={"redirect_uris": [address]}).status_code, 400
            )
        self.authorise("deny")
        self.assertFalse(self.owner.get("/desk/projects/north/setup").json()["connections"])

    def test_private_agent_share(self):
        token = self.authorise()["access_token"]
        path = "/desk/builds/1/share"
        self.assertEqual(self.owner.get(path).status_code, 409)
        for fid, status in [(1, "changes"), (2, "rejected")]:
            self.owner.post(f"/desk/features/{fid}/decision",
                            json=dict(status=status, message="Adjust layout", revision="c"*40)).raise_for_status()
        preview = self.owner.get(path).raise_for_status().json()
        cid = preview["agents"][0]["id"]
        send = f"{path}/{cid}/{preview['snapshot']}"
        self.assertEqual(self.client.post(send, json={}, headers=WRITE).status_code, 401)
        self.assertEqual(self.owner.post(f"{path}/999/{preview['snapshot']}", json={}).status_code, 403)
        first = self.owner.post(send, json={}).raise_for_status().json()
        self.assertEqual(self.owner.post(send, json={}).json(), first)
        self.assertEqual(first["submitted"], "agent")
        self.assertIsNone(first["agents"][0]["fetched_at"])
        def latest(tok):
            return self.tool(tok, "list_reviews", project="north")["structuredContent"]["reviews"][0]
        self.assertIn("shared_at", latest(token))
        self.assertNotIn("submitted", latest(token))
        self.assertNotIn("shared_at", latest(self.authorise()["access_token"]))
        feedback = self.tool(token, "get_feedback", project="north", build=1)["structuredContent"]
        self.assertEqual(feedback["shared_at"], latest(token)["shared_at"])
        self.assertTrue(any(a.get("fetched_at") for a in self.owner.get(path).json()["agents"]))
        revision = {"revision": "c" * 40}
        self.assertEqual(self.owner.post("/desk/features/1/decision",
                                        json={**revision, "status": "approved"}).status_code, 409)
        self.assertEqual(self.owner.post("/desk/features/1/comments", json={"message": "Stale"}).status_code, 409)
        reopen = "/desk/builds/1/reopen"
        self.assertEqual(self.client.post(reopen, json=revision, headers=WRITE).status_code, 401)
        self.assertEqual(self.owner.post(reopen, json={"revision": "a"*40}).status_code, 409)
        self.owner.post(reopen, json=revision).raise_for_status()
        self.assertNotIn("shared_at", latest(token))
        self.owner.post("/desk/features/1/comments", json={"message":"More detail"}).raise_for_status()
        self.assertNotIn("shared_at", latest(token))
        self.assertEqual(self.owner.post(send, json={}).status_code, 409)

    def test_shared_review_upgrade_and_disconnect(self):
        self.authorise()
        for fid in (1, 2):
            self.owner.post(f"/desk/features/{fid}/decision",
                            json=dict(status="approved", revision="c"*40)).raise_for_status()
        # Simulate a share made before the durable submission marker existed.
        with sqlite3.connect(self.app.state.database) as db:
            db.execute("INSERT INTO agent_shares(connection,build,shared_at) SELECT id,1,? FROM agent_connections",
                       (now(),))
        create(self.folder, settings=SETTINGS)
        with sqlite3.connect(self.app.state.database) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("DELETE FROM agent_connections")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM agent_shares").fetchone()[0], 0)
        create(self.folder, settings=SETTINGS)
        project = next(p for p in self.owner.get("/desk/projects").json()["projects"] if p["slug"] == "north")
        self.assertEqual(project["builds"][0]["submitted"], "agent")
        self.assertEqual(self.owner.get("/desk/builds/1").json()["submitted"], "agent")
        self.owner.post("/desk/builds/1/released", json={"revision": "c"*40}).raise_for_status()
        self.assertEqual(self.owner.post("/desk/builds/1/reopen", json={"revision": "c"*40}).status_code, 409)

    def test_mcp_permissions_and_screenshot(self):
        tok = self.authorise()["access_token"]
        tools = self.rpc(tok, "tools/list", {}).json()["result"]["tools"]
        names = [t["name"] for t in tools]
        self.assertCountEqual(
            names, ["list_projects", "list_reviews", "get_feedback", "get_screenshot", "submit_review"]
        )
        submit = next(t for t in tools if t["name"] == "submit_review")
        self.assertIn("explicit user confirmation for this exact revision", submit["description"])
        info = self.tool(tok, "list_projects")
        self.assertFalse(info["isError"], info)
        self.assertFalse(info["structuredContent"]["can_submit"])
        self.assertNotIn("other", str(info))
        self.assertTrue(self.tool(tok, "list_reviews", project="other")["isError"])
        self.assertTrue(self.tool(tok, "get_feedback", project="north", build=2)["isError"])
        self.assertTrue(
            self.tool(tok, "get_screenshot", project="north", build=1, image_id=2)["isError"]
        )
        data = self.tool(tok, "get_screenshot", project="north", build=1, image_id=1)
        self.assertEqual(data["content"][0]["type"], "image")
        self.assertEqual(
            base64.b64decode(data["content"][0]["data"]), self.owner.get("/desk/images/1").content
        )
        self.assertTrue(self.tool(tok, "submit_review", **payload(revision="8" * 40))["isError"])
        self.assertEqual(
            self.client.post(
                "/desk/builds", headers={**WRITE, "Authorization": "Bearer " + tok}, json=payload()
            ).status_code,
            401,
        )

    def test_submit_refresh_disconnect_and_backup(self):
        auth = self.authorise("submit")
        tok = auth["access_token"]
        result = self.tool(tok, "submit_review", **payload(revision="8" * 40))
        self.assertFalse(result["isError"], result)
        self.assertEqual(result["structuredContent"]["id"], 3)
        self.assertTrue(self.tool(tok, "submit_review", **payload("other", "8" * 40))["isError"])
        self.assertTrue(self.tool(tok, "submit_review", **payload(revision="8" * 40))["isError"])
        refresh = dict(
            client_id=self.cid, grant_type="refresh_token", refresh_token=auth["refresh_token"]
        )
        renewed = self.client.post("/token", data=refresh).raise_for_status().json()
        self.assertEqual(self.client.post("/token", data=refresh).status_code, 400)
        self.assertEqual(self.rpc(tok, "tools/list", {}).status_code, 401)
        tok = renewed["access_token"]
        self.assertEqual(
            self.tool(tok, "get_feedback", project="north", build=3)["structuredContent"]["revision"],
            "8" * 40,
        )
        output = Path(self.folder) / "copy.sqlite3"
        backup(self.app.state.database, output)
        with sqlite3.connect(output) as db:
            for table in ("agent_connections", "agent_clients", "agent_pending"):
                self.assertFalse(db.execute("SELECT * FROM " + table).fetchall())
        conn = self.owner.get("/desk/projects/north/setup").json()["connections"][0]
        self.owner.delete("/desk/projects/north/connections/" + str(conn["id"])).raise_for_status()
        self.assertEqual(self.rpc(tok, "tools/list", {}).status_code, 401)
        self.assertEqual(
            self.client.post(
                "/token", data={**refresh, "refresh_token": renewed["refresh_token"]}
            ).status_code,
            400,
        )

    def test_edit_existing_connection_and_revoke(self):
        auth = self.authorise()
        token = auth["access_token"]
        agent = self.owner.get("/desk/agents").json()["connections"][0]
        self.assertEqual(agent["projects"], ["north"])
        self.assertFalse(agent["all_projects"])
        path = "/desk/agents/" + str(agent["id"])
        update = dict(projects=["north", "other"], publish=True)
        self.assertEqual(self.client.get("/desk/agents").status_code, 401)
        key = self.owner.post("/desk/projects/north/key", json={}).json()["token"]
        headers = {**WRITE, "Authorization": "Bearer " + key}
        self.assertEqual(self.client.put(path, json=update, headers=headers).status_code, 403)
        self.assertEqual(self.client.delete(path, headers=headers).status_code, 403)
        for invalid in [dict(projects=[]), dict(projects=["missing"]), dict(all_projects=True),
                        dict(all_projects="false")]:
            self.assertIn(self.owner.put(path, json={**update, **invalid}).status_code, (404, 422))
        self.assertTrue(self.tool(token, "list_reviews", project="other")["isError"])
        self.owner.put(path, json=update).raise_for_status()
        self.assertFalse(self.tool(token, "submit_review", **payload("other", "8"*40))["isError"])
        self.assertTrue(self.tool(key, "list_reviews", project="other")["isError"])
        self.assertTrue(self.tool(token, "get_feedback", project="north", build=2)["isError"])
        self.assertTrue(self.tool(token, "get_screenshot", project="other", build=1, image_id=1)["isError"])
        legacy = "/desk/projects/north/connections/" + str(agent["id"])
        self.assertEqual(self.owner.delete(legacy).status_code, 409)
        self.owner.post("/desk/projects", json=dict(slug="later", name="Later")).raise_for_status()
        self.assertTrue(self.tool(token, "list_reviews", project="later")["isError"])
        self.owner.put(path, json=dict(all_projects=True, publish=False)).raise_for_status()
        self.owner.post("/desk/projects", json=dict(slug="future", name="Future")).raise_for_status()
        self.assertFalse(self.tool(token, "list_reviews", project="future")["isError"])
        self.assertTrue(self.tool(token, "submit_review", **payload("other", "9"*40))["isError"])
        self.owner.put(path, json=dict(projects=["other"], publish=False)).raise_for_status()
        self.assertTrue(self.tool(token, "list_reviews", project="north")["isError"])
        self.assertFalse(self.tool(token, "list_reviews", project="other")["isError"])
        self.owner.delete(path).raise_for_status()
        self.assertEqual(self.rpc(token, "tools/list", {}).status_code, 401)
        self.assertEqual(self.owner.get("/desk/agents").json()["connections"], [])

    def test_consent_scopes_and_backup(self):
        selected = self.authorise(projects=["north", "other"])["access_token"]
        full = self.authorise("submit", all_projects=True)
        self.owner.post("/desk/projects", json=dict(slug="third", name="Third")).raise_for_status()
        self.assertTrue(self.tool(selected, "list_reviews", project="third")["isError"])
        self.assertFalse(self.tool(selected, "list_reviews", project="other")["isError"])
        refresh = dict(client_id=self.cid, grant_type="refresh_token", refresh_token=full["refresh_token"])
        token = self.client.post("/token", data=refresh).raise_for_status().json()["access_token"]
        result = self.tool(token, "list_projects")["structuredContent"]
        self.assertEqual({p["slug"] for p in result["projects"]}, {"north", "other", "third"})
        self.assertFalse(self.tool(token, "submit_review", **payload("third"))["isError"])
        output = Path(self.folder) / "multi.sqlite3"
        backup(self.app.state.database, output)
        with sqlite3.connect(output) as db:
            for table in ("agent_connections", "agent_all_projects", "agent_extra_projects"):
                self.assertFalse(db.execute("SELECT * FROM " + table).fetchall())

    def test_portable_setup_and_project_key(self):
        key = self.owner.post("/desk/projects/north/key", json={}).json()["token"]
        self.assertEqual(
            self.tool(key, "list_projects")["structuredContent"]["projects"][0]["slug"], "north"
        )
        setup = "/desk/projects/north/setup"
        info = self.owner.get(setup).json()
        self.assertEqual(self.client.get(setup + "/codex.zip").status_code, 401)
        self.assertNotIn(key, str(info))
        self.assertEqual({agent["id"] for agent in info["agents"]}, set(review.AGENTS))
        for agent in info["agents"]:
            self.assertEqual(agent["prompt"].count(review.CONFIRM_QUESTION), 1)
            self.assertEqual(agent["prompt"].count(review.CHOICE_POLICY), 1)
            self.assertIn("draft pull request", agent["prompt"])
            self.assertIn("I've reviewed it", agent["prompt"])
            if agent["id"] == "chat":
                self.assertFalse(agent["file"])
                self.assertIn(review.CONFIRM_POLICY, agent["prompt"])
                self.assertIn("read-only", agent["prompt"].lower())
                self.assertIn("list_reviews", agent["prompt"])
                self.assertIn("get_feedback", agent["prompt"])
                self.assertNotIn(review.CONFIRM_MARKER, agent["prompt"])
                self.assertNotIn(review.CHOICE_MARKER, agent["prompt"])
                self.assertEqual(self.owner.get(setup + "/chat.zip").status_code, 404)
                continue
            data = self.owner.get(setup + "/" + agent["id"] + ".zip").raise_for_status().content
            with ZipFile(io.BytesIO(data)) as files:
                self.assertIn("review-setup/templates/" + agent["file"], files.namelist())
                self.assertEqual(
                    json.loads(files.read("review-setup/templates/.dibble.json")), {"project": "north"}
                )
                skill = files.read("review-setup/client/skills/dibble/SKILL.md").decode()
                self.assertTrue(skill.startswith("---"))
                self.assertIn(review.CONFIRM_QUESTION, skill)
                self.assertIn(review.CHOICE_POLICY, skill)
                guide = files.read("review-setup/templates/" + agent["file"]).decode()
                self.assertIn("draft pull request", guide)
                self.assertEqual(guide.count(review.CONFIRM_MARKER), 1)
                self.assertIn(review.CONFIRM_RULES, guide)
                self.assertIn(review.CHOICE_RULES, guide)
                self.assertIn(guide, agent["prompt"])
                self.assertEqual(files.read("review-setup/SETUP.md").decode().strip(), agent["prompt"])
                self.assertIn(URL + "/mcp", agent["prompt"])
                for file in files.namelist():
                    self.assertNotIn(key.encode(), files.read(file))
        self.owner.delete("/desk/projects/north/key").raise_for_status()
        self.assertEqual(self.rpc(key, "tools/list", {}).status_code, 401)
