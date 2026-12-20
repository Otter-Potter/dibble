"use strict";
function form(title, body, submit, save, accent = "primary") {
  show(
    title,
    `<form id="fields">${body}<p class="error" role="alert"></p><div class="row foot">
    ${btn("close", null, "Cancel", "plain")}<button class="${accent}" type="submit">${attr(submit)}</button></div></form>`,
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
  const open = feature.comments.filter((c) => !c.resolved).length;
  form(
    options[val] + " feature",
    `<h3>${attr(feature.title)}</h3>
   <p>${attr(build.version)} · ${build.revision.slice(0, 8)} · ${open} open comment${open === 1 ? "" : "s"}</p>
   <label>Decision note <textarea name="message" maxlength="6000" rows="4" placeholder="${val === "approved" ? "Optional note" : "What should change?"}"></textarea></label>
   <p>Your agent can read this decision the next time it checks. Deployment stays separate.</p>`,
    options[val],
    async (data) => {
      await api("features/" + fid + "/decision", { ...data, status: val, revision: build.revision });
      await sync();
      actions.close();
      actions.doneFeedback();
      notify(lab[val] + " · Saved");
    },
    val === "approved" ? "accept" : val === "rejected" ? "reject" : "primary",
  );
};
actions.buildInfo = () => {
  show(
    "Review history",
    `<h3>${attr(build.title)}</h3><p>${attr(project.name)} · ${attr(build.version)}</p>
    <code>${build.revision}</code><p>${badge(build.status)}</p>
    ${build.features.map((f) => `<div class="history"><h3>${attr(f.title)}</h3>${f.decisions.map((d) => `<div class="row">${badge(d.status)} <small>${dateLabel(d.created)}</small></div><p>${attr(d.message)}</p>`).join("") || "<p>No decisions recorded.</p>"}</div>`).join("")}
    <div class="row foot">${!closed() && feature.status !== "pending" ? btn("decide", "rotate-ccw", "Reopen feature", "outline", "", "data-value=pending") : ""}
    ${build.status === "approved" ? btn("released", "rocket", "Record release", "primary") : ""}</div>`,
  );
};
actions.released = () =>
  form(
    "Record release",
    `<p>Only record ${attr(build.version)} as released if you have already deployed ${build.revision.slice(0, 8)}. This closes the review and does not run a deployment.</p>`,
    "Record release",
    async () => {
      await api("builds/" + build.id + "/released", { revision: build.revision });
      location.reload();
    },
  );
actions.handoff = async () => {
  if (!canShare()) return;
  await sync();
  if (!canShare()) return notify("Record a decision for every feature before sharing.");
  const pull = project.repo && !build.archived && build.revision.length === 40;
  show(
    "Share review",
    `<p>Comments and decisions are saved. Your agent can read them when you ask it to check this review.</p>
    ${pull && !catalog.github ? "<p>PR submission requires a GitHub export token on the Dibble server.</p>" : ""}
    <div class="row wrap">${pull && catalog.github ? btn("pullTargets", "git-branch", "Share to pull request", "accept") : ""}
    ${btn("copyReport", "copy", "Copy feedback", pull && catalog.github ? "outline" : "primary")}${btn("link", "link", "Copy private link", "outline")}</div>
    <div class="error" id="pullError" role="alert"></div>
    <pre class="report">${attr(build.report)}</pre>
    ${build.github ? `<a class="btn outline" rel="noopener noreferrer" target="_blank" href="${attr(build.github)}">View GitHub issue ${icon("external-link")}</a>` : catalog.github && project.repo && !build.archived ? btn("github", "git-branch", "Create private GitHub issue", "outline") : ""}
    <div class="foot">${btn("connect", "terminal", "Connect an agent", "plain")}</div>`,
  );
};
actions.link = () => copy(location.origin + "/review/?build=" + build.id + "&feature=" + feature.id);
actions.copyReport = () => copy(build.report);
actions.github = () =>
  form(
    "Share with GitHub",
    `<p>Post this review’s text and private links to <b>${attr(project.repo)}</b>? Repository members can read the issue. Images stay in Dibble.</p>`,
    "Create issue",
    async () => {
      await api("builds/" + build.id + "/github", { revision: build.revision });
      await actions.handoff();
    },
  );

actions.pullTargets = async () => {
  const path = "builds/" + build.id + "/pulls";
  const error = $("#pullError");
  error.textContent = "Checking open pull requests…";
  let result;
  try {
    result = await api(path);
  } catch (err) {
    error.textContent = err.message;
    return;
  }
  if (!panel.isConnected || !error.isConnected) return;
  const { repo, targets, snapshot, text } = result;
  if (!targets.length) {
    error.textContent = "No open PR in " + repo + " has this exact commit at its head.";
    return;
  }
  const options = targets.map(p => `<option value="${p.number}">#${p.number} · ${attr(p.title)}</option>`).join("");
  form(
    "Submit review to GitHub",
    `<label>Pull request in ${attr(repo)}
      <select name="number" required>${targets.length > 1 ? '<option value="">Choose a pull request</option>' : ""}${options}</select></label>
      <p>Everyone with repository access, including connected agents, can read this comment. Screenshots stay in Dibble. Posting won’t start an agent.</p>
      <pre class="report">${attr(text)}</pre>`,
    "Submit to PR",
    async ({ number }) => {
      const { url } = await api(path + "/" + number + "/" + snapshot, {});
      show("Review submitted", `<a class="btn outline" target="_blank" rel="noopener noreferrer" href="${attr(url)}">View comment on ${attr(repo)} #${number} ${icon("external-link")}</a>`);
    },
    "accept",
  );
};
