"""Dibble. Self-hosted entry point with an explicit reviewer owner allowlist."""

import asyncio
import base64
import hashlib
import html
import json
import os
import secrets
import sqlite3
from contextlib import asynccontextmanager, closing
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx
import deployment
from reviewer_auth import PROVIDERS, RepositoryAccess, configured, identity
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.routing import Route

from agent_auth import AccessUpdate, Consent, connections, consent_screen
from agent_auth import decide as grant_consent
from agent_tools import server
from model import (
    ROOT,
    Build,
    Comment,
    CommentEdit,
    Decision,
    Project,
    Release,
    Resolve,
    build_info,
    check_url,
    connect,
    digest,
    insert_build,
    now,
    one,
    report,
    rows,
    summaries,
)
from onboarding import setup_bundle, setup_info, skill_bundle

COOKIE = "__Host-review"
FLOW = "__Host-review-start"
AGENT = "__Host-review-agent"
VERIFIER = "__Host-review-verifier"
MAX_BODY = 48_000_000


def problem(status, detail):
    return JSONResponse({"detail": detail}, status_code=status)


def pull_body(build, base, text):
    # Keep user Markdown, mentions and remote images inert on GitHub.
    safe = html.escape(text, quote=False).replace("@", "@\u200b")
    return (f"## Dibble review · {build['revision']}\n\n"
            f"[Open private review]({base}/review/?build={build['id']})\n\n<pre>{safe}</pre>")


def migrate_exports(db, base):
    # Legacy PR exports survive edits. Only a matching report counts as submitted.
    pending = rows(db, """SELECT DISTINCT build FROM pr_exports
                          WHERE build NOT IN (SELECT build FROM review_submissions)""")
    for row in pending:
        bid = row["build"]
        build = build_info(db, bid)
        body = pull_body(build, base, report(build, base))
        exports = rows(db, "SELECT repo,snapshot FROM pr_exports WHERE build=?", bid)
        matched = any(digest(r["repo"] + body) == r["snapshot"] for r in exports)
        db.execute("INSERT OR IGNORE INTO review_submissions VALUES (?,?)", (bid, "pull" if matched else None))


