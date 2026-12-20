"""Server-side deployment of the verified public Dibble main branch. Python 3.6+."""
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from urllib.request import Request, urlopen

REPO = "Otter-Potter/dibble"
REMOTE = "https://github.com/" + REPO + ".git"
STATE = Path("/var/lib/dibble-deploy")
COMPOSE = ["docker", "compose", "-p", "dibble", "--env-file", str(STATE / ".env"),
           "-f", str(STATE / "compose.yaml")]
LABEL = "io.dibble.release"


def run(*args, **options):
    return subprocess.check_output(args, timeout=options.pop("timeout", 90), **options).decode().strip()


def head():
    sha = run("git", "ls-remote", "--exit-code", REMOTE, "refs/heads/main").split()[0]
    if not re.fullmatch("[a-f0-9]{40}", sha):
        raise ValueError("Invalid revision")
    return sha


def verified(sha):
    address = ("https://api.github.com/repos/" + REPO +
               "/actions/workflows/check.yml/runs?branch=main&event=push&head_sha=" + sha)
    with urlopen(Request(address, headers={"User-Agent": "dibble-deploy"}), timeout=20) as reply:
        runs = json.load(reply)["workflow_runs"]
    if not runs:
        return False
    latest = max(runs, key=lambda r: r["id"])
    return (latest["head_sha"] == sha and latest["head_branch"] == "main"
            and latest["event"] == "push" and latest["conclusion"] == "success"
            and latest["head_repository"]["full_name"] == REPO)


def merged(sha):
    url = "https://api.github.com/repos/" + REPO + "/commits/" + sha + "/pulls"
    with urlopen(Request(url, headers={"User-Agent": "dibble-deploy"}), timeout=20) as reply:
        pulls = json.load(reply)
    return any(pr["merged_at"] and pr["merge_commit_sha"] == sha and pr["base"]["ref"] == "main"
               and pr["base"]["repo"]["full_name"] == REPO for pr in pulls)


def build(sha, tag):
    # Send only the committed source to Docker. Never include the production .env.
    with tempfile.TemporaryDirectory() as folder:
        git = ["git", "-C", folder]
        run(*git, "init", "-q")
        run(*git, "fetch", "--no-tags", "--depth=1", REMOTE, "refs/heads/main")
        if run(*git, "rev-parse", "FETCH_HEAD") != sha:
            raise RuntimeError("Branch advanced during fetch")
        source = subprocess.check_output(git + ["archive", sha], timeout=60)
        run("docker", "build", "--label", LABEL + "=" + sha, "-t", tag, "-",
            input=source, timeout=900)
    cid = run("docker", "run", "-d", "--network=none", "--read-only", "--tmpfs",
              "/data:uid=10001,gid=10001", "--tmpfs", "/tmp", "--cap-drop=ALL",
              "--health-interval=2s", "-e", "REVIEW_URL=https://review.example.org",
              "-e", "DISCORD_OWNERS=1", "-e", "DISCORD_CLIENT_ID=1",
              "-e", "DISCORD_CLIENT_SECRET=test", tag)
    try:
        for _ in range(30):
            if run("docker", "inspect", "-f", "{{.State.Health.Status}}", cid) == "healthy":
                return
            time.sleep(2)
        raise RuntimeError("Candidate failed isolated health check")
    finally:
        run("docker", "rm", "-f", cid)


def backup(cid, sha):
    directory = STATE / "backups"
    directory.mkdir(mode=0o700, exist_ok=True)
    dest = directory / (str(int(time.time())) + "-" + sha + ".sqlite3")
    # Online SQLite backup via the running app. Use the data volume for large snapshots.
    with dest.with_suffix(".part").open("wb") as out:
        subprocess.run(["docker", "exec", "-e", "TMPDIR=/data", cid,
                        "python", "backup.py", "-"], stdout=out, check=True, timeout=300)
        if out.tell() < 512:
            raise RuntimeError("Empty backup")
    dest.with_suffix(".part").rename(dest)
    for old in sorted(directory.glob("*.sqlite3"))[:-5]:
        old.unlink()


def activate(image, origin):
    override = STATE / "image.yaml"
    override.write_text(json.dumps({"services": {"desk": {"image": image}}}))
    run(*COMPOSE, "-f", str(override), "up", "--no-deps", "--no-build", "--pull", "never",
        "--wait", "--wait-timeout", "90", "-d", "desk", timeout=150)
    for _ in range(10):
        try:
            with urlopen(origin + "/health", timeout=5) as reply:
                if reply.geturl() == origin + "/health" and json.load(reply).get("ok") is True:
                    return
        except (OSError, ValueError):
            pass
        time.sleep(2)
    raise RuntimeError("Public HTTPS health check failed")


def deploy():
    sha = head()
    cid = run(*COMPOSE, "ps", "-q", "desk")
    if not cid:
        raise RuntimeError("Start the existing Dibble desk service first")
    def inspect(fmt):
        return run("docker", "inspect", "-f", fmt, cid)
    if inspect('{{index .Config.Labels "' + LABEL + '"}}') == sha:
        return
    failure = STATE / "failed"
    if failure.exists() and failure.read_text() == sha:
        return
    if not verified(sha):
        print("Waiting for successful main CI", sha)
        return
    if not merged(sha):
        print("No matching merged pull request for", sha)
        return
    origin = inspect('{{range .Config.Env}}{{println .}}{{end}}')
    origin = next(line[11:] for line in origin.splitlines() if line.startswith("REVIEW_URL="))
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+", origin):
        raise ValueError("Expected a dedicated HTTPS origin")
    previous = inspect("{{.Image}}")
    tag = "dibble-release:" + sha
    print("Testing", sha, flush=True)
    build(sha, tag)
    backup(cid, sha)
    if head() != sha or run(*COMPOSE, "ps", "-q", "desk") != cid:
        print("Deployment superseded")
        return
    rollback = "dibble-release:previous"
    run("docker", "tag", previous, rollback)
    try:
        activate(tag, origin)
    except Exception:
        failure.write_text(sha)
        print("Deployment failed. Restoring previous image.", flush=True)
        activate(rollback, origin)
        raise
    print("Live", sha, flush=True)
    for image in run("docker", "image", "ls", "dibble-release", "--format", "{{.Repository}}:{{.Tag}}").splitlines():
        if image not in (tag, rollback) and re.fullmatch("dibble-release:[0-9a-f]{40}", image):
            subprocess.run(["docker", "image", "rm", image], timeout=60)


if __name__ == "__main__":
    os.umask(0o077)
    with (STATE / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        deploy()
