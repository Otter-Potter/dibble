"use strict";
function form(title, body, submit, save, accent = "primary", placement = "sidebar") {
  show(
    title,
    `<form id="fields">${body}<p class="error" role="alert"></p><div class="row foot">
    ${btn("close", null, "Cancel", "plain")}<button class="${accent}" type="submit">${attr(submit)}</button></div></form>`,
    placement,
  );
  $("#fields").onsubmit = async (e) => {
    e.preventDefault();
    const target = e.target,
      button = $("[type=submit]", target);
    if (button.disabled) return;
    button.disabled = true;
    try {
      await save(Object.fromEntries(new FormData(target)), target);
    } catch (err) {
      $(".error", target).textContent = err.message;
    } finally {
      button.disabled = false;
    }
  };
}
function entry(title, name, placeholder = "", props = "") {
  return `<label>${title}<input name="${name}" placeholder="${attr(placeholder)}" ${props}></label>`;
}
function projectForm(repo = "") {
  form(
    "Add a project",
    `${catalog.githubPicker ? btn("newProject", "arrow-left", repo ? "Change repository" : "Choose from GitHub", "plain") : ""}
    ${entry("Project name", "name", "My project", "required maxlength=120")}
    ${entry("Project ID", "slug", "my-project", 'required maxlength="63" pattern="[a-z0-9][a-z0-9\\-]*"')}
    ${entry("GitHub repository <small>Optional</small>", "repo", "owner/repository")}
    ${entry("Test link <small>Optional</small>", "target", "https://test.example.com", "type=url")}`,
    "Create project",
    async (data) => {
      const p = await api("projects", data);
      location.assign("?project=" + p.slug + "&setup=1");
    },
  );
  const slug = $("[name=slug]");
  slug.oninput = () => (slug.dataset.edited = "yes");
  $("[name=name]").oninput = (e) => {
    if (!slug.dataset.edited)
      slug.value = e.target.value
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "-")
        .replace(/(^-|-$)/g, "")
        .slice(0, 63);
  };
  if (repo) {
    const name = $("[name=name]");
    $("[name=repo]").value = repo;
    name.value = repo.split("/")[1].replace(/[._-]+/g, " ").trim()
      .replace(/\b[a-z]/g, (letter) => letter.toUpperCase()) || repo.split("/")[1];
    name.dispatchEvent(new Event("input"));
    const base = slug.value.replace(/-$/, "") || "project";
    let candidate = base;
    for (let i = 2; catalog.projects.some((p) => p.slug === candidate); i++)
      candidate = base.slice(0, 62 - String(i).length) + "-" + i;
    slug.value = candidate;
  }
  panel.scrollTop = 0;
}
function featureFields() {
  return `<fieldset><legend>Feature</legend>
    ${entry("Feature name", "feature", "What changed?", "required maxlength=120")}
    <label>Description<textarea name="summary" maxlength="6000" rows="2" placeholder="What should the reviewer try?"></textarea></label>
    ${entry("Test link", "target", project.target || "https://test.example.com/feature", "type=url")}
    <label>Screenshots <small>PNG, JPEG or WebP</small><input type="file" name="shots" accept="image/jpeg,image/webp,image/png" multiple></label>
    <details><summary>Compare with previous screenshots</summary><p>Choose the originals in the same order as the new screenshots.</p>
    <input type="file" name="prior" aria-label="Before screenshots" accept="image/jpeg,image/webp,image/png" multiple></details></fieldset>`;
}
actions.addFeature = (el) => el.insertAdjacentHTML("beforebegin", featureFields());
async function fileImage(file) {
  if (file.size > 9000000) throw Error("Keep each screenshot under 9 MB.");
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(",")[1]);
    reader.onerror = () => reject(Error("Unable to read this screenshot."));
    reader.readAsDataURL(file);
  });
}
actions.newBuild = () => {
  form(
    "New review",
    `<p>${attr(project.name)} · Approvals apply to this build only.</p>
    ${entry("Build title", "title", "Release name", "required maxlength=120")}
    ${entry("Version", "version", "v1.0.0", "required maxlength=120")}
    ${entry("Commit SHA or build digest", "revision", "Full Git SHA or SHA-256", "required pattern=[a-fA-F0-9]{40}|[a-fA-F0-9]{64}")}
    ${featureFields()}${btn("addFeature", "plus", "Add feature", "outline")}
    <label>Release notes <small>Optional</small><textarea name="notes" rows="3" maxlength="40000"></textarea></label>`,
    "Submit for review",
    async (data, form) => {
      const features = [];
      let total = 0;
      for (const group of $$("fieldset", form)) {
        const after = $("[name=shots]", group).files,
          prior = $("[name=prior]", group).files,
          images = [];
        if (prior.length && prior.length !== after.length)
          throw Error("Choose a before image for every screenshot.");
        for (let i = 0; i < after.length; i++) {
          const label = after[i].name.replace(/\.[^.]+$/, "");
          total += after[i].size + (prior[i]?.size || 0);
          if (total > 35000000) throw Error("Use less than 35 MB of screenshots per build.");
          images.push({ label, data: await fileImage(after[i]) });
          if (prior.length) images.push({ label, data: await fileImage(prior[i]), prior: true });
        }
        features.push({
          title: $("[name=feature]", group).value,
          summary: $("[name=summary]", group).value,
          target: $("[name=target]", group).value,
          images,
        });
      }
      const b = await api("builds", {
        project: project.slug,
        title: data.title,
        version: data.version,
        revision: data.revision.toLowerCase(),
        notes: data.notes,
        features,
      });
      location.assign("?build=" + b.id);
    },
  );
};
actions.decide = (el) => {
  if (closed()) return actions.buildInfo();
  $("#notice").classList.remove("show");
  const val = el.dataset.value;
  const options = {
    approved: "Approve",
    changes: "Request changes",
    rejected: "Reject",
    pending: "Reopen",
  };
  if (!val) {
    show(
      "Review feature",
      `<p>${attr(feature.title)}</p><div class="choices">${Object.entries(options)
        .filter(([s]) => s !== feature.status)
        .map(([s, n]) =>
          btn(
            "decide",
            glyph[s],
            n,
            s === "approved" ? "accept" : s === "rejected" ? "outline danger" : "outline",
            "",
            `data-value="${s}"`,
          ),
        )
        .join("")}</div>`,
    );
    return;
  }
  const fid = feature.id;
  const {id, revision} = build;
  const open = feature.comments.filter((c) => !c.resolved).length;
  form(
    val === "changes" ? options[val] : options[val] + " feature",
    `<h3>${attr(feature.title)}</h3>
   <p>${attr(build.version)} · ${build.revision.slice(0, 8)} · ${open} open comment${open === 1 ? "" : "s"}</p>
   <label>Decision note <textarea name="message" maxlength="6000" rows="4" placeholder="${val === "approved" ? "Optional note" : "What should change?"}"></textarea></label>`,
    options[val],
    async (data, fields) => {
      await api("features/" + fid + "/decision", { ...data, status: val, revision });
      if (build?.id !== id) return;
      await sync();
      // The reviewer may have left the decision panel while the save was in flight.
      if (!fields.isConnected || feature?.id !== fid) return;
      actions.close();
      actions.doneFeedback();
      if (closed() || feature.status !== val || !decided(feature)) return notify(lab[val] + " · Saved");
      return advanceReview();
    },
    val === "approved" ? "accept" : val === "rejected" ? "reject" : "primary",
    "replace",
  );
};
function advanceReview() {
  const {features} = build;
  const pending = features.filter(f => !decided(f));
  if (pending.length) {
    // Wrap to the first unfinished feature if the reviewer started partway through.
    const index = features.indexOf(feature);
    const next = features.find((f, i) => i > index && !decided(f)) || pending[0];
    choose(next);
    $(".intro h1").focus({preventScroll: true});
    $(".feat.selected").scrollIntoView({block: "nearest"});
    notify(`Decision saved · ${features.length - pending.length} of ${features.length} reviewed`);
    return;
  }
  // Both panels only preview the handoff. Sending or merging needs a separate click.
  $("header .share").focus({preventScroll: true});
  return readyForDeployment(project, build) ? actions.deployment() : actions.handoff();
}
function reopenReviewButton(classes) {
  if (!build.submitted || build.merged || build.archived || build.released) return "";
  return btn("reopen", "rotate-ccw", "Reopen review", classes);
}
actions.buildInfo = () => {
  show(
    "Review history",
    `<h3>${attr(build.title)}</h3><p>${attr(project.name)} · ${attr(build.version)}</p>
    <code>${build.revision}</code><p>${badge(build.status)}</p>
    ${build.submitted === "agent" ? btn("receipt", "check", "View sharing receipt", "outline full") : ""}
    ${build.features.map((f) => `<div class="history"><h3>${attr(f.title)}</h3>${f.decisions.map((d) => `<div class="row">${badge(d.status)} <small>${dateLabel(d.created)}</small></div><p>${attr(d.message)}</p>`).join("") || "<p>No decisions recorded.</p>"}</div>`).join("")}
    <div class="row foot">${!closed() && feature.status !== "pending" ? btn("decide", "rotate-ccw", "Reopen feature", "outline", "", "data-value=pending") : ""}
    ${reopenReviewButton("outline")}
    ${build.status === "approved" ? btn("released", "rocket", "Record release", "primary") : ""}</div>`,
    "beside",
  );
};
actions.reopen = () =>
  form(
    "Reopen review",
    `<p>Return ${attr(build.version)} to the review queue? Your decisions and comments will stay in place.
    ${build.submitted === "agent" ? "This clears the sharing receipt. Share again when your changes are ready." : "Any existing pull request comment will stay on GitHub."}</p>`,
    "Reopen review",
    async () => {
      await api("builds/" + build.id + "/reopen", { revision: build.revision });
      location.reload();
    },
    "primary",
    "replace",
  );
