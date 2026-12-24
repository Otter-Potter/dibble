# Dibble project workflow

Follow this process for every change to Otter-Potter/dibble, including documentation and deployment changes.

1. Start a dedicated branch from the latest main. Never commit or push directly to main. Follow CONTRIBUTING.md and SECURITY.md. Keep credentials, review data and backups private. Use isolated test and preview data.
2. Run checks appropriate to the change before review. Add regression tests for fixes and verify UI changes on mobile and desktop. Open a draft GitHub pull request with the changes, checks and any limitations.
3. Summarise the tested change, give the PR link and commit, and ask “Would you like to review this change in Dibble?” Wait for an explicit yes for this exact revision before sending anything to Dibble. If the user declines or doesn't reply, leave it unsubmitted. Ask again for each new revision, including fixes and test-only changes. Submission access, passing checks, shared feedback and earlier approvals never authorise submission.
   Ask once using the agent's native interactive question tool with clickable “Yes” and “No” options when available and permitted. Otherwise ask the same question in plain text. A default selection, dismissal or timeout never counts as consent.
   After confirmation, verify the full tested SHA still matches the GitHub PR head and the connected project matches Otter-Potter/dibble. Reuse the private link if this revision already has a review. Otherwise submit it at https://dibble.otterpotter.co.uk with the PR link, commit SHA, feature summaries, test steps, relevant preview links and screenshots for visual changes. Return the private review link. If access is missing, keep the PR in draft and request the Dibble project connection.
4. Read feedback in Dibble and on the PR. Keep private feedback and screenshots off public GitHub. Address requested changes on the same branch, rerun checks and repeat step 3 for the updated revision.
5. Wait for review and explicit user approval to merge the current revision. Confirm PR checks pass before merging. Never infer permission to merge from passing tests or a feature decision.
6. After merge, monitor Verify Dibble in .github/workflows/check.yml. Tests on main must pass before the signed webhook queues the verified merge in Coolify. Avoid manual releases, duplicate push triggers and the legacy deployment timer. Keep production storage intact.
7. Verify Coolify finished the expected commit and check /health. Report any missing verification or failure. A queued deployment or healthy endpoint alone cannot establish which version is live.

## Use Graphify for each change

- Before editing, run `python tools/graphify/refresh.py --check` at the repository root. On a new checkout run `python tools/graphify/refresh.py --setup` once. Refresh a stale or missing map with `python tools/graphify/refresh.py`. Never rely on a failed check.
- Trace the relevant connections before choosing what to edit. For example, run `python tools/graphify/refresh.py feedback`. Use `--help` for topics or pass a quoted search phrase. Follow callers, storage and tests back to the source. Check dynamic JavaScript actions, HTTP routes, templates and styles manually. Treat inferred edges as hints.
- The map describes committed HEAD. Check `git status` and both staged and unstaged diffs separately. Never stage, stash or commit someone's work just to map it. If Graphify is unavailable, say so and use direct source inspection.
- Refresh after changing revisions, including commits, pulls, rebases and merges. Run `--check` again before handing off. Keep this part of normal development, without watchers, hooks, scheduled jobs or automatic uploads.
- Keep generated maps, caches and reports private under the worktree's Git directory. Never include them in commits, PRs, Dibble submissions, previews, app assets or container images. See [Contributing](CONTRIBUTING.md#private-graphify-map).
