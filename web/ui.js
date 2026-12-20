"use strict";
const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const attr = (x) =>
  String(x ?? "").replace(
    /[<>"'&]/g,
    (c) => ({ "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;", "&": "&amp;" })[c],
  );
const icon = (name, size = 17) =>
  `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${glyphs[name] || ""}</svg>`;
const btn = (id, g, text = "", cls = "", tip = "", params = "") =>
  `<button type="button" data-do="${id}" class="${cls}" ${tip ? `aria-label="${attr(tip)}" title="${attr(tip)}"` : ""} ${params}>${g ? icon(g) : ""}${attr(text)}</button>`;
const lab = {
  pending: "Needs review",
  changes: "Changes requested",
  approved: "Approved",
  rejected: "Rejected",
  released: "Released",
  archive: "Archive",
};
const glyph = {
  pending: "circle-dashed",
  changes: "message-circle",
  approved: "circle-check",
  rejected: "circle-x",
  released: "rocket",
  archive: "archive",
};
const badge = (s) => `<span class="badge ${s}">${icon(glyph[s], 14)}${lab[s]}</span>`;
const dateLabel = (t) =>
  new Date(t * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
const brand = `<a class="brand" href="/review/"><img alt="" width="32" height="32" src="/review-static/mark.svg">Dibble</a>`;
const avatar = (p) =>
  `<span class="avatar" style="--h:${[...p.name].reduce((n, c) => n + c.charCodeAt(0), 0) % 44 + 4}">${attr(
    p.name
      .split(/\s+/)
      .slice(0, 2)
      .map((w) => w[0])
      .join("")
      .toUpperCase(),
  )}</span>`;
try {
  const queryString = sessionStorage.getItem("returnToReview");
  sessionStorage.removeItem("returnToReview");
  if (!location.search && queryString?.startsWith("?"))
    history.replaceState(null, "", "/review/" + queryString);
} catch {
  /* Continue on the current URL if storage is disabled. */
}
const query = new URLSearchParams(location.search);
const modal = $("#modal");
const touch = matchMedia("(max-width: 1040px)");
let catalog,
  project,
  build,
  feature,
  image,
  oldImage,
  before = false,
  zoom = 1,
  mark = null,
  focusNote = null;
let timer;
const actions = {};
const closed = () => !!(build?.released || build?.archived);
function notify(msg) {
  clearTimeout(timer);
  $("#notice").textContent = msg;
  $("#notice").classList.add("show");
  timer = setTimeout(() => $("#notice").classList.remove("show"), 4600);
}
async function api(path, body, method) {
  const res = await fetch("/desk/" + path, {
    method: method || (body ? "POST" : "GET"),
    headers: { "X-Review": "1", "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401) {
    location.reload();
    throw Error("Please sign in again.");
  }
  const data = await res.json().catch(() => ({ detail: "The server did not respond. Please try again." }));
  if (!res.ok) throw Error(data.detail || "Could not save. Please try again.");
  return data;
}
function show(title, html) {
  modal.innerHTML = `<div class="row dialog-top"><h2 id="dialog-title">${attr(title)}</h2>${btn("close", "x", "", "plain", "Close")}</div>${html}`;
  modal.setAttribute("aria-labelledby", "dialog-title");
  if (!modal.open) modal.showModal();
}
actions.close = () => modal.close();
modal.addEventListener("click", (e) => {
  if (e.target !== modal) return;
  const r = modal.getBoundingClientRect();
  if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) modal.close();
});
async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
    notify("Copied to clipboard");
    return true;
  } catch {
    show("Copy text", `<textarea id="clip" rows="9" readonly>${attr(text)}</textarea>`);
    $("#clip").select();
    return false;
  }
}
document.addEventListener("click", async (e) => {
  const el = e.target.closest("[data-do]");
  if (!el || el.disabled || el.dataset.busy) return;
  const action = actions[el.dataset.do];
  if (!action) return;
  el.dataset.busy = 1;
  try {
    await action(el, e);
  } catch (err) {
    notify(err.message);
  } finally {
    delete el.dataset.busy;
  }
});
function projectMenu() {
  return `<div class="projects">${catalog.projects.map((p) => `<a class="choice" href="?project=${p.slug}">${avatar(p)}<span>${attr(p.name)}<small>${p.builds.length} builds</small></span>${p.slug === project?.slug ? icon("check") : ""}</a>`).join("")}</div>
  <div class="row foot">${btn("newProject", "plus", "Add project", "primary")}</div>`;
}
actions.projects = () => show("Projects", projectMenu());
actions.drawer = () => {
  if (document.body.classList.contains("feedback")) document.body.classList.remove("feedback");
  else document.body.classList.toggle("drawer");
};
actions.inbox = () => {
  show(
    "Review queue",
    catalog.projects
      .map((p) => {
        const items = p.builds.filter((b) => !b.released && !b.archived);
        return `<h3 class="section-title">${attr(p.name)}</h3>${items.map((b) => `<a class="choice" href="?build=${b.id}"><span>${attr(b.title)}<small>${attr(b.version)} · ${b.open} open comments</small></span>${badge(b.status)}</a>`).join("") || "<p>No open builds.</p>"}`;
      })
      .join("") || "<p>Connect a project to begin.</p>",
  );
};
actions.history = () =>
  show(
    "Build history",
    project.builds
      .map(
        (b) =>
          `<a class="choice" href="?build=${b.id}"><span>${attr(b.title)}<small>${attr(b.version)} · ${dateLabel(b.created)} · ${b.revision.slice(0, 8)}</small></span>${badge(b.status)}</a>`,
      )
      .join("") || "<p>No reviews yet.</p>",
  );
const decided = (f) => ["approved", "changes", "rejected"].includes(f.status);
const canShare = () => !!build?.features.length && build.features.every(decided);
function sidebar() {
  const active = catalog.projects.flatMap(pendingReviews).length;
  const progress = build?.features.filter(decided).length;
  return `<aside id="side"><div class="logoRow">${brand}${btn("drawer", "x", "", "plain narrow", "Close menu")}</div>
    <div class="sideBody">
    <a class="plain left btn" href="/review/">${icon("layers")}Project dashboard</a>
    ${project ? `<button class="switcher" data-do="projects">${avatar(project)}<span>${attr(project.name)}</span>${icon("chevrons-up-down", 16)}</button>` : btn("newProject", "plus", "Add project", "primary")}
    <button class="plain left" data-do="inbox">${icon("inbox")}Review queue<b class="count">${active}</b></button>
    ${project ? btn("history", "history", "Build history", "plain left") + btn("newBuild", "plus", "New review", "plain left") : ""}
    ${
      build
        ? `<div class="divider"></div><div class="row caps">Features<span>${progress} / ${build.features.length}</span></div>
    <div class="features">${build.features.map((f) => `<button data-do="feature" data-id="${f.id}" class="plain feat ${feature.id === f.id ? "selected" : ""}" ${feature.id === f.id ? 'aria-current="page"' : ""}><span class="${f.status}" title="${lab[f.status]}">${icon(glyph[f.status], 16)}</span><span>${attr(f.title)}</span>${f.comments.filter((c) => !c.resolved).length ? `<b class="count">${f.comments.filter((c) => !c.resolved).length}</b>` : ""}</button>`).join("")}</div>
    ${build.notes ? btn("notes", "file-text", "Release notes", "plain left") : ""}`
        : ""
    }
    </div><footer>${btn("newProject", "folder-plus", "Add project", "plain left")}
      ${btn("connect", "terminal", "Connect an agent", "plain left")}
      ${catalog.cloud ? "" : agentLink("plain left btn")}
      ${catalog.cloud ? "" : btn("logout", "log-out", "Sign out", "plain left")}
    </footer></aside><button class="scrim" aria-label="Close navigation" data-do="drawer"></button>`;
}
function header() {
  const ready = canShare();
  return `<header><div class="row titleRow">${btn("drawer", "menu", "", "plain narrow", "Open projects and features")}
    <button class="plain crumb" data-do="projects">${attr(project?.name || "Projects")}</button>
    ${build ? `<span class="slash">/</span><button class="plain version" data-do="history">${attr(build.version)}${icon("chevron-down", 15)}</button>` : ""}</div>
    ${
      build
        ? `<div class="row headRight"><span class="wide">${badge(build.archived ? "archive" : build.status)}</span>
    ${btn("handoff", "send", "Share review", ready ? "accept share" : "outline share",
      "Share review", ready ? "" : 'disabled aria-description="Record a decision for every feature to share this review."')}
    ${feature.target ? `<a class="btn primary" href="${attr(feature.target)}" target="_blank" rel="noopener noreferrer">Open test ${icon("external-link", 15)}</a>` : ""}</div>`
        : ""
    }</header>`;
}
function render() {
  document.title = (build ? feature.title + " · " : "") + "Dibble";
  $("#app").innerHTML = `${sidebar()}<main>${header()}
    ${
      !build
        ? `<div class="sign"><section class="signin">${icon("layers", 38)}<h1>${attr(project?.name || "Your first project")}</h1>
    <p>${project ? "Submit a build here or connect an agent to send screenshots from your repository." : "Bring your screenshots, test links and decisions together in one private workspace."}</p>
    ${project ? btn("newBuild", "plus", "New review", "primary") : btn("newProject", "plus", "Add project", "primary")} ${btn("connect", "terminal", "Connect an agent", "outline")}</section></div>`
        : `<div class="workspace">
      <section id="work"><div class="intro">
      <div class="row"><div class="meta"><button class="plain" data-do="buildInfo">${icon("git-commit-horizontal", 15)} ${build.revision.slice(0, 8)}</button><span>·</span>${dateLabel(build.created)}</div>
        <div class="step">${btn("previous", "chevron-left", "", "plain", "Previous feature")}<button class="plain" data-do="drawer" aria-label="Choose feature">${build.features.findIndex((f) => f.id === feature.id) + 1} of ${build.features.length}</button>${btn("next", "chevron-right", "", "plain", "Next feature")}</div>
      </div><h1>${attr(feature.title)}</h1>${feature.summary ? `<p>${attr(feature.summary)}</p>` : ""}
      </div><div id="canvas"></div></section>
      <aside id="rail"></aside>
      <div class="mobileDock">${btn("feedback", "message-square", "Feedback (" + feature.comments.length + ")", "outline")}${btn("decide", "check-check", closed() ? "History" : "Review", "primary")}</div>
    </div>`
    }
  </main>`;
  if (build) {
    if (build.features.length === 1) $(".step").hidden = true;
    drawCanvas();
    drawRail();
  }
}
function choose(f, initial = false) {
  feature = f;
  const note = initial ? feature.comments.find((c) => c.id === Number(query.get("comment"))) : null;
  image =
    f.images.find((i) => i.id === note?.image) ||
    f.images.find((i) => !i.prior && i.label.toLowerCase() === (innerWidth < 720 ? "mobile" : "desktop")) ||
    f.images.find((i) => !i.prior);
  before = false;
  mark = null;
  zoom = 1;
  focusNote = note?.id;
  document.body.classList.remove("drawer", "feedback", "enlarged");
  if (!initial) history.replaceState(null, "", `?build=${build.id}&feature=${f.id}`);
  render();
  if (note) actions.jump({ dataset: { id: note.id } });
}
actions.feature = (el) => choose(build.features.find((f) => f.id === +el.dataset.id));
function moveFeature(dir) {
  const list = build.features,
    index = list.indexOf(feature);
  choose(list[(index + dir + list.length) % list.length]);
}
actions.next = () => moveFeature(1);
actions.previous = () => moveFeature(-1);
actions.feedback = () => document.body.classList.add("feedback");
actions.doneFeedback = () => document.body.classList.remove("feedback");
actions.notes = () =>
  show(
    "Release notes",
    `<pre>${attr(build.notes)}</pre><div class="foot">${btn("copyNotes", "copy", "Copy notes", "primary")}</div>`,
  );
actions.copyNotes = () => copy(build.notes);
actions.logout = async () => {
  await fetch("/logout", { method: "POST", headers: { "X-Review": "1" } });
  location.reload();
};
async function sync() {
  const [fresh, data] = await Promise.all([api("builds/" + build.id), api("projects")]);
  build = fresh;
  catalog = data;
  project = catalog.projects.find((p) => p.slug === build.project);
  feature = build.features.find((f) => f.id === feature.id);
  if (image) image = feature.images.find((i) => i.id === image.id);
  $("#side").outerHTML = sidebar().split('<button class="scrim"')[0];
  $("header").outerHTML = header();
  $(".mobileDock button").innerHTML = icon("message-square") + "Feedback (" + feature.comments.length + ")";
  drawRail();
  drawMarks();
}
async function loadReview() {
  catalog = await api("projects");
  if (query.has("agents") && !catalog.cloud) return agentSettings();
  if (!query.has("project") && !query.has("build") && !query.has("setup")) return dashboard();
  const bid = +query.get("build");
  project =
    catalog.projects.find((p) => p.builds.some((b) => b.id === bid)) ||
    catalog.projects.find((p) => p.slug === query.get("project")) ||
    catalog.projects.find((p) => p.builds.some((b) => !b.archived && !b.released)) ||
    catalog.projects[0];
  const b = bid || project?.builds[0]?.id;
  if (!b) {
    render();
    return;
  }
  build = await api("builds/" + b);
  const requested = build.features.find((f) => f.id === +query.get("feature"));
  const pending = query.get("next") === "1" && !closed() && build.features.find((f) => f.status === "pending");
  choose(requested || pending || build.features[0], true);
}
window.addEventListener("DOMContentLoaded", () =>
  loadReview()
    .then(() => {
      if (query.has("add") && catalog.githubPicker) {
        history.replaceState(null, "", "/review/");
        actions.newProject();
        query.delete("add");
        return;
      }
      if (query.get("new") === "1" && project?.slug === query.get("project")) return actions.newBuild();
      if (query.get("setup") === "1") return actions.connect();
    })
    .catch((e) => {
      $("#app").innerHTML =
        `<main class="sign"><div class="signin"><h1>Couldn’t open this review</h1><p>${attr(e.message)}</p><a class="btn" href="/review/">Back to projects</a></div></main>`;
    }),
);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !modal.open) {
    document.body.classList.remove("drawer", "feedback", "enlarged");
    updatePreviewButton();
  }
});