actions.released = () =>
  form(
    "Record release",
    `<p>Only record ${attr(build.version)} as released if you have already deployed ${build.revision.slice(0, 8)}. This closes the review and does not run a deployment.</p>`,
    "Record release",
    async () => {
      await api("builds/" + build.id + "/released", { revision: build.revision });
      location.replace("?project=" + project.slug);
    },
  );
actions.handoff = () => canShare() && openSharing();
actions.receipt = () => openSharing();
async function openSharing() {
  const path = "builds/" + build.id + "/share";
  show(build.submitted ? "Sharing receipt" : "Share review", '<p role="status">Checking connected agents…</p>', "replace");
  const status = $("#panel [role=status]");
  try {
    const review = await api(path);
    if (status.isConnected) renderShare(review, path);
  } catch (err) {
    if (status.isConnected) status.textContent = err.message;
  }
}

function feedbackPrompt({id, version, title, notes}, repo) {
  // Only copy numeric references. Build text can come from an untrusted submitter.
  const numbers = new Set();
  for (const text of [version, title]) {
    for (const match of (text || "").matchAll(/\b(?:PR|pull request)(?:\s*#\s*|\s+)([1-9]\d{0,14})\b/gi))
      numbers.add(match[1]);
  }
  const links = /(?:^|[\s(<])https:\/\/github\.com\/([\w.-]+\/[\w.-]+)\/pull\/([1-9]\d{0,14})\b/gi;
  for (const [, ownerRepo, number] of (notes || "").matchAll(links)) {
    if (ownerRepo.toLowerCase() === repo?.toLowerCase()) numbers.add(number);
  }
  if (numbers.size === 1) return `PR #${[...numbers][0]} feedback shared in Dibble.`;
  return Number.isSafeInteger(id) ? `Feedback shared in Dibble for review #${id}.` : "Feedback shared in Dibble.";
}

function renderShare(review, path, prompt = "") {
  const recipients = review.agents.map(agent => {
    const time = agent.fetched_at || agent.shared_at;
    const receipt = time ? (agent.fetched_at ? "Retrieved" : "Shared") + " · " +
      new Date(time * 1000).toLocaleString(undefined, {dateStyle: "medium", timeStyle: "short"}) : "";
    return `<div class="recipient">
      <div class="row">${icon("terminal")}<strong><bdi>${attr(agent.label)}</bdi></strong></div>
      <small>${attr(agent.callback)} · Connected ${dateLabel(agent.created)}</small>
      ${receipt ? `<div class="row receipt" role="status">${icon("check")}${attr(receipt)}</div>` :
        btn("shareAgent", "send", "Share with " + agent.label, "accept full", "", 'data-id="' + agent.id + '"')}
    </div>`;
  }).join("");
  show(review.submitted ? "Sharing receipt" : "Share review", `
    <div class="share-summary">
      <strong>${attr(review.version)}</strong> · <code>${attr(review.revision.slice(0, 8))}</code>
      ${review.features.map(f => `<div class="row"><span>${attr(f.title)}</span>${badge(f.status)}</div>`).join("")}
    </div>
    ${recipients ? `${recipients}${!prompt && review.agents.some(a => a.shared_at && !a.fetched_at) ? "<p>Ask your agent to check the review.</p>" : ""}` :
      review.submitted ? "<p>This review was submitted. Its receipt is no longer available.</p>" :
      `<p>No agent is connected to this project yet.</p>${btn("connect", "terminal", "Connect an agent", "primary full")}`}
    ${prompt ? '<div id="agent-prompt" role="status">Copying prompt…</div>' : ""}
    <div class="error" role="alert"></div>`, "replace");
  if (prompt) {
    const box = $("#agent-prompt");
    actions.copyPrompt = async (button) => {
      if (button) button.disabled = true;
      try {
        await navigator.clipboard.writeText(prompt);
        box.innerHTML = `<strong>${icon("check")} Prompt in clipboard</strong>
          <p>Paste it into your agent’s chat.</p>`;
      } catch {
        box.innerHTML = `<p>${attr(prompt)}</p>${btn("copyPrompt", "copy", "Copy prompt", "outline full")}
          ${button ? "<p>Select the prompt above and copy it manually.</p>" : ""}`;
      }
    };
    actions.copyPrompt();
  }
  actions.shareAgent = async (button) => {
    button.disabled = true;
    try {
      const result = await api(path + "/" + button.dataset.id + "/" + review.snapshot, {});
      finishReview({submitted: result.submitted});
      if (button.isConnected) renderShare(result, path,
        result.submitted === "agent" ? feedbackPrompt(build, project.repo) : "");
    } catch (err) {
      if (button.isConnected) {
        $("#panel [role=alert]").textContent = err.message;
        button.disabled = false;
      }
    }
  };
}
