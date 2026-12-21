"use strict";

function reviewAction(ready) {
  if (build.merged)
    return btn("deployment", "rocket", "Deployment status", "outline share", "Deployment status");
  const enabled = project.deployWorkflow && !closed();
  if (enabled && ready && build.status === "approved")
    return btn("deployment", "rocket", "Approve & deploy", "accept share", "Approve & deploy");
  const label = enabled ? "Share feedback" : "Share review";
  return btn("handoff", "send", label, ready ? "accept share" : "outline share",
    label, ready ? "" : 'disabled aria-description="Record a decision for every feature to share this review."');
}

actions.deploymentSettings = () => {
  const {slug, name, repo, deployWorkflow} = project;
  const path = "projects/" + slug + "/deployment";
  const blocked = !repo || !catalog.deployConfigured;
  const help = !repo ? "Link this project to its GitHub repository first."
    : "Ask the server owner to configure the deployment GitHub App, then refresh this page.";
  form("Project settings", `
    <div class="recipient deployment">
      <div class="row">${icon("rocket")}<strong>${attr(name)}</strong></div>
      <small>${attr(repo || "No GitHub repository linked")}</small>
      <label><input type="checkbox" name="enabled" ${deployWorkflow ? "checked" : ""}
        ${blocked && !deployWorkflow ? "disabled" : ""}>Approve &amp; deploy</label>
      <p>Once every feature is approved, a reviewer can confirm the merge into <strong>main</strong>. GitHub Actions handles deployment.</p>
      ${blocked ? `<p>${help}</p>` : ""}
    </div>
    <div class="workflow-setup" aria-live="polite">
      ${deployWorkflow ? `<div class="row saved-workflow"><strong>${icon("circle-check")} ${attr(deployWorkflow)}</strong>
        <button type="button" class="plain">Change workflow</button></div>`
        : `<div class="row">${icon("git-branch")}<strong>Automatic setup</strong></div>
           <p>Dibble will find the deployment workflow on GitHub when you save.</p>`}
    </div>`, "Save settings", save);
  const fields = $("#fields");
  const toggle = fields.elements.enabled;
  const submit = $("[type=submit]", fields);
  const setup = $(".workflow-setup", fields);
  const error = $(".error", fields);
  const change = $("button", setup);
  if (!blocked) error.insertAdjacentHTML("afterend", `
    <div class="workflow-help">
      <a href="https://github.com/settings/installations" target="_blank" rel="noopener noreferrer">App access ↗</a>
      <a href="https://github.com/${attr(repo)}/actions" target="_blank" rel="noopener noreferrer">GitHub Actions ↗</a>
    </div>`);

  function update() {
    error.textContent = "";
    setup.hidden = blocked || !toggle.checked;
    if (fields.elements.workflow) fields.elements.workflow.disabled = setup.hidden;
    submit.disabled = blocked && (!deployWorkflow || toggle.checked);
  }
  toggle.onchange = update;
  update();

  function choose(choices, message) {
    setup.innerHTML = `<label>Deployment workflow<select name="workflow" required>
      <option value="">Select a workflow</option>
      ${choices.map(c => `<option value="${attr(c.workflow)}">${attr(c.name)} (${attr(c.workflow)})</option>`).join("")}
    </select></label><p>${attr(message)}</p>`;
    fields.elements.workflow.focus();
  }
  function busy(value) {
    toggle.disabled = value;
    if (change) change.disabled = value;
    if (fields.elements.workflow) fields.elements.workflow.disabled = value;
    submit.disabled = value;
    submit.textContent = value ? "Checking GitHub…" : "Save settings";
  }
  if (change) change.onclick = async () => {
    error.textContent = "";
    busy(true);
    try {
      const {choices} = await api(path + "/workflows");
      choose(choices, "Choose the workflow that deploys to main.");
    } catch (err) {
      error.textContent = err.message;
    } finally {
      busy(false);
    }
  };
  async function save(data) {
    const enabled = !!data.enabled;
    const workflow = data.workflow || deployWorkflow;
    error.textContent = "";
    busy(true);
    try {
      const result = await api(path, enabled && workflow ? {enabled, workflow} : {enabled}, "PUT");
      if (project?.slug === slug) {
        project.deployWorkflow = result.workflow || null;
        if (build) $("header").outerHTML = header();
      }
      if (fields.isConnected) actions.close();
      notify(enabled ? "Approve & deploy enabled with " + result.workflow : "Approve & deploy disabled");
    } catch (err) {
      if (err.choices?.length) choose(err.choices, err.message);
      else throw err;
    } finally {
      busy(false);
    }
  }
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
      ${btn("handoff", "send", "Share feedback instead", "plain full")}`, "replace");
    const button = $("#confirm-merge");
    const error = $("#panel [role=alert]");
    button.onclick = async () => {
      button.disabled = true;
      button.textContent = "Checking and merging…";
      try {
        const result = await api(path, {number, revision, snapshot});
        if (build?.id === id) {
          build.merged = true;
          $("header").outerHTML = header();
        }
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
    if (!build.merged) status.insertAdjacentHTML("afterend", btn("handoff", "send", "Share feedback", "outline full"));
  }
};
