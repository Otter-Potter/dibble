"""Project consent and storage for the official MCP SDK's OAuth 2.1 handlers."""

import re
import secrets
from contextlib import closing
from html import escape
from typing import Literal
from urllib.parse import urlsplit

from fastapi import HTTPException
from fastapi.responses import HTMLResponse
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from pydantic import Field, StrictBool

from model import Input, Slug, connect, digest, now, one, rows

ACCESS_TTL = 3600
REFRESH_TTL = 30 * 86400
SCOPES = ["review"]


class ProjectAccess(Input):
    projects: list[Slug] = Field(default_factory=list)
    all_projects: StrictBool = False

    def selection(self, db):
        if self.all_projects:
            if self.projects:
                raise HTTPException(422, "Choose either selected projects or all projects.")
            first = db.execute("SELECT slug FROM projects ORDER BY slug LIMIT 1").fetchone()
            if first:
                return [first[0]]
        elif self.projects:
            selected = list(dict.fromkeys(self.projects))
            for slug in selected:
                one(db, "SELECT slug FROM projects WHERE slug=?", slug)
            return selected
        raise HTTPException(422, "Select at least one project.")

    def save_scope(self, db, cid, selected):
        db.execute("DELETE FROM agent_extra_projects WHERE connection=?", (cid,))
        db.execute("DELETE FROM agent_all_projects WHERE connection=?", (cid,))
        if self.all_projects:
            db.execute("INSERT INTO agent_all_projects(connection) VALUES (?)", (cid,))
        else:
            db.executemany(
                "INSERT INTO agent_extra_projects(connection,project) VALUES (?,?)",
                [(cid, slug) for slug in selected[1:]],
            )


class AccessUpdate(ProjectAccess):
    publish: StrictBool


def connections(db, slug=None):
    result = []
    extras = {}
    for row in db.execute("SELECT connection,project FROM agent_extra_projects ORDER BY project"):
        extras.setdefault(row["connection"], []).append(row["project"])
    for item in rows(
        db,
        """SELECT id,label,callback,publish,created,project,
            EXISTS(SELECT 1 FROM agent_all_projects WHERE connection=c.id) AS all_projects
            FROM agent_connections c WHERE access IS NOT NULL AND refresh_expiry>? ORDER BY id DESC""",
        now(),
    ):
        primary = item.pop("project")
        item["all_projects"] = bool(item["all_projects"])
        item["projects"] = [] if item["all_projects"] else [primary, *extras.get(item["id"], [])]
        if slug is None or item["all_projects"] or slug in item["projects"]:
            result.append(item)
    return result


class Consent(ProjectAccess):
    ticket: str
    project: str = ""  # Support consent pages opened before the upgrade.
    permission: Literal["deny", "read", "submit"]


def pending(db, ticket):
    row = one(
        db,
        """SELECT p.*,c.metadata FROM agent_pending p JOIN agent_clients c ON c.id=p.client
        WHERE ticket=? AND expiry>?""",
        digest(ticket),
        now(),
    )
    return (
        OAuthClientInformationFull.model_validate_json(row["metadata"]),
        AuthorizationParams.model_validate_json(row["params"]),
    )


def consent_screen(db, ticket):
    client, params = pending(db, ticket)
    choices = rows(db, "SELECT name,slug FROM projects ORDER BY name")
    options = "".join(
        f'<label class="grant"><input name="projects" type="checkbox" value="{escape(p["slug"])}">'
        f'<span>{escape(p["name"])} <small>{escape(p["slug"])}</small></span></label>'
        for p in choices
    )
    name = escape(client.client_name or "Unnamed agent")
    origin = escape(urlsplit(str(params.redirect_uri)).netloc)
    extra = (
        ""
        if choices
        else '<p><a href="/review/" target="_blank">Add a project</a> first, then reload this page.</p>'
    )
    return HTMLResponse(f"""<!doctype html><html lang="en-GB"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Connect an agent · Dibble</title>
    <link rel="stylesheet" href="/review-static/desk.css">
    <link rel="stylesheet" href="/review-static/agents.css">
    <script defer src="/review-static/consent.js"></script></head>
    <body class="sign"><main class="signin permission">
    <img src="/review-static/mark.svg" width="42" alt=""><h1>Connect an agent</h1>
    <p><bdi>{name}</bdi> wants to read builds, test links, screenshots and feedback.</p>
    <div class="return"><small>Returns to</small><strong>{origin}</strong></div>
    <p>Only continue if you started this connection and recognise the address. Anyone can register an app name.</p>
    {extra}
    <fieldset><legend>Project access</legend>
    <label class="grant"><input type="radio" name="scope" checked id="selected">Selected projects only</label>
    <div id="project-list">{options}</div>
    <label class="grant"><input type="radio" name="scope" id="all-projects">All current and future projects</label>
    </fieldset>
    <label class="grant"><input type="checkbox" id="submit">Also allow submitting new builds</label>
    <p>Only reviewers can make decisions. Manage access in Connected Agents.</p>
    <p id="error" role="alert" class="error"></p>
    <div class="row"><button class="outline" id="deny">Deny</button>
    <button class="primary" id="allow">Connect</button></div>
    </main></body></html>""")


