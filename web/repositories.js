"use strict";

actions.newProject = () => {
  if (!catalog.githubPicker) return projectForm();
  show("Add a project", `
    <div class="repo-tabs">
      <button type="button" aria-pressed="true">${icon("code-xml")} GitHub</button>
      <button type="button" data-do="manualProject">Enter manually</button>
    </div>
    <section id="picker"><p role="status">Checking GitHub connection…</p></section>
  `);
  const picker = $("#picker");
  const repos = [];
  let page = 1;

  function connect(message = "") {
    picker.innerHTML = `
      <h3>Choose from GitHub</h3>
      <p>Connect your account to browse public repositories. Your Dibble sign-in stays the same.</p>
      ${message ? `<p role="alert">${attr(message)}</p>` : ""}
      ${btn("linkGithub", "external-link", "Connect GitHub", "primary full")}`;
  }

  function filter() {
    const term = $("#repo-search", picker).value.trim().toLowerCase();
    const matches = repos.filter((r) => r.name.toLowerCase().includes(term));
    $("#repo-results", picker).innerHTML = matches.map((repo) => {
      const existing = catalog.projects.find((p) => p.repo.toLowerCase() === repo.name.toLowerCase());
      const [owner, name] = repo.name.split("/");
      return `<button type="button" class="choice repo-item" data-do="pickRepo"
          data-name="${attr(repo.name)}" ${existing ? "disabled" : ""}>
        ${icon("folder")}<span>${attr(name)}<small>${attr(owner)} · ${repo.private ? "Private" : "Public"}</small></span>
        ${existing ? "<small>Already added</small>" : icon("chevron-right")}</button>`;
    }).join("") || '<p role="status">No matching repositories in this list.</p>';
  }

  async function load() {
    const button = $("#more-repos", picker);
    if (button) button.disabled = true;
    try {
      const result = await api("github/repos?page=" + page);
      if (!picker.isConnected) return;
      if (!result.connected) return connect(page > 1 ? "Your GitHub connection expired." : "");
      if (page === 1) {
        picker.innerHTML = `
          <div class="row repo-account"><strong>@${attr(result.login)}</strong>
            ${btn("unlinkGithub", null, "Disconnect", "plain")}</div>
          <input id="repo-search" type="search" aria-label="Filter repositories" placeholder="Filter by owner or repository">
          <div id="repo-results"></div>
          <button type="button" class="outline full" id="more-repos">Load more repositories</button>
          ${result.private ? "" : `<details><summary>Need a private repository?</summary>
            <p>GitHub’s repo permission includes read and write access to public and private repositories.
            Dibble only reads the list. To avoid granting this permission, enter the project manually.</p>
            ${btn("linkGithub", "external-link", "Allow private repositories", "outline full", "", 'data-private="1"')}</details>`}
          <p role="alert" class="error"></p>`;
        $("#repo-search", picker).oninput = filter;
        $("#more-repos", picker).onclick = load;
      }
      repos.push(...result.repos);
      page++;
      $("#more-repos", picker).hidden = !result.more;
      $(".error", picker).textContent = "";
      filter();
    } catch (err) {
      if (page === 1) {
        picker.innerHTML = `<p role="alert">${attr(err.message)}</p>${btn("newProject", null, "Retry", "outline")} ${btn("unlinkGithub", null, "Disconnect", "plain")}`;
      } else $(".error", picker).textContent = err.message;
    } finally {
      const more = $("#more-repos", picker);
      if (more) more.disabled = false;
    }
  }
  if (query.get("add") === "cancelled") connect("GitHub connection cancelled or unsuccessful.");
  else load();
};

actions.manualProject = () => projectForm();
actions.pickRepo = (el) => projectForm(el.dataset.name);
actions.linkGithub = async (el) => {
  const path = "github/connect" + (el.dataset.private ? "?private=true" : "");
  const { url } = await api(path, {});
  location.assign(url);
};
actions.unlinkGithub = async () => {
  await api("github/connect", null, "DELETE");
  actions.newProject();
};
