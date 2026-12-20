# Dibble project workflow

Follow this process for every change to Otter-Potter/dibble, including documentation and deployment changes.

1. Start a dedicated branch from the latest main. Never commit or push directly to main. Follow CONTRIBUTING.md and SECURITY.md. Keep credentials, review data and backups private. Use isolated test and preview data.
2. Run checks appropriate to the change before review. Add regression tests for fixes and verify UI changes on mobile and desktop. Open a draft GitHub pull request with the changes, checks and any limitations.
3. Submit the current PR revision for private review at https://dibble.otterpotter.co.uk. Verify the connected project matches Otter-Potter/dibble. Include the PR link, commit SHA, feature summaries, test steps, relevant preview links and screenshots for visual changes. If access is missing, keep the PR in draft and request the Dibble project connection.
4. Read feedback in Dibble and on the PR. Keep private feedback and screenshots off public GitHub. Address requested changes on the same branch, rerun checks and resubmit the updated revision.
5. Wait for review and explicit user approval to merge the current revision. Confirm PR checks pass before merging. Never infer permission to merge from passing tests or a feature decision.
6. After merge, monitor Verify Dibble in .github/workflows/check.yml. Tests on main must pass before the signed webhook queues the verified merge in Coolify. Avoid manual releases, duplicate push triggers and the legacy deployment timer. Keep production storage intact.
7. Verify Coolify finished the expected commit and check /health. Report any missing verification or failure. A queued deployment or healthy endpoint alone cannot establish which version is live.
