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

function publishingOptions(choices, current) {
  const labels = choices.map(({name, workflow}) => {
    const short = name.replace(/^(publish|deploy|release) (the )?/i, "")
      .replace(/ (checks and publishing|build and deploy)$/i, "").trim();
    return short ? short[0].toUpperCase() + short.slice(1) : workflow;
  });
  return choices.map(({name, workflow}, i) => {
    // Keep similarly named destinations distinguishable without requiring file names.
    const text = labels[i];
    const duplicate = labels.indexOf(text) !== labels.lastIndexOf(text);
    const title = duplicate ? `${name} (${workflow})` : text;
    const glyph = /docs|documentation/i.test(text) ? "book-open" : /website/i.test(text) ? "monitor" : "rocket";
    return `<label class="publish-option">
      <input type="radio" name="workflow" value="${attr(workflow)}" required ${workflow === current ? "checked" : ""}>
      ${icon(glyph)}<span>${attr(title)}</span>
    </label>`;
  }).join("");
}

actions.deploymentSettings = () => {
  const {slug, name, repo, deployWorkflow} = project;
  const path = "projects/" + slug + "/deployment";
  const blocked = !repo || !catalog.deployConfigured;
  const help = !repo ? "Connect this project to GitHub first."
    : "Ask your administrator to connect Dibble to GitHub, then refresh this page.";
  form("Project settings", `
    <div class="recipient deployment">
      <div class="row">${icon("rocket")}<strong>${attr(name)}</strong></div>
      <small>${attr(repo || "No GitHub repository linked")}</small>
      <label><input type="checkbox" name="enabled" ${deployWorkflow ? "checked" : ""}
        ${blocked && !deployWorkflow ? "disabled" : ""}>Approve &amp; deploy</label>
      <p>After approving every feature, you can choose to publish the update. Saving these settings won’t publish anything.</p>
      ${blocked ? `<p>${help}</p>` : ""}
    </div>
    <div class="workflow-setup" aria-live="polite">
      ${deployWorkflow ? `<div class="row saved-workflow"><strong>${icon("circle-check")} ${attr(deployWorkflow)}</strong>
        <button type="button" class="plain">Change workflow</button></div>`
        : `<div class="row">${icon("git-branch")}<strong>Automatic setup</strong></div>
           <p>Dibble will check how your project goes live when you save.</p>`}
    </div>`, "Save settings", save);
  const fields = $("#fields");
  const toggle = fields.elements.enabled;
  const submit = $("[type=submit]", fields);
  const setup = $(".workflow-setup", fields);
  const error = $(".error", fields);
  const change = $("button", setup);
  let retryChange = false;
  if (!blocked) error.insertAdjacentHTML("afterend", `
    <div class="workflow-help">
      <a class="btn outline" href="https://github.com/settings/installations" target="_blank" rel="noopener noreferrer">
        ${icon("lock")}Allow access on GitHub${icon("external-link", 15)}</a>
      <a class="btn outline" href="https://github.com/${attr(repo)}/actions" target="_blank" rel="noopener noreferrer">
        ${icon("git-branch")}Open GitHub Actions${icon("external-link", 15)}</a>
    </div>`);

  function update(busy = false) {
    toggle.disabled = busy || (blocked && !deployWorkflow);
    setup.hidden = blocked || !toggle.checked;
    if (change) change.disabled = busy;
    for (const option of $$("input", setup)) option.disabled = busy || setup.hidden;
    submit.disabled = busy || (blocked && (!deployWorkflow || toggle.checked));
    submit.textContent = busy ? "Checking GitHub…" : error.textContent ? "Try again" : "Save settings";
  }
  toggle.onchange = () => {
    retryChange = false;
    error.textContent = "";
    update();
  };
  update();

  function choose(choices, message) {
    const unsure = choices.every(c => c.suggested === false);
    setup.innerHTML = `<fieldset class="publish-options">
      <legend>${unsure ? "How does this project go live?" : "What are you publishing?"}</legend>
      <p>${unsure ? attr(message) : "Choose what you want Dibble to track after approval."}</p>
      ${publishingOptions(choices, deployWorkflow)}
    </fieldset>`;
    ($("input:checked", setup) || $("input", setup)).focus();
  }
  async function loadChoices() {
    retryChange = false;
    error.textContent = "";
    update(true);
    try {
      const {choices} = await api(path + "/workflows");
      choose(choices, "Only select this option if it publishes your project.");
    } catch (err) {
      retryChange = true;
      error.textContent = err.message;
    } finally {
      update();
    }
  }
  if (change) change.onclick = loadChoices;
  async function save(data) {
    if (retryChange) return loadChoices();
    const enabled = !!data.enabled;
    const workflow = data.workflow || deployWorkflow;
    error.textContent = "";
    update(true);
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
      else error.textContent = err.message;
    } finally {
      update();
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
