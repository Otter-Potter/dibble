"""Reviewer-initiated, revision-bound GitHub merges. Delivery stays in GitHub Actions."""
import json
import re
import time
from contextlib import contextmanager
from datetime import datetime
from fnmatch import fnmatchcase

import httpx
import jwt
import yaml
from fastapi import Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import Field, StrictBool

from model import Input, Revision, build_info, digest, now, one

WORKFLOW_FILE = r"^[\w-][\w. -]{0,100}\.ya?ml$"


class Settings(Input):
    enabled: StrictBool
    workflow: str | None = Field(default=None, pattern=WORKFLOW_FILE)


class Confirmation(Input):
    revision: Revision
    number: int = Field(gt=0, strict=True)
    snapshot: str


def require(condition, message):
    if not condition:
        raise HTTPException(409, message)


@contextmanager
def github(config, repo, *, setup=False, read_only=False):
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
            installation = client.get(f"/repos/{repo}/installation")
            if installation.status_code == 404:
                raise HTTPException(502, f"Dibble needs permission to see {repo}. Allow access on GitHub, then try again.")
            installation = installation.raise_for_status().json()
            permissions = {"contents": "read", "pull_requests": "read"} if read_only else {
                "contents": "write", "pull_requests": "write", "actions": "read",
                "checks": "read", "statuses": "read"}
            token = client.post(
                f"/app/installations/{int(installation['id'])}/access_tokens",
                json={"repositories": [repo.split("/")[1]], "permissions": permissions},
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
        if setup:
            message = {
                401: "Dibble couldn’t sign in to GitHub. Ask your administrator to reconnect it.",
                403: "GitHub blocked the check. Make sure Dibble can read this project and its GitHub Actions.",
                404: f"Dibble couldn’t find {repo} or its GitHub Actions. Check access on GitHub, then try again.",
                422: "Accept Dibble’s permission request on GitHub, then try again.",
            }.get(code, "GitHub couldn’t check this project. Try again in a moment.")
        raise HTTPException(502, message) from exc
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(502, "GitHub did not confirm the request. Check GitHub before retrying.") from exc


def configured(config):
    return bool(config.get("DEPLOY_APP_ID") and config.get("DEPLOY_APP_PRIVATE_KEY"))


def get(client, path, **params):
    return client.get(path, params=params).raise_for_status().json()


def targets_main(filters, event):
    if not filters:
        return True
    if not isinstance(filters, dict):
        return False
    if event == "pull_request" and "types" in filters:
        if not {"opened", "synchronize", "reopened"}.intersection(filters["types"]):
            return False
    branches = filters.get("branches")
    if branches is None:
        if event == "push" and "branches-ignore" not in filters and ("tags" in filters or "tags-ignore" in filters):
            return False
        return not any(fnmatchcase("main", pattern) for pattern in filters.get("branches-ignore", []))
    # GitHub evaluates negative and positive branch patterns in order.
    matches = False
    for pattern in branches:
        if fnmatchcase("main", pattern.removeprefix("!")):
            matches = not pattern.startswith("!")
    return matches


def inspect_workflow(content):
    """Return None for incompatible triggers, otherwise whether a deployment job is apparent."""
    # BaseLoader treats "on" as a string, never as YAML 1.1's boolean True.
    try:
        doc = yaml.load(content, Loader=yaml.BaseLoader)
        events = doc["on"]
        if isinstance(events, list):
            events = dict.fromkeys(events)
        if not isinstance(events, dict) or not doc.get("jobs"):
            return None
        for event in ("pull_request", "push"):
            if event not in events or not targets_main(events[event], event):
                return None
        # A test-only workflow can have the very same triggers. When uncertain,
        # let the reviewer identify the publisher rather than silently choosing it.
        for key, job in doc["jobs"].items():
            label = (key + " " + job.get("name", "")).replace("_", " ").lower()
            if (re.search(r"\b(deploy|deployment|publish|release|coolify)\b", label)
                    and not re.search(r"\b(preview|staging|dry-run)\b", label)):
                return True
        return False
    except (yaml.YAMLError, AttributeError, TypeError, KeyError, RecursionError):
        return None


def workflow_choices(client, repo, selected=None):
    root = f"/repos/{repo}"
    info = get(client, root)
    require(info["full_name"].lower() == repo.lower(), "Check the linked repository in GitHub.")
    require(info["allow_merge_commit"], "Turn on Allow merge commits in GitHub repository settings, then save again.")
    branch = client.get(root + "/branches/main")
    require(branch.status_code != 404, "Create the main branch in GitHub before enabling deployment.")
    ref = branch.raise_for_status().json()["commit"]["sha"]
    # Actions can list old workflows and workflows from other branches.
    folder = client.get(root + "/contents/.github/workflows", params={"ref": ref})
    require(folder.status_code != 404, "This project needs a way to publish updates. Ask your developer to set up GitHub Actions.")
    files = {f["path"] for f in folder.raise_for_status().json() if f["type"] == "file"}
    active = {}
    for page in range(1, 11):
        result = get(client, root + "/actions/workflows", per_page=100, page=page)
        for item in result["workflows"]:
            filename = item["path"].removeprefix(".github/workflows/")
            if (item["state"] == "active" and item["path"] in files
                    and re.fullmatch(WORKFLOW_FILE, filename)):
                active[filename] = {"name": item["name"], "workflow": filename}
        if page * 100 >= result["total_count"]:
            break
    else:
        raise HTTPException(409, "Too many GitHub workflows to check. Remove unused workflows and try again.")
    require(active, "No publishing options are active. Open GitHub Actions and enable publishing, then try again.")
    if selected:
        require(selected in active, "This option is no longer available. Choose another way to publish.")
    elif len(active) > 20:
        # Bound GitHub requests for large repositories. Check the chosen file on save.
        return list(active.values())
    choices = []
    candidates = [active[selected]] if selected else active.values()
    for candidate in candidates:
        path = root + "/contents/.github/workflows/" + candidate["workflow"]
        raw = client.get(path, params={"ref": ref}, headers={"Accept": "application/vnd.github.raw+json"})
        content = raw.raise_for_status().content
        if len(content) <= 512 * 1024:
            deploys = inspect_workflow(content)
            if deploys is not None:
                choices.append({**candidate, "suggested": deploys})
    require(choices, "Ask your developer to set up GitHub Actions to check pull requests and publish updates from main.")
    return choices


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


def recent_merges(client, repo):
    # Query only repository metadata. Review text and even candidate SHAs stay local.
    owner, name = repo.split("/")
    result = client.post("/graphql", json={
        "query": """query($owner:String!, $name:String!) {
          repository(owner:$owner, name:$name) {
            nameWithOwner
            pullRequests(first:30, states:[MERGED], baseRefName:"main",
                         orderBy:{field:UPDATED_AT,direction:DESC}) {
              nodes { number mergedAt baseRefName headRefOid headRepository { nameWithOwner }
                      commits(last:100) { nodes { commit { oid } } } }
            }
          }
        }""",
        "variables": {"owner": owner, "name": name},
    }).raise_for_status().json()
    repository = (result.get("data") or {}).get("repository")
    require(not result.get("errors") and repository and repository["nameWithOwner"].lower() == repo.lower(),
            "GitHub could not verify this repository.")
    return [pr for pr in repository["pullRequests"]["nodes"]
            if pr["mergedAt"] and pr["baseRefName"] == "main" and
            (pr.get("headRepository") or {}).get("nameWithOwner", "").lower() == repo.lower()]


def completed_revisions(db, slug):
    # Never hide an unfinished review or one deliberately reopened after sharing.
    return {row["revision"]: row for row in db.execute("""
        SELECT b.id,b.revision,MAX(d.created) decided,
            NOT b.archived AND NOT b.merged AND b.released IS NULL AND NOT EXISTS
              (SELECT 1 FROM review_submissions WHERE build=b.id) AS outstanding
        FROM reviewer_builds b JOIN features f ON f.build=b.id
        LEFT JOIN decisions d ON d.id=(SELECT MAX(id) FROM decisions WHERE feature=f.id)
        WHERE b.project=? AND length(b.revision)=40
        GROUP BY b.id HAVING MIN(COALESCE(d.status != 'pending',0))=1""", (slug,))}


def register(app, config, owner, database):
    auth = [Depends(owner, scope="function")]
    session = Depends(database, scope="function")
    merge_cache = {}

    @app.get("/desk/projects/{slug}/merged-reviews", dependencies=auth)
    def merged_reviews(slug: str, db=session):
        setting = db.execute("""SELECT d.repo FROM deployment_settings d JOIN projects p
            ON p.slug=d.project AND p.repo=d.repo WHERE p.slug=?""", (slug,)).fetchone()
        require(setting, "Enable deployment for this project first.")
        completed = completed_revisions(db, slug)
        candidates = {sha: row for sha, row in completed.items() if row["outstanding"]}
        if not candidates:
            return {"reviews": []}
        repo = setting["repo"]
        expiry, pulls = merge_cache.get(repo, (0, []))
        if time.monotonic() >= expiry:
            with github(config, repo, read_only=True) as client:
                pulls = recent_merges(client, repo)
            merge_cache[repo] = (time.monotonic() + 300, pulls)
        # Historical shares may have no receipt. Only group earlier revisions
        # with a verified final head in this project and the same merged PR.
        matches = {}
        for pr in pulls:
            merged = datetime.fromisoformat(pr["mergedAt"]).timestamp()
            head = completed.get(pr["headRefOid"])
            if not head or head["decided"] > merged:
                continue
            revisions = {node["commit"]["oid"] for node in pr["commits"]["nodes"]}
            revisions.add(pr["headRefOid"])
            for sha in candidates.keys() & revisions:
                if candidates[sha]["decided"] <= merged:
                    matches.setdefault(candidates[sha]["id"], pr["number"])
        return {"reviews": [{"id": bid, "number": number} for bid, number in matches.items()]}

    @app.get("/desk/projects/{slug}/deployment/workflows", dependencies=auth)
    def workflows(slug: str, db=session):
        repo = one(db, "SELECT repo FROM projects WHERE slug=?", slug)["repo"]
        with github(config, repo, setup=True) as client:
            return {"choices": workflow_choices(client, repo)}

    @app.put("/desk/projects/{slug}/deployment", dependencies=auth)
    def settings(slug: str, item: Settings, db=session):
        repo = one(db, "SELECT repo FROM projects WHERE slug=?", slug)["repo"]
        if not item.enabled:
            db.execute("DELETE FROM deployment_settings WHERE project=?", (slug,))
            return {"enabled": False}
        with github(config, repo, setup=True) as client:
            choices = workflow_choices(client, repo, item.workflow)
        if not item.workflow:
            # Ignore checks-only matches when a publisher is available. The
            # manual picker still offers all compatible workflows as overrides.
            publishers = [c for c in choices if c.get("suggested")]
            if len(publishers) != 1:
                detail = ("Choose what you publish so Dibble can track it after you approve." if publishers else
                          "Dibble found tests but couldn’t tell what publishes your project. Only choose an option if you’re sure.")
                return JSONResponse({"detail": detail, "choices": publishers or choices}, status_code=409)
            choices = publishers
        db.execute("INSERT OR REPLACE INTO deployment_settings VALUES (?,?,?)",
                   (slug, repo, choices[0]["workflow"]))
        return {"enabled": True, **choices[0]}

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
