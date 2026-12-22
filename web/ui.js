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
const panel = document.createElement("section");
panel.id = "panel";
panel.setAttribute("aria-labelledby", "panel-title");
let panelTrigger;
let returnToProject = false;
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
let compactSidebar = false;
try {
  compactSidebar = localStorage.getItem("dibble.sidebar") === "compact";
} catch {
  // The toggle still works when browser storage is unavailable.
}
const closed = (b = build) => !!(b?.submitted || b?.merged || b?.released || b?.archived);
function notify(msg) {
  clearTimeout(timer);
  $("#notice").textContent = msg;
  $("#notice").classList.add("show");
  timer = setTimeout(() => $("#notice").classList.remove("show"), 4600);
}
async function api(path, body, method, signal) {
  const res = await fetch("/desk/" + path, {
    signal,
    method: method || (body ? "POST" : "GET"),
    headers: { "X-Review": "1", "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401) {
    location.reload();
    throw Error("Please sign in again.");
  }
  const data = await res.json().catch(() => ({ detail: "The server did not respond. Please try again." }));
  if (!res.ok) {
    const error = Error(data.detail || "Could not save. Please try again.");
    error.choices = data.choices;
    throw error;
  }
  return data;
}
function themeButton(compact = false) {
  const dark = document.documentElement.dataset.theme === "dark";
  const label = dark ? "Light mode" : "Dark mode";
  return btn("theme", dark ? "sun" : "moon", compact ? "" : label, compact ? "outline" : "plain left", label);
}
actions.theme = (button) => {
  const root = document.documentElement;
  root.dataset.theme = root.dataset.theme === "dark" ? "light" : "dark";
  try {
    localStorage.setItem("dibble.theme", root.dataset.theme);
  } catch {
    notify("Theme changed for this page only.");
  }
  button.outerHTML = themeButton(!!button.closest(".dashboard"));
  $('[data-do="theme"]').focus();
};
function holdSidebarClosed(trigger) {
  const side = trigger.closest("#side.compact:hover");
  if (side && !touch.matches) {
    side.classList.add("folded");
    trigger.addEventListener("pointerleave", () => side.classList.remove("folded"), {once: true});
  }
}
// Keep the folded toggle under the pointer when approached directly.
document.addEventListener("pointerover", (event) => {
  const side = event.target.closest("#side.compact");
  if (!side || side.contains(event.relatedTarget)) return;
  const row = event.target.closest(".logoRow");
  if (row) holdSidebarClosed(row);
  else side.classList.remove("folded");
});
function show(title, html, placement = "sidebar") {
  const trigger = document.activeElement;
  // Uncover the new panel as soon as a pointer selects a sidebar action.
  holdSidebarClosed(trigger);
  if (!panel.contains(trigger)) {
    panelTrigger?.removeAttribute("aria-expanded");
    panelTrigger = trigger.closest("button");
    panelTrigger?.setAttribute("aria-expanded", "true");
  }
  document.body.classList.remove("drawer", "enlarged");
  panel.classList.toggle("rail-panel", placement === "replace");
  if (placement !== "sidebar" && $("#rail")) {
    if (placement !== "replace") document.body.classList.remove("feedback");
    $("#rail").before(panel);
  } else $("#app > main").before(panel);
  panel.innerHTML = `<div class="row panel-top"><h2 id="panel-title" tabindex="-1">${attr(title)}</h2>${btn("close", "x", "", "plain", "Close")}</div>${html}`;
  panel.scrollTop = 0;
  $("#panel-title").focus({preventScroll: true});
}
actions.close = () => {
  panel.remove();
  panel.replaceChildren();
  panelTrigger?.removeAttribute("aria-expanded");
  const target = panelTrigger?.offsetWidth ? panelTrigger : $("header [data-do=drawer]");
  target?.focus({preventScroll: true});
  panelTrigger = null;
  if (returnToProject) showProjectHome();
};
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
  if (el === panelTrigger && panel.isConnected) return actions.close();
  if (el.dataset.do === "decide" || el.closest("#side, .dashboard, header") && ["inbox", "history", "newBuild", "newProject", "connect", "handoff", "deploymentSettings", "deployment"].includes(el.dataset.do))
    el.focus({preventScroll: true});
  el.dataset.busy = 1;
  try {
    await action(el, e);
  } catch (err) {
    notify(err.message);
  } finally {
    delete el.dataset.busy;
  }
});
const projectMenu = $("#project-menu");
actions.projects = (trigger) => {
  if (projectMenu.matches(":popover-open")) return;
  const rect = trigger.getBoundingClientRect();
  const width = Math.min(Math.max(264, rect.width), innerWidth - 24);
  const top = rect.bottom + 6;
  Object.assign(projectMenu.style, {
    width: width + "px",
    left: Math.max(12, Math.min(rect.left, innerWidth - width - 12)) + "px",
    top: top + "px",
    maxHeight: Math.min(400, innerHeight - top - 12) + "px",
  });
  projectMenu.innerHTML = catalog.projects.map((p) => {
    const current = p.slug === project?.slug;
    const count = p.builds.length;
    return `<a href="?project=${p.slug}" ${current ? 'aria-current="page"' : ""}>
      ${avatar(p)}<span>${attr(p.name)}<small>${count} ${count === 1 ? "build" : "builds"}</small></span>
      ${current ? icon("check", 16) : ""}</a>`;
  }).join("") + btn("newProject", "plus", "Add project", "plain");
};
projectMenu.addEventListener("click", () => projectMenu.hidePopover());
window.addEventListener("resize", () => projectMenu.hidePopover());
document.addEventListener("scroll", (event) => {
  if (event.target !== projectMenu && projectMenu.matches(":popover-open")) projectMenu.hidePopover();
}, true);
actions.drawer = () => {
  if (document.body.classList.contains("feedback")) document.body.classList.remove("feedback");
  else document.body.classList.toggle("drawer");
};
function sidebarToggle() {
  return btn("toggleSidebar", compactSidebar ? "expand-sidebar" : "collapse-sidebar",
    "", "plain sidebar-toggle", compactSidebar ? "Expand sidebar" : "Collapse sidebar",
    `aria-expanded="${!compactSidebar}" aria-controls="side"`);
}
actions.toggleSidebar = (button) => {
  compactSidebar = !compactSidebar;
  $("#side").classList.toggle("compact", compactSidebar);
  // Ignore the current hover until the pointer returns to the icon strip.
  $("#side").classList.toggle("folded", compactSidebar);
  button.outerHTML = sidebarToggle();
  $(".sidebar-toggle").focus({ preventScroll: true });
  try {
    localStorage.setItem("dibble.sidebar", compactSidebar ? "compact" : "expanded");
  } catch {
    notify("Sidebar changed for this page only.");
  }
};
const queueProjects = () => project ? [project] : catalog.projects;
function buildChoice(b, detail, next = false) {
  return `<a class="choice" href="?build=${b.id}${next ? "&next=1" : ""}" ${b.id === build?.id ? 'aria-current="page"' : ""}>
    <span>${attr(b.title)}<small>${attr(b.version)} · ${attr(detail)}</small></span>${badge(next && b.undecided ? "pending" : b.status)}</a>`;
}
function refreshQueue() {
  for (const button of $$("#side .all-projects, [data-do=inbox]")) {
    $(".queue-count", button)?.remove();
    const projects = button.dataset.do === "inbox" ? queueProjects() : catalog.projects;
    button.insertAdjacentHTML("beforeend", queueCount(projects));
  }
  renderProjectCards();
}

