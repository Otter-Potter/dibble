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
