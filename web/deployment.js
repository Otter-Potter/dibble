"use strict";

function reviewAction(ready) {
  if (build.merged && !catalog.cloud)
    return btn("deployment", "rocket", "Deployment status", "outline share", "Deployment status");
  const enabled = project.deployWorkflow && !build.merged && !build.released && !build.archived;
  // Previously shared approvals can still be deployed after a project opts in.
  if (enabled && (ready || build.submitted) && build.status === "approved")
    return btn("deployment", "rocket", "Approve & deploy", "accept share", "Approve & deploy");
  if (build.submitted === "agent")
    return btn("receipt", "check", "Shared", "outline share", "View sharing receipt");
  if (closed())
    return btn("buildInfo", "history", "History", "outline share", "Review history");
  const label = enabled ? "Share feedback" : "Share review";
  return btn("handoff", "send", label, ready ? "accept share" : "outline share",
    label, ready ? "" : 'disabled aria-description="Record a decision for every feature to share this review."');
}

actions.deploymentSettings = () => {
  const {slug, name, repo, deployWorkflow} = project;
  const blocked = !repo || !catalog.deployConfigured;
  form("Project settings", `
    <div class="recipient deployment">
      <div class="row">${icon("rocket")}<strong>${attr(name)}</strong></div>
      <small>${attr(repo || "No GitHub repository linked")}</small>
      <label><input type="checkbox" name="enabled" ${deployWorkflow ? "checked" : ""}
        ${blocked && !deployWorkflow ? "disabled" : ""}>Approve &amp; deploy</label>
      <p>After every feature is approved, a reviewer can merge the exact commit into <strong>main</strong>. GitHub Actions handles deployment.</p>
      ${blocked ? "<p>Link a repository and configure the deployment GitHub App on the server to enable this option.</p>" : ""}
    </div>
    ${entry("GitHub Actions workflow", "workflow", "check.yml",
      'value="' + attr(deployWorkflow || "check.yml") + '" required pattern="[a-zA-Z0-9_\\-][a-zA-Z0-9_.\\-]{0,100}\\.ya?ml"')}
    <small>Use the workflow filename that tests the PR and deploys on push to main.</small>`,
    "Save settings", async data => {
      await api("projects/" + slug + "/deployment", {enabled: !!data.enabled, workflow: data.workflow}, "PUT");
      location.reload();
    });
};

const deliveryLabels = {
  waiting: "Waiting for GitHub Actions",
  running: "Workflow in progress",
  failed: "Workflow failed or cancelled",
  skipped: "Deployment skipped",
  unconfirmed: "Workflow passed · Deployment unconfirmed",
  completed: "Deployment job passed",
  queued: "Queued in Coolify",
};

function deploymentStatus(info) {
  const url = "https://github.com/" + info.repo;
  show("Deployment status", `<div class="recipient deployment" role="status">
    <div class="row receipt">${icon("check")}Merged PR #${info.number} into main</div>
    <small>${attr(info.repo)} · ${attr(info.sha.slice(0, 8))}</small>
    <strong>${deliveryLabels[info.state]}</strong>
    <p>Check the deployment provider to confirm when this version is live.</p>
    <a target="_blank" rel="noopener noreferrer" href="${attr(url)}/actions${info.run ? "/runs/" + info.run : ""}">View GitHub Actions ↗</a>
  </div>${btn("deployment", "history", "Refresh status", "outline full")}`, "replace");
}

actions.deployment = async () => {
  const id = build.id;
  const path = "builds/" + id + "/deployment";
  show(build.merged ? "Deployment status" : "Approve & deploy",
    '<p role="status">Checking GitHub…</p>', "replace");
  const status = $("#panel [role=status]");
  try {
    const info = await api(path);
    if (!status.isConnected) return;
    if (info.state) return deploymentStatus(info);
    const {repo, number, revision, snapshot, workflow} = info;
    show("Approve & deploy", `
      <div class="recipient deployment">
        <div class="row receipt">${icon("circle-check")}All features approved</div>
        <small>${attr(repo)} → main</small>
        <a target="_blank" rel="noopener noreferrer" href="https://github.com/${attr(repo)}/pull/${number}">#${number} · ${attr(info.title)} ↗</a>
        <code>${attr(revision)}</code>
      </div>
      <p>Dibble will check GitHub’s tests and rules, ${info.draft ? "mark this draft ready for review, " : ""}then merge this commit into <strong>main</strong>.</p>
      <p>The merge triggers <strong>${attr(workflow)}</strong> for production. A failed deployment won’t undo the merge.</p>
      <p class="error" role="alert"></p>
      <button type="button" id="confirm-merge" class="accept full">${icon("rocket")}Merge &amp; deploy</button>
      ${canShare() ? btn("handoff", "send", "Share feedback instead", "plain full") : ""}`, "replace");
    const button = $("#confirm-merge");
    const error = $("#panel [role=alert]");
    button.onclick = async () => {
      button.disabled = true;
      button.textContent = "Checking and merging…";
      try {
        const result = await api(path, {number, revision, snapshot});
        if (build?.id === id) finishReview({merged: true});
        if (button.isConnected) deploymentStatus({...result, state: "waiting"});
        else notify("Merged PR #" + number + ". Check GitHub Actions for deployment.");
      } catch (err) {
        if (!button.isConnected) return notify(err.message);
        error.textContent = err.message;
        button.textContent = "Check again";
        button.onclick = actions.deployment;
        button.disabled = false;
      }
    };
  } catch (err) {
    if (!status.isConnected) return;
    status.textContent = err.message;
    if (canShare()) status.insertAdjacentHTML("afterend", btn("handoff", "send", "Share feedback", "outline full"));
  }
};
