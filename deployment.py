"""Reviewer-initiated, revision-bound GitHub merges. Delivery stays in GitHub Actions."""
import json
import re
import time
from contextlib import contextmanager

import httpx
import jwt
from fastapi import Depends, HTTPException
from pydantic import Field, StrictBool

from model import Input, Revision, build_info, digest, now, one


class Settings(Input):
    enabled: StrictBool
    workflow: str = Field(default="check.yml", pattern=r"^[\w-][\w.-]{0,100}\.ya?ml$")


class Confirmation(Input):
    revision: Revision
    number: int = Field(gt=0, strict=True)
    snapshot: str


def require(condition, message):
    if not condition:
        raise HTTPException(409, message)


@contextmanager
def github(config, repo):
    """Use a short-lived installation token restricted to this one repository."""
    require(configured(config), "Configure the deployment GitHub App first.")
    require(bool(repo) and repo.split("/")[-1] not in (".", ".."), "Link a GitHub repository first.")
    t = now()
    try:
        signed = jwt.encode(
            {"iat": t - 60, "exp": t + 480, "iss": config["DEPLOY_APP_ID"]},
            config["DEPLOY_APP_PRIVATE_KEY"].replace("\\n", "\n"), algorithm="RS256",
        )
    except (ValueError, TypeError, jwt.PyJWTError) as exc:
        raise HTTPException(503, "Check the deployment GitHub App key.") from exc
    try:
        with httpx.Client(base_url="https://api.github.com", timeout=8,
                          headers={"Authorization": "Bearer " + signed}) as client:
            installation = client.get(f"/repos/{repo}/installation").raise_for_status().json()
            token = client.post(
                f"/app/installations/{int(installation['id'])}/access_tokens",
                json={"repositories": [repo.split("/")[1]], "permissions": {
                    "contents": "write", "pull_requests": "write", "actions": "read",
                    "checks": "read", "statuses": "read"}},
            ).raise_for_status().json()["token"]
            client.headers["Authorization"] = "Bearer " + token
            yield client
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        message = {
            401: "Check the deployment GitHub App credentials.",
            403: "GitHub denied access. Check app permissions, branch rules and rate limits.",
            404: "Check the app installation, repository, workflow and pull request.",
            405: "GitHub blocked the merge. Check branch protection and required reviews.",
            409: "The PR changed. Review the latest revision before merging.",
            422: "GitHub rejected this request. Check the PR and app permissions.",
        }.get(code, "GitHub could not confirm the request. Check the PR before retrying.")
        raise HTTPException(502, message) from exc
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(502, "GitHub did not confirm the request. Check the PR before retrying.") from exc


def configured(config):
    return bool(config.get("DEPLOY_APP_ID") and config.get("DEPLOY_APP_PRIVATE_KEY"))


def get(client, path, **params):
    return client.get(path, params=params).raise_for_status().json()


def matching(pr, repo, sha):
    base, head = pr["base"], pr["head"]
    return (pr["state"] == "open" and base["ref"] == "main" and head["sha"] == sha
            and all((side.get("repo") or {}).get("full_name", "").lower() == repo.lower()
                    for side in (base, head)))


def pull(client, repo, sha):
    root = f"/repos/{repo}"
    candidates = get(client, f"{root}/commits/{sha}/pulls", per_page=100)
    matches = [pr for pr in candidates if matching(pr, repo, sha)]
    require(len(matches) == 1 and len(candidates) < 100,
            "Expected one open PR from this repository into main at the reviewed commit.")
    pr = get(client, f"{root}/pulls/{int(matches[0]['number'])}")
    require(matching(pr, repo, sha), "The PR changed. Check the reviewed commit.")
    return pr


def checks(client, repo, sha, workflow):
    root = f"/repos/{repo}"
    runs = get(client, f"{root}/actions/workflows/{workflow}/runs", head_sha=sha, per_page=100)
    tests = [r for r in runs["workflow_runs"] if r["head_sha"] == sha and
             r["event"] in ("pull_request", "push")]
    require(tests and runs["total_count"] <= 100 and all(r["conclusion"] == "success" for r in tests),
            "Wait for the configured GitHub workflow to pass on this commit.")
    for run in tests:
        jobs = get(client, f"{root}/actions/runs/{int(run['id'])}/jobs", per_page=100)["jobs"]
        require(any(job["conclusion"] == "success" for job in jobs),
                "The workflow must have a successful job on this revision.")
    checks = get(client, f"{root}/commits/{sha}/check-runs", per_page=100)
    jobs = checks["check_runs"]
    require(len(jobs) == checks["total_count"] and any(j["conclusion"] == "success" for j in jobs)
            and all(j["conclusion"] in ("success", "skipped", "neutral") for j in jobs),
            "GitHub checks are incomplete or failing.")
    status = get(client, f"{root}/commits/{sha}/status")
    require(not status["total_count"] or status["state"] == "success", "Commit statuses must pass.")


def review(db, bid):
    b = build_info(db, bid)
    setting = db.execute("""SELECT d.repo,d.workflow FROM deployment_settings d
                      JOIN projects p ON p.slug=d.project AND p.repo=d.repo WHERE d.project=?""", (b["project"],)).fetchone()
    require(setting, "Enable deployment for this project first.")
    setting = dict(setting)
    require(b["status"] == "approved" and b["features"] and
            all(f["status"] == "approved" for f in b["features"]),
            "Approve every feature of an open review first.")
    require(not any(c["resolved"] is None for f in b["features"] for c in f["comments"]),
            "Resolve all open comments before deployment.")
    require(len(b["revision"]) == 40, "Review a full GitHub commit SHA first.")
    require(not db.execute("SELECT 1 FROM deployment_merges WHERE build=?", (bid,)).fetchone(),
            "This review has already been merged.")
    return {**setting, "revision": b["revision"], "snapshot": digest(json.dumps([setting, b], sort_keys=True))}


