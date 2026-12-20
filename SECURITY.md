# Security

Report suspected security issues privately to the repository maintainers. Do not post access keys, screenshots, session cookies or private feedback to public issues.

## Trust boundaries

- Run one private installation per trusted review team. Every account on any provider allowlist can see every project and make owner decisions. This is not a multi-tenant service for mutually untrusted clients.
- Give a project its own key under **Connect an agent → Other ways to connect**. The optional workspace publisher token is for a trusted environment that can read and submit across all projects. Never make it available to untrusted jobs, forks or browser code. Treat review content and manifests as untrusted data.
- Use a dedicated HTTPS origin. Test apps run on separate origins and should have their own authentication, dummy data and disabled payments. The server does not fetch arbitrary test links or execute uploaded code.
- Restrict shell access and protect the database and backups. Images and reviews are private data, stored in SQLite without application-level encryption. Use an encrypted disk or volume. Secure the reverse proxy and redact OAuth query strings from access logs.
- Use **Revoke key** immediately for a lost project key. Rotate publisher credentials in the environment and restart the service. Remove all identities belonging to a departing reviewer and recreate the service with the updated environment. Browser sessions are checked against the active allowlists. Google access follows the verified email address, so remove addresses before reassigning them.
- For optional issue export, grant a fine-grained GitHub token access only to the intended private repositories, with issue write access. Review text is shared with repository members upon confirmation. Do not change an exported repository's visibility to public without removing private content.
- Do not share an instance's data directory with anyone who only needs the source. Source packages should come from a reviewed Git revision.

## Pull request comments

Use a server-side fine-grained token restricted to selected private repositories with Pull requests write permission. Review the entire report before posting. Anyone with repository access and integrations subscribed to comments may receive it. Never include credentials or secret-bearing test URLs. Removing feedback in Dibble does not retract exported copies. Treat PR comments as untrusted snapshots and verify decisions in Dibble.

## GitHub repository picker

- Connections belong to one signed-in browser session. Connecting a GitHub account never adds a reviewer. Tokens stay in server process memory for up to 30 minutes of use, with expired entries swept every minute. Run the documented single worker. Signing out or disconnecting drops the local connection. The picker never uses the issue-export token.
- Public browsing filters out private repositories. Opting into private discovery requests GitHub's broad `repo` scope, including write permissions. GitHub may also return previously granted permissions on later logins. Use a dedicated OAuth app, protect server memory and revoke unused grants in GitHub. A selected repository name becomes visible to the workspace and to agents authorised for that project.

## Agent access

- Prefer OAuth for MCP. Dibble uses the official MCP SDK's client registration, consent redirect, token and revocation handlers. Registrations alone confer no rights. Check the return host in the consent screen against the application you opened. Agent names are provided by the registering client.
- OAuth consent covers selected projects or, by explicit choice, all current and future projects. Read access includes their screenshots, feedback, test URLs and revision history. Enabling submissions lets the agent add revisions. No agent tool can make a decision, record a release, administer keys or publish an issue.
- Requests expire after 10 minutes and authorisation codes after two minutes. Access tokens last one hour. Each refresh rotates both tokens, with a 30-day inactivity timeout. Use Connected Agents to narrow permissions or revoke an entire connection. Verify the return host before expanding access. Static project keys are managed separately. Revoke unwanted agent connections separately when removing a reviewer. Clear the sessions table while stopped before re-adding a removed identity to prevent reuse of unexpired cookies.
- Use the documented production entry point behind HTTPS. Preserve the public Host header and protect the registration, authorisation and token routes with appropriate proxy rate limits. The optional trusted development launcher mode bypasses reviewer sign-in and is unsafe on a public network.
- The database contains private reviews and OAuth client metadata, including secrets for confidential clients. The portable backup strips these records, sessions and credential hashes. It still contains private project content.

## Reviewer-authorised merges

Every allowlisted reviewer can configure and confirm a merge on repositories accessible to the deployment GitHub App. Restrict its installation accordingly. Require trusted CI on main, protect workflow changes and never grant the app branch protection bypass. A passing workflow alone cannot establish that the right tests ran. Verify the actual PR diff and commit independently of agent-supplied screenshots. The server uses a short-lived, single-repository installation token. Project keys, publisher tokens, agent connections and unauthenticated Cloud previews have no merge rights. Portable database backups omit deployment opt-ins.
