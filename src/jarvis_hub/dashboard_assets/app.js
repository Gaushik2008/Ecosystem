"use strict";
const $ = id => document.getElementById(id);
let theme = localStorage.getItem("ecosystem-theme") === "light" ? "light" : "dark";
function applyTheme() {
  document.documentElement.dataset.theme = theme;
  $("theme").textContent = theme === "light" ? "Dark theme" : "Light theme";
}
applyTheme();
$("theme").addEventListener("click", () => {
  theme = theme === "light" ? "dark" : "light";
  localStorage.setItem("ecosystem-theme", theme); applyTheme();
});
const compact = matchMedia("(max-width: 760px)");
function setNav(open) {
  $("navigation").hidden = !open;
  $("nav-toggle").setAttribute("aria-expanded", String(open));
  $("app").classList.toggle("nav-closed", !open);
  if (open && compact.matches) setStatus(false);
}
function setStatus(open) {
  $("workspace-status").hidden = !open;
  $("status-toggle").setAttribute("aria-expanded", String(open));
  $("app").classList.toggle("status-open", open);
  if (open && compact.matches) setNav(false);
}
setNav(!compact.matches);
compact.addEventListener("change", event => { setStatus(false); setNav(!event.matches); });
$("nav-toggle").addEventListener("click", () => setNav($("navigation").hidden));
$("status-toggle").addEventListener("click", () => setStatus($("workspace-status").hidden));
document.addEventListener("keydown", event => {
  if (event.key !== "Escape" || $("auth").open) return;
  if (!$("workspace-status").hidden) { setStatus(false); $("status-toggle").focus(); }
  else if (compact.matches && !$("navigation").hidden) { setNav(false); $("nav-toggle").focus(); }
});
const fragment = new URLSearchParams(location.hash.slice(1));
let token = fragment.get("token") || sessionStorage.getItem("ecosystem-token") || "";
let selected = fragment.get("session") || null;
if (location.hash) history.replaceState(null, "", location.pathname);
let current = null, snapshot = null, sessionRows = [], view = "conversation";
let sending = false, polling = false, refreshing = false, generation = 0, viewGeneration = 0;
const active = turn => turn && ["running", "stopping"].includes(turn.state);
const state = row => row?.turns?.at(-1);
function element(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (cls) node.className = cls;
  return node;
}
function button(text, fn, cls = "secondary") {
  const item = element("button", text, cls);
  item.type = "button";
  item.addEventListener("click", () => action(fn));
  return item;
}
function notice(message = "") {
  $("notice").textContent = message;
  $("notice").hidden = !message;
}
async function action(fn) {
  try { notice(); await fn(); } catch (error) { notice(error.message); }
}
async function api(path, method = "GET", data) {
  const headers = { Authorization: "Bearer " + token };
  const options = { method, headers, cache: "no-store", redirect: "error" };
  if (data !== undefined) { headers["Content-Type"] = "application/json"; options.body = JSON.stringify(data); }
  const response = await fetch("/v1" + path, options);
  if (response.status === 401) {
    disconnect();
    throw new Error("Local token expired or invalid. Reconnect.");
  }
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || "Request failed.");
  return payload;
}
function disconnect() {
  generation++; viewGeneration++;
  token = ""; sessionStorage.removeItem("ecosystem-token");
  current = selected = snapshot = null; sessionRows = [];
  $("connection").textContent = "Disconnected";
  $("workspace").replaceChildren(); renderSessions(); renderTranscript(); renderContext();
  $("token").value = "";
  if (!$("auth").open) $("auth").showModal();
}
async function connect() {
  const result = await api("/sessions");
  sessionStorage.setItem("ecosystem-token", token);
  $("connection").textContent = "Connected · local";
  if ($("auth").open) $("auth").close();
  $("token").value = "";
  sessionRows = result.sessions;
  if (!selected || !sessionRows.some(row => row.id === selected)) selected = sessionRows[0]?.id || null;
  renderSessions();
  if (selected) await choose(selected);
  await refreshOverview();
}
function renderSessions() {
  const query = $("search").value.trim().toLowerCase();
  $("sessions").replaceChildren();
  for (const row of sessionRows.filter(row => row.id.includes(query) || row.title.toLowerCase().includes(query))) {
    const line = element("div", null, "session-row" + (row.id === selected ? " active" : ""));
    const open = button(row.title,
      () => choose(row.id), "quiet");
    open.title = row.id + " · " + row.created_at;
    const remove = button("×", async () => {
      if (!confirm("Delete this in-memory conversation?")) return;
      await api("/sessions/" + row.id, "DELETE");
      if (selected === row.id) { generation++; selected = current = null; renderTranscript(); }
      await refreshSessions();
    }, "quiet");
    remove.setAttribute("aria-label", "Delete conversation " + row.id);
    remove.disabled = ["running","stopping"].includes(row.state);
    line.append(open, remove); $("sessions").append(line);
  }
}
async function refreshSessions() {
  const result = await api("/sessions");
  if (!token) return;
  sessionRows = result.sessions; renderSessions();
}
async function choose(id) {
  const epoch = ++generation;
  selected = id; current = null; setView("conversation"); renderSessions(); renderTranscript();
  const result = await api("/sessions/" + id);
  if (epoch !== generation || id !== selected) return;
  current = result; renderTranscript();
}
async function create() {
  const result = await api("/sessions", "POST", {});
  await refreshSessions(); await choose(result.id);
  $("prompt").focus();
}
// Safe DOM-only Markdown subset. No HTML, external resources, or live links.
function inlineMarkdown(node, text) {
  const pattern = /(`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*)/g;
  let cursor = 0;
  for (const match of text.matchAll(pattern)) {
    node.append(document.createTextNode(text.slice(cursor, match.index)));
    const value = match[0], marker = value.startsWith("**") ? 2 : 1;
    node.append(element(value.startsWith("`") ? "code" : marker === 2 ? "strong" : "em",
      value.slice(marker, -marker)));
    cursor = match.index + value.length;
  }
  node.append(document.createTextNode(text.slice(cursor)));
}
function renderMarkdown(target, text) {
  let inCode = false, block = [], list = null, listType = null;
  const flush = () => {
    if (!block.length) return;
    if (inCode) {
      const container = element("div", null, "code-block");
      const pre = element("pre"); pre.append(element("code", block.join("\n")));
      const source = block.join("\n");
      container.append(button("Copy code", () => navigator.clipboard.writeText(source), "quiet"), pre);
      target.append(container);
    } else {
      const p = element("p"); inlineMarkdown(p, block.join("\n")); target.append(p);
    }
    block = [];
  };
  const lines = text.split("\n");
  const cells = line => line.trim().replace(/^\||\|$/g, "").split("|").map(cell => cell.trim());
  const separator = line => line.includes("|") && cells(line).every(cell => /^:?-{3,}:?$/.test(cell));
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (!inCode && line.includes("|") && i + 1 < lines.length && separator(lines[i+1])) {
      const headings = cells(line), widths = cells(lines[i+1]);
      if (headings.length === widths.length && headings.length <= 20) {
        flush(); list = null;
        const wrap = element("div", null, "table-wrap");
        const table = element("table"), thead = element("thead"), tr = element("tr");
        for (const heading of headings) { const th = element("th"); th.scope = "col"; inlineMarkdown(th, heading); tr.append(th); }
        thead.append(tr); table.append(thead);
        const body = element("tbody"); i++;
        while (i + 1 < lines.length && lines[i+1].includes("|") && cells(lines[i+1]).length === headings.length) {
          const row = element("tr");
          for (const cell of cells(lines[++i])) { const td = element("td"); inlineMarkdown(td, cell); row.append(td); }
          body.append(row);
        }
        table.append(body); wrap.append(table); target.append(wrap); continue;
      }
    }
    if (line.startsWith("```")) { flush(); inCode = !inCode; list = null; }
    else if (inCode) block.push(line);
    else if (/^#{1,6} /.test(line)) {
      flush(); list = null; const h = element("h4");
      inlineMarkdown(h, line.replace(/^#{1,6} /, "")); target.append(h);
    } else if (/^(?:[-*] |\d+\. )/.test(line)) {
      flush(); const type = /^\d/.test(line) ? "ol" : "ul";
      if (!list || listType !== type) { list = element(type); target.append(list); listType = type; }
      const li = element("li"); inlineMarkdown(li, line.replace(/^(?:[-*] |\d+\. )/, "")); list.append(li);
    } else if (/^> /.test(line)) {
      flush(); list = null; const quote = element("blockquote"); inlineMarkdown(quote, line.slice(2)); target.append(quote);
    } else if (!line.trim()) { flush(); list = null; }
    else { list = null; block.push(line); }
  }
  flush();
}
function renderTranscript() {
  const transcript = $("transcript");
  const nearBottom = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 100;
  transcript.replaceChildren();
  if (!current?.turns.length) {
    const welcome = element("div", null, "welcome");
    welcome.append(element("h2", "Start a conversation"),
      element("p", "Ask a question or prepare a task plan."));
    transcript.append(welcome);
  }
  for (const turn of current?.turns || []) {
    const message = element("div", null, "message user-message");
    message.append(element("div", turn.input), button("Save as memory", async () => {
      if (!confirm("Save this message to your persistent global memory library? Do not save secrets.")) return;
      await api("/memories", "POST", {content: turn.input, category: "fact", project: null});
      notice("Saved to your local memory library.");
    }, "quiet"));
    transcript.append(message);
    const reply = element("article", null, "message reply");
    reply.append(element("div", turn.mode === "plan" ? "Plan preview · not executed" :
      "Local model · " + (turn.model || turn.state), "message-label"));
    if (turn.plan) {
      reply.append(element("p", "Proposed steps only. Provider availability and execution authorization have not been established."));
      for (const step of turn.plan.steps) {
        const card = element("div", null, "plan-step");
        card.append(element("strong", step.id + " · " + step.platform),
          element("p", step.description), element("small", "Expected: " + step.expected_output +
          " | Dependencies: " + (step.depends_on.join(", ") || "none") + " | Risk: " + step.risk),
          element("p", "Verification: " + step.completion_criterion));
        reply.append(card);
      }
    } else {
      if (turn.output) renderMarkdown(reply, turn.output);
      if (turn.memory_ids) reply.append(element("p", "Recalled " + turn.memory_ids.length + " global memory record(s) at request time.", "muted"));
      if (turn.output && !active(turn)) reply.append(button("Copy response", () => navigator.clipboard.writeText(turn.output), "quiet"));
      if (active(turn)) reply.append(element("p", turn.state === "stopping" ?
        "Stopping local response; waiting for the stream to end…" : "Generating…", "muted"));
      if (turn.error) reply.append(element("p", turn.error, "error"));
      else if (turn.state === "cancelled") reply.append(element("p", "Response stopped. Partial text may be incomplete.", "muted"));
    }
    transcript.append(reply);
  }
  if (nearBottom || current?.turns.length === 1 && !polling) transcript.scrollTop = transcript.scrollHeight;
  const turn = state(current);
  $("stop").hidden = !active(turn); $("stop").disabled = turn?.state === "stopping";
  $("send").disabled = sending || active(turn) || !token || (selected !== null && current === null);
}
function setView(next) {
  view = next;
  if (compact.matches) setNav(false);
  $("view-title").textContent = {conversation:"Conversation",tasks:"Tasks & workflows",agents:"Agents",projects:"Projects",models:"Models",memory:"Memory library"}[view];
  for (const nav of document.querySelectorAll("[data-view]")) {
    if (nav.dataset.view === view) nav.setAttribute("aria-current", "page"); else nav.removeAttribute("aria-current");
  }
  $("conversation").hidden = view !== "conversation";
  $("workspace").hidden = view === "conversation";
  if (view !== "conversation") action(renderView);
}
function renderContext() {
  const project = snapshot?.projects?.find(row => row.current);
  $("project-name").textContent = project?.name || (snapshot ? "No active project" : "—");
  $("project-branch").textContent = project?.branch || "—";
  $("model-name").textContent = snapshot?.settings?.model || snapshot?.settings?.default_model || (snapshot ? "Config default" : "—");
  $("chat-model").textContent = snapshot ? "Local · " + $("model-name").textContent : "Local assistant";
  $("provider-name").textContent = "Routing: " + (snapshot?.settings?.provider || (snapshot ? "automatic" : "—"));
  const rows = snapshot?.tasks ? [...snapshot.tasks.foreground, ...snapshot.tasks.background] : null;
  for (const [id, states] of Object.entries({running:["running"], approvals:["awaiting_approval"], completed:["succeeded"], failed:["failed"]})) {
    $("" + id).textContent = rows ? rows.filter(row => states.includes(row.state)).length : "—";
  }
  $("agent-summary").replaceChildren();
  for (const row of snapshot?.agents?.providers || []) {
    const node = element("div", null, "agent-mini");
    node.append(element("strong", row.name), element("span", row.status)); $("agent-summary").append(node);
  }
}
function table(rows, columns, detail) {
  const wrap = element("div", null, "table-wrap"), grid = element("table"), head = element("thead"), tr = element("tr");
  for (const [title] of columns) { const th = element("th", title); th.scope = "col"; tr.append(th); }
  head.append(tr); grid.append(head);
  const body = element("tbody");
  for (const row of rows) {
    const line = element("tr");
    for (const [, value] of columns) {
      const cell = element("td"), content = value(row);
      if (content instanceof Node) cell.append(content); else cell.textContent = content ?? "—";
      line.append(cell);
    }
    body.append(line);
  }
  grid.append(body); wrap.append(grid); return wrap;
}
async function renderMemory(area, epoch) {
  area.append(element("h2", "Your memory library"), element("p",
    "Save facts, preferences, decisions and project knowledge locally. Review, correct or delete records any time. No automatic saving. Do not store passwords or API keys.", "muted"));
  const form = element("form", null, "card memory-form");
  const input = element("textarea"); input.rows = 4; input.maxLength = 4096; input.required = true;
  input.placeholder = "An important fact, preference or decision…"; input.setAttribute("aria-label", "Memory content");
  const category = element("select"); category.setAttribute("aria-label", "Memory category");
  for (const value of ["fact","preference","decision","knowledge","outcome","conversation"]) {
    const option = element("option", value); option.value = value; category.append(option);
  }
  const project = element("select"); project.setAttribute("aria-label", "Memory scope");
  const global = element("option", "Personal · global"); global.value = ""; project.append(global);
  for (const row of snapshot?.projects || []) {
    const option = element("option", row.name); option.value = row.name; project.append(option);
  }
  const submit = element("button", "Save memory", "primary"); submit.type = "submit";
  const actions = element("div", null, "card-actions"); actions.append(category, project, submit);
  form.append(input, actions); area.append(form);
  const search = element("form", null, "card-actions memory-search");
  const query = element("input"); query.type = "search"; query.maxLength = 256;
  query.placeholder = "Search memory"; query.setAttribute("aria-label", "Search memory");
  const archive = element("input"); archive.type = "checkbox";
  const archiveLabel = element("label"); archiveLabel.append(archive, document.createTextNode(" Include archived"));
  const go = element("button", "Search", "secondary"); go.type = "submit";
  search.append(query, archiveLabel, go); area.append(search);
  const results = element("div"); area.append(results);
  let requestNumber = 0;
  const refresh = async () => {
    const n = ++requestNumber;
    const data = await api("/memories/search", "POST", {query: query.value.trim(), include_expired: archive.checked});
    if (view !== "memory" || epoch !== viewGeneration || n !== requestNumber) return;
    results.replaceChildren();
    if (!data.memories.length) results.append(element("p", "No matching memories yet.", "muted"));
    if (data.has_more) results.append(element("p", "Showing the first 30 matches. Refine your search for older records.", "muted"));
    for (const record of data.memories) {
      const card = element("article", null, "card memory-card");
      const archived = record.expires_at !== null && record.expires_at <= Date.now() / 1000;
      card.append(element("strong", record.category + " · " + (record.project || "Personal") + (archived ? " · archived" : "")),
        element("p", record.content + (record.truncated ? " … [preview]" : "")),
        element("small", "Source: " + record.source + (record.is_inference ? " · inferred" : "") + " · " + record.memory_id));
      const edit = button("Correct", async () => {
        const value = prompt("Correct this memory (the previous version will be archived):", record.content);
        if (value === null || !value.trim()) return;
        await api("/memories/" + record.memory_id + "/correct", "POST", {content:value});
        await refresh();
      });
      edit.disabled = archived || record.truncated;
      card.append(edit, button("Delete", async () => {
        if (!confirm("Permanently remove this memory record? Existing chat text is not deleted.")) return;
        await api("/memories/" + record.memory_id, "DELETE"); await refresh();
      }));
      results.append(card);
    }
  };
  form.addEventListener("submit", event => {
    event.preventDefault();
    action(async () => {
      submit.disabled = true;
      try {
        await api("/memories", "POST", {content: input.value, category: category.value, project: project.value || null});
        input.value = ""; await refresh();
      } finally { submit.disabled = false; }
    });
  });
  search.addEventListener("submit", event => { event.preventDefault(); action(refresh); });
  archive.addEventListener("change", () => action(refresh));
  await refresh();
}
async function renderView() {
  const name = view, area = $("workspace"), epoch = ++viewGeneration;
  if (name === "conversation") return;
  area.replaceChildren();
  if (!snapshot) { area.append(element("p", "Loading local metadata…")); return; }
  if (name === "memory") {
    await renderMemory(area, epoch);
  } else if (name === "tasks") {
    area.append(element("h2", "Execution history"), element("p", "Tasks, approvals and progress are shared through the authenticated local API with connected clients.", "muted"));
    const approvalForm = element("form", null, "card");
    const platformLabel = element("label", "Platform ");
    const platformSelect = element("select");
    for (const [value, label] of [["openjarvis", "OpenJarvis"], ["claude_code_fcc", "Claude Code (FCC)"], ["freebuff", "Freebuff"]]) {
      const option = element("option", label); option.value = value; platformSelect.append(option);
    }
    platformLabel.append(platformSelect);
    const taskInput = element("input"); taskInput.placeholder = "Task to approve"; taskInput.maxLength = 4096; taskInput.required = true;
    taskInput.setAttribute("aria-label", "Task to approve");
    const requestButton = element("button", "Request approval", "primary"); requestButton.type = "submit";
    const approvalRow = element("div", null, "card-actions");
    approvalRow.append(platformLabel, taskInput, requestButton);
    approvalForm.append(element("h3", "Structured task approval"), approvalRow);
    approvalForm.addEventListener("submit", event => {
      event.preventDefault();
      const task = taskInput.value.trim(); if (!task) return;
      action(async () => {
        const created = await api("/approvals", "POST", {platform: platformSelect.value, task});
        taskInput.value = "";
        notice("Approval requested. Review the exact scope before approving; scope " + created.scope_digest.slice(0, 12) + "…");
        await renderView();
      });
    });
    area.append(approvalForm, element("h3", "Approval requests"));
    try {
      const approvals = await api("/approvals");
      if (view !== name || epoch !== viewGeneration) return;
      if (!approvals.approvals.length) area.append(element("p", "No approval requests."));
      for (const approval of approvals.approvals) {
        const card = element("article", null, "card");
        card.append(element("strong", approval.scope.platform + " · " + approval.state),
          element("p", approval.scope.task),
          element("p", "Directory: " + approval.scope.cwd, "muted"),
          element("p", "Scope: " + approval.scope_digest.slice(0, 16) + "… · expires " + approval.expires_at, "muted"));
        if (approval.state === "pending") {
          card.append(button("Approve exact scope", async () => {
            await api("/approvals/" + approval.id + "/approve", "POST", {scope_digest: approval.scope_digest});
            await refreshOverview(); await renderView();
          }, "primary"), button("Deny", async () => {
            await api("/approvals/" + approval.id + "/deny", "POST", {});
            await renderView();
          }));
        } else if (approval.state === "approved") {
          card.append(button("Run approved task", async () => {
            const payload = {approval_id: approval.id};
            if (selected) payload.session_id = selected;
            const created = await api("/tasks", "POST", payload);
            notice("Task " + created.id.slice(0, 8) + " submitted · state " + created.state + ".");
            await refreshOverview(); await renderView();
          }, "primary"), button("Deny", async () => {
            await api("/approvals/" + approval.id + "/deny", "POST", {});
            await renderView();
          }));
        }
        area.append(card);
      }
    } catch (error) {
      if (view === name && epoch === viewGeneration && token) area.append(element("p", error.message, "error"));
    }
    area.append(element("h3", "Execution records"));
    const rows = snapshot.tasks ? [...snapshot.tasks.foreground, ...snapshot.tasks.background] : null;
    if (!rows) area.append(element("p", "Task metadata unavailable.", "error"));
    else if (!rows.length) area.append(element("p", "No tasks recorded."));
    else {
      const details = element("div");
      area.append(table(rows, [["Task", row => button(row.id.slice(0,8), async () => {
        const result = await api("/tasks/" + row.id);
        const logs = await api("/tasks/" + row.id + "/logs");
        details.replaceChildren(element("h3", "Task " + row.id),
          element("p", "State: " + result.state + " · provider: " + result.platform));
        if (["running", "awaiting_approval", "approved"].includes(result.state)) {
          details.append(button("Cancel task", async () => {
            await api("/tasks/" + row.id + "/cancel", "POST", {});
            notice("Cancellation requested for task " + row.id.slice(0, 8) + ".");
            await refreshOverview(); await renderView();
          }));
        }
        if (result.output) details.append(element("pre", result.output));
        if (result.error) details.append(element("p", result.error, "error"));
        const events = logs.events || [];
        details.append(events.length ? table(events, [["Category", ev => ev.category], ["State", ev => ev.state], ["Recorded", ev => ev.at]]) : element("p", "No recorded events."));
      }, "quiet")], ["State", row => row.state], ["Agent",row => row.platform], ["Updated",row => typeof row.updated_at === "number" ? new Date(row.updated_at * 1000).toLocaleString() : row.updated_at]]), details);
    }
    area.append(element("h3", "Workflows"));
    if (!snapshot.workflows) area.append(element("p", "Workflow metadata unavailable.", "error"));
    else if (!snapshot.workflows.length) area.append(element("p", "No workflows recorded."));
    else for (const row of snapshot.workflows) {
      const card = element("details", null, "card"), summary = element("summary", row.id.slice(0,8) + " · " + row.state);
      card.append(summary, table(row.steps || [], [["Step", x => x.step], ["State",x=>x.status], ["Agent",x=>x.platform], ["Depends on", x=>(x.depends_on || []).join(", ") || "—"]]));
      area.append(card);
    }
  } else if (name === "agents") {
    area.append(element("h2", "Routing preferences"), element("p", "Selection changes the existing Ecosystem routing preference; it does not authorize or start an agent.", "muted"));
    area.append(button("Use automatic routing", async () => { await api("/providers/select","POST",{provider:null}); await refreshOverview(); }));
    if (!snapshot.agents) area.append(element("p", "Agent probes unavailable.", "error"));
    for (const row of snapshot.agents?.providers || []) {
      const card = element("article", null, "card");
      card.append(element("strong", row.name + (row.selected ? " · selected" : "")), element("p", row.status + " · live inference not verified by probes"), element("p", row.summary),
        element("p", "Capabilities: " + row.capabilities.join(", ")),
        element("p", row.status_detail || row.setup_hint || ""), button("Select", async () => { await api("/providers/select","POST",{provider:row.id}); await refreshOverview(); }));
      const stats = snapshot.metrics?.reliability?.[row.id];
      if (stats) card.append(element("p", "Retained classified outcomes: " + stats.successes + " succeeded, " +
        stats.failures + " failed · " + stats.retries + " retries."));
      area.append(card);
    }
  } else if (name === "projects") {
    area.append(element("h2", "Registered projects"), element("p", "Register and select local project directories through the authenticated API. Selecting a project never changes repository files.", "muted"));
    const projectForm = element("form", null, "card");
    const pathInput = element("input"); pathInput.placeholder = "/absolute/path/to/project"; pathInput.required = true;
    pathInput.setAttribute("aria-label", "Project directory path");
    const nameInput = element("input"); nameInput.placeholder = "optional-name"; nameInput.maxLength = 64;
    nameInput.setAttribute("aria-label", "Optional project name");
    const addButton = element("button", "Register project", "primary"); addButton.type = "submit";
    const projectRow = element("div", null, "card-actions"); projectRow.append(pathInput, nameInput, addButton);
    projectForm.append(element("h3", "Register a project"), projectRow);
    projectForm.addEventListener("submit", event => {
      event.preventDefault();
      const path = pathInput.value.trim(); if (!path) return;
      const name = nameInput.value.trim();
      action(async () => {
        const payload = {path}; if (name) payload.name = name;
        await api("/projects", "POST", payload);
        pathInput.value = ""; nameInput.value = "";
        await refreshOverview(); await renderView();
      });
    });
    area.append(projectForm);
    if (!snapshot.projects) area.append(element("p", "Project metadata unavailable.", "error"));
    else if (!snapshot.projects.length) area.append(element("p", "No projects registered."));
    for (const row of snapshot.projects || []) {
      const card = element("article", null, "card");
      card.append(element("strong", row.name + (row.current ? " · active" : "")), element("p", row.path), element("p", row.exists ? "Branch: " + row.branch : "Directory missing"));
      const select = button("Select project", async () => { await api("/projects/select","POST",{name:row.name}); await refreshOverview(); });
      select.disabled = row.current || !row.exists; card.append(select); area.append(card);
    }
  } else if (name === "models") {
    area.append(element("h2", "Local Ollama models"), element("p", "Select a locally reported model. Model discovery is not an inference test.", "muted"));
    try {
      const result = await api("/models");
      if (view !== name || epoch !== viewGeneration) return;
      const card = element("article", null, "card");
      card.append(element("p", "Selected: " + (result.selected || "none") + " · " + result.endpoint));
      for (const model of result.models) {
        const item = element("div", null, "card-actions");
        item.append(element("p", model), button("Select", async () => { await api("/models/select","POST",{model}); await refreshOverview(); }));
        card.append(item);
      }
      if (!result.models.length) card.append(element("p", "No models reported. Install a model through Ollama."));
      card.append(button("Reset to OpenJarvis default", async () => { await api("/models/select","POST",{model:null}); await refreshOverview(); }));
      area.append(card);
    } catch (error) {
      if (view === name && epoch === viewGeneration && token) area.append(element("p", error.message, "error"));
    }
  }
}
async function refreshOverview(force = true) {
  if (refreshing || !token) return;
  refreshing = true;
  try {
    const result = await api("/overview");
    if (!token) return;
    const changed = JSON.stringify(snapshot) !== JSON.stringify(result);
    snapshot = result; renderContext();
    if (force || (changed && !["models", "memory"].includes(view))) await renderView();
  }
  finally { refreshing = false; }
}
$("composer").addEventListener("submit", event => {
  event.preventDefault();
  if (sending || active(state(current))) return;
  const text = $("prompt").value.trim(), mode = $("mode").value;
  if (!text) return;
  sending = true; renderTranscript();
  action(async () => {
    try {
      if (!selected) await create();
      const id = selected, epoch = ++generation;
      const response = await api("/sessions/" + id + "/turns","POST",{text,mode,use_memory: mode === "chat" && $("use-memory").checked});
      if (id === selected && epoch === generation) { current = response; $("prompt").value = ""; $("use-memory").checked = false; }
      await refreshSessions();
    } finally { sending = false; renderTranscript(); }
  });
});
$("prompt").addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing && !$("send").disabled) { event.preventDefault(); $("composer").requestSubmit(); }
});
$("mode").addEventListener("change", () => {
  $("use-memory").disabled = $("mode").value !== "chat";
  $("mode-note").textContent = $("mode").value === "plan" ?
    "Offline structured planning. No agent is launched and no files are changed." :
    "Uses the selected local Ollama model. No tools or web access.";
});
$("stop").addEventListener("click", () => action(async () => {
  const id = selected, epoch = ++generation, turn = state(current);
  const response = await api("/sessions/" + id + "/stop","POST",{turn_id:turn.id});
  if (id === selected && epoch === generation) { current = response; renderTranscript(); }
}));
$("new-session").addEventListener("click", () => action(create));
$("search").addEventListener("input", renderSessions);
$("refresh").addEventListener("click", () => action(async () => { await refreshSessions(); await refreshOverview(); }));
$("disconnect").addEventListener("click", disconnect);
for (const nav of document.querySelectorAll("[data-view]")) nav.addEventListener("click", () => setView(nav.dataset.view));
$("auth-form").addEventListener("submit", event => {
  event.preventDefault(); token = $("token").value.trim();
  connect().catch(error => { $("auth-error").textContent = error.message; });
});
$("auth").addEventListener("cancel", event => event.preventDefault());
setInterval(async () => {
  if (!token || !selected || sending || polling || !active(state(current))) return;
  polling = true;
  const id = selected, epoch = generation;
  try {
    const response = await api("/sessions/" + id);
    if (id === selected && epoch === generation) {
      current = response; renderTranscript();
      if (!active(state(current))) await refreshSessions();
    }
  } catch (error) { notice(error.message); } finally { polling = false; }
}, 700);
// Synchronize companion-created sessions and updates even when idle; avoid
// overwriting an in-flight local submission or navigation.
setInterval(() => {
  if (!token || sending || polling) return;
  action(async () => {
    await refreshSessions();
    if (selected && !sending && !polling && !active(state(current))) {
      const id = selected, epoch = generation;
      if (!sessionRows.some(row => row.id === id)) { current = selected = null; renderTranscript(); return; }
      const response = await api("/sessions/" + id);
      if (id === selected && epoch === generation && !sending && JSON.stringify(current) !== JSON.stringify(response)) { current = response; renderTranscript(); }
    }
  });
}, 3500);
setInterval(() => { if (token) refreshOverview(false).catch(error => notice(error.message)); }, 10000);
if (token) connect().catch(error => { if (!token) $("auth-error").textContent = error.message; else notice(error.message); });
else $("auth").showModal();
