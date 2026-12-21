import unittest
from unittest.mock import patch

import httpx

import test_reviews as fixtures
from test_reviews import PUBLISHER, PROJ

SETTINGS = "/desk/projects/north/deployment"
PATH = "/desk/builds/1/deployment"
SHA = "c" * 40
MERGED = "e" * 40


def response(data):
    return httpx.Response(200, json=data, request=httpx.Request("GET", "https://api.github.com"))


class Deployment(unittest.TestCase):
    post = fixtures.Desk.post

    def setUp(self):
        fixtures.Desk.setUp(self)
        self.api = self.enterContext(patch("deployment.github")).return_value.__enter__.return_value
        self.repo = {"full_name": PROJ["repo"], "allow_merge_commit": True}
        self.pr = dict(state="open", draft=False, number=8, title="Change", node_id="pr",
                       head=dict(sha=SHA, repo=self.repo), base=dict(ref="main", repo=self.repo, sha="a"*40),
                       mergeable=True, mergeable_state="clean")
        self.run = dict(id=1, head_sha=SHA, event="pull_request", conclusion="success")
        self.data = {
            "north": self.repo, "main": {}, "check.yml": {"state": "active"},
            "pulls": [self.pr], "8": self.pr, "runs": dict(total_count=1, workflow_runs=[self.run]),
            "jobs": {"jobs": [{"name": "test", "conclusion": "success"}]},
            "check-runs": dict(total_count=1, check_runs=[{"conclusion": "success"}]),
            "status": dict(total_count=0),
        }
        self.api.get.side_effect = lambda path, **kwargs: response(self.data[path.split("/")[-1]])
        self.api.put.return_value = response(dict(merged=True, sha=MERGED))

    def enable(self):
        self.client.put(SETTINGS, json={"enabled": True}).raise_for_status()
        for fid in (1, 2):
            self.post(f"/desk/features/{fid}/decision", dict(status="approved", revision=SHA))
        info = self.client.get(PATH).raise_for_status().json()
        return {key: info[key] for key in ("number", "revision", "snapshot")}

    def test_opt_in_and_owner_only(self):
        self.assertEqual(self.client.get(PATH).status_code, 409)
        headers = {"Authorization": "Bearer " + PUBLISHER}
        self.assertEqual(self.client.put(SETTINGS, headers=headers, json={"enabled": True}).status_code, 403)
        self.assertEqual(self.client.get(PATH, headers=headers).status_code, 403)
        body = self.enable()
        self.assertEqual(self.client.post(PATH, headers=headers, json=body).status_code, 403)
        self.client.put(SETTINGS, json={"enabled": False}).raise_for_status()
        self.post(PATH, body, 409)
        self.api.put.assert_not_called()

    def test_review_guards(self):
        self.client.put(SETTINGS, json={"enabled": True}).raise_for_status()
        self.assertEqual(self.client.get(PATH).status_code, 409)
        body = self.enable()
        self.post("/desk/features/1/decision", dict(status="rejected", message="No", revision=SHA))
        self.post(PATH, body, 409)
        self.post("/desk/features/1/decision", dict(status="approved", revision=SHA))
        self.post(PATH, body, 409)
        self.post("/desk/features/1/comments", dict(message="Open"))
        self.assertEqual(self.client.get(PATH).status_code, 409)
        self.api.put.assert_not_called()

    def test_exact_pr_and_checks(self):
        body = self.enable()
        self.post(PATH, {**body, "number": 7}, 409)
        self.post(PATH, {**body, "revision": MERGED}, 409)
        self.data["pulls"].append(self.pr)
        self.post(PATH, body, 409)
        self.data["pulls"].pop()
        for obj, key, value in [(self.pr["head"], "repo", {"full_name": "fork/north"}),
                                (self.pr["head"], "sha", MERGED), (self.pr["base"], "sha", MERGED),
                                (self.pr["base"], "ref", "dev"), (self.pr, "mergeable_state", "blocked"),
                                (self.run, "conclusion", None), (self.data["jobs"], "jobs", []),
                                (self.data["check-runs"]["check_runs"][0], "conclusion", "failure")]:
            with patch.dict(obj, {key: value}):
                self.post(PATH, body, 409)
        self.api.put.assert_not_called()

    def test_draft_and_progress(self):
        self.pr["draft"] = True
        body = self.enable()
        self.api.post.assert_not_called()

        def ready(*args, **kwargs):
            self.pr["draft"] = False
            return response({"data": {"markPullRequestReadyForReview": {"pullRequest": {"isDraft": False}}}})
        self.api.post.side_effect = ready
        self.assertEqual(self.post(PATH, body)["sha"], MERGED)
        self.post(PATH, body, 409)
        self.assertTrue(self.client.get("/desk/projects").json()["projects"][0]["builds"][0]["merged"])
        self.assertTrue(self.client.get("/desk/builds/1").json()["merged"])
        self.post("/desk/features/1/decision", dict(status="pending", revision=SHA), 409)
        self.post("/desk/builds/1/reopen", dict(revision=SHA), 409)
        self.api.put.assert_called_once_with("/repos/example/north/pulls/8/merge",
                                             json={"sha": SHA, "merge_method": "merge"})
        self.assertEqual(self.client.get(PATH).json()["state"], "waiting")
        self.run.update(head_sha=MERGED, status="completed", event="push")
        self.assertEqual(self.client.get(PATH).json()["state"], "unconfirmed")
        self.data["jobs"]["jobs"].append(dict(name="deploy", conclusion="success", steps=[
            dict(name="Queue the tested commit in Coolify", conclusion="success")]))
        self.assertEqual(self.client.get(PATH).json()["state"], "queued")
        self.run.update(conclusion="failure")
        self.assertEqual(self.client.get(PATH).json()["state"], "failed")


class Credentials(unittest.TestCase):
    def test_app_token_scope(self):
        from deployment import github
        with patch("deployment.jwt.encode", return_value="signed") as encode, patch("deployment.httpx.Client") as factory:
            api = factory.return_value.__enter__.return_value
            api.headers = {}
            api.get.return_value = response({"id": 10})
            api.post.return_value = response({"token": "installation"})
            with github({"DEPLOY_APP_ID": "12", "DEPLOY_APP_PRIVATE_KEY": "fake\\nkey"}, PROJ["repo"]) as client:
                self.assertEqual(client.headers["Authorization"], "Bearer installation")
            self.assertEqual(encode.call_args.args[1], "fake\nkey")
            api.get.assert_called_once_with("/repos/example/north/installation")
            self.assertEqual(api.post.call_args.args[0], "/app/installations/10/access_tokens")
            self.assertEqual(api.post.call_args.kwargs["json"]["repositories"], ["north"])