def decide(db, item):
    db.execute("BEGIN IMMEDIATE")
    client, params = pending(db, item.ticket)
    db.execute("DELETE FROM agent_pending WHERE ticket=?", (digest(item.ticket),))
    redirect = str(params.redirect_uri)
    if item.permission == "deny":
        return {"redirect": construct_redirect_uri(redirect, error="access_denied", state=params.state)}
    if item.project:
        if item.projects or item.all_projects:
            raise HTTPException(422, "Ambiguous project selection.")
        item.projects = [item.project]
    selected = item.selection(db)
    code = secrets.token_urlsafe(36)
    cursor = db.execute(
        """INSERT INTO agent_connections(project,client,label,callback,publish,created,request,code,expiry,refresh_expiry)
        VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            selected[0],
            client.client_id,
            client.client_name or "Unnamed agent",
            urlsplit(redirect).netloc,
            item.permission == "submit",
            now(),
            params.model_dump_json(),
            digest(code),
            now() + 120,
            now() + 120,
        ),
    )
    item.save_scope(db, cursor.lastrowid, selected)
    return {"redirect": construct_redirect_uri(redirect, code=code, state=params.state)}


class Provider:
    def __init__(self, path, base):
        self.path = path
        self.base = base
        self.resource = base + "/mcp"

    async def register_client(self, client_info):
        if client_info.token_endpoint_auth_method not in (
            "none",
            "client_secret_post",
            "client_secret_basic",
        ):
            raise RegistrationError("invalid_client_metadata", "Use a supported authentication method.")
        addresses = client_info.redirect_uris
        if not addresses or len(addresses) > 12 or len(client_info.client_name or "") > 120:
            raise RegistrationError("invalid_client_metadata", "Check the name and return URLs.")
        for uri in addresses:
            url = urlsplit(str(uri))
            local = url.hostname in ("127.0.0.1", "localhost", "::1")
            if (
                not url.hostname
                or "@" in url.netloc
                or url.fragment
                or len(str(uri)) > 2000
                or not (url.scheme == "https" or (local and url.scheme == "http"))
            ):
                raise RegistrationError("invalid_redirect_uri", "Use HTTPS or a loopback address.")
        with closing(connect(self.path)) as db, db:
            db.execute("DELETE FROM agent_pending WHERE expiry<=?", (now(),))
            db.execute("DELETE FROM agent_connections WHERE refresh_expiry<=?", (now(),))
            db.execute(
                """DELETE FROM agent_clients WHERE created<? AND id NOT IN (SELECT client FROM agent_connections)
                AND id NOT IN (SELECT client FROM agent_pending)""",
                (now() - 86400 * 30,),
            )
            if db.execute("SELECT count(*) FROM agent_clients").fetchone()[0] >= 5000:
                raise RegistrationError(
                    "invalid_client_metadata", "This installation has too many clients."
                )
            db.execute(
                "INSERT INTO agent_clients VALUES (?,?,?)",
                (client_info.client_id, client_info.model_dump_json(), now()),
            )

    async def get_client(self, client_id):
        with closing(connect(self.path)) as db:
            row = db.execute("SELECT metadata FROM agent_clients WHERE id=?", (client_id,)).fetchone()
            return OAuthClientInformationFull.model_validate_json(row[0]) if row else None

    async def authorize(self, client, params):
        if params.resource not in (None, self.resource) or not re.fullmatch(
            "[A-Za-z0-9_-]{43}", params.code_challenge
        ):
            raise AuthorizeError(
                "invalid_request", "Check the requested MCP address and PKCE challenge."
            )
        ticket = secrets.token_urlsafe(36)
        with closing(connect(self.path)) as db, db:
            db.execute("DELETE FROM agent_pending WHERE expiry<=?", (now(),))
            if db.execute("SELECT count(*) FROM agent_pending").fetchone()[0] >= 2000:
                raise AuthorizeError("temporarily_unavailable", "Please try again in ten minutes.")
            db.execute(
                "INSERT INTO agent_pending VALUES (?,?,?,?)",
                (digest(ticket), client.client_id, params.model_dump_json(), now() + 600),
            )
        return self.base + "/connect/allow?ticket=" + ticket

    async def load_authorization_code(self, client, authorization_code):
        with closing(connect(self.path)) as db:
            row = db.execute(
                "SELECT * FROM agent_connections WHERE code=? AND client=? AND expiry>?",
                (digest(authorization_code), client.client_id, now()),
            ).fetchone()
            if not row:
                return None
            params = AuthorizationParams.model_validate_json(row["request"])
            return AuthorizationCode(
                code=authorization_code,
                client_id=client.client_id,
                scopes=SCOPES,
                code_challenge=params.code_challenge,
                expires_at=row["expiry"],
                resource=self.resource,
                redirect_uri=params.redirect_uri,
                redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            )

    def rotate(self, client, value, *, renew=False):
        access, refresh = secrets.token_urlsafe(40), secrets.token_urlsafe(44)
        condition = "refresh=? AND refresh_expiry>?" if renew else "code=? AND expiry>?"
        with closing(connect(self.path)) as db, db:
            changed = db.execute(
                """UPDATE agent_connections SET request=NULL, code=NULL, access=?,refresh=?,
                expiry=?,refresh_expiry=? WHERE client=? AND """
                + condition,
                (
                    digest(access),
                    digest(refresh),
                    now() + ACCESS_TTL,
                    now() + REFRESH_TTL,
                    client.client_id,
                    digest(value),
                    now(),
                ),
            ).rowcount
            if not changed:
                raise TokenError("invalid_grant", "Reconnect the agent.")
        return OAuthToken(
            access_token=access, refresh_token=refresh, scope="review", expires_in=ACCESS_TTL
        )

    async def exchange_authorization_code(self, client, authorization_code):
        return self.rotate(client, authorization_code.code)

    async def load_refresh_token(self, client, refresh_token):
        with closing(connect(self.path)) as db:
            row = db.execute(
                "SELECT refresh_expiry FROM agent_connections WHERE refresh=? AND client=? AND refresh_expiry>?",
                (digest(refresh_token), client.client_id, now()),
            ).fetchone()
            if row:
                return RefreshToken(
                    token=refresh_token, client_id=client.client_id, expires_at=row[0], scopes=SCOPES
                )
            return None

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        return self.rotate(client, refresh_token.token, renew=True)

    async def load_access_token(self, token):
        if not token:
            return None
        key = digest(token)
        with closing(connect(self.path)) as db:
            row = db.execute(
                """SELECT c.*, EXISTS(SELECT 1 FROM agent_all_projects WHERE connection=c.id) AS all_projects,
                    (SELECT group_concat(project) FROM agent_extra_projects WHERE connection=c.id) AS extras
                    FROM agent_connections c WHERE access=? AND expiry>?""", (key, now())
            ).fetchone()
            if row:
                return AccessToken(
                    token=token,
                    client_id=row["client"],
                    resource=self.resource,
                    scopes=SCOPES,
                    expires_at=row["expiry"],
                    subject=row["project"],
                    claims={
                        "connection": row["id"],
                        "submit": bool(row["publish"]),
                        "all_projects": bool(row["all_projects"]),
                        "extras": row["extras"].split(",") if row["extras"] else [],
                    },
                )
            # A manually created single-project key also works for non-OAuth clients.
            row = db.execute("SELECT slug FROM projects WHERE keyhash=?", (key,)).fetchone()
            if row:
                return AccessToken(
                    token=token,
                    client_id="project-key",
                    resource=self.resource,
                    scopes=SCOPES,
                    subject=row[0],
                    claims={"submit": True},
                )
        return None

    async def revoke_token(self, token):
        key = digest(token.token)
        with closing(connect(self.path)) as db, db:
            db.execute(
                "DELETE FROM agent_connections WHERE client=? AND (access=? OR refresh=?)",
                (token.client_id, key, key),
            )
