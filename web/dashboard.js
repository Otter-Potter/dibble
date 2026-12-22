"use strict";

function pendingReviews(p) {
  return p.builds.filter((b) => !closed(b) && !b.mergedPR);
}

function readyLabel(p, b) {
  return p.deployWorkflow && b.status === "approved" ? "Ready to deploy" : "Ready to share";
}

function queueCount(projects = catalog.projects) {
  const total = projects.reduce((n, p) => n + pendingReviews(p).length, 0);
  return total ? `<b class="count queue-count">${total}</b>` : "";
}

function projectCard(p) {
  const pending = pendingReviews(p);
  const next = pending[0];
  const href = next ? "?build=" + next.id + "&next=1" : "?project=" + p.slug;
  const label = next ? (next.undecided ? "Start reviewing" : readyLabel(p, next)) : "Open project";
  return `<article class="project-card${pending.length ? " actionable" : ""}">
    <a href="${href}" class="project-open">
      <div class="project-heading">${avatar(p)}
        <div><h2>${attr(p.name)}</h2><small>${attr(p.repo || p.slug)}</small></div>
      </div>
      <div class="project-summary">
        ${next ? `<div class="row wrap">${badge(next.undecided ? "pending" : next.status)}
          ${pending.length > 1 ? `<small>+ ${pending.length - 1} more pending</small>` : ""}</div>
          <h3>${attr(next.title)}</h3>
          <small>${attr(next.version)} · ${next.total - next.undecided} of ${next.total} reviewed · ${next.open} open ${next.open === 1 ? "note" : "notes"}</small>`
          : p.builds.length ? "<h3>All caught up!</h3><p>Past reviews are in Build history.</p>"
            : "<h3>No reviews yet</h3><p>Add your first build or connect an agent to submit it.</p>"}
      </div>
      <span class="card-action">${label} ${icon("arrow-right", 16)}</span>
    </a>
    <div class="project-links">
      <a href="?project=${p.slug}&new=1">${icon("plus", 16)}New review</a>
      <a href="?project=${p.slug}&setup=1">${icon("terminal", 16)}Connect an agent</a>
    </div>
  </article>`;
}

function renderProjectCards() {
  const grid = $(".project-grid");
  if (!grid) return;
  const projects = [...catalog.projects].sort((a, b) =>
    (pendingReviews(b)[0]?.id || 0) - (pendingReviews(a)[0]?.id || 0));
  grid.innerHTML = projects.map(projectCard).join("");
  const search = $("#search-projects");
  if (!search) return;
  search.oninput = () => {
    const term = search.value.trim().toLowerCase();
    $$(".project-card", grid).forEach((card, i) => {
      const p = projects[i];
      card.hidden = ![p.name, p.repo, p.slug].join(" ").toLowerCase().includes(term);
    });
    $("#no-projects").hidden = !!$(".project-card:not([hidden])");
  };
  search.oninput();
}

function dashboard() {
  document.title = "Projects · Dibble";
  const projects = catalog.projects;
  $("#app").innerHTML = `<main class="dashboard">
    <nav><div class="dash-wrap row">${brand}
      <div class="row">
        ${themeButton(true)}
        <button class="plain" data-do="inbox">${icon("inbox")}Review queue${queueCount()}</button>
        ${catalog.cloud ? "" : btn("logout", "log-out", "", "outline", "Sign out")}
      </div></div></nav>
    <div class="dash-wrap dash-content">
      ${projects.length ? `<div class="row wrap dash-title">
        <div><h1>Projects</h1><p>Choose a project to review its latest work.</p></div>
        <div class="row wrap agent-actions">${catalog.cloud ? "" : agentLink("btn outline")}
          ${btn("newProject", "plus", "Add project", "primary")}</div>
      </div>
      ${projects.length > 6 ? '<input type="search" id="search-projects" placeholder="Find a project" aria-label="Find a project">' : ""}
      <div class="project-grid"></div>
      <p hidden id="no-projects" role="status">No projects match your search.</p>`
      : `<section class="first-project">
        ${icon("layers", 44)}<h1>Add your first project</h1>
        <p>${catalog.githubPicker ? "Choose a GitHub repository or enter a project manually." : "Start with a project name and add a test link or screenshots."} You can connect an agent after setup.</p>
        ${btn("newProject", "plus", "Add project", "primary")}
        ${catalog.cloud ? "" : agentLink("btn plain")}
      </section>`}
    </div></main>`;
  renderProjectCards();
}
