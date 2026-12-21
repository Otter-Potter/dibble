"use strict";
const shapes = {
  pin: ["message-circle-plus", "Pin comment"],
  circle: ["circle", "Circle"],
  rectangle: ["rectangle", "Rectangle"],
  arrow: ["move-up-right", "Arrow"],
  highlight: ["highlighter", "Highlight"],
};
const toolKey = "dibble.annotationTool";
let tool = "pin";
try {
  const saved = localStorage.getItem(toolKey);
  if (Object.hasOwn(shapes, saved)) tool = saved;
} catch {
  // Browser storage may be disabled. Keep the selection in memory.
}
const feedbackDrafts = new Map();
const phoneScreen = matchMedia("(max-width: 780px)");
function fitScreenshotHeight() {
  $("#canvas")?.classList.toggle("full-height", !!image &&
    (phoneScreen.matches || device(image.label) === "smartphone"));
}
phoneScreen.addEventListener("change", fitScreenshotHeight);
function device(label) {
  return /mobile|phone/i.test(label)
    ? "smartphone"
    : /desktop|wide/i.test(label)
      ? "monitor"
      : /tablet/i.test(label)
        ? "tablet"
        : "image";
}
function drawCanvas() {
  fitScreenshotHeight();
  const shots = feature.images.filter((i) => !i.prior);
  if (!image) {
    $("#canvas").innerHTML =
      `<div class="empty">${icon("file-text", 32)}<h2>Review the details</h2><p>${closed() ? "This review is read only." : feature.target ? "Open the test to try this feature, then leave feedback." : "Read the description and leave your feedback."}</p></div>`;
    return;
  }
  oldImage = feature.images.find((i) => i.prior && i.label === image.label);
  const source = before && oldImage ? oldImage : image;
  const tools = Object.entries(shapes)
    .map(([key, [ic, title]]) =>
      btn("tool", ic, "", "plain", title, `data-tool="${key}" aria-pressed="${tool === key}"`),
    )
    .join("");
  $("#canvas").innerHTML = `<div class="previewTop row">
    <div class="viewTabs">${shots.map((i) => btn("image", device(i.label), i.label, "plain", "", `data-id="${i.id}" aria-pressed="${image.id === i.id}"`)).join("")}</div>
    ${oldImage ? `<div class="compare viewTabs">${btn("prior", null, "Before", "plain", "", `aria-pressed="${before}"`)}${btn("after", null, "After", "plain", "", `aria-pressed="${!before}"`)}</div>` : ""}
  </div><div class="stage"><div class="bar row">
    <div class="tools row">${closed() ? "<span>Read only</span>" : before ? "<span>Original screenshot</span>" : tools}</div>
    <div class="zoom row">${btn("minus", "minus", "", "plain", "Zoom out")}${btn("fit", null, zoom === 1 ? "Fit" : Math.round(zoom * 100) + "%", "plain", "Fit to width")}${btn("plus", "plus", "", "plain", "Zoom in")}<span class="vline"></span>${btn("large", "maximize-2", "", "plain", "Enlarge preview")}</div>
  </div><div id="viewport"><div id="paper"><img src="/desk/images/${source.id}" alt="${attr(feature.title + " · " + source.label)}" width="${source.width}" height="${source.height}" draggable="false"><div id="marks"></div></div></div></div>`;
  updatePreviewButton();
  const paper = $("#paper");
  paper.style.width = `min(${source.width * zoom}px, ${100 * zoom}%)`;
  drawMarks();
  if (before || closed()) return;
  paper.classList.toggle("drawing", tool !== "pin");
  let start = null;
  const coord = (e) => {
    const r = paper.getBoundingClientRect();
    const bound = (x) => Math.min(1, Math.max(0, x));
    return { x: bound((e.clientX - r.left) / r.width), y: bound((e.clientY - r.top) / r.height) };
  };
  paper.onpointerdown = (e) => {
    if (!e.isPrimary || e.button !== 0 || e.target.closest("button")) return;
    start = coord(e);
    if (tool !== "pin") paper.setPointerCapture(e.pointerId);
  };
  paper.onpointermove = (e) => {
    if (!e.isPrimary || !start || tool === "pin") return;
    const { x, y } = coord(e);
    drawMarks({ ...start, endX: x, endY: y, kind: tool });
  };
  paper.onpointercancel = () => {
    start = null;
    drawMarks();
  };
  paper.onpointerup = (e) => {
    if (!start || !e.isPrimary) return;
    const { x, y } = coord(e);
    const delta = Math.hypot((x - start.x) * paper.clientWidth, (y - start.y) * paper.clientHeight);
    const pos = start;
    start = null;
    if (tool === "pin" && delta > 8) return;
    if (tool !== "pin" && delta < 6) {
      drawMarks();
      notify("Drag on the screenshot to draw a mark.");
      return;
    }
    if (tool === "rectangle" && (Math.abs(x - pos.x) * paper.clientWidth < 3 ||
        Math.abs(y - pos.y) * paper.clientHeight < 3)) {
      drawMarks();
      notify("Drag diagonally to draw a rectangle.");
      return;
    }
    mark = { ...pos, endX: x, endY: y, kind: tool };
    drawMarks();
    drawRail();
    actions.feedback();
    $("#comment").focus({ preventScroll: true });
  };
}
function drawMarks(live = null) {
  const space = $("#marks");
  if (!space) return;
  if (before) {
    space.replaceChildren();
    return;
  }
  const { width: w, height: h } = image;
  let content = "";
  const add = (m, n, id, resolved) => {
    const x = m.x * w,
      y = m.y * h,
      ex = m.endX * w,
      ey = m.endY * h;
    let shape = "";
    if (m.kind === "arrow") {
      const t = Math.atan2(ey - y, ex - x),
        s = Math.max(w / 48, 12);
      shape = `<path d="M${x} ${y}L${ex} ${ey}m${-s * Math.cos(t - 0.52)} ${-s * Math.sin(t - 0.52)}L${ex} ${ey}l${-s * Math.cos(t + 0.52)} ${-s * Math.sin(t + 0.52)}"/>`;
    } else if (m.kind === "circle") {
      shape = `<ellipse cx="${(x + ex) / 2}" cy="${(y + ey) / 2}" rx="${Math.abs(x - ex) / 2}" ry="${Math.abs(y - ey) / 2}"/>`;
    } else if (m.kind === "rectangle" || m.kind === "highlight") {
      const style = m.kind === "highlight" ? 'fill="#ffcf1244" stroke="#ffd600"' : 'fill="none"';
      shape = `<rect x="${Math.min(x, ex)}" y="${Math.min(y, ey)}" width="${Math.abs(x - ex)}" height="${Math.abs(y - ey)}" ${style}/>`;
    }
    const cls = `${resolved ? "resolved" : ""} ${focusNote === id ? "focused" : ""}`;
    if (shape)
      content += `<svg viewBox="0 0 ${w} ${h}" fill="none" stroke="#ff5648" stroke-linecap="round" stroke-linejoin="round" class="shape ${cls}">${shape}</svg>`;
    content += `<button class="pin ${cls}" style="left:clamp(14px,${m.x * 100}%,100% - 14px);top:clamp(14px,${m.y * 100}%,100% - 14px)" aria-label="Comment ${n}" ${id ? `data-do="editNote" data-id="${id}"` : "disabled"}>${n}</button>`;
  };
  feature.comments.forEach((c, i) => {
    if (c.mark && c.image === image.id) add(c.mark, i + 1, c.id, c.resolved);
  });
  if (live || mark) add(live || mark, feature.comments.length + 1, null);
  space.innerHTML = content;
}
function drawRail() {
  const notes = feature.comments,
    decisions = feature.decisions;
  const comments = notes
    .map((c, i) => {
      const source = feature.images.find((s) => s.id === c.image);
      return `<article id="note-${c.id}" class="note ${c.resolved ? "resolved" : ""} ${c.id === focusNote ? "focused" : ""}">
    <div class="row"><div class="noteLabel">
      <button data-do="editNote" data-id="${c.id}" class="plain" aria-label="${closed() ? "View" : "Edit"} comment ${i + 1}"><b>${i + 1}</b></button>
      ${source ? btn("jump", null, source.label, "plain note-source", "Show " + source.label, `data-id="${c.id}"`) : "<small>Feature</small>"}
    </div>
    ${closed() ? "" : btn("resolve", c.resolved ? "rotate-ccw" : "check", c.resolved ? "Reopen" : "Resolve", "plain compact", "", `data-id="${c.id}" data-resolved="${c.resolved ? 1 : 0}"`)}</div>
    <p>${attr(c.message)}</p>
    ${btn("editNote", null, closed() ? "View comment" : "Edit", "plain edit-link", "", `data-id="${c.id}"`)}
    ${c.version ? "<small>Edited</small>" : ""}</article>`;
    })
    .join("");
  const last = decisions[0];
  $("#rail").innerHTML =
    `<div class="row railTop"><h2>Feedback <span class="count">${notes.length}</span></h2>
    ${btn("buildInfo", "history", "", "plain", "Decision history")}${btn("doneFeedback", "x", "", "plain narrow", "Close feedback")}</div>
    <div class="noteList">${comments || `<div class="empty"><div class="hintIcon">${icon("message-square-text", 25)}<i>+</i></div><h3>No comments yet</h3><p>${closed() ? "This review is read only." : image ? "Tap the screenshot to leave a pin, or write a general comment below." : "Write a comment about this feature below."}</p></div>`}</div>
    ${
      closed()
        ? ""
        : `<form id="commentBox">
      ${mark ? `<div class="row anchor"><span>${shapes[mark.kind][1]} · ${attr(image.label)}</span>${btn("unpin", "x", "", "plain", "Remove mark")}</div>` : ""}
      <textarea id="comment" maxlength="6000" aria-label="Feedback" required rows="3" placeholder="${mark ? "What needs changing here?" : "Add a comment…"}">${attr(feedbackDrafts.get(feature.id) || "")}</textarea>
      <div class="row"><small>${mark ? "Pinned to screenshot" : "Feature feedback"}</small><button class="send primary" title="Save comment" aria-label="Save comment">${icon("send", 16)}</button></div></form>`
    }
    <div class="decision"><div class="row"><h3>Decision</h3>${badge(feature.status)}</div>
    ${last?.message ? `<p>${attr(last.message)}</p>` : ""}
    ${
      closed()
        ? `<div class="history-actions">${btn("buildInfo", "history", "View history", "outline")}
            ${reopenReviewButton("plain")}</div>`
        : `<div class="choices">${btn("decide", "check", "Approve", "accept", "", "data-value=approved")}
    ${btn("decide", "message-square", "Request changes", "outline", "", "data-value=changes")}
    ${btn("decide", "x", "Reject", "plain danger", "", "data-value=rejected")}</div>`
    }</div>`;
  if (closed()) return;
  $("#comment").oninput = (e) => feedbackDrafts.set(feature.id, e.target.value);
  $("#commentBox").onsubmit = async (e) => {
    e.preventDefault();
    const text = $("#comment").value.trim();
    if (!text || e.target.sending) return;
    e.target.sending = true;
    const ref = feature.id;
    try {
      const saved = await api("features/" + ref + "/comments", {
        message: text,
        image: mark ? image.id : null,
        mark,
      });
      feedbackDrafts.delete(ref);
      if (ref !== feature.id) return;
      mark = null;
      focusNote = saved.id;
      await sync();
      drawCanvas();
      $("#note-" + saved.id)?.scrollIntoView({ block: "nearest" });
      notify("Feedback saved");
    } catch (err) {
      notify(err.message);
    } finally {
      e.target.sending = false;
    }
  };
}
actions.resolve = async (el) => {
  await api("comments/" + el.dataset.id, { resolved: !Number(el.dataset.resolved) });
  await sync();
};
actions.jump = (el) => {
  const c = feature.comments.find((n) => n.id === +el.dataset.id);
  if (!c) return;
  focusNote = c.id;
  if (c.image) {
    image = feature.images.find((i) => i.id === c.image);
    before = false;
    mark = null;
    zoom = 1;
    drawCanvas();
    actions.doneFeedback();
    $(".pin.focused")?.scrollIntoView({ block: "center", inline: "center" });
  }
  drawRail();
  $("#note-" + focusNote)?.scrollIntoView({ block: "nearest" });
};
actions.editNote = (el) => {
  const index = feature.comments.findIndex((note) => note.id === +el.dataset.id);
  if (index < 0) return;
  const note = feature.comments[index];
  const title = "Comment " + (index + 1);
  const details = note.version ? '<details id="prior-text"><summary>Previous versions</summary></details>' : "";
  if (closed()) {
    show(title, `<p class="note-text">${attr(note.message)}</p>${details}<p>This review is read only.</p>`, "replace");
  } else {
    form(
      "Edit comment " + (index + 1),
      `<label>Feedback<textarea name="message" maxlength="6000" rows="5" required>${attr(note.message)}</textarea></label>
       ${note.resolved ? "<small>This comment will stay resolved.</small>" : ""}${details}`,
      "Save changes",
      async ({ message }, fields) => {
        const text = message.trim();
        if (!text) throw Error("Enter a comment before saving.");
        if (text !== note.message) {
          await api("comments/" + note.id, { message: text, version: note.version }, "PATCH");
          focusNote = note.id;
          await sync();
          notify("Comment updated");
        }
        if (fields.isConnected) {
          actions.close();
          $("#note-" + note.id)?.scrollIntoView({ block: "nearest" });
        }
      },
      "primary",
      "replace",
    );
    $("#fields textarea").focus();
  }
  const history = $("#prior-text");
  if (history) history.ontoggle = async () => {
    if (!history.open || history.dataset.loaded) return;
    history.dataset.loaded = "1";
    try {
      const versions = await api("comments/" + note.id + "/history");
      for (const v of versions)
        history.insertAdjacentHTML("beforeend", `<p class="note-text"><small>Edited ${dateLabel(v.edited)}</small><br>${attr(v.message)}</p>`);
    } catch (err) {
      history.insertAdjacentHTML("beforeend", `<p role="alert">${attr(err.message)}</p>`);
    }
  };
};
actions.unpin = () => {
  mark = null;
  drawMarks();
  drawRail();
};
actions.image = (el) => {
  image = feature.images.find((i) => i.id === +el.dataset.id);
  before = false;
  zoom = 1;
  mark = null;
  drawCanvas();
  drawRail();
};
actions.after = () => {
  before = false;
  drawCanvas();
};
actions.prior = () => {
  before = true;
  mark = null;
  drawRail();
  drawCanvas();
};
actions.tool = (el) => {
  tool = el.dataset.tool;
  try {
    localStorage.setItem(toolKey, tool);
  } catch {
    // The current page can still use the selected tool.
  }
  drawCanvas();
};
actions.fit = () => {
  zoom = 1;
  drawCanvas();
};
actions.plus = () => {
  zoom = Math.min(4, zoom + 0.25);
  drawCanvas();
};
actions.minus = () => {
  zoom = Math.max(0.5, zoom - 0.25);
  drawCanvas();
};
function updatePreviewButton() {
  const button = $('#canvas [data-do="large"]');
  if (!button) return;
  const expanded = document.body.classList.contains("enlarged");
  button.title = expanded ? "Exit fullscreen" : "Enlarge preview";
  button.setAttribute("aria-label", button.title);
  button.innerHTML = icon(expanded ? "collapse-preview" : "maximize-2");
}
actions.large = () => {
  document.body.classList.toggle("enlarged");
  updatePreviewButton();
};
