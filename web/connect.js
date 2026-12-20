"use strict";
let activeAgent = "auto";

actions.connect = async () => {
  document.body.classList.remove("drawer");
  if (!project) {
    show(
      "Connect an agent",
      `<p>Add your first project to generate its setup prompt and files.</p>
    ${btn("newProject", "plus", "Add project", "primary full")}`,
    );
    return;
  }
  const slug = project.slug;
  const { agents, connections } = await api("projects/" + slug + "/setup");
  if (project?.slug !== slug) return;
  const mcpURL = catalog.origin + "/mcp";
  const other = `<details id="manual"><summary>Other ways to connect</summary>
    <p>For a local MCP client, use the Python client with the <code>mcp</code> command. For scripts, use the same client in a terminal.</p>
    <p>Set <code>REVIEW_URL</code> to your trusted server address and keep <code>REVIEW_TOKEN</code> in your agent’s secret store. Never paste a key into chat.</p>
    <pre>python3 review.py --project ${slug} init --instructions
python3 review.py feedback${build ? " --build " + build.id : ""}</pre>
    <div class="row wrap"><a class="btn outline" href="/connect/review.py" download>${icon("download")}Python client</a>
    ${btn("key", "lock", project.connected ? "Replace key" : "Create project key", "outline")}
    ${project.connected ? btn("revoke", "x", "Revoke key", "plain danger") : ""}</div></details>`;
  const connected = connections
    .map(
      (c) => `<div class="choice">
    <span>${attr(c.label)}<small>${attr(c.callback)} · ${c.publish ? "Read and submit" : "Read only"}</small></span>
    ${btn("disconnect", null, "Disconnect", "plain danger", "", "data-id=" + c.id)}</div>`,
    )
    .join("");
  show(
    "Connect an agent",
    `<div class="connector">
    <div class="choice setup-project">${avatar(project)}<span>${attr(project.name)}<small>${slug}</small></span>
    ${btn("projects", "chevrons-up-down", "", "plain", "Change project")}</div>
    <label for="agent-type">Which agent do you use?</label>
    <select id="agent-type">${agents.map((a) => `<option value="${a.id}" ${a.id === activeAgent ? "selected" : ""}>${attr(a.name)}</option>`).join("")}</select>
    <section id="recipe"></section>
    ${connected ? `<div class="agent-list"><h3>Connected agents</h3>${connected}</div>` : ""}
    ${
      catalog.cloud
        ? `<p class="tip">${icon("lock", 15)}<span>This preview works with the current Cloud workspace. External agents can connect once Dibble is hosted on your domain.</span></p>`
        : `<div class="mcp-endpoint"><h3>Already using MCP?</h3>
      <p>Add this server in your agent and sign in to choose its access.</p>
      <div class="row"><code>${attr(mcpURL)}</code>${btn("mcpUrl", "copy", "Copy URL", "outline")}</div></div>`
    }
    ${catalog.cloud ? "" : other}
    <details><summary>What can an agent do?</summary>
    <p>An agent can read the connected project’s reviews and screenshots. You can also let it submit builds. Only you and other reviewers can approve, reject or record a release.</p>
    <p>To pick up new feedback, ask your agent to check your reviews. For chats without tools, use Share review → Copy feedback.</p></details>
    ${catalog.cloud ? `<a class="source-link" href="/source/">${icon("code-xml")} Download Dibble source</a>` : ""}</div>`,
  );
  const picker = $("#agent-type");
  picker.onchange = () => {
    activeAgent = picker.value;
    const current = agents.find((a) => a.id === activeAgent);
    $("#recipe").innerHTML = `<p>${
      current.file
        ? `Paste the prompt into your project chat. It adds the Dibble review workflow, including draft PRs for GitHub projects, to <strong>${attr(current.file)}</strong> without replacing your rules.`
        : "Paste the prompt into your chat, then ask it to check Dibble and any matching PR comments."
    }</p>
    ${btn("copySetup", "copy", "Copy setup prompt", "primary full")}
    <small id="setup-status" role="status">No passwords or keys in this prompt.</small>
    <details><summary>Preview prompt</summary><pre id="setup-prompt">${attr(current.prompt)}</pre></details>
    ${
      current.file
        ? `<div class="kit"><h3>Prefer to install it yourself?</h3>
      <p>The skill teaches your agent the review process. The setup kit also includes the project files and Python client.</p>
      <div class="downloads"><a class="btn outline" href="/connect/skill.zip" download>${icon("download")}Dibble skill</a>
      <a class="btn outline" href="/desk/projects/${slug}/setup/${activeAgent}.zip" download>${icon("download")}Setup kit</a></div></div>`
        : ""
    }`;
  };
  picker.onchange();
  modal.scrollTop = 0;
};
actions.mcpUrl = async (el) => {
  if (await copy(catalog.origin + "/mcp")) el.textContent = "URL copied";
};
actions.copySetup = async (el) => {
  if ((await copy($("#setup-prompt").textContent)) && el.isConnected) {
    el.innerHTML = icon("check") + "Prompt copied";
    $("#setup-status").textContent = "Paste it into your agent’s chat to start.";
  }
};
actions.disconnect = (el) => {
  const path = "projects/" + project.slug + "/connections/" + el.dataset.id;
  form(
    "Disconnect this agent?",
    `<p>It will lose access to ${attr(project.name)} immediately. Existing reviews stay in Dibble.</p>`,
    "Disconnect",
    async () => {
      await api(path, undefined, "DELETE");
      await actions.connect();
    },
    "reject",
  );
};
actions.key = () =>
  form(
    "Project key",
    `<p>This key grants access to read reviews and submit builds for ${attr(project.name)}. ${project.connected ? "Creating it disconnects the previous key." : ""} Save it privately when it appears.</p>`,
    "Create key",
    async () => {
      const result = await api("projects/" + project.slug + "/key", {});
      project.connected = 1;
      show(
        "Save this key now",
        `<p>It will only be shown once. Keep it in your secret store, outside your code and chat.</p>
      <input readonly type="password" id="secret" aria-label="Project key"><div class="foot">${btn("connect", null, "Done", "plain")}${btn("copyKey", "copy", "Copy key", "primary")}</div>`,
      );
      $("#secret").value = result.token;
    },
  );
actions.copyKey = async (el) => {
  if (await copy($("#secret").value)) el.textContent = "Key copied";
};
actions.revoke = () =>
  form(
    "Revoke key",
    `<p>Disconnect the project key for ${attr(project.name)}?</p>`,
    "Revoke",
    async () => {
      await api("projects/" + project.slug + "/key", undefined, "DELETE");
      project.connected = 0;
      await actions.connect();
    },
    "reject",
  );
modal.addEventListener("close", () => {
  if (!modal.open) modal.replaceChildren();
});
