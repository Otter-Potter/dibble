"""Build and query a private Graphify snapshot of the current Dibble commit."""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

VERSION = "0.9.132"
ARTIFACTS = ("graph.json", "graph.html", "GRAPH_REPORT.md")
EXTENSIONS = {".py", ".js", ".sql", ".sh", ".md", ".yml", ".yaml"}
SKIP = {".git", ".venv", "data", "node_modules", "graphify-out"}
# Start at both ends of browser/API and database boundaries that static calls cannot cross.
TOPICS = {
    "queue": "web_dashboard_pendingreviews web_ui_loadreview desk_create_listing model_summaries",
    "comments": "web_annotations_drawrail desk_create_edit_comment model_commentedit schema_comment_edits",
    "feedback": "web_forms_rendershare desk_create_decide desk_create_share_agent agent_tools_server_get_feedback",
    "agents": "web_agents_agentsettings desk_create_change_access agent_auth_projectaccess agent_tools_grant",
    "submissions": "onboarding_setup_info agent_tools_server_submit_review model_insert_build schema_builds",
    "signin": "reviewer_auth_identity desk_create_finish reviewer_auth_repositoryaccess desk_create_repo_page",
    "merge": "web_deployment_reviewaction deployment_review deployment_checks deployment_merge",
    "deploy": "web_deployment_deploymentstatus deployment_progress schema_deployment_merges github_workflows_check_jobs_deploy",
}


def git(*args):
    return subprocess.check_output(["git", *args])


def snapshot(revision, target):
    # Read exact blobs. Checkout filters, the index, symlinks and local secrets stay outside.
    for record in git("ls-tree", "-rz", "--full-tree", revision).split(b"\0"):
        if not record:
            continue
        header, name = record.split(b"\t", 1)
        mode, _, oid = header.split()
        path = Path(os.fsdecode(name))
        if mode not in (b"100644", b"100755") or path.suffix.lower() not in EXTENSIONS:
            continue
        if path.anchor or ".." in path.parts or SKIP.intersection(path.parts):
            continue
        if any(part.startswith(".env") for part in path.parts):
            continue
        file = target / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(git("cat-file", "blob", oid.decode()))


def fingerprint(output, revision):
    return {
        "commit": revision,
        "graphify": VERSION,
        "files": {name: hashlib.sha256((output / name).read_bytes()).hexdigest() for name in ARTIFACTS},
    }


def write_stamp(output, revision):
    (output / "revision.json").write_text(json.dumps(fingerprint(output, revision), indent=2) + "\n")


def current(output, revision):
    try:
        return json.loads((output / "revision.json").read_text()) == fingerprint(output, revision)
    except (OSError, ValueError):
        return False


def build(output, revision, python, env):
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        source = Path(work) / "dibble"
        source.mkdir()
        snapshot(revision, source)
        subprocess.run([python, "-I", "-m", "graphify", "update", "."], cwd=source, env=env, check=True)
        fresh = source / "graphify-out"
        subprocess.run([python, "-I", Path(__file__).with_name("render.py").resolve(), revision, VERSION],
                       cwd=fresh, env=env, check=True)
        write_stamp(fresh, revision)
        if git("rev-parse", "HEAD").decode().strip() != revision:
            raise SystemExit("HEAD moved during extraction. Run the refresh again.")
        output.mkdir(exist_ok=True)
        # Publish the stamp last. An interrupted or partial update cannot pass the next check.
        for name in (*ARTIFACTS, "revision.json"):
            (fresh / name).replace(output / name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--setup", action="store_true", help="install pinned Graphify in a private venv first")
    action.add_argument("--check", action="store_true", help="fail on a missing, damaged or stale map without rebuilding")
    action.add_argument("--force", action="store_true", help="regenerate even if current")
    parser.add_argument("topic", nargs="?", help="search text or one of: " + ", ".join(TOPICS))
    args = parser.parse_args()

    os.umask(0o077)
    revision = git("rev-parse", "HEAD").decode().strip()
    root = Path(os.fsdecode(git("rev-parse", "--absolute-git-dir")).strip()) / "graphify"
    output = root / "graphify-out"
    python = root / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if args.setup:
        venv.create(root / "venv", with_pip=True)
        subprocess.run([python, "-I", "-m", "pip", "install", "--only-binary=:all:",
                        f"graphifyy[sql]=={VERSION}", "networkx>=3.5,<4"], check=True)
    stale = not current(output, revision)
    if stale and args.check:
        raise SystemExit(f"Missing, damaged or stale Graphify map for {revision}. Run {parser.prog} without --check.")
    if (stale or args.force or args.topic) and not python.is_file():
        raise SystemExit("Run python tools/graphify/refresh.py --setup once in this checkout.")
    # No provider credentials, external graph locations, project settings or Git discovery.
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT") if key in os.environ}
    env.update(HOME=str(root), USERPROFILE=str(root), GIT_CEILING_DIRECTORIES=str(root), GRAPHIFY_NO_TIPS="1")
    if stale or args.force:
        build(output, revision, python, env)
    graph = json.loads((output / "graph.json").read_bytes())
    seeds = {node["id"] for node in graph["nodes"]}
    missing = set(" ".join(TOPICS.values()).split()) - seeds
    if missing:
        raise SystemExit("Update renamed graph shortcuts in TOPICS: " + ", ".join(sorted(missing)))
    print(f"Dibble {revision} · {len(seeds)} nodes · {len(graph['links'])} links\n{output}", flush=True)
    if args.topic:
        query = [python, "-I", "-m", "graphify", "query", args.topic, "--depth", "1"]
        for seed in TOPICS.get(args.topic, "").split():
            query.extend(["--seed", seed])
        # Preserve Graphify’s ambiguity and no-match hints and exit codes.
        return subprocess.run(query, cwd=root, env=env).returncode


if __name__ == "__main__":
    sys.exit(main())