def create(directory=None, *, cloud=False, settings=None):
    config = os.environ if settings is None else settings
    base = config.get("REVIEW_URL", "").rstrip("/")
    logins = {} if cloud else configured(config)
    providers = {name: login for name, login in logins.items() if login.owners}
    repositories = RepositoryAccess()

    async def expire_accounts():
        while True:
            await asyncio.sleep(60)
            repositories.expire(now())

    reviewers = {f"owner:{name}:{uid}" for name, login in logins.items() for uid in login.owners}
    publisher = config.get("PUBLISHER_TOKEN", "")
    github = config.get("REVIEW_GITHUB_TOKEN", "")
    if not base or urlsplit(check_url(base)).path or urlsplit(base).query or urlsplit(base).fragment:
        raise RuntimeError("Configure REVIEW_URL as the HTTPS origin of your review site.")
    if publisher and len(publisher) < 32:
        raise RuntimeError("Use a randomly generated publisher token with at least 32 characters.")
    directory = Path(directory or config.get("DATA_DIR", ROOT / "data"))
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / "desk.sqlite3"
    with closing(connect(path)) as db:
        db.executescript((ROOT / "schema.sql").read_text())
        with db:
            migrate_exports(db, base)
    mcp = server(path, base, cloud=cloud)
    agent_app = mcp.streamable_http_app()
    local_client = config.get("LOCAL_CLIENT", "the preconfigured review.py") if cloud else ""

    @asynccontextmanager
    async def lifespan(_app):
        async with mcp.session_manager.run():
            async with asyncio.TaskGroup() as tasks:
                expiry = tasks.create_task(expire_accounts())
                try:
                    yield
                finally:
                    expiry.cancel()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.database = path
    app.state.origin = base

    def database():
        with closing(connect(path)) as db:
            with db:
                yield db

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        err = exc.errors()[0]
        return problem(422, " · ".join(str(x) for x in err["loc"][1:]) + " " + err["msg"])

    @app.exception_handler(sqlite3.IntegrityError)
    async def conflict(request, exc):
        return problem(409, "This project or revision already exists. Refresh the list.")

    @app.middleware("http")
    async def guard(request, call_next):
        url = request.url.path
        write = request.method not in ("GET", "HEAD")
        if not cloud and url in ("/token", "/register", "/authorize", "/revoke") and write:
            length = request.headers.get("content-length", "")
            if not length.isdecimal() or len(length) > 8 or int(length) > 32_000:
                return problem(413, "Keep this request under 32 KB.")
            if url == "/token":
                from urllib.parse import parse_qs

                if not request.headers.get("content-type", "").startswith(
                    "application/x-www-form-urlencoded"
                ):
                    return problem(415, "Use URL-encoded form data.")
                params = parse_qs((await request.body()).decode(errors="replace"))
                if "resource" in params and params["resource"] != [base + "/mcp"]:
                    return JSONResponse({"error": "invalid_target"}, status_code=400)
        if write and (url.startswith("/desk/") or url == "/logout"):
            length = request.headers.get("content-length", "0" if request.method == "DELETE" else "")
            if not length.isdecimal() or len(length) > 9 or int(length) > MAX_BODY:
                return problem(413, "Keep the request under 48 MB.")
            if request.headers.get("x-review") != "1":
                return problem(403, "Request verification failed.")
            if (
                request.headers.get("origin", base) != base
                or request.headers.get("sec-fetch-site") == "cross-site"
            ):
                return problem(403, "Use the same site to submit your review.")
        result = await call_next(request)
        if url.startswith(
            (
                "/review",
                "/desk/",
                "/auth/",
                "/logout",
                "/connect/",
                "/authorize",
                "/token",
                "/register",
                "/revoke",
                "/mcp",
            )
        ):
            result.headers["Cache-Control"] = "private, no-store"
            result.headers["Referrer-Policy"] = "no-referrer"
            result.headers["X-Content-Type-Options"] = "nosniff"
            result.headers["X-Robots-Tag"] = "noindex, nofollow"
            result.headers["Content-Security-Policy"] = (
                "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
                "form-action 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'"
            )
        return result

    def session(db, request):
        if cloud:
            return True  # Only the separate, private Cloud launcher supplies this argument.
        value = request.cookies.get(COOKIE, "")
        row = value and db.execute(
            "SELECT kind FROM sessions WHERE digest=? AND expiry>?", (digest(value), now())
        ).fetchone()
        return bool(row and row["kind"] in reviewers)

    def auth(request: Request, db=Depends(database, scope="function")):
        bearer = request.headers.get("authorization", "")
        if bearer:
            if bearer.startswith("Bearer "):
                token = bearer[7:]
                if publisher and secrets.compare_digest(publisher.encode(), token.encode()):
                    return "*"
                row = db.execute(
                    "SELECT slug FROM projects WHERE keyhash=?", (digest(token),)
                ).fetchone()
                if row:
                    return row[0]
        elif session(db, request):
            return "owner:"
        raise HTTPException(401, "Sign in to continue or check the project key.")

    def owner(scope=Depends(auth, scope="function")):
        if scope != "owner:":
            raise HTTPException(403, "Only the reviewer can do that.")

    def permit(scope, slug):
        if scope not in ("owner:", "*", slug):
            raise HTTPException(403, "This key belongs to a different project.")

    def build_for(db, scope, bid):
        permit(scope, one(db, "SELECT project FROM builds WHERE id=?", bid)["project"])
        return build_info(db, bid)

    def mutable(db, feature):
        db.execute("BEGIN IMMEDIATE")
        b = one(db, "SELECT b.* FROM features f JOIN reviewer_builds b ON b.id=f.build WHERE f.id=?", feature)
        if locked(b):
            raise HTTPException(409, "This review is read only. Refresh to view its history.")
        return b

    def review_state(db, bid):
        b = one(db, "SELECT revision,released,archived,submitted,merged FROM reviewer_builds WHERE id=?", bid)
        b["merged"] = bool(b["merged"])
        return b

    def locked(b):
        return b["released"] or b["archived"] or b["merged"] or b["submitted"]

    @app.get("/health")
    def health():
        return {"ok": True}

    if not cloud:

        @app.get("/")
        def main():
            return RedirectResponse("/review/")

    def chooser(agent=""):
        query = "?" + html.escape(urlencode({"agent": agent})) if agent else ""
        links = [
            f'<a class="btn primary" href="/auth/{name}{query}">Sign in with {PROVIDERS[name].label}</a>'
            for name in providers
        ]
        template = (ROOT / "web/login.html").read_text()
        return Response(template.replace("<!-- providers -->", "".join(links)), media_type="text/html")

    @app.get("/review/")
    def home(request: Request, db=Depends(database, scope="function")):
        if not session(db, request):
            return chooser()
        return FileResponse(ROOT / "web/index.html")

    def login(provider: str, agent: str = "", db=Depends(database, scope="function")):
        if cloud:
            return RedirectResponse("/review/")
        if provider not in providers:
            raise HTTPException(404, "Sign-in unavailable.")
        return start(provider, agent, db, "flow:" + provider)

    @app.post("/desk/github/connect", dependencies=[Depends(owner, scope="function")])
    def link(request: Request, private: bool = False, db=Depends(database, scope="function")):
        if "github" not in logins:
            raise HTTPException(404, "GitHub is unavailable.")
        mode = "private" if private else "public"
        return start("github", "", db, f"link:{mode}:" + digest(request.cookies[COOKIE]))

    @app.get("/desk/github/repos", dependencies=[Depends(owner, scope="function")])
    def repo_page(request: Request, page: int = 1):
        if cloud or page < 1 or page > 10000:
            raise HTTPException(400, "Invalid repository request.")
        return repositories.list_page(digest(request.cookies[COOKIE]), page, now())

    @app.delete("/desk/github/connect", dependencies=[Depends(owner, scope="function")])
    def unlink(request: Request):
        repositories.forget(digest(request.cookies.get(COOKIE, "")))
        return {"ok": True}

    def start(provider, agent, db, kind):
        if provider not in logins:
            raise HTTPException(404, "Sign-in unavailable.")
        spec = PROVIDERS[provider]
        state = secrets.token_urlsafe(32)
        db.execute("DELETE FROM sessions WHERE expiry<=?", (now(),))
        db.execute("INSERT INTO sessions VALUES (?,?,?)",
                   (digest(state), now() + 600, kind))
        params = dict(client_id=logins[provider].client, redirect_uri=base + spec.callback,
                      response_type="code", state=state)
        if spec.scope:
            params["scope"] = spec.scope
        if kind.startswith("link:private:"):
            params["scope"] = "repo"
        verifier = None
        if provider in ("github", "google"):
            verifier = secrets.token_urlsafe(48)
            challenge = hashlib.sha256(verifier.encode()).digest()
            params.update(code_challenge=base64.urlsafe_b64encode(challenge).decode().rstrip("="),
                          code_challenge_method="S256")
        url = spec.authorize + "?" + urlencode(params)
        result = JSONResponse({"url": url}) if kind.startswith("link:") else RedirectResponse(url)
        if verifier:
            result.set_cookie(VERIFIER, verifier, secure=True, httponly=True, samesite="lax", max_age=600)
        if (
            agent
            and len(agent) == 48
            and all(c.isalnum() or c in "-_" for c in agent)
            and agent.isascii()
        ):
            result.set_cookie(AGENT, agent, secure=True, httponly=True, samesite="lax", max_age=600)
        else:
            result.delete_cookie(AGENT, secure=True, httponly=True)
        result.set_cookie(FLOW, state, secure=True, httponly=True, samesite="lax", max_age=600)
        return result

    @app.get("/auth/{provider}/return")
    @app.get("/auth/return")
    def finish(
        request: Request, code: str = "", state: str = "", db=Depends(database, scope="function")
    ):
        provider = request.path_params.get("provider", "discord")
        key = digest(request.cookies.get(COOKIE, ""))
        verifier = request.cookies.get(VERIFIER) if provider != "discord" else None
        if (
            provider not in logins
            or request.url.path != PROVIDERS[provider].callback
            or (provider != "discord" and not verifier)
            or not state
            or state != request.cookies.get(FLOW)
        ):
            raise HTTPException(403, "This sign-in has expired. Go back and sign in again.")
        flow = db.execute(
            "DELETE FROM sessions WHERE digest=? AND expiry>? AND (kind=? OR kind IN (?,?)) RETURNING kind",
            (digest(state), now(), "flow:" + provider,
             "link:public:" + key if provider == "github" else "",
             "link:private:" + key if provider == "github" else ""),
        ).fetchone()
        db.commit()
        if not flow:
            raise HTTPException(403, "This sign-in has expired. Go back and sign in again.")
        linking = flow["kind"].startswith("link:")
        if linking and not session(db, request):
            raise HTTPException(403, "Sign in again before connecting GitHub.")
        private = flow["kind"].startswith("link:private:")
        try:
            if not code:
                raise ValueError
            uid, account = identity(provider, logins[provider], code, base, verifier, private=private)
        except (KeyError, TypeError, ValueError, AttributeError, httpx.HTTPError):
            if linking:
                return RedirectResponse("/review/?add=cancelled")
            raise HTTPException(403, "Could not verify this account. Please sign in again.") from None
        if linking:
            repositories.remember(key, account, now())
            result = RedirectResponse("/review/?add=github")
            result.delete_cookie(VERIFIER, secure=True, httponly=True)
            result.delete_cookie(FLOW, secure=True, httponly=True)
            return result
        if uid not in logins[provider].owners:
            raise HTTPException(403, "This account does not have review access.")
        value = secrets.token_urlsafe(36)
        db.execute("INSERT INTO sessions VALUES (?,?,?)",
                   (digest(value), now() + 86400 * 7, f"owner:{provider}:{uid}"))
        if account:
            repositories.remember(digest(value), account, now())
        ticket = request.cookies.get(AGENT)
        result = RedirectResponse(
            "/connect/allow?" + urlencode({"ticket": ticket}) if ticket else "/review/"
        )
        result.delete_cookie(AGENT, secure=True, httponly=True)
        result.delete_cookie(VERIFIER, secure=True, httponly=True)
        result.delete_cookie(FLOW, secure=True, httponly=True)
        result.set_cookie(COOKIE, value, secure=True, httponly=True, samesite="lax", max_age=86400 * 7)
        return result

    app.get("/auth/{provider}")(login)

    @app.post("/logout", dependencies=[Depends(owner, scope="function")])
    def logout(request: Request, db=Depends(database, scope="function")):
        db.execute("DELETE FROM sessions WHERE digest=?", (digest(request.cookies.get(COOKIE, "")),))
        repositories.forget(digest(request.cookies.get(COOKIE, "")))
        result = JSONResponse({"ok": True})
        result.delete_cookie(COOKIE, secure=True, httponly=True)
        return result

    @app.get("/desk/projects")
    def listing(db=Depends(database, scope="function"), scope=Depends(auth, scope="function")):
        projects = rows(
            db,
            """SELECT slug,name,repo,target,created,keyhash IS NOT NULL AS connected
                               FROM projects WHERE slug=? OR ? IN ('owner:','*') ORDER BY created DESC, name""",
            scope,
            scope,
        )
        for p in projects:
            p["builds"] = summaries(db, p["slug"], reviewer=scope == "owner:")
            if scope == "owner:" and not cloud:
                setting = db.execute("SELECT workflow FROM deployment_settings WHERE project=? AND repo=?",
                                     (p["slug"], p["repo"])).fetchone()
                p["deployWorkflow"] = setting[0] if setting else None
        return {"projects": projects, "github": bool(github), "cloud": cloud, "origin": base,
                "deployConfigured": scope == "owner:" and not cloud and deployment.configured(config),
                "githubPicker": "github" in logins and scope == "owner:"}

    @app.post("/desk/projects")
    def add(p: Project, db=Depends(database, scope="function"), scope=Depends(auth, scope="function")):
        if scope not in ("owner:", "*"):
            raise HTTPException(403, "A project key cannot register other projects.")
        db.execute(
            "INSERT INTO projects(slug,name,repo,target,created) VALUES (?,?,?,?,?)",
            (p.slug, p.name, p.repo, p.target, now()),
        )
        return {"slug": p.slug, "url": base + "/review/?project=" + p.slug}

    @app.post("/desk/projects/{slug}/key", dependencies=[Depends(owner, scope="function")])
    def issue(slug: str, db=Depends(database, scope="function")):
        one(db, "SELECT slug FROM projects WHERE slug=?", slug)
        token = secrets.token_urlsafe(36)
        db.execute("UPDATE projects SET keyhash=? WHERE slug=?", (digest(token), slug))
        return {"token": token}

    @app.delete("/desk/projects/{slug}/key", dependencies=[Depends(owner, scope="function")])
    def revoke(slug: str, db=Depends(database, scope="function")):
        db.execute("UPDATE projects SET keyhash=NULL WHERE slug=?", (slug,))
        return {"ok": True}

    @app.post("/desk/builds")
    def publish(
        item: Build, db=Depends(database, scope="function"), scope=Depends(auth, scope="function")
    ):
        permit(scope, item.project)
        bid = insert_build(db, item)
        return {"id": bid, "url": f"{base}/review/?build={bid}", "revision": item.revision}

    @app.get("/desk/builds/{bid}")
    def get_build(
        bid: int, db=Depends(database, scope="function"), scope=Depends(auth, scope="function")
    ):
        db.execute("BEGIN")
        b = build_for(db, scope, bid)
        if scope == "owner:":
            b.update(review_state(db, bid))
        return {**b, "report": report(b, base)}

    @app.get("/desk/images/{iid}")
    def image(iid: int, db=Depends(database, scope="function"), scope=Depends(auth, scope="function")):
        info = one(
            db,
            """SELECT b.project FROM images i JOIN features f ON f.id=i.feature
                        JOIN builds b ON f.build=b.id WHERE i.id=?""",
            iid,
        )
        permit(scope, info["project"])
        return Response(
            one(db, "SELECT content FROM images WHERE id=?", iid)["content"], media_type="image/png"
        )

    @app.post("/desk/features/{fid}/comments", dependencies=[Depends(owner, scope="function")])
    def comment(fid: int, item: Comment, db=Depends(database, scope="function")):
        b = mutable(db, fid)
        if item.image is not None:
            one(db, "SELECT id FROM images WHERE id=? AND feature=? AND prior=0", item.image, fid)
        elif item.mark:
            raise HTTPException(422, "A mark needs a screenshot.")
        cursor = db.execute(
            "INSERT INTO comments(feature,image,mark,message,created) VALUES(?,?,?,?,?)",
            (fid, item.image, item.mark.model_dump_json() if item.mark else None, item.message, now()),
        )
        return {"id": cursor.lastrowid, "build": b["id"]}

    @app.patch("/desk/comments/{cid}", dependencies=[Depends(owner, scope="function")])
    def edit_comment(cid: int, item: CommentEdit, db=Depends(database, scope="function")):
        fid = one(db, "SELECT feature FROM comments WHERE id=?", cid)["feature"]
        mutable(db, fid)
        previous = one(db, "SELECT message FROM comments WHERE id=?", cid)["message"]
        version = one(db, "SELECT count(*) AS n FROM comment_edits WHERE comment=?", cid)["n"]
        if version != item.version:
            raise HTTPException(409, "This comment changed. Copy your draft and refresh before editing.")
        if previous != item.message:
            db.execute(
                "INSERT INTO comment_edits(comment,version,message,edited) VALUES(?,?,?,?)",
                (cid, version, previous, now()),
            )
            db.execute("UPDATE comments SET message=? WHERE id=?", (item.message, cid))
            version += 1
        return {"id": cid, "version": version}

    @app.get("/desk/comments/{cid}/history", dependencies=[Depends(owner, scope="function")])
    def comment_history(cid: int, db=Depends(database, scope="function")):
        one(db, "SELECT id FROM comments WHERE id=?", cid)
        return rows(db, "SELECT message,edited FROM comment_edits WHERE comment=? ORDER BY version DESC", cid)

    @app.post("/desk/comments/{cid}", dependencies=[Depends(owner, scope="function")])
    def resolve(cid: int, item: Resolve, db=Depends(database, scope="function")):
        fid = one(db, "SELECT feature FROM comments WHERE id=?", cid)["feature"]
        mutable(db, fid)
        db.execute("UPDATE comments SET resolved=? WHERE id=?", (now() if item.resolved else None, cid))
        return {"id": cid}

    @app.post("/desk/features/{fid}/decision", dependencies=[Depends(owner, scope="function")])
    def decide(fid: int, item: Decision, db=Depends(database, scope="function")):
        b = mutable(db, fid)
        if b["revision"] != item.revision:
            raise HTTPException(409, "This revision does not match the one you viewed.")
        if (
            item.status in ("rejected", "changes")
            and not item.message
            and not db.execute(
                "SELECT 1 FROM comments WHERE feature=? AND resolved IS NULL", (fid,)
            ).fetchone()
        ):
            raise HTTPException(422, "Leave a note or a pin so your agent knows what to change.")
        db.execute(
            "INSERT INTO decisions(feature,status,message,created) VALUES (?,?,?,?)",
            (fid, item.status, item.message, now()),
        )
        return {"status": item.status, "revision": b["revision"]}

    @app.post("/desk/builds/{bid}/released", dependencies=[Depends(owner, scope="function")])
    def release(bid: int, item: Release, db=Depends(database, scope="function")):
        db.execute("BEGIN IMMEDIATE")
        b = build_info(db, bid)
        if item.revision != b["revision"] or b["status"] != "approved":
            raise HTTPException(409, "Approve every feature of this exact build first.")
        db.execute("UPDATE builds SET released=? WHERE id=?", (now(), bid))
        return {"status": "released"}

    @app.post("/desk/builds/{bid}/reopen", dependencies=[Depends(owner, scope="function")])
    def reopen(bid: int, item: Release, db=Depends(database, scope="function")):
        db.execute("BEGIN IMMEDIATE")
        b = review_state(db, bid)
        if (b["revision"] != item.revision or not b["submitted"] or
                b["released"] or b["archived"] or b["merged"]):
            raise HTTPException(409, "This review cannot be reopened.")
        db.execute("DELETE FROM agent_shares WHERE build=?", (bid,))
        db.execute("UPDATE review_submissions SET via=NULL WHERE build=?", (bid,))
        return {"submitted": None}

    def record_submission(db, bid, via):
        db.execute("INSERT OR REPLACE INTO review_submissions(build,via) VALUES (?,?)", (bid, via))

    def share_options(db, bid, state):
        if locked(state) and not state["submitted"]:
            raise HTTPException(409, "This review is already closed.")
        b = build_info(db, bid)
        if b["archived"] or not b["features"] or any(
            f["status"] not in ("approved", "changes", "rejected") for f in b["features"]
        ):
            raise HTTPException(409, "Record a decision for every feature before sharing.")
        receipts = {r["connection"]: dict(r) for r in db.execute(
            "SELECT connection,shared_at,fetched_at FROM agent_shares WHERE build=?", (bid,)
        )}
        agents = [
            {**{key: c[key] for key in ("id", "label", "callback", "created")}, **receipts.get(c["id"], {})}
            for c in connections(db, b["project"])
            if not locked(state) or c["id"] in receipts
        ]
        return {"agents": agents, "submitted": state["submitted"], "snapshot": digest(json.dumps(b, sort_keys=True)),
                "version": b["version"], "revision": b["revision"], "status": b["status"],
                "features": [{"title": f["title"], "status": f["status"]} for f in b["features"]]}

    @app.get("/desk/builds/{bid}/share", dependencies=[Depends(owner, scope="function")])
    def share_preview(bid: int, db=Depends(database, scope="function")):
        db.execute("BEGIN")
        return share_options(db, bid, review_state(db, bid))

    @app.post("/desk/builds/{bid}/share/{cid}/{snapshot}", dependencies=[Depends(owner, scope="function")])
    def share_agent(bid: int, cid: int, snapshot: str, db=Depends(database, scope="function")):
        db.execute("BEGIN IMMEDIATE")
        state = review_state(db, bid)
        current = share_options(db, bid, state)
        if snapshot != current["snapshot"]:
            raise HTTPException(409, "Feedback changed. Reopen Share review to check the latest version.")
        if any(c["id"] == cid and c.get("shared_at") for c in current["agents"]):
            return current
        if locked(state):
            raise HTTPException(409, "This review is already closed.")
        if not any(c["id"] == cid for c in current["agents"]):
            raise HTTPException(403, "This agent no longer has access to the project.")
        db.execute("INSERT INTO agent_shares(connection,build,shared_at) VALUES (?,?,?)",
                   (cid, bid, now()))
        record_submission(db, bid, "agent")
        return share_options(db, bid, review_state(db, bid))

    def review_snapshot(db, bid):
        b = build_info(db, bid)
        repo = one(db, "SELECT repo FROM projects WHERE slug=?", b["project"])["repo"]
        if not github or not repo or len(b["revision"]) != 40:
            raise HTTPException(409, "Configure GitHub export, a repository and a full commit SHA.")
        if b["archived"] or not b["features"] or any(
            f["status"] not in ("approved", "changes", "rejected") for f in b["features"]
        ):
            raise HTTPException(409, "Record a decision for every feature before submitting.")
        text = report(b, base)
        body = pull_body(b, base, text)
        if len(body) > 64000:
            raise HTTPException(422, "This review is too long for a single PR comment.")
        return repo, b["revision"], text, body, digest(repo + body)

    def private_repo(client, repo):
        url = "https://api.github.com/repos/" + repo
        info = client.get(url).raise_for_status().json()
        if info.get("private") is not True or info["full_name"].lower() != repo.lower():
            raise HTTPException(403, "Export is limited to the named private repository.")
        return url

    def matches(pr, repo, sha):
        return (pr["state"] == "open" and pr["head"]["sha"] == sha
                and pr["base"]["repo"]["full_name"].lower() == repo.lower())

    def pr_client():
        return httpx.Client(headers={"Authorization": "Bearer " + github,
                                     "Accept": "application/vnd.github+json"}, timeout=8)

    @app.get("/desk/builds/{bid}/pulls", dependencies=[Depends(owner, scope="function")])
    def pull_targets(bid: int, db=Depends(database, scope="function")):
        repo, sha, text, _, snapshot = review_snapshot(db, bid)
        try:
            with pr_client() as client:
                url = private_repo(client, repo)
                pulls = client.get(f"{url}/commits/{sha}/pulls?per_page=100").raise_for_status().json()
                targets = [{"number": int(p["number"]), "title": p["title"]}
                           for p in pulls if matches(p, repo, sha)]
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise HTTPException(502, "Check GitHub token permissions and commit access.") from None
        return {"repo": repo, "targets": targets, "text": text, "snapshot": snapshot}

    @app.post("/desk/builds/{bid}/pulls/{number}/{snapshot}", dependencies=[Depends(owner, scope="function")])
    def submit_pull(bid: int, number: int, snapshot: str, db=Depends(database, scope="function")):
        db.execute("BEGIN IMMEDIATE")
        repo, sha, _, body, current = review_snapshot(db, bid)
        if snapshot != current or number < 1:
            raise HTTPException(409, "Review changed. Reopen Share review before posting.")
        prior = db.execute("SELECT snapshot,comment FROM pr_exports WHERE build=? AND repo=? AND number=?",
                           (bid, repo, number)).fetchone()
        link = f"https://github.com/{repo}/pull/{number}#issuecomment-"
        state = review_state(db, bid)
        if prior and prior["snapshot"] == current:
            if not locked(state):
                record_submission(db, bid, "pull")
            return {"url": link + str(prior["comment"])}
        if locked(state):
            raise HTTPException(409, "This review is already closed.")
        try:
            with pr_client() as client:
                url = private_repo(client, repo)
                pr = client.get(f"{url}/pulls/{number}").raise_for_status().json()
                if pr["number"] != number or not matches(pr, repo, sha):
                    raise HTTPException(409, "The PR closed or changed. Review its latest commit.")
                result = client.post(f"{url}/issues/{number}/comments", json={"body": body})
                comment = int(result.raise_for_status().json()["id"])
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise HTTPException(502, "Could not confirm submission. Check the PR before retrying.") from None
        db.execute("INSERT OR REPLACE INTO pr_exports VALUES (?,?,?,?,?)",
                   (bid, repo, number, current, comment))
        record_submission(db, bid, "pull")
        return {"url": link + str(comment)}

    @app.post("/desk/builds/{bid}/github", dependencies=[Depends(owner, scope="function")])
    def send_issue(bid: int, item: Release, db=Depends(database, scope="function")):
        if not github:
            raise HTTPException(409, "GitHub export is not configured.")
        db.execute("BEGIN IMMEDIATE")
        b = build_info(db, bid)
        if b["github"] or b["archived"] or b["revision"] != item.revision:
            raise HTTPException(409, "Check this build and its linked issue before exporting.")
        repo = one(db, "SELECT repo FROM projects WHERE slug=?", b["project"])["repo"]
        if not repo:
            raise HTTPException(422, "This project has no GitHub repository.")
        url = "https://api.github.com/repos/" + repo
        headers = {"Authorization": "Bearer " + github, "Accept": "application/vnd.github+json"}
        body = report(b, base).replace("@", "@\u200b")
        if len(body) > 64000:
            raise HTTPException(
                422, "This report is too long for a single GitHub issue. Copy it instead."
            )
        try:
            with httpx.Client(headers=headers, timeout=8) as client_api:
                info = client_api.get(url).raise_for_status().json()
                if info.get("private") is not True or info.get("full_name", "").lower() != repo.lower():
                    raise HTTPException(403, "Export is limited to the named private repository.")
                issue = (
                    client_api.post(
                        url + "/issues",
                        json={
                            "title": ("Review " + b["version"] + " · " + b["title"]).replace(
                                "@", "@\u200b"
                            ),
                            "body": body,
                        },
                    )
                    .raise_for_status()
                    .json()
                )
                address = f"https://github.com/{repo}/issues/{int(issue['number'])}"
        except (KeyError, ValueError, httpx.HTTPError):
            raise HTTPException(
                502, "Could not confirm export. Check GitHub before trying again."
            ) from None
        db.execute("UPDATE builds SET github=? WHERE id=?", (address, bid))
        return {"url": address}

    @app.get("/connect/review.py")
    def installer():
        return FileResponse(ROOT / "review.py", filename="review.py")

    @app.get("/connect/skill.zip")
    def skill_download():
        return skill_bundle()

    @app.get("/desk/agents", dependencies=[Depends(owner, scope="function")])
    def agents(db=Depends(database, scope="function")):
        db.execute("BEGIN")
        return {"connections": connections(db)}

    @app.put("/desk/agents/{cid}", dependencies=[Depends(owner, scope="function")])
    def change_access(cid: int, item: AccessUpdate, db=Depends(database, scope="function")):
        db.execute("BEGIN IMMEDIATE")
        selected = item.selection(db)
        updated = db.execute(
            """UPDATE agent_connections SET project=?, publish=?
            WHERE id=? AND access IS NOT NULL AND refresh_expiry>?""",
            (selected[0], item.publish, cid, now()),
        )
        if not updated.rowcount:
            raise HTTPException(404, "Connection expired or disconnected.")
        item.save_scope(db, cid, selected)
        if not item.all_projects:
            db.execute("""DELETE FROM agent_shares WHERE connection=? AND build IN
                       (SELECT id FROM builds WHERE project<>? AND project NOT IN
                       (SELECT project FROM agent_extra_projects WHERE connection=?))""",
                       (cid, selected[0], cid))
        return {"ok": True}

    @app.delete("/desk/agents/{cid}", dependencies=[Depends(owner, scope="function")])
    def remove_agent(cid: int, db=Depends(database, scope="function")):
        db.execute("DELETE FROM agent_connections WHERE id=?", (cid,))
        return {"ok": True}

    @app.get("/desk/projects/{slug}/setup", dependencies=[Depends(owner, scope="function")])
    def instructions(slug: str, db=Depends(database, scope="function")):
        one(db, "SELECT slug FROM projects WHERE slug=?", slug)
        return {"agents": setup_info(slug, base, local_client), "connections": connections(db, slug)}

    @app.get("/desk/projects/{slug}/setup/{agent}.zip", dependencies=[Depends(owner, scope="function")])
    def kit(slug: str, agent: str, db=Depends(database, scope="function")):
        one(db, "SELECT slug FROM projects WHERE slug=?", slug)
        return setup_bundle(slug, base, agent, local_client)

    @app.delete(
        "/desk/projects/{slug}/connections/{cid}", dependencies=[Depends(owner, scope="function")]
    )
    def disconnect(slug: str, cid: int, db=Depends(database, scope="function")):
        db.execute("BEGIN IMMEDIATE")
        for agent in connections(db, slug):
            if agent["id"] == cid and (agent["all_projects"] or len(agent["projects"]) > 1):
                raise HTTPException(409, "Manage shared access under Connected Agents.")
        db.execute("DELETE FROM agent_connections WHERE project=? AND id=?", (slug, cid))
        return {"ok": True}

    if not cloud:

        @app.get("/connect/allow")
        def consent(request: Request, ticket: str, db=Depends(database, scope="function")):
            if not session(db, request):
                if len(providers) > 1:
                    return chooser(ticket)
                return RedirectResponse(f"/auth/{next(iter(providers))}?" + urlencode({"agent": ticket}))
            return consent_screen(db, ticket)

        @app.post("/desk/consent", dependencies=[Depends(owner, scope="function")])
        def allow(item: Consent, db=Depends(database, scope="function")):
            return grant_consent(db, item)

    if not cloud:
        deployment.register(app, config, owner, database)
    app.mount("/review-static", StaticFiles(directory=ROOT / "web"))
    if cloud:
        # The private preview proxy cannot complete OAuth for third-party clients.
        # Local stdio clients can use a project key. Never treat the browser session as an MCP key.
        app.router.routes.append(Route("/mcp", endpoint=agent_app))
    else:
        app.mount("/", agent_app)
    return app
