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
        if not client or not secret or not owners or not all(re.fullmatch(pattern, x) for x in owners):
            raise RuntimeError(f"Check {provider.label} client ID, secret and owner allowlist.")
        enabled[name] = Login(client, secret, owners)
    if not enabled:
        raise RuntimeError("Configure at least one reviewer sign-in provider.")
    return enabled


def identity(name, login, code, base, verifier):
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
    if name == "google":
        if user.get("email_verified") is not True or not isinstance(user.get("email"), str):
            raise ValueError
        return user["email"].lower()
    uid = user["id"]
    if type(uid) not in (int, str):
        raise ValueError
    return str(uid)
