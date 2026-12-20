"""Reviewer sign-in is independent of MCP authorisation and GitHub issue export."""

import re
from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class Provider:
    label: str
    authorize: str
    token: str
    profile: str
    callback: str
    scope: str


PROVIDERS = {
    "discord": Provider(
        "Discord", "https://discord.com/oauth2/authorize",
        "https://discord.com/api/v10/oauth2/token", "https://discord.com/api/v10/users/@me",
        "/auth/return", "identify",
    ),
    "github": Provider(
        "GitHub", "https://github.com/login/oauth/authorize",
        "https://github.com/login/oauth/access_token", "https://api.github.com/user",
        "/auth/github/return", "",
    ),
    "google": Provider(
        "Google", "https://accounts.google.com/o/oauth2/v2/auth",
        "https://oauth2.googleapis.com/token", "https://openidconnect.googleapis.com/v1/userinfo",
        "/auth/google/return", "openid email",
    ),
}


@dataclass(frozen=True)
class Login:
    client: str
    secret: str
    owners: frozenset[str]


def configured(config):
    enabled = {}
    for name, provider in PROVIDERS.items():
        prefix = name.upper()
        client = config.get(prefix + "_CLIENT_ID", "").strip()
        secret = config.get(prefix + "_CLIENT_SECRET", "").strip()
        raw = config.get(prefix + "_OWNERS", "").strip()
        if not (client or secret or raw):
            continue
        owners = frozenset(x.strip().lower() for x in raw.split(",") if x.strip())
        pattern = r"[^@\s]+@[^@\s]+" if name == "google" else r"[0-9]+"
        if not client or not secret or (not owners and name != "github") or not all(re.fullmatch(pattern, x) for x in owners):
            raise RuntimeError(f"Check {provider.label} client ID, secret and owner allowlist.")
        enabled[name] = Login(client, secret, owners)
    if not any(item.owners for item in enabled.values()):
        raise RuntimeError("Configure at least one reviewer sign-in provider.")
    return enabled


def identity(name, login, code, base, verifier, *, private=False):
    provider = PROVIDERS[name]
    data = dict(client_id=login.client, client_secret=login.secret, code=code,
                grant_type="authorization_code", redirect_uri=base + provider.callback)
    if verifier:
        data["code_verifier"] = verifier
    response = httpx.post(provider.token, data=data, headers={"Accept": "application/json"},
                          timeout=10).raise_for_status().json()
    token = response["access_token"]
    if not isinstance(token, str) or not token:
        raise ValueError
    user = httpx.get(provider.profile, headers={"Authorization": "Bearer " + token},
                     timeout=10).raise_for_status().json()
    if not isinstance(user, dict):
        raise ValueError
    if name == "google":
        if user.get("email_verified") is not True or not isinstance(user.get("email"), str):
            raise ValueError
        return user["email"].lower(), None
    uid = user["id"]
    if type(uid) not in (int, str):
        raise ValueError
    account = None
    if name == "github":
        granted = "repo" in str(response.get("scope", "")).replace(",", " ").split()
        account = (token, user.get("login") or str(uid), private and granted)
    return str(uid), account


class RepositoryAccess:
    """Short-lived, process-local GitHub credentials keyed by the hashed reviewer session."""

    def __init__(self):
        from threading import Lock

        self.lock = Lock()
        self.accounts = {}

    def remember(self, key, account, now):
        with self.lock:
            self.accounts[key] = (now + 1800, account)

    def forget(self, key):
        with self.lock:
            self.accounts.pop(key, None)

    def expire(self, now):
        with self.lock:
            self.accounts = {k: v for k, v in self.accounts.items() if v[0] > now}

    def list_page(self, key, page, now):
        with self.lock:
            expiry, account = self.accounts.get(key, (0, None))
        if not account or expiry <= now:
            return {"connected": False}
        token, login, private = account
        try:
            response = httpx.get(
                "https://api.github.com/user/repos",
                headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json"},
                params={"sort": "updated", "per_page": 100, "page": page,
                        "visibility": "all" if private else "public"},
                timeout=10,
            )
            if response.status_code == 401:
                self.forget(key)
                return {"connected": False}
            items = response.raise_for_status().json()
            if not isinstance(items, list):
                raise ValueError
            repos = [
                {"name": item["full_name"], "private": item["private"]}
                for item in items if private or item["private"] is False
            ]
            return {"connected": True, "login": login, "private": private,
                    "repos": repos, "more": "next" in response.links}
        except (KeyError, TypeError, ValueError, httpx.HTTPError):
            from fastapi import HTTPException

            raise HTTPException(502, "GitHub could not list repositories. Try again later.") from None
