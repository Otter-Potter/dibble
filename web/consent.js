"use strict";
const all = document.querySelector("#all-projects");
const list = document.querySelector("#project-list");
function updateScope() {
  list.hidden = all.checked;
  message.textContent = "";
}
document.querySelectorAll('[name="scope"]').forEach(input => input.onchange = updateScope);
const message = document.querySelector("#error");
list.onchange = updateScope;
const allow = document.querySelector("#allow");
const deny = document.querySelector("#deny");
const submit = document.querySelector("#submit");
updateScope();
async function respond(permission) {
  const projects = all.checked ? [] : [...list.querySelectorAll(":checked")].map(el => el.value);
  if (permission !== "deny" && !all.checked && !projects.length) {
    message.textContent = "Choose at least one project.";
    list.querySelector("input")?.focus();
    return;
  }
  allow.disabled = deny.disabled = true;
  try {
    const res = await fetch("/desk/consent", {
      method: "POST",
      headers: { "X-Review": "1", "Content-Type": "application/json" },
      body: JSON.stringify({
        ticket: new URLSearchParams(location.search).get("ticket"),
        projects,
        all_projects: all.checked,
        permission,
      }),
    });
    if (!res.ok) throw new Error();
    location.replace((await res.json()).redirect);
  } catch {
    message.textContent = "This request may have expired. Start again in your agent.";
    allow.disabled = deny.disabled = false;
  }
}
allow.onclick = () => respond(submit.checked ? "submit" : "read");
deny.onclick = () => respond("deny");
