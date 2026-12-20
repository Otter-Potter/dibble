# Deploying the upstream main branch

This opt-in installer trusts **Otter-Potter/dibble** to publish application code to your server. Do not install it for a fork. Require pull requests and a passing GitHub Actions `test` check on main. Restrict write access and review changes to application code, dependencies and workflows. Only the current main commit from a merged PR with successful push CI is eligible. Direct commits are skipped. Use a merge commit or squash merge so GitHub can identify the resulting SHA. Review decisions inside Dibble never trigger deployment.

## Install once

Use an existing healthy Compose project named `dibble` with volume `dibble_reviews`, HTTPS on the standard port, the original Compose file and a private `.env` in a stable directory. The Linux host needs systemd, Git, Python 3.6+ with trusted CA certificates, Docker Engine and a current Compose plugin. Keep an independent off-server backup. Review the scripts before installing as root.

From the checkout on the server run:

```sh
sudo bash deploy/install.sh
```

The timer checks every two minutes after each run. No inbound webhook, GitHub write token, self-hosted Actions runner or SSH key is required. The first eligible run also tests and replaces the manually built image. The timer retries while CI is pending or GitHub is unavailable. GitHub's public API rate limits apply. The workstation checkout is independent of deployment.

## What changes

* The installed service and Compose configuration are pinned under `/var/lib/dibble-deploy`. The server's original .env remains in use through a symlink. The checkout stays untouched. Review infrastructure changes separately and rerun the installer after updating that checkout to adopt them.
* The updater checks the latest push run of `check.yml` for the exact main SHA. The server builds from that commit independently of CI. Only the Git archive goes into the build. The resulting local image runs an isolated smoke test with temporary data and dummy login settings.
* The updater takes a private, integrity-checked SQLite backup using backup.py. It retains five copies in `/var/lib/dibble-deploy/backups`. These omit sessions and agent credentials. Monitor disk space and keep separate recovery backups.
* It rechecks main before switching only the desk service. The existing TLS proxy and reviews volume stay in place. Expect a brief interruption during container replacement. Compose checks container health and the service checks the public HTTPS health endpoint.
* If switching or HTTPS verification fails, the service attempts to restore the previous image and blocks retries for that SHA. Image rollback does not reverse database changes. Keep migrations backward compatible. If rollback fails, inspect the journal and recover manually. CI success alone does not prove a live deployment.

## Operate

```sh
sudo systemctl status dibble-deploy.timer
sudo journalctl -u dibble-deploy.service -n 30 --no-pager
sudo docker inspect -f '{{index .Config.Labels "io.dibble.release"}}' dibble-desk-1
```

Pause updates with `sudo systemctl disable --now dibble-deploy.timer`. Let an active deployment finish before manual work. After investigating a failed rollout, merge a fix or clear the blocked revision with `sudo rm -f /var/lib/dibble-deploy/failed` and start the service again. Resume with `sudo systemctl enable --now dibble-deploy.timer`. Use a revert PR to return to a prior code version through the normal process.