def snapshot(current, pr):
    return digest(current["snapshot"] + pr["base"]["sha"])


def merge(client, db, bid, request):
    current = review(db, bid)
    repo, sha = current["repo"], current["revision"]
    require(request.revision == sha,
            "The review changed. Reopen the deployment panel.")
    pr = pull(client, repo, sha)
    require(request.snapshot == snapshot(current, pr) and pr["number"] == request.number,
            "The review or PR changed. Reopen the deployment panel.")
    checks(client, repo, sha, current["workflow"])
    if pr["draft"]:
        result = client.post("/graphql", json={
            "query": """mutation Ready($id: ID!) { markPullRequestReadyForReview(
                input:{pullRequestId:$id}) { pullRequest { isDraft } } }""",
            "variables": {"id": pr["node_id"]},
        }).raise_for_status().json()
        require(not result.get("errors") and
                result["data"]["markPullRequestReadyForReview"]["pullRequest"]["isDraft"] is False,
                "GitHub could not mark the draft ready.")
    path = f"/repos/{repo}/pulls/{request.number}"
    # GitHub recalculates mergeability asynchronously when a draft becomes ready.
    for delay in (0, 0.5, 1, 2):
        if delay:
            time.sleep(delay)
        latest = get(client, path)
        if latest["mergeable"] is not None and latest["mergeable_state"] != "unknown":
            break
    require(matching(latest, repo, sha) and snapshot(current, latest) == request.snapshot
            and not latest["draft"] and latest["mergeable"] is True
            and latest["mergeable_state"] == "clean",
            "GitHub is still checking this PR or a repository rule blocks merging. Check GitHub and retry.")
    if pr["draft"]:
        checks(client, repo, sha, current["workflow"])
    # Serialize the final approval check with reviewer edits and concurrent clicks.
    db.execute("BEGIN IMMEDIATE")
    require(review(db, bid) == current, "The review changed. Reopen the deployment panel.")
    result = client.put(path + "/merge", json={"sha": sha, "merge_method": "merge"}).raise_for_status().json()
    require(result["merged"] is True and re.fullmatch("[0-9a-f]{40}", result["sha"]),
            "GitHub did not confirm the merge. Check the PR.")
    db.execute("INSERT INTO deployment_merges VALUES (?,?,?,?,?,?)",
               (bid, repo, current["workflow"], request.number, result["sha"], now()))
    return {"sha": result["sha"], "number": request.number, "repo": repo}


def progress(client, record):
    repo, workflow, sha = record["repo"], record["workflow"], record["sha"]
    root = f"/repos/{repo}/actions"
    runs = get(client, f"{root}/workflows/{workflow}/runs", head_sha=sha, branch="main", event="push")
    run = next((r for r in runs["workflow_runs"] if r["head_sha"] == sha), None)
    if not run:
        return {"state": "waiting"}
    rid = int(run["id"])
    state = "running"
    if run["status"] == "completed":
        state = "failed"
        if run["conclusion"] == "success":
            jobs = get(client, f"{root}/runs/{rid}/jobs", per_page=100)["jobs"]
            state = "unconfirmed"
            for job in jobs:
                if job["name"] == "deploy":
                    if job["conclusion"] != "success":
                        return {"state": "skipped" if job["conclusion"] == "skipped" else "failed", "run": rid}
                    state = "completed"
                    for step in job.get("steps", []):
                        if step["name"] == "Queue the tested commit in Coolify":
                            state = "queued" if step["conclusion"] == "success" else "skipped"
    return {"state": state, "run": rid}


def register(app, config, owner, database):
    auth = [Depends(owner, scope="function")]
    session = Depends(database, scope="function")

    @app.put("/desk/projects/{slug}/deployment", dependencies=auth)
    def settings(slug: str, item: Settings, db=session):
        repo = one(db, "SELECT repo FROM projects WHERE slug=?", slug)["repo"]
        if item.enabled:
            with github(config, repo) as client:
                root = f"/repos/{repo}"
                info = get(client, root)
                require(info["full_name"].lower() == repo.lower() and info["allow_merge_commit"],
                        "Check repository identity and enable merge commits on GitHub.")
                get(client, root + "/branches/main")
                workflow = get(client, f"{root}/actions/workflows/{item.workflow}")
                require(workflow["state"] == "active", "Enable this GitHub Actions workflow first.")
            db.execute("INSERT OR REPLACE INTO deployment_settings VALUES (?,?,?)",
                       (slug, repo, item.workflow))
        else:
            db.execute("DELETE FROM deployment_settings WHERE project=?", (slug,))
        return {"enabled": item.enabled}

    @app.get("/desk/builds/{bid}/deployment", dependencies=auth)
    def preview(bid: int, db=session):
        record = db.execute("SELECT * FROM deployment_merges WHERE build=?", (bid,)).fetchone()
        if record:
            with github(config, record["repo"]) as client:
                return {**dict(record), **progress(client, record)}
        current = review(db, bid)
        with github(config, current["repo"]) as client:
            pr = pull(client, current["repo"], current["revision"])
            return {**current, "snapshot": snapshot(current, pr), "number": pr["number"], "title": pr["title"], "draft": pr["draft"]}

    @app.post("/desk/builds/{bid}/deployment", dependencies=auth)
    def deploy(bid: int, item: Confirmation, db=session):
        with github(config, review(db, bid)["repo"]) as client:
            return merge(client, db, bid, item)
