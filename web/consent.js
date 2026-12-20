"use strict";
const project = document.querySelector("#project");
const message = document.querySelector("#error");
const allow = document.querySelector("#allow");
const deny = document.querySelector("#deny");
const submit = document.querySelector("#submit");
async function respond(permission) {
  if (permission !== "deny" && !project.value) {
    message.textContent = "Choose the project to connect.";
    project.focus();
    return;
  }
  allow.disabled = deny.disabled = true;
  try {
    const res = await fetch("/desk/consent", {
      method: "POST",
      headers: { "X-Review": "1", "Content-Type": "application/json" },
      body: JSON.stringify({
        ticket: new URLSearchParams(location.search).get("ticket"),
        project: project.value,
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
