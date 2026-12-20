"use strict";

function agentLink(classes) {
  return `<a class="${classes}" href="?agents=1">${icon("settings-2")}Connected Agents</a>`;
}

function agentCard(connection) {
  const { id, label, callback, projects, all_projects, publish, created } = connection;
  const active = all_projects ? "All current and future projects" :
    projects.length + (projects.length === 1 ? " project" : " projects");
  return `<article id="agent-${id}" class="agent-card">
    <div class="row agent-heading">
      <div class="agent-symbol">${icon("terminal", 22)}</div>
      <div><h2><bdi>${attr(label)}</bdi></h2><small>${attr(callback)} · Connected ${dateLabel(created)}</small></div>
    </div>
    <p class="agent-summary">${active} · ${publish ? "Read and submit" : "Read only"}</p>
    <form>
      <fieldset><legend>Project access</legend>
        <label><input type="radio" name="scope" value="selected" ${all_projects ? "" : "checked"}>Selected projects only</label>
        <div class="agent-projects" ${all_projects ? "hidden" : ""}>
          ${catalog.projects.map(p => `<label>
            <input type="checkbox" name="projects" value="${attr(p.slug)}" ${projects.includes(p.slug) ? "checked" : ""}>
            ${avatar(p)}<span>${attr(p.name)}<small>${attr(p.repo || p.slug)}</small></span>
          </label>`).join("")}
        </div>
        <label><input type="radio" name="scope" value="all" ${all_projects ? "checked" : ""}>All current and future projects</label>
      </fieldset>
      <fieldset><legend>Permissions</legend>
        <p>Read builds, screenshots, test links and feedback. Only reviewers can make decisions.</p>
        <label><input type="checkbox" name="publish" ${publish ? "checked" : ""}>Also allow submitting builds</label>
      </fieldset>
      <p class="error" role="alert"></p>
      <div class="row wrap">
        <button class="plain danger" type="button" name="disconnect">Disconnect</button>
        <button class="primary" type="submit" disabled>Save changes</button>
      </div>
      <div class="agent-confirm" hidden>
        <p>Disconnect this agent from every project? Existing reviews will stay in Dibble.</p>
        <div class="row wrap"><button class="outline" type="button" name="cancel">Cancel</button>
          <button class="reject" type="button" name="revoke">Confirm disconnect</button></div>
      </div>
    </form>
  </article>`;
}

function setupAgent(connection) {
  const card = $("#agent-" + connection.id);
  const form = $("form", card);
  const fields = form.elements;
  const save = $("button[type=submit]", form);
  const error = $(".error", form);
  const confirm = $(".agent-confirm", form);
  const path = "agents/" + connection.id;
  form.onchange = () => {
    $(".agent-projects", form).hidden = fields.scope.value === "all";
    save.disabled = false;
    error.textContent = "";
  };
  fields.disconnect.onclick = () => {
    confirm.hidden = false;
    fields.cancel.focus();
  };
  fields.cancel.onclick = () => {
    confirm.hidden = true;
    fields.disconnect.focus();
  };
  fields.revoke.onclick = async () => {
    fields.revoke.disabled = true;
    try {
      await api(path, undefined, "DELETE");
      card.remove();
      $("#no-agents").hidden = !!$("article.agent-card");
      notify("Agent disconnected");
    } catch (err) {
      error.textContent = err.message;
      fields.revoke.disabled = false;
    }
  };
  form.onsubmit = async (event) => {
    event.preventDefault();
    const all = fields.scope.value === "all";
    const projects = all ? [] : new FormData(form).getAll("projects");
    if (!all && !projects.length) {
      error.textContent = "Select at least one project or disconnect this agent.";
      return;
    }
    const changes = { projects, all_projects: all, publish: fields.publish.checked };
    form.inert = true;
    try {
      await api(path, changes, "PUT");
      Object.assign(connection, changes);
      card.outerHTML = agentCard(connection);
      setupAgent(connection);
      notify("Agent access updated");
    } catch (err) {
      error.textContent = err.message;
    } finally {
      form.inert = false;
    }
  };
}

async function agentSettings() {
  const { connections } = await api("agents");
  document.title = "Connected Agents · Dibble";
  $("#app").innerHTML = `<main class="dashboard agent-settings">
    <nav><div class="dash-wrap row">${brand}<a class="btn plain" href="/review/">${icon("arrow-left")}Projects</a></div></nav>
    <div class="dash-wrap dash-content">
      <h1>Connected Agents</h1>
      <p>Manage project access for each MCP connection. Verify the return address before granting more access.</p>
      <section class="agent-card" id="no-agents" ${connections.length ? "hidden" : ""}>
        <h2>No connected agents</h2><p>Open a project and choose Connect an agent to get started.</p>
        <a class="btn primary" href="/review/">View projects</a>
      </section>
      ${connections.map(agentCard).join("")}
    </div></main>`;
  connections.forEach(setupAgent);
  if (/^#agent-\d+$/.test(location.hash)) $(location.hash)?.scrollIntoView();
}