// A review can predate submission tracking. Never infer delivery from a decision.
async function checkMergedReviews(data) {
  if (!data.deployConfigured) return;
  await Promise.all(data.projects.map(async (p) => {
    if (!p.deployWorkflow || !pendingReviews(p).some(b => !b.undecided && b.revision.length === 40)) return;
    try {
      const {reviews} = await api("projects/" + p.slug + "/merged-reviews", null, "GET", AbortSignal.timeout(4000));
      for (const {id, number} of reviews) {
        const item = p.builds.find(b => b.id === id);
        if (item && !item.undecided && !closed(item)) item.mergedPR = number;
      }
    } catch {
      // Keep unconfirmed entries visible when GitHub is unavailable.
    }
  }));
}

function checkHistory(data) {
  return checkMergedReviews(data).then(() => {
    if (data === catalog && data.projects.some(p => p.builds.some(b => b.mergedPR))) refreshQueue();
  });
}

// Pick up decisions from other tabs without replacing the review or its drafts.
async function reviewList(title, contents) {
  show(title, '<p role="status">Loading reviews…</p>');
  const loading = $("#panel [role=status]");
  try {
    const data = await api("projects");
    await checkMergedReviews(data);
    if (!loading.isConnected) return;
    catalog = data;
    if (project) project = catalog.projects.find(p => p.slug === project.slug);
    refreshQueue();
    const html = contents();
    if (html) loading.outerHTML = html;
  } catch (err) {
    loading.textContent = err.message;
  }
}
actions.inbox = () => reviewList("Review queue", () => {
  const sections = queueProjects().map((p) => {
    const items = pendingReviews(p);
    if (!items.length) return "";
    const links = items.map((b) => {
      if (!b.undecided) return buildChoice(b, readyLabel(p, b), true);
      const left = b.undecided + (b.undecided === 1 ? " feature left" : " features left");
      const notes = b.open ? " · " + b.open + (b.open === 1 ? " open comment" : " open comments") : "";
      return buildChoice(b, left + notes, true);
    });
    return `<h3 class="section-title">${avatar(p)}${attr(p.name)}</h3>${links.join("")}`;
  });
  const entries = sections.join("");
  if (entries) return entries;
  // Leave unsent feedback intact if another tab completed this review.
  if (build && (closed() || (!mark && ![...feedbackDrafts.values()].some(Boolean))))
    return showProjectHome();
  return `<div class="empty-queue">${$(".caught-up") ? icon("circle-check", 30) : queueArt}
    <p>No reviews waiting.</p></div>`;
});
actions.history = () => reviewList("Build history", () => {
  const links = project.builds.map((b) => {
    const state = b.merged ? " · Merged" : b.submitted ? " · Shared"
      : b.mergedPR ? " · PR #" + b.mergedPR + " merged" : "";
    return buildChoice(b, dateLabel(b.created) + " · " + b.revision.slice(0, 8) + state);
  });
  return links.join("") || "<p>No reviews yet.</p>";
});
const decided = (f) => ["approved", "changes", "rejected"].includes(f.status);
const canShare = () => !closed() && !!build?.features.length && build.features.every(decided);
function sidebar() {
  const progress = build?.features.filter(decided).length;
  return `<aside id="side" class="${compactSidebar ? "compact" : ""}"><div class="logoRow">${brand}${sidebarToggle()}${btn("drawer", "x", "", "plain narrow", "Close menu")}</div>
    <div class="sideBody">
    <a class="plain left btn all-projects" href="/review/">${icon("layers")}All projects${queueCount()}</a>
    ${project ? `<button class="switcher" data-do="projects" popovertarget="project-menu" title="${attr(project.name)}">${avatar(project)}<span>${attr(project.name)}</span>${icon("chevrons-up-down", 16)}</button>` : btn("newProject", "plus", "Add project", "primary")}
    <button class="plain left" data-do="inbox">${icon("inbox")}Review queue${queueCount(queueProjects())}</button>
    ${project ? btn("history", "history", "Build history", "plain left") + btn("newBuild", "plus", "New review", "plain left") : ""}
    ${
      build
        ? `<div class="divider"></div><div class="row caps">Features<span>${progress} / ${build.features.length}</span></div>
    <div class="features">${build.features.map((f) => `<button data-do="feature" data-id="${f.id}" class="plain feat ${feature.id === f.id ? "selected" : ""}" ${feature.id === f.id ? 'aria-current="page"' : ""}><span class="${f.status}" title="${lab[f.status]}">${icon(glyph[f.status], 16)}</span><span title="${attr(f.title)}">${attr(f.title)}</span>${f.comments.filter((c) => !c.resolved).length ? `<b class="count">${f.comments.filter((c) => !c.resolved).length}</b>` : ""}</button>`).join("")}</div>
    ${build.notes ? btn("notes", "file-text", "Release notes", "plain left") : ""}`
        : ""
    }
    </div><footer>${project && !catalog.cloud ? btn("deploymentSettings", "settings-2", "Project settings", "plain left") : ""}
      ${themeButton()}${btn("newProject", "folder-plus", "Add project", "plain left")}
      ${btn("connect", "terminal", "Connect an agent", "plain left")}
      ${catalog.cloud ? "" : agentLink("plain left btn")}
      ${catalog.cloud ? "" : btn("logout", "log-out", "Sign out", "plain left")}
    </footer></aside>`;
}
function mobileActions() {
  return btn("feedback", "message-square", "Feedback (" + feature.comments.length + ")", "outline") +
    (closed() ? btn("buildInfo", "history", "History", "primary") : btn("decide", "check-check", "Review", "primary"));
}
function header() {
  const ready = canShare();
  return `<header><div class="row titleRow">${btn("drawer", "menu", "", "plain narrow", "Open projects and features")}
    <button class="plain crumb" data-do="projects" popovertarget="project-menu">${attr(project?.name || "Projects")}</button>
    ${build ? `<span class="slash">/</span><button class="plain version" data-do="history">${attr(build.version)}${icon("chevron-down", 15)}</button>` : ""}</div>
    ${
      build
        ? `<div class="row headRight"><span class="wide">${badge(build.archived ? "archive" : build.status)}</span>
    ${reviewAction(ready)}
    ${feature.target ? `<a class="btn primary" href="${attr(feature.target)}" target="_blank" rel="noopener noreferrer">Open test ${icon("external-link", 15)}</a>` : ""}</div>`
        : ""
    }</header>`;
}
const queueArt = '<img src="/review-static/caught-up.svg" alt="" width="300" height="188">';
function projectHome() {
  if (project?.builds.length) return `<section class="caught-up">
    ${queueArt}
    <h1 tabindex="-1">All caught up!</h1>
    <p>Nothing to review in <bdi>${attr(project.name)}</bdi> right now.</p>
    ${btn("history", "history", "View build history", "outline")}
  </section>`;
  return `<div class="sign"><section class="signin">${icon("layers", 38)}<h1>${attr(project?.name || "Your first project")}</h1>
    <p>${project ? "Submit a build here or connect an agent to send screenshots from your repository." : "Bring your screenshots, test links and decisions together in one private workspace."}</p>
    ${project ? btn("newBuild", "plus", "New review", "primary") : btn("newProject", "plus", "Add project", "primary")} ${btn("connect", "terminal", "Connect an agent", "outline")}</section></div>`;
}
function render() {
  if (panel.isConnected) actions.close();
  document.title = (build ? feature.title + " · " : "") + "Dibble";
  $("#app").innerHTML = `${sidebar()}<button class="scrim" aria-label="Close navigation" data-do="drawer"></button><main>${header()}
    ${
      !build
        ? projectHome()
        : `<div class="workspace">
      <section id="work"><div class="intro">
      <div class="row"><div class="meta"><button class="plain" data-do="buildInfo">${icon("git-commit-horizontal", 15)} ${build.revision.slice(0, 8)}</button><span>·</span>${dateLabel(build.created)}</div>
        <div class="step">${btn("previous", "chevron-left", "", "plain", "Previous feature")}<button class="plain" data-do="drawer" aria-label="Choose feature">${build.features.findIndex((f) => f.id === feature.id) + 1} of ${build.features.length}</button>${btn("next", "chevron-right", "", "plain", "Next feature")}</div>
      </div><h1>${attr(feature.title)}</h1>${feature.summary ? `<p>${attr(feature.summary)}</p>` : ""}
      </div><div id="canvas"></div></section>
      <aside id="rail"></aside>
      <div class="mobileDock">${mobileActions()}</div>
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
actions.feedback = () => {
  if (panel.isConnected && panel.classList.contains("rail-panel")) actions.close();
  document.body.classList.add("feedback");
};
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
  const wasClosed = closed();
  const [fresh, data] = await Promise.all([api("builds/" + build.id), api("projects")]);
  build = fresh;
  catalog = data;
  project = catalog.projects.find((p) => p.slug === build.project);
  feature = build.features.find((f) => f.id === feature.id);
  if (image) image = feature.images.find((i) => i.id === image.id);
  refreshReview(wasClosed !== closed());
  checkHistory(catalog);
}
// Use the confirmed handoff immediately, even if the reviewer closed the panel
// while the request was in flight. Keep the receipt or deployment panel open.
function finishReview(state) {
  const wasOpen = !closed();
  Object.assign(build, state);
  Object.assign(project.builds.find(b => b.id === build.id), state);
  if (wasOpen && closed() && !pendingReviews(project).length) {
    if (!panel.isConnected) return showProjectHome();
    returnToProject = true;
  }
  refreshReview(true);
}
function showProjectHome() {
  returnToProject = false;
  if (pendingReviews(project).length) return;
  build = feature = image = oldImage = mark = focusNote = null;
  document.body.classList.remove("drawer", "feedback", "enlarged");
  history.replaceState(null, "", "?project=" + project.slug);
  render();
  $(".caught-up h1")?.focus({preventScroll: true});
}
function refreshReview(redraw) {
  $("#side").outerHTML = sidebar();
  $("header").outerHTML = header();
  $(".mobileDock").innerHTML = mobileActions();
  if (redraw) {
    mark = null;
    drawCanvas();
  } else drawMarks();
  drawRail();
}
async function loadReview() {
  catalog = await api("projects");
  if (query.has("agents") && !catalog.cloud) return agentSettings();
  const historyCheck = checkHistory(catalog);
  if (!query.has("project") && !query.has("build") && !query.has("setup")) return dashboard();
  const bid = +query.get("build");
  project =
    catalog.projects.find((p) => p.builds.some((b) => b.id === bid)) ||
    catalog.projects.find((p) => p.slug === query.get("project")) ||
    catalog.projects.find((p) => pendingReviews(p).length) ||
    catalog.projects[0];
  // Only explicit build links should open past reviews. A queue link can go
  // stale between choosing the project and fetching its latest state.
  const fromQueue = !bid || query.get("next") === "1";
  let b = bid;
  if (fromQueue && project) {
    const queue = pendingReviews(project);
    const next = queue.find(item => item.id === bid) || queue[0];
    if (project.deployWorkflow && next && !next.undecided) await historyCheck;
    b = next?.mergedPR ? pendingReviews(project)[0]?.id : next?.id;
    if (bid && b !== bid)
      history.replaceState(null, "", b ? "?build=" + b + "&next=1" : "?project=" + project.slug);
  }
  if (!b) {
    render();
    return;
  }
  build = await api("builds/" + b);
  const requested = build.features.find((f) => f.id === +query.get("feature"));
  const pending = fromQueue && !closed() && build.features.find((f) => f.status === "pending");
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
  if (e.key === "Escape" && !projectMenu.matches(":popover-open")) {
    if (panel.isConnected) return actions.close();
    document.body.classList.remove("drawer", "feedback", "enlarged");
    updatePreviewButton();
  }
});
