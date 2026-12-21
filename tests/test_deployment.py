import sqlite3
import unittest
from unittest.mock import patch

import httpx

import test_reviews as fixtures
from test_reviews import PUBLISHER, PROJ

SETTINGS = "/desk/projects/north/deployment"
PATH = "/desk/builds/1/deployment"
MERGED_REVIEWS = "/desk/projects/north/merged-reviews"
SHA = "c" * 40
MERGED = "e" * 40
WORKFLOW = b"on: [pull_request, push]\njobs:\n  deploy:\n    needs: test\n"


def response(data):
    return httpx.Response(200, json=data, request=httpx.Request("GET", "https://api.github.com"))


class Deployment(unittest.TestCase):
    post = fixtures.Desk.post

    def setUp(self):
        fixtures.Desk.setUp(self)
        self.github = self.enterContext(patch("deployment.github"))
        self.api = self.github.return_value.__enter__.return_value
        self.repo = {"full_name": PROJ["repo"], "allow_merge_commit": True}
        self.pr = dict(state="open", draft=False, number=8, title="Change", node_id="pr",
                       head=dict(sha=SHA, repo=self.repo), base=dict(ref="main", repo=self.repo, sha="a"*40),
                       mergeable=True, mergeable_state="clean")
        self.run = dict(id=1, head_sha=SHA, event="pull_request", conclusion="success")
        self.files = {"check.yml": WORKFLOW}
        self.data = {
            "north": self.repo, "main": {"commit": {"sha": MERGED}},
            "pulls": [self.pr], "8": self.pr, "runs": dict(total_count=1, workflow_runs=[self.run]),
            "jobs": {"jobs": [{"name": "test", "conclusion": "success"}]},
            "check-runs": dict(total_count=1, check_runs=[{"conclusion": "success"}]),
            "status": dict(total_count=0),
        }
        self.api.get.side_effect = self.github_get
        self.api.put.return_value = response(dict(merged=True, sha=MERGED))

    def github_get(self, path, **kwargs):
        if path.endswith("/actions/workflows"):
            records = [dict(name=name.split(".")[0], path=".github/workflows/" + name, state="active")
                       for name in self.files]
            # GitHub may still list workflows that only exist on other branches.
            records.append(dict(name="Old preview", path=".github/workflows/preview.yml", state="active"))
            return response(dict(workflows=records, total_count=len(records)))
        if "/contents/" in path:
            self.assertEqual(kwargs["params"], {"ref": MERGED})
            if path.endswith("/.github/workflows"):
                return response([dict(path=".github/workflows/" + name, type="file") for name in self.files])
            self.assertEqual(kwargs["headers"]["Accept"], "application/vnd.github.raw+json")
            return httpx.Response(200, content=self.files[path.split("/")[-1]],
                                  request=httpx.Request("GET", "https://api.github.com"))
        return response(self.data[path.split("/")[-1]])

    def saved(self):
        return self.client.get("/desk/projects").json()["projects"][0]["deployWorkflow"]

    def test_auto_setup_from_main_and_offline_disable(self):
        self.files = {
            "website.yml": b"on:\n  pull_request:\n  push:\n    branches: [main, staging]\njobs:\n  coolify: {}",
            "native.yml": b"on: workflow_dispatch\njobs:\n  publish: {}",
            "staging.yml": b"on:\n  pull_request:\n  push:\n    branches: [staging]\njobs:\n  deploy: {}",
        }
        result = self.client.put(SETTINGS, json={"enabled": True}).raise_for_status().json()
        self.assertEqual(result["workflow"], "website.yml")
        self.assertEqual(self.saved(), "website.yml")
        self.api.post.assert_not_called()
        self.api.put.assert_not_called()
        self.api.get.reset_mock()
        self.client.put(SETTINGS, json={"enabled": False}).raise_for_status()
        self.api.get.assert_not_called()
        self.assertIsNone(self.saved())

    def test_publisher_is_selected_automatically_among_checks(self):
        self.files = {
            "checks.yml": b"on: [push, pull_request]\njobs:\n  test: {}",
            "preview.yml": b"on: [push, pull_request]\njobs:\n  deploy-preview: {}",
            "website.yml": WORKFLOW,
        }
        self.client.put(SETTINGS, json={"enabled": True}).raise_for_status()
        self.assertEqual(self.saved(), "website.yml")
        choices = self.client.get(SETTINGS + "/workflows").raise_for_status().json()["choices"]
        self.assertEqual(len(choices), 3)
        self.api.post.assert_not_called()
        self.api.put.assert_not_called()

    def test_ambiguous_workflows_require_a_valid_choice(self):
        self.files["docs.yaml"] = WORKFLOW
        result = self.client.put(SETTINGS, json={"enabled": True})
        self.assertEqual(result.status_code, 409)
        self.assertIsNone(self.saved())
        choices = result.json()["choices"]
        self.assertEqual([c["workflow"] for c in choices], ["check.yml", "docs.yaml"])
        self.assertEqual(self.client.get(SETTINGS + "/workflows").json()["choices"], choices)
        self.files["test.yml"] = b"on: [push, pull_request]\njobs:\n  test: {}"
        self.assertEqual(self.client.put(SETTINGS, json={"enabled": True}).json()["choices"], choices)
        self.client.put(SETTINGS, json={"enabled": True, "workflow": "docs.yaml"}).raise_for_status()
        del self.files["check.yml"]
        for filename, status in [("check.yml", 409), ("preview.yml", 409), ("../docs.yaml", 422)]:
            resp = self.client.put(SETTINGS, json={"enabled": True, "workflow": filename})
            self.assertEqual(resp.status_code, status)
            self.assertEqual(self.saved(), "docs.yaml")

    def test_no_silent_selection_for_checks_or_incompatible_events(self):
        self.files = {"ci.yaml": b"on: [push, pull_request]\njobs:\n  test: {}"}
        result = self.client.put(SETTINGS, json={"enabled": True})
        self.assertEqual(result.status_code, 409)
        self.assertEqual(result.json()["choices"][0]["workflow"], "ci.yaml")
        self.assertIsNone(self.saved())
        for events in ["[pull_request]", "[push]", "{push: {tags: ['v*']}, pull_request: {}}",
                       "{push: {}, pull_request: {branches-ignore: [main]}}",
                       "{push: {branches: ['*', '!main']}, pull_request: {}}",
                       "{push: {}, pull_request: {types: [closed]}}", "bad: ["]:
            with self.subTest(events=events):
                self.files["ci.yaml"] = f"on: {events}\njobs:\n  deploy: {{}}".encode()
                res = self.client.put(SETTINGS, json={"enabled": True, "workflow": "ci.yaml"})
                self.assertEqual(res.status_code, 409)
                self.assertIn("publish updates from main", res.json()["detail"])
                self.assertIsNone(self.saved())

    def test_disabled_workflow_and_merge_rules(self):
        self.repo["allow_merge_commit"] = False
        res = self.client.put(SETTINGS, json={"enabled": True})
        self.assertIn("Allow merge commits", res.json()["detail"])
        self.repo["allow_merge_commit"] = True
        def disabled(path, **kwargs):
            if path.endswith("/actions/workflows"):
                return response(dict(total_count=1, workflows=[
                    dict(name="Deploy", state="disabled_manually", path=".github/workflows/check.yml")]))
            return self.github_get(path, **kwargs)
        self.api.get.side_effect = disabled
        res = self.client.put(SETTINGS, json={"enabled": True})
        self.assertEqual(res.status_code, 409)
        self.assertIn("Open GitHub Actions", res.json()["detail"])
        self.assertIsNone(self.saved())

    def enable(self):
        self.client.put(SETTINGS, json={"enabled": True}).raise_for_status()
        for fid in (1, 2):
            self.post(f"/desk/features/{fid}/decision", dict(status="approved", revision=SHA))
        info = self.client.get(PATH).raise_for_status().json()
        return {key: info[key] for key in ("number", "revision", "snapshot")}

    def test_opt_in_and_owner_only(self):
        self.assertEqual(self.client.get(PATH).status_code, 409)
        headers = {"Authorization": "Bearer " + PUBLISHER}
        self.assertEqual(self.client.get(SETTINGS + "/workflows", headers=headers).status_code, 403)
        self.assertEqual(self.client.put(SETTINGS, headers=headers, json={"enabled": True}).status_code, 403)
        self.assertEqual(self.client.get(PATH, headers=headers).status_code, 403)
        body = self.enable()
        self.assertEqual(self.client.post(PATH, headers=headers, json=body).status_code, 403)
        self.client.put(SETTINGS, json={"enabled": False}).raise_for_status()
        self.post(PATH, body, 409)
        self.api.put.assert_not_called()

    def merged_reviews(self, *pulls):
        pr = dict(number=8, mergedAt="2099-01-01T00:00:00Z", baseRefName="main",
                  headRepository={"nameWithOwner": PROJ["repo"]}, headRefOid=SHA,
                  commits={"nodes": [{"commit": {"oid": SHA}}]})
        nodes = [{**pr, **changes} for changes in pulls] or [pr]
        repo = dict(nameWithOwner=PROJ["repo"], pullRequests={"nodes": nodes})
        self.api.post.return_value = response({"data": {"repository": repo}})
        return self.client.get(MERGED_REVIEWS).raise_for_status().json()["reviews"]

    def test_merged_reviews_are_read_only_and_owner_only(self):
        self.assertEqual(self.client.get(MERGED_REVIEWS).status_code, 409)
        self.enable()
        headers = {"Authorization": "Bearer " + PUBLISHER}
        self.assertEqual(self.client.get(MERGED_REVIEWS, headers=headers).status_code, 403)
        self.api.post.assert_not_called()
        self.assertEqual(self.merged_reviews(), [{"id": 1, "number": 8}])
        self.assertTrue(self.github.call_args.kwargs["read_only"])
        self.api.post.assert_called_once()
        self.assertEqual(self.api.post.call_args.args, ("/graphql",))
        self.assertNotIn("mutation", self.api.post.call_args.kwargs["json"]["query"])
        self.api.put.assert_not_called()
        build = self.client.get("/desk/builds/1").json()
        self.assertFalse(build["merged"])
        self.assertIsNone(build["submitted"])
        self.post("/desk/features/1/decision", dict(status="pending", revision=SHA))
        self.assertEqual(self.merged_reviews(), [])

    def test_explicit_reopen_is_never_hidden_by_a_past_merge(self):
        self.enable()
        with sqlite3.connect(self.app.state.database) as db:
            db.execute("INSERT INTO review_submissions VALUES (1, 'agent')")
        self.post("/desk/builds/1/reopen", dict(revision=SHA))
        self.assertEqual(self.merged_reviews(), [])
        self.api.post.assert_not_called()

    def test_merged_reviews_require_matching_pr_after_review(self):
        self.enable()
        self.assertEqual(self.merged_reviews(
            dict(headRefOid=MERGED), dict(headRepository={"nameWithOwner": "fork/north"}),
            dict(baseRefName="staging"), dict(mergedAt=None), dict(mergedAt="2001-01-01T00:00:00Z")
        ), [])

    def test_merged_reviews_include_earlier_revision_of_reviewed_head(self):
        self.enable()
        head = "f" * 40
        self.post("/desk/builds", fixtures.payload(revision=head))
        for fid in (3, 4):
            self.post(f"/desk/features/{fid}/decision", dict(status="approved", revision=head))
        commits = {"nodes": [{"commit": {"oid": sha}} for sha in (SHA, head)]}
        self.assertCountEqual(self.merged_reviews(dict(headRefOid=head, commits=commits)),
                              [{"id": 1, "number": 8}, {"id": 2, "number": 8}])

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
    def test_missing_installation_shows_the_next_step(self):
        from deployment import github
        from fastapi import HTTPException
        with patch("deployment.jwt.encode", return_value="signed"), patch("deployment.httpx.Client") as factory:
            api = factory.return_value.__enter__.return_value
            api.get.return_value = httpx.Response(404)
            with self.assertRaises(HTTPException) as error:
                with github({"DEPLOY_APP_ID": "12", "DEPLOY_APP_PRIVATE_KEY": "fake"}, PROJ["repo"], setup=True):
                    self.fail("No token should be issued")
            self.assertIn("permission to see " + PROJ["repo"], error.exception.detail)
            self.assertIn("Allow access on GitHub", error.exception.detail)
            api.post.assert_not_called()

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
