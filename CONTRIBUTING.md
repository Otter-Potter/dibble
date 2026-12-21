# Contributing

Use Python 3.12. The browser client is plain HTML, JavaScript and CSS. No frontend build step is needed.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt playwright
python -m playwright install chromium
python -m unittest discover -s tests -v
for asset in web/*.js; do node --check "$asset"; done
```

Set `CHROMIUM` to the executable path to use a locally installed Chromium. The browser tests use intercepted requests and an isolated temporary database. Discord, GitHub and Google calls are mocked. Do not use a production database, credentials or an actual customer screenshot in tests.

For a live development server set the variables described in the README, including `REVIEW_URL`, and run `python -m uvicorn desk:create --factory --port 8787 --no-access-log` behind your private HTTPS development proxy.

Please add a regression test for a fix. Check mobile and desktop behaviour for interface changes. Keep the standard-library command-line client portable. Document any schema changes and provide an upgrade path for existing databases.

Contributions are licensed under the MIT licence. Preserve third-party licences. Follow SECURITY.md for private reports.

## Private Graphify map

Run these from the repository root with Python 3.12. The first command installs the pinned Graphify CLI with SQL support into an isolated virtual environment and builds the initial map. Only setup needs package downloads.

```sh
python tools/graphify/refresh.py --setup
python tools/graphify/refresh.py --check
python tools/graphify/refresh.py comments
python tools/graphify/refresh.py "insert_build"
```

A normal run refreshes missing, damaged or stale outputs before querying. Use `--check` for a read-only check and `--force` to rebuild the same commit. Run again after a commit or branch change. If a symbol moves or is renamed, update its Graphify ID in `TOPICS` using the new graph and recheck.

The command prints the private output directory. Open `graph.html` locally for an offline interactive view, read `GRAPH_REPORT.md` for the overview or inspect `graph.json` for exact node IDs. `revision.json` records the full commit and file digests. Each worktree has its own map. Run `git rev-parse --git-path graphify/graphify-out` to locate it.

Queries accept a search phrase or one of eight shortcuts. Each shortcut starts at four symbols spanning an app flow.

| Topic | Where to start |
| --- | --- |
| `queue` | Project selection, pending reviews and summaries |
| `comments` | Annotations, edits and comment history |
| `feedback` | Decisions, sharing and agent retrieval |
| `agents` | Connected Agents and project access |
| `submissions` | Onboarding, MCP submission and stored builds |
| `signin` | Reviewer identity and GitHub repository selection |
| `merge` | Approval, checks and the exact PR revision |
| `deploy` | Deployment status, merge records and GitHub Actions |

Graphify parses committed Python, JavaScript, SQL, shell, Markdown and YAML locally. Check HTML, CSS, packaging, proxy configuration and dynamic bindings in the source. Static analysis can miss relationships or infer the wrong ones. Check local changes with Git separately. Keep graph outputs private. No setup step is needed for the app, CI or production.
