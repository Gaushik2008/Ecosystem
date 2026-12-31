"use strict";
const $ = id => document.getElementById(id);
const fragment = new URLSearchParams(location.hash.slice(1));
let token = fragment.get("token") || sessionStorage.getItem("ecosystem-token") || "";
let selected = fragment.get("session") || null;
if (location.hash) history.replaceState(null, "", location.pathname);
let current = null, snapshot = null, sessionRows = [], view = "conversation";
let memoryPage = 0, memoryQuery = "", currentWork = null, workLoading = false, settingsTab = "General";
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
// Spoken replies: the shared speaker (speech.js) with the same voice, mute and ownership as the
// Command Centre and DO.IT. Only the reply to a message sent from this page is spoken, sentence
// by sentence while it is written, so nothing is announced twice.
const speech = JarvisSpeech({auth: () => token, onState: () => {
  const b = $("voice"); b.hidden = !speech.sp; b.textContent = speech.on ? "Voice on" : "Voice off"; b.setAttribute("aria-pressed", speech.on);
}});
let spoken = null;
function speakProgress() {
  if (!spoken) return;
  const turn = selected === spoken.id ? current?.turns?.find(row => row.id === spoken.turn) : null;
  if (!turn || turn.plan || turn.state === "cancelled") { speech.halt(); spoken = null; return; }
  if (active(turn)) spoken.feed.push(turn.output);
  else { spoken.feed.end(turn.error ? "" : turn.output); spoken = null; }
}
function disconnect() {
  speech.halt(); spoken = null;
  generation++; viewGeneration++;
  memoryPage = 0; $("use-memory").checked = false; $("temporary-conversation").checked = false;
  $("allow-cloud").checked = false; $("mode").value = "chat"; updateComposerMode();
  token = ""; sessionStorage.removeItem("ecosystem-token");
  current = selected = snapshot = currentWork = null; toolRunSelected = null; sessionRows = [];
  $("specialist").replaceChildren(element("option", "General assistant"));
  $("specialist").firstChild.value = "";
  $("connection").textContent = "Disconnected";
  $("workspace").replaceChildren(); renderSessions(); renderTranscript(); renderContext();
  $("token").value = "";
  if (!$("auth").open) $("auth").showModal();
}
async function connect() {
  const result = await api("/sessions");
  sessionStorage.setItem("ecosystem-token", token);
  $("connection").textContent = "Connected · local";
  speech.load().then(() => speech.watch()).catch(() => {});
  if ($("auth").open) $("auth").close();
  $("token").value = "";
  sessionRows = result.sessions;
  if (!selected || !sessionRows.some(row => row.id === selected)) selected = sessionRows[0]?.id || null;
  renderSessions();
  if (selected) await choose(selected);
  await refreshOverview();
  const catalog = await api("/agency");
  const selector = $("specialist");
  selector.replaceChildren();
  const general = element("option", "General assistant");
  general.value = "";
  selector.append(general);
  for (const agent of catalog.agents) {
    const option = element("option", agent.name);
    option.value = agent.id;
    selector.append(option);
  }
  updateComposerMode();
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
      if (selected === row.id) { generation++; selected = current = currentWork = null; renderTranscript(); }
      await refreshSessions();
    }, "quiet");
    remove.setAttribute("aria-label", "Delete conversation " + row.id);
    remove.disabled = active(row);
    line.append(open, remove); $("sessions").append(line);
  }
}
async function refreshSessions() {
  const result = await api("/sessions");
  if (!token) return;
  sessionRows = result.sessions; renderSessions();
}
async function discardTemporary() {
  if (!current?.temporary) return;
  if (active(state(current)) || sending) throw new Error("Stop and wait for the temporary request before leaving.");
  if (!confirm("Discard this temporary conversation permanently?")) throw new Error("Temporary conversation retained.");
  await api("/sessions/" + current.id, "DELETE");
  generation++; current = selected = currentWork = null;
  $("temporary-conversation").checked = false; $("allow-cloud").checked = false;
  renderTranscript(); updateComposerMode();
}
async function choose(id) {
  if (current?.temporary && current.id !== id) await discardTemporary();
  const epoch = ++generation;
  $("use-memory").checked = false; $("allow-cloud").checked = false;
  selected = id; current = currentWork = null; setView("conversation"); renderSessions(); renderTranscript();
  const result = await api("/sessions/" + id);
  if (epoch !== generation || id !== selected) return;
  current = result; $("temporary-conversation").checked = Boolean(result.temporary); renderTranscript(); updateComposerMode();
  await refreshWork();
}
async function create(temporary = false) {
  if (current?.temporary) await discardTemporary();
  const result = await api("/sessions", "POST", temporary ? {temporary: true} : {});
  await refreshSessions(); await choose(result.id);
  $("prompt").focus();
}
// A deliberately small, text-only Markdown subset. Untrusted model output
// never becomes HTML or links, and cannot invoke any API.
function renderMarkdown(target, text) {
  let inCode = false, block = [];
  const flush = () => {
    if (!block.length) return;
    if (inCode) {
      const source = block.join("\n"), pre = element("pre"), box = element("div", null, "code-block");
      pre.append(element("code", source));
      box.append(button("Copy code", () => navigator.clipboard.writeText(source), "quiet"), pre);
      target.append(box);
    }
    else target.append(element("p", block.join("\n")));
    block = [];
  };
  const lines = text.split("\n");
  const cells = line => line.trim().replace(/^\||\|$/g, "").split("|").map(cell => cell.trim());
  const separator = line => line.includes("|") && cells(line).every(cell => /^:?-{3,}:?$/.test(cell));
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (!inCode && line.includes("|") && separator(lines[i+1] || "") && cells(line).length === cells(lines[i+1]).length
        && cells(line).length <= 20) {
      flush();
      const headings = cells(line), wrap = element("div", null, "table-wrap"), table = element("table");
      const head = element("tr");
      for (const heading of headings) { const th = element("th", heading); th.scope = "col"; head.append(th); }
      const thead = element("thead"), body = element("tbody"); thead.append(head); i++;
      while (i + 1 < lines.length && lines[i+1].includes("|") && cells(lines[i+1]).length === headings.length) {
        const row = element("tr");
        for (const cell of cells(lines[++i])) row.append(element("td", cell));
        body.append(row);
      }
      table.append(thead, body); wrap.append(table); target.append(wrap);
    }
    else if (line.startsWith("```")) { flush(); inCode = !inCode; }
    else if (!inCode && /^#{1,4} /.test(line)) { flush(); target.append(element("h4", line.replace(/^#{1,4} /, ""))); }
    else if (!inCode && !line.trim()) flush();
    else block.push(line);
  }
  flush();
}
async function refreshWork() {
  if (!token || !selected || view !== "conversation" || workLoading) return;
  const id = selected, epoch = generation;
  workLoading = true;
  try {
    const result = await api("/sessions/" + id + "/work");
    if (selected === id && generation === epoch && token && JSON.stringify(currentWork) !== JSON.stringify(result)) {
      currentWork = result; renderTranscript();
    }
  } finally { workLoading = false; }
}
const taskTerminal = state => ["succeeded","failed","cancelled","interrupted","timed_out","unavailable","denied"].includes(state);
function approvalCard(approval, changed) {
  const card = element("article", null, "card approval-card");
  const scope = approval.scope;
  card.append(element("strong", scope.platform + " · " + approval.state),
    element("p", scope.task, "approval-task"),
    element("p", "Directory: " + scope.cwd),
    element("p", "Execution provider permissions apply. The directory is not an OS sandbox.", "hint"));
  if (approval.route) {
    card.append(element("small", approval.route.method + " · fit " + approval.route.score + "/100 · inference not verified"));
    for (const reason of [...approval.route.reasons, ...approval.route.warnings]) card.append(element("small", reason));
  }
  const details = element("details", null, "approval-details"); details.open = true;
  details.append(element("summary", "Exact launch scope"),
    element("p", "Timeout: " + scope.timeout + " seconds · Artifact: " + (scope.expected_artifact || "none")),
    element("p", "Project: " + (scope.project || "working directory") + " · Mode: " + scope.mode),
    element("pre", JSON.stringify(scope.argv, null, 2)),
    element("small", "Scope digest: " + approval.scope_digest),
    element("small", "Expires " + approval.expires_at));
  if (approval.kind === "background") details.append(
    element("p", "Background queue priority: " + scope.priority),
    element("p", scope.durable ? "Approved prompt and directory are stored locally until completion; queued work may recover on supervisor restart. Storage is not encrypted." : "Prompt is not persisted; unstarted work cannot recover after supervisor restart."),
    element("p", "Background work retains state and events, not model output. It can continue when this dashboard closes."));
  if (scope.specialist) details.append(element("p", "Specialist: " + scope.specialist));
  card.append(details);
  const controls = element("div", null, "card-actions");
  function guarded(label, fn, style) {
    const control = button(label, async () => {
      for (const item of controls.querySelectorAll("button")) item.disabled = true;
      try { await fn(); await changed(); }
      finally { for (const item of controls.querySelectorAll("button")) item.disabled = false; }
    }, style);
    controls.append(control);
  }
  if (approval.state === "pending") guarded("Approve exact scope", () =>
    api("/approvals/" + approval.id + "/approve", "POST", {scope_digest: approval.scope_digest}), "primary");
  if (approval.state === "approved") guarded(approval.kind === "background" ? "Queue approved task" : "Run approved task", async () => {
    const payload = {approval_id: approval.id};
    if (approval.kind !== "background" && (scope.session_id || selected)) payload.session_id = scope.session_id || selected;
    const task = await api("/tasks", "POST", payload);
    notice("Task submitted · " + task.state);
  }, "primary");
  if (["pending", "approved"].includes(approval.state)) guarded("Deny", () =>
    api("/approvals/" + approval.id + "/deny", "POST", {}));
  card.append(controls);
  return card;
}
function renderSessionWork(transcript) {
  if (!currentWork || (!currentWork.approvals.length && !currentWork.tasks.length && !currentWork.tool_approvals.length && !currentWork.tool_runs.length)) return;
  const section = element("section", null, "conversation-work");
  if (currentWork.approvals.length) section.append(element("h2", "Execution requests"));
  for (const approval of currentWork.approvals) section.append(approvalCard(approval, refreshWork));
  if (currentWork.tasks.length) section.append(element("h2", "Task results"));
  if (currentWork.task_count > currentWork.tasks.length) section.append(element("small", "Showing recent linked tasks. Older tasks are in Tasks & workflows."));
  for (const task of currentWork.tasks) {
    const card = element("article", null, "card task-result");
    card.append(element("strong", (task.platform || "Task") + " · " + task.state),
      element("small", task.id));
    if (task.error) card.append(element("p", typeof task.error === "string" ? task.error : JSON.stringify(task.error), "error"));
    if (task.output) card.append(element("pre", task.output));
    if (task.output_truncated) card.append(element("small", "Output preview. Complete retained output is in Tasks & workflows."));
    if (!taskTerminal(task.state)) card.append(button("Cancel task", async () => {
      await api("/tasks/" + task.id + "/cancel", "POST", {});
      await refreshWork();
    }));
    section.append(card);
  }
  if (currentWork.tool_approvals.length) section.append(element("h2", "Computer requests"));
  for (const approval of currentWork.tool_approvals) section.append(toolApprovalCard(approval, refreshWork));
  if (currentWork.tool_runs.length) section.append(element("h2", "Computer results"));
  for (const run of currentWork.tool_runs) {
    const card = element("article", null, "card task-result");
    card.append(element("strong", run.tool + " · " + run.state));
    if (run.error) card.append(element("p", run.error.message || JSON.stringify(run.error), "error"));
    if (run.output) card.append(element("pre", run.output));
    if (!taskTerminal(run.state)) card.append(button("Cancel operation", async () => {
      await api("/tools/runs/" + run.id + "/cancel", "POST", {});
      await refreshWork();
    }));
    section.append(card);
  }
  transcript.append(section);
}
function renderTranscript() {
  const transcript = $("transcript");
  const nearBottom = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 100;
  transcript.replaceChildren();
  if (!current?.turns.length && !currentWork?.approvals.length && !currentWork?.tasks.length && !currentWork?.tool_approvals.length && !currentWork?.tool_runs.length) {
    const welcome = element("div", null, "welcome");
    welcome.append(element("div", "J", "orb"), element("h2", "What would you like to do?"),
      element("p", "Ask your local model a question, or create a review-only plan for an agent task."));
    transcript.append(welcome);
  }
  if (current?.temporary) {
    const banner = element("div", "Temporary conversation — no history, memory recall, automatic extraction, or persistent tasks. Cloud providers may still retain prompts under their own policy.", "notice temporary-notice");
    const discard = button("Discard temporary conversation", discardTemporary);
    discard.disabled = active(state(current)) || sending;
    banner.append(discard); transcript.append(banner);
  }
  for (const turn of current?.turns || []) {
    transcript.append(element("div", turn.input, "message user-message"));
    if (!current.temporary) {
      const save = button("Save as memory", async () => {
        if (!confirm("Save this message as a global memory?")) return;
        await api("/memory", "POST", {content: turn.input, category: "fact", scope: "global", project: null});
        notice("Saved to memory.");
      }, "quiet");
      const row = element("div", null, "message-actions"); row.append(save); transcript.append(row);
    }
    const reply = element("article", null, "message reply");
    reply.append(element("div", turn.mode === "plan" ? "Plan preview · not executed" :
      (["nebius","nebius_plan","nebius_stream"].includes(turn.mode) ? "Nebius · " : "Local model · ") + (turn.model || turn.state) + (turn.specialist ? " · " + turn.specialist : "") +
      (turn.memory_ids ? " · " + turn.memory_ids.length + (turn.memory_ids.length === 1 ? " memory recalled" : " memories recalled") : "") +
      (turn.memory_stored ? " · " + turn.memory_stored + (turn.memory_stored === 1 ? " memory saved" : " memories saved") : ""), "message-label"));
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
      if (turn.output && !active(turn)) reply.append(button("Copy response", () => navigator.clipboard.writeText(turn.output), "quiet"));
      if (active(turn)) reply.append(element("p", turn.state === "stopping" ?
        "Stopping response; waiting for the request to end…" : (turn.waiting || "Generating…"), "muted"));
      if (turn.error) reply.append(element("p", turn.error, "error"));
      else if (turn.state === "cancelled") reply.append(element("p", "Response stopped. Partial text may be incomplete.", "muted"));
    }
    if (turn.usage) reply.append(element("p", "Reported usage: " + turn.usage.prompt_tokens + " input · " +
      turn.usage.completion_tokens + " output tokens", "muted"));
    if (turn.truncated) reply.append(element("p", "Output reached the completion limit.", "muted"));
    if (turn.warning) reply.append(element("p", turn.warning, "muted"));
    if (turn.plan?.source === "nebius") reply.append(element("p", "Validated dependency graph · review only", "muted"));
    transcript.append(reply);
  }
  renderSessionWork(transcript);
  if (nearBottom || current?.turns.length === 1 && !polling) transcript.scrollTop = transcript.scrollHeight;
  const turn = state(current);
  $("stop").hidden = !active(turn); $("stop").disabled = turn?.state === "stopping";
  $("send").disabled = sending || active(turn) || !token || (selected !== null && current === null);
  speakProgress();
}
function setView(next) {
  view = next;
  $("view-title").textContent = {conversation:"Conversation",tasks:"Tasks & workflows",computer:"Computer controls",agents:"Agents",projects:"Projects",memory:"Memory",models:"Models",settings:"Settings"}[view];
  for (const nav of document.querySelectorAll("[data-view]")) {
    if (nav.dataset.view === view) nav.setAttribute("aria-current", "page"); else nav.removeAttribute("aria-current");
  }
  $("conversation").hidden = view !== "conversation";
  $("workspace").hidden = view === "conversation";
  if (view !== "conversation") action(renderView);
  else action(refreshWork);
}
function renderContext() {
  const project = snapshot?.projects?.find(row => row.current);
  $("project-name").textContent = project?.name || (snapshot ? "No active project" : "—");
  $("project-branch").textContent = project?.branch || "—";
  $("model-name").textContent = snapshot?.settings?.model || snapshot?.settings?.default_model || (snapshot ? "Config default" : "—");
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
// Generate controls only from the bundled tool registry schema. No model text
// can select or invoke a tool; all requests are explicit and approval-bound.
let toolRunSelected = null, computerRefreshing = false;
function toolFields(schema, area) {
  const fields = [];
  for (const [key, property] of Object.entries(schema.properties || {})) {
    const required = (schema.required || []).includes(key);
    const label = element("label", key.replaceAll("_", " ") + (required ? " (required)" : " (optional)"), "tool-field");
    let input;
    if (property.enum || property.type === "boolean") {
      input = element("select");
      const empty = element("option", "Choose"); empty.value = ""; input.append(empty);
      const values = property.enum || [true, false];
      for (const value of values) {
        const option = element("option", String(value)); option.value = JSON.stringify(value); input.append(option);
      }
    } else if (["array","object"].includes(property.type) || ["text","content","command"].includes(key)) {
      input = element("textarea"); input.rows = 2;
      if (["array","object"].includes(property.type)) input.placeholder = property.type === "array" ? 'JSON array, for example ["arg1"]' : "JSON object";
    } else {
      input = element("input"); input.type = ["integer","number"].includes(property.type) ? "number" : "text";
      if (property.minimum !== undefined) input.min = property.minimum;
      if (property.maximum !== undefined) input.max = property.maximum;
      if (property.type === "integer") input.step = "1";
    }
    if (property.maxLength !== undefined && (input.tagName === "TEXTAREA" || input.type === "text")) input.maxLength = property.maxLength;
    input.required = required && property.minLength !== 0 && key !== "content" && key !== "text";
    input.setAttribute("aria-label", "Tool argument " + key);
    label.append(input); area.append(label);
    fields.push({key, property, required, input});
  }
  return () => {
    const result = {};
    for (const {key,property,required,input} of fields) {
      const value = input.value;
      if (!value && !required) continue;
      if (property.enum || ["boolean","array","object"].includes(property.type)) {
        try { result[key] = JSON.parse(value); }
        catch { throw new Error("Enter a valid value for " + key + "."); }
      } else if (["integer","number"].includes(property.type)) {
        if (!value) throw new Error("Enter a number for " + key + ".");
        result[key] = Number(value);
      } else result[key] = value;
    }
    return result;
  };
}
function toolApprovalCard(approval, refresh) {
  const card = element("article", null, "card approval-card");
  card.append(element("strong", approval.tool + " · " + approval.state),
    element("p", approval.summary),
    element("small", "Risk: " + approval.risk + " · " + (approval.mutating ? "May change system state" : "Read-only operation")));
  const scope = element("details"); scope.open = true;
  scope.append(element("summary", "Exact operation scope"), element("pre", JSON.stringify(approval.scope, null, 2)),
    element("small", "Scope digest: " + approval.scope_digest), element("small", "Expires " + approval.expires_at));
  card.append(scope);
  const controls = element("div", null, "card-actions");
  function guarded(label, callback, style) {
    const control = button(label, async () => {
      for (const item of controls.querySelectorAll("button")) item.disabled = true;
      try { await callback(); await refresh(); }
      finally { for (const item of controls.querySelectorAll("button")) item.disabled = false; }
    }, style);
    controls.append(control);
  }
  if (approval.state === "pending") guarded("Approve operation", () =>
    api("/tools/approvals/" + approval.id + "/approve", "POST", {scope_digest:approval.scope_digest}), "primary");
  if (approval.state === "approved") guarded("Execute operation", async () => {
    const payload = {approval_id:approval.id};
    if (approval.scope.session_id) payload.session_id = approval.scope.session_id;
    const result = await api("/tools/execute", "POST", payload);
    toolRunSelected = result.run.id;
  }, "primary");
  if (["pending","approved"].includes(approval.state)) guarded("Deny operation", () => api("/tools/approvals/" + approval.id + "/deny", "POST", {}));
  card.append(controls);
  return card;
}
async function refreshComputerStatus() {
  if (!token || view !== "computer" || computerRefreshing || !$("computer-results")) return;
  computerRefreshing = true;
  const epoch = viewGeneration;
  const target = $("computer-results");
  try {
    const [approvals, runs] = await Promise.all([api("/tools/approvals"), api("/tools/runs")]);
    if (view !== "computer" || epoch !== viewGeneration || !token) return;
    const stopped = approvals.emergency_stop.active;
    $("computer-stop-state").textContent = stopped ? "Emergency stop is active. Operations blocked." : "Computer-use operations enabled";
    $("computer-stop").disabled = stopped;
    $("computer-reset").disabled = !stopped;
    $("tool-request").disabled = stopped;
    const key = JSON.stringify([approvals.approvals, runs.runs.map(({duration_ms,...row}) => row), toolRunSelected]);
    if (target.dataset.key === key) return;
    target.dataset.key = key;
    target.replaceChildren(element("h3", "Operation approvals"));
    if (!approvals.approvals.length) target.append(element("p", "No operations requested.", "muted"));
    for (const approval of approvals.approvals.slice(0,12)) target.append(toolApprovalCard(approval, refreshComputerStatus));
    target.append(element("h3", "Run history"));
    for (const run of runs.runs.slice(0,12)) {
      const card = element("article", null, "card task-result");
      card.append(element("strong", run.tool + " · " + run.state), element("small", run.id));
      if (run.error) card.append(element("p", run.error.message || JSON.stringify(run.error), "error"));
      card.append(button("View operation result", async () => {
        toolRunSelected = run.id; target.dataset.key = ""; await refreshComputerStatus();
      }));
      if (!taskTerminal(run.state) && run.state !== "denied") card.append(button("Cancel operation", async () => {
        await api("/tools/runs/" + run.id + "/cancel", "POST", {});
        target.dataset.key = ""; await refreshComputerStatus();
      }));
      target.append(card);
      if (toolRunSelected === run.id) {
        const detail = await api("/tools/runs/" + run.id);
        if (view !== "computer" || epoch !== viewGeneration || !token) return;
        card.append(element("pre", JSON.stringify(detail.result || detail.error || {state:detail.state}, null, 2)));
      }
    }
  } finally { computerRefreshing = false; }
}
async function renderComputer(area, epoch) {
  area.append(element("h2", "Computer controls"),
    element("p", "Choose a local operation, inspect its scope, then approve and execute. Terminal commands run as your user, not in an OS sandbox; managed Chrome never uses your personal browser profile.", "muted"));
  const capabilities = await api("/tools/capabilities");
  if (view !== "computer" || epoch !== viewGeneration || !token) return;
  const status = element("div", null, "card");
  const state = element("strong"); state.id = "computer-stop-state";
  const stop = button("Emergency stop", async () => {
    if (!confirm("Stop active computer-use operations, managed terminal processes and managed Chrome? Agent tasks are separate.")) return;
    await api("/tools/emergency-stop", "POST", {}); await refreshComputerStatus();
  }, "secondary"); stop.id = "computer-stop";
  const reset = button("Reset emergency stop", async () => {
    if (!confirm("Allow new computer-use operations? Expired approvals will not be restored.")) return;
    await api("/tools/emergency-stop/reset", "POST", {}); await refreshComputerStatus();
  }); reset.id = "computer-reset";
  state.textContent = capabilities.emergency_stop.active ? "Emergency stop is active. Operations blocked." : "Computer-use operations enabled";
  stop.disabled = capabilities.emergency_stop.active; reset.disabled = !capabilities.emergency_stop.active;
  status.append(state, element("p", "Chrome: " + (capabilities.browser.available ? "detected" : "not detected") +
    " · Desktop: " + (capabilities.desktop.display_available ? capabilities.desktop.session_type : "display not detected")),
    stop, reset);
  status.append(button("Verify audit trail", async () => {
    const audit = await api("/tools/audit");
    const result = audit.verification;
    notice(result.ok ? "Audit chain verified: " + result.events + " entries." : "Audit verification failed: " + result.error);
  }));
  area.append(status);
  const form = element("form", null, "card tool-form");
  const choose = element("select"); choose.setAttribute("aria-label", "Computer operation");
  for (const group of capabilities.groups) {
    const optgroup = element("optgroup"); optgroup.label = group;
    for (const tool of capabilities.tools.filter(tool => tool.group === group)) {
      const option = element("option", tool.name); option.value = tool.name; optgroup.append(option);
    }
    choose.append(optgroup);
  }
  if (capabilities.tools.some(tool => tool.name === "system.info")) choose.value = "system.info";
  const description = element("p", null, "muted"), fields = element("div", null, "tool-fields");
  const request = element("button", "Request operation approval", "primary"); request.type = "submit"; request.id = "tool-request";
  request.disabled = capabilities.emergency_stop.active;
  let readArguments;
  function selectTool() {
    const tool = capabilities.tools.find(tool => tool.name === choose.value);
    fields.replaceChildren(); description.textContent = tool.description;
    readArguments = toolFields(tool.input_schema, fields);
  }
  choose.addEventListener("change", selectTool);
  selectTool();
  form.append(choose, description, fields, request);
  form.addEventListener("submit", event => {
    event.preventDefault(); if (request.disabled) return;
    request.disabled = true;
    action(async () => {
      try {
        await api("/tools/approvals", "POST", {tool:choose.value, arguments:readArguments()});
        if (epoch === viewGeneration && view === "computer") await refreshComputerStatus();
      } finally { if (epoch === viewGeneration && view === "computer") {
        const cap = await api("/tools/capabilities"); request.disabled = cap.emergency_stop.active;
      } }
    });
  });
  const results = element("section"); results.id = "computer-results";
  area.append(form, results);
  await refreshComputerStatus();
}
async function renderView() {
  const name = view, area = $("workspace"), epoch = ++viewGeneration;
  if (name === "conversation") return;
  area.replaceChildren();
  if (!snapshot) { area.append(element("p", "Loading local metadata…")); return; }
  if (name === "tasks") {
    area.append(element("h2", "Execution history"), element("p", "Tasks, approvals and progress are shared through the authenticated local API with connected clients.", "muted"));
    const approvalForm = element("form", null, "card");
    const platformLabel = element("label", "Platform ");
    const platformSelect = element("select");
    for (const [value, label] of [["openjarvis", "OpenJarvis"], ["claude_code_fcc", "Claude Code (FCC)"], ["freebuff", "Freebuff"], ["codex", "Codex"]]) {
      const option = element("option", label); option.value = value; platformSelect.append(option);
    }
    platformLabel.append(platformSelect);
    const roleLabel = element("label", "Specialist ");
    const roleSelect = element("select");
    roleSelect.setAttribute("aria-label", "Execution specialist");
    roleSelect.style.maxWidth = "220px";
    for (const option of $("specialist").options) {
      const copy = element("option", option.textContent); copy.value = option.value; roleSelect.append(copy);
    }
    roleLabel.append(roleSelect);
    const taskInput = element("input"); taskInput.placeholder = "Task to approve"; taskInput.maxLength = 4096; taskInput.required = true;
    taskInput.setAttribute("aria-label", "Task to approve");
    roleSelect.addEventListener("change", () => { taskInput.maxLength = roleSelect.value ? 3000 : 4096; });
    const requestButton = element("button", "Request approval", "primary"); requestButton.type = "submit";
    const approvalRow = element("div", null, "card-actions");
    approvalRow.append(platformLabel, roleLabel, taskInput, requestButton);
    approvalForm.append(element("h3", "Structured task approval"), approvalRow);
    approvalForm.addEventListener("submit", event => {
      event.preventDefault();
      const task = taskInput.value.trim(); if (!task) return;
      action(async () => {
        const payload = {platform: platformSelect.value, task};
        if (roleSelect.value) payload.specialist = roleSelect.value;
        const created = await api("/approvals", "POST", payload);
        taskInput.value = "";
        notice("Approval requested. Review the exact scope before approving; scope " + created.scope_digest.slice(0, 12) + "…");
        await renderView();
      });
    });
    area.append(approvalForm);
    const bgForm = element("form", null, "card");
    const bgStatus = element("p", "Checking supervisor status…");
    const bgInput = element("input"); bgInput.placeholder = "Background task"; bgInput.required = true; bgInput.maxLength = 4096;
    bgInput.setAttribute("aria-label", "Background task");
    const priority = element("input"); priority.type = "number"; priority.min = 0; priority.max = 9; priority.value = 0;
    priority.setAttribute("aria-label", "Queue priority");
    const priorityLabel = element("label", "Queue priority (0–9) "); priorityLabel.append(priority);
    const persist = element("input"); persist.type = "checkbox";
    const persistLabel = element("label", " "); persistLabel.append(persist, document.createTextNode(" Persist approved task for queue recovery"));
    const bgButton = element("button", "Request background approval", "primary"); bgButton.type = "submit"; bgButton.disabled = true;
    bgForm.append(element("h3", "Background queue · OpenJarvis"), bgStatus,
      element("p", "Supervisor tasks keep running if the dashboard closes. State and events are retained, not output.", "hint"),
      bgInput, priorityLabel, persistLabel, bgButton);
    area.append(bgForm, element("h3", "Approval requests"));
    try {
      const info = await api("/background/status");
      if (view !== name || epoch !== viewGeneration) return;
      const ready = info.supported && info.run_enabled && info.running && info.accepting;
      bgStatus.textContent = ready ? "Supervisor accepting work" : !info.supported ? "Background supervision requires POSIX." :
        "Start with JARVIS_HUB_ALLOW_RUN=1 jarvis-hub supervisor start and launch the dashboard with the same run flag.";
      bgButton.disabled = !ready;
    } catch (error) { bgStatus.textContent = error.message; }
    bgForm.addEventListener("submit", event => {
      event.preventDefault();
      action(async () => {
        bgButton.disabled = true;
        try {
          await api("/approvals", "POST", {kind:"background", platform:"openjarvis", task:bgInput.value.trim(),
            priority:Number(priority.value), durable:persist.checked});
          notice("Background approval requested. Review the scope and persistence choice.");
          await renderView();
        } finally { bgButton.disabled = false; }
      });
    });
    try {
      const approvals = await api("/approvals");
      if (view !== name || epoch !== viewGeneration) return;
      if (!approvals.approvals.length) area.append(element("p", "No approval requests."));
      for (const approval of approvals.approvals) area.append(approvalCard(approval, async () => {
        await refreshOverview(); await renderView();
      }));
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
        if (["running", "awaiting_approval", "approved", "queued", "claimed", "cancellation_requested"].includes(result.state)) {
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
  } else if (name === "computer") {
    await renderComputer(area, epoch);
  } else if (name === "memory") {
    area.append(element("h2", "Saved memory"),
      element("p", "Save important facts, preferences and project decisions. Automatic extraction is off by default and only reads your own successful chat messages. Temporary conversations are never extracted. Recall is opt-in for each local reply.", "muted"));
    try {
      const setting = await api("/memory/extraction");
      if (view === name && epoch === viewGeneration && token) {
        const card = element("article", null, "card");
        const label = element("label", null, "memory-opt");
        const toggle = element("input"); toggle.type = "checkbox"; toggle.id = "memory-extraction";
        toggle.checked = Boolean(setting.enabled);
        label.append(toggle, document.createTextNode(" Extract useful facts automatically after a successful chat reply (local regex, opt-in)"));
        const status = element("small", setting.enabled ? "Automatic extraction is on." : "Automatic extraction is off.");
        toggle.addEventListener("change", () => action(async () => {
          const out = await api("/memory/extraction", "POST", {enabled: toggle.checked});
          toggle.checked = Boolean(out.enabled);
          status.textContent = out.enabled ? "Automatic extraction is on." : "Automatic extraction is off.";
        }));
        card.append(label, status);
        area.append(card);
      }
    } catch (error) {
      if (view === name && epoch === viewGeneration && token) area.append(element("p", error.message, "error"));
    }
    const form = element("form", null, "card memory-form");
    const input = element("textarea");
    input.rows = 4; input.maxLength = 4096; input.required = true;
    input.placeholder = "What should Jarvis remember?";
    input.setAttribute("aria-label", "Memory content");
    const category = element("select");
    category.setAttribute("aria-label", "Memory category");
    for (const value of ["fact", "preference", "decision", "knowledge", "outcome", "conversation"]) {
      const option = element("option", value[0].toUpperCase()+value.slice(1));
      option.value = value; category.append(option);
    }
    const scope = element("select");
    scope.setAttribute("aria-label", "Memory scope");
    const global = element("option", "Global"); global.value = ""; scope.append(global);
    for (const project of snapshot.projects || []) {
      const option = element("option", "Project: " + project.name);
      option.value = project.name; scope.append(option);
    }
    const save = element("button", "Save memory", "primary"); save.type = "submit";
    const controls = element("div", null, "card-actions");
    controls.append(category, scope, save);
    form.append(input, controls, element("small", "Do not save passwords, API keys or other secrets."));
    form.addEventListener("submit", event => {
      event.preventDefault();
      if (save.disabled) return;
      save.disabled = true;
      action(async () => {
        try {
          await api("/memory", "POST", {content: input.value, category: category.value,
            scope: scope.value ? "project" : "global", project: scope.value || null});
          memoryPage = 0;
          if (view === name && epoch === viewGeneration) await renderView();
        } finally { save.disabled = false; }
      });
    });
    area.append(form);
    const search = element("form", null, "card-actions memory-search");
    const query = element("input"); query.type = "search"; query.maxLength = 256; query.value = memoryQuery;
    query.placeholder = "Search saved memory"; query.setAttribute("aria-label", "Search saved memory");
    const go = element("button", "Search", "secondary"); go.type = "submit";
    search.append(query, go);
    search.addEventListener("submit", event => {
      event.preventDefault(); memoryQuery = query.value.trim(); memoryPage = 0; action(renderView);
    });
    area.append(search);
    const result = memoryQuery ? await api("/memory/search?mode=hybrid&limit=30&q=" + encodeURIComponent(memoryQuery))
      : await api("/memory/page/" + memoryPage);
    if (view !== name || epoch !== viewGeneration || !token) return;
    if (!result.entries.length) area.append(element("p", memoryQuery ? "No saved memory matches this search." : "No memories on this page.", "muted"));
    for (const entry of result.entries) {
      const card = element("article", null, "card memory-card");
      const scopeName = entry.project ? "Project: " + entry.project : "Global";
      const expired = entry.expires_at !== null && entry.expires_at <= Date.now()/1000;
      card.append(element("small", scopeName + " · " + entry.category + " · " + entry.source +
        (entry.is_inference ? " (inference)" : "") + (expired ? " · expired" : "")),
        element("p", entry.content, "memory-content"));
      const actions = element("div", null, "card-actions");
      actions.append(button("Edit memory", async () => {
        const edit = element("textarea"); edit.value = entry.content; edit.rows = 4;
        edit.maxLength = 4096; edit.setAttribute("aria-label", "Correct memory");
        const saveEdit = button("Save correction", async () => {
          if (saveEdit.disabled) return;
          saveEdit.disabled = true;
          try {
            await api("/memory/" + entry.memory_id + "/correct", "POST", {content: edit.value});
            if (view === name && epoch === viewGeneration) await renderView();
          } finally { saveEdit.disabled = false; }
        }, "primary");
        actions.replaceChildren(edit, saveEdit, button("Cancel", async () => {
          if (view === name && epoch === viewGeneration) await renderView();
        }));
        edit.focus();
      }), button("Delete memory", async () => {
        if (!confirm("Delete this saved memory? Existing conversation replies are not erased.")) return;
        await api("/memory/" + entry.memory_id, "DELETE");
        if (result.entries.length === 1 && memoryPage > 0) memoryPage--;
        if (view === name && epoch === viewGeneration) await renderView();
      }));
      card.append(actions); area.append(card);
    }
    const pager = element("div", null, "card-actions");
    const prev = button("Previous page", async () => { memoryPage--; await renderView(); });
    prev.disabled = memoryPage === 0;
    const next = button("Next page", async () => { memoryPage++; await renderView(); });
    next.disabled = !result.has_more;
    pager.append(prev, element("span", "Page " + (memoryPage+1)), next);
    area.append(pager);
  } else if (name === "settings") {
    area.append(element("h2", "Settings"), element("p", "Live values from this local JARVIS instance. Only controls backed by a real local API are shown.", "muted"));
    let status, router, vs, scr, ext, weekly;
    try {
      [status, router, vs, scr, ext, weekly] = await Promise.all([
        api("/hq/status"), api("/router"), api("/voice/status"), api("/screen"),
        api("/memory/extraction"), api("/hq/weekly")]);
    } catch (error) {
      if (view === name && epoch === viewGeneration && token) area.append(element("p", error.message, "error"));
      return;
    }
    if (view !== name || epoch !== viewGeneration || !token) return;
    const card = (title, rows) => {
      const node = element("article", null, "card settings-card");
      node.append(element("h3", title));
      for (const row of rows) node.append(row instanceof Node ? row : element("p", row));
      return node;
    };
    const line = (label, value) => element("p", label + ": " + (value ?? "unknown"), "settings-line");
    // General: local project, briefing and opt-in reminders/proactive assistance.
    const project = snapshot.projects?.find(row => row.current);
    const remForm = element("form", null, "settings-form");
    const checks = [["enabled", "Reminders enabled"], ["proactive", "Proactive suggestions enabled"], ["health", "System health alerts"]];
    const boxes = {};
    for (const [key, label] of checks) {
      const wrap = element("label", null, "memory-opt");
      const input = element("input"); input.type = "checkbox";
      input.addEventListener("change", async () => {
        try { await api("/hq/proactive", "POST", {[key]: input.checked}); notice(); }
        catch (error) { input.checked = !input.checked; notice(error.message); }
      });
      boxes[key] = input; wrap.append(input, document.createTextNode(label)); remForm.append(wrap);
    }
    const nums = element("div", null, "card-actions");
    const qs = element("input"); qs.type = "number"; qs.min = 0; qs.max = 23; qs.value = 22;
    const qe = element("input"); qe.type = "number"; qe.min = 0; qe.max = 23; qe.value = 7;
    const lead = element("input"); lead.type = "number"; lead.min = 0; lead.max = 14; lead.value = 1;
    const saveRem = element("button", "Save quiet hours", "secondary"); saveRem.type = "submit";
    nums.append(element("label", "Quiet start "), qs, element("label", "Quiet end "), qe, element("label", "Lead days "), lead, saveRem);
    remForm.append(nums);
    remForm.addEventListener("submit", event => {
      event.preventDefault();
      action(async () => {
        await api("/hq/proactive", "POST", {quiet_start: Number(qs.value), quiet_end: Number(qe.value), lead_days: Number(lead.value)});
        notice();
      });
    });
    api("/hq/proactive").then(async data => {
      if (view !== name || epoch !== viewGeneration || !token) return;
      for (const [key] of checks) boxes[key].checked = Boolean(data.settings[key]);
      qs.value = data.settings.quiet_start; qe.value = data.settings.quiet_end; lead.value = data.settings.lead_days;
    }).catch(() => {});
    const cards = {};
    cards.General = card("General", [
      line("Active project", project ? project.name : "none"),
      line("Today", weekly.text),
      remForm,
    ]);
    // AI Models: observed local runtime and fail-closed cloud policy.
    const local = router.runtime?.local || {};
    const modelRow = element("div", null, "card-actions");
    for (const model of local.models || []) {
      modelRow.append(button((model === local.selected ? "✓ " : "") + model, async () => {
        await api("/models/select", "POST", {model}); await refreshOverview(); await renderView();
      }, "secondary"));
    }
    const cloudRows = (router.runtime?.cloud || []).map(m =>
      `${m.provider_name} · ${m.id}: key ${m.key_present ? "present" : "absent"}, provider switched ${m.provider_switched_on ? "on" : "off"}, usable ${m.usable_by_router ? "yes" : "no"}, inference verified ${m.inference_verified ? "yes" : "no"}`);
    cards["AI Models"] = card("AI Models", [
      line("Local service", local.reachable ? "reachable" : "not reachable"),
      line("Selected model", local.selected || "none"),
      line("Selected model installed", local.selected_installed === null || local.selected_installed === undefined ? "unknown" : (local.selected_installed ? "yes" : "no")),
      line("Local inference verified", local.inference_verified ? "yes" : "no (status is observation only)"),
      modelRow,
      line("Cloud policy", router.settings?.cloud ? "enabled by configuration" : "off"),
      line("Cloud mode", router.runtime?.cloud_policy?.mode || router.settings?.mode || "balanced"),
      ...cloudRows.map(row => element("p", row, "settings-line")),
    ]);
    // Voice
    const speech = vs.speech || {};
    const voiceToggle = element("input"); voiceToggle.type = "checkbox"; voiceToggle.checked = Boolean(speech.settings?.enabled);
    voiceToggle.addEventListener("change", () => action(async () => {
      await api("/voice/settings", "POST", {enabled: voiceToggle.checked});
      await renderView();
    }));
    const voiceLabel = element("label", null, "memory-opt");
    voiceLabel.append(voiceToggle, document.createTextNode(" Voice replies enabled"));
    cards.Voice = card("Voice", [
      line("Server voice", speech.active ? "active (" + (speech.label || "ready") + ")" : "unavailable"),
      line("Kokoro voice", (speech.settings?.kokoro_voice || "unknown") + (speech.kokoro?.available ? (speech.kokoro.loaded ? " · worker loaded" : " · available") : " · not installed")),
      line("Voice fallback", speech.settings?.fallback || "unknown"),
      line("Local ASR", vs.available ? (vs.engine + (vs.model ? " · " + vs.model : "")) : "not available"),
      line("ASR network", vs.network ? "enabled" : "disabled (local only)"),
      voiceLabel,
    ]);
    // Screen
    const screenToggle = element("input"); screenToggle.type = "checkbox"; screenToggle.checked = Boolean(scr.enabled);
    screenToggle.addEventListener("change", () => action(async () => {
      await api("/screen/settings", "POST", {enabled: screenToggle.checked});
      await renderView();
    }));
    const screenLabel = element("label", null, "memory-opt");
    screenLabel.append(screenToggle, document.createTextNode(" Screen awareness enabled"));
    const engines = status.screen?.ocr_engines || {};
    cards.Screen = card("Screen", [
      line("Screen awareness", scr.enabled ? "enabled" : "disabled"),
      line("Live capture", scr.live ? "active" : "inactive"),
      line("Local OCR", "tesseract " + (engines.tesseract ? "installed" : "missing") + " · PaddleOCR " + (engines.paddleocr ? "installed" : "not installed") + " · configured: " + (engines.configured || "auto")),
      line("OCR cache entries (RAM)", status.screen?.ocr_cache ?? "unknown"),
      line("Stored screenshots", scr.stored ? "yes" : "no (transient RAM only)"),
      screenLabel,
    ]);
    // Memory
    const layers = status.memory?.layers || {};
    const memToggle = element("input"); memToggle.type = "checkbox"; memToggle.checked = Boolean(ext.enabled);
    memToggle.addEventListener("change", () => action(async () => {
      await api("/memory/extraction", "POST", {enabled: memToggle.checked});
      await renderView();
    }));
    const memLabel = element("label", null, "memory-opt");
    memLabel.append(memToggle, document.createTextNode(" Automatic local fact extraction after successful chat"));
    cards.Memory = card("Memory", [
      ...["working", "episodic", "semantic", "project", "procedural"].map(name => line(name[0].toUpperCase() + name.slice(1) + " layer", layers[name] ?? 0)),
      line("Store", status.memory?.semantic_db ? "single local memory.db" : "unavailable"),
      memLabel,
    ]);
    // Privacy
    cards.Privacy = card("Privacy", [
      line("Cloud usage", router.settings?.cloud ? "configuration enabled (only explicit cloud modes send prompts)" : "disabled"),
      line("Sensitive text classification", "deterministic local rules (PRIVATE / MIXED / UNKNOWN stay local)"),
      line("Local chat transport", "local Ollama only; remote model ids and endpoints rejected"),
      line("Saved memory", "recall is opt-in per reply; automatic extraction is " + (ext.enabled ? "on" : "off")),
      line("Temporary conversations", "not listed and not extracted"),
    ]);
    // System
    cards.System = card("System", [
      line("Dashboard", status.dashboard?.state + " · database " + status.dashboard?.database),
      line("Desktop EMO", status.desktop?.connected ? "connected" : "not connected"),
      line("Health", status.health?.state + (status.health?.alerts?.length ? " · alerts: " + status.health.alerts.length : "")),
      line("Latency", status.latency?.dashboard_ms !== null && status.latency?.dashboard_ms !== undefined ? status.latency.dashboard_ms + " ms" : "unmeasured"),
      line("AI", status.ai?.state + (status.ai?.model ? " · " + status.ai.model : "")),
      line("Microphone", "EMO desktop owns it (live state shown in EMO); local ASR " + (status.microphone?.local_asr ? (status.microphone.asr_engine || "available") : "unavailable")),
      line("Screen capture", status.screen?.capturing ? "capturing" : "idle"),
      line("Local runtime", "JARVIS " + (status.runtime_version || "unknown") + " · Python local API " + (status.version ?? "")),
    ]);
    const tablist = element("div", null, "settings-tabs");
    tablist.setAttribute("role", "tablist"); tablist.setAttribute("aria-label", "Settings categories");
    const panel = element("div", null, "settings-panel");
    const categories = ["General", "AI Models", "Voice", "Screen", "Memory", "Privacy", "System"];
    const showTab = (selected) => {
      settingsTab = selected;
      for (const tab of tablist.querySelectorAll("button")) {
        const on = tab.dataset.settingsTab === selected;
        tab.setAttribute("aria-selected", on ? "true" : "false");
        tab.className = on ? "secondary" : "quiet";
      }
      panel.replaceChildren(cards[selected]);
    };
    for (const category of categories) {
      const tab = element("button", category, "quiet");
      tab.type = "button"; tab.dataset.settingsTab = category;
      tab.setAttribute("role", "tab"); tab.setAttribute("aria-controls", "settings-panel");
      tab.addEventListener("click", () => showTab(category));
      tablist.append(tab);
    }
    panel.id = "settings-panel"; panel.setAttribute("role", "tabpanel");
    area.append(tablist, panel);
    showTab(cards[settingsTab] ? settingsTab : "General");
  } else if (name === "models") {
    area.append(element("h2", "Nebius Token Factory"));
    try {
      const result = await api("/nebius/status");
      if (view !== name || epoch !== viewGeneration) return;
      const card = element("article", null, "card");
      card.append(element("strong", result.configured ? "Optional cloud reasoning · " + result.model :
        (result.enabled ? "Configuration required" : "Disabled · local chat remains available")),
        element("p", result.message));
      if (result.configured) {
        card.append(element("p", "UTC daily attempts: " + result.daily_attempts + "/" + result.daily_limit +
          " · monthly: " + result.monthly_attempts + "/" + result.monthly_limit),
          element("p", result.remaining + " remaining attempts · " + result.max_tokens + " maximum output tokens per request"));
      }
      card.append(element("p", "Local limits count attempts, not dollars. Failed or cancelled requests may still cost money. No automatic cloud fallback."));
      area.append(card);
    } catch (error) {
      if (view === name && epoch === viewGeneration && token) area.append(element("p", error.message, "error"));
    }
    if (view !== name || epoch !== viewGeneration) return;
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
    if (force || (changed && view !== "models" && view !== "memory" && view !== "computer")) await renderView();
  }
  finally { refreshing = false; }
}
$("composer").addEventListener("submit", event => {
  event.preventDefault();
  if (sending || active(state(current))) return;
  const text = $("prompt").value.trim(), mode = $("mode").value;
  const specialist = ["chat","task","nebius"].includes(mode) ? $("specialist").value : "";
  const platform = $("task-provider").value;
  const project = snapshot?.projects?.find(row => row.current)?.name;
  const temporary = $("temporary-conversation").checked || current?.temporary;
  const useMemory = !temporary && mode === "chat" && $("use-memory").checked;
  if (temporary && ["task", "computer"].includes(mode)) { notice("Temporary conversations cannot create persistent tasks. Discard this conversation or select chat."); return; }
  if (!text) return;
  const cloudMode = ["nebius","nebius_plan","nebius_stream"].includes(mode);
  const allowCloud = cloudMode && $("allow-cloud").checked;
  if (cloudMode && !allowCloud) return;
  if (allowCloud) {
    // Paid mode is a one-turn selection. Never leave it armed after submitting.
    $("allow-cloud").checked = false;
    $("mode").value = "chat";
    updateComposerMode();
  }
  sending = true; renderTranscript();
  action(async () => {
    try {
      const tempRequested = $("temporary-conversation").checked;
      if (!selected) await create(tempRequested);
      else if (tempRequested && current && !current.temporary) {
        current = await api("/sessions", "POST", {temporary: true});
        selected = current.id; await refreshSessions(); renderTranscript();
      }
      const id = selected, epoch = ++generation;
      if (mode === "computer") {
        await api("/sessions/" + id + "/computer-request", "POST", {text});
        if (id === selected && epoch === generation) {
          $("prompt").value = ""; await refreshWork();
          $("transcript").scrollTop = $("transcript").scrollHeight;
        }
      } else if (mode === "task") {
        const payload = {task:text, platform, session_id:id};
        if (project) payload.project = project;
        if (specialist) payload.specialist = specialist;
        await api("/approvals", "POST", payload);
        if (id === selected && epoch === generation) {
          $("prompt").value = ""; await refreshWork();
          $("transcript").scrollTop = $("transcript").scrollHeight;
        }
      } else {
        const payload = specialist ? {text,mode,specialist} : {text,mode};
        if (useMemory) payload.use_memory = true;
        if (allowCloud) payload.allow_cloud = true;
        const response = await api("/sessions/" + id + "/turns","POST",payload);
        if (id === selected && epoch === generation) { current = response; spoken = {id, turn: state(response)?.id, feed: speech.stream()}; $("prompt").value = ""; $("use-memory").checked = false; $("temporary-conversation").checked = Boolean(response.temporary); }
      }
      await refreshSessions();
    } finally { sending = false; renderTranscript(); }
  });
});
function updateComposerMode() {
  const mode = $("mode").value;
  const cloudMode = ["nebius","nebius_plan","nebius_stream"].includes(mode);
  $("specialist").disabled = !["chat","task","nebius","nebius_stream"].includes(mode);
  $("task-provider-label").hidden = mode !== "task";
  $("send").textContent = ["task","computer"].includes(mode) ? "Request approval" :
    cloudMode ? "Send to Nebius" : "Send";
  $("cloud-consent-label").hidden = !cloudMode;
  $("allow-cloud").disabled = !cloudMode;
  $("allow-cloud").required = cloudMode;
  if (!cloudMode) $("allow-cloud").checked = false;
  $("use-memory").disabled = mode !== "chat" || $("temporary-conversation").checked || Boolean(current?.temporary);
  if ($("use-memory").disabled) $("use-memory").checked = false;
  $("prompt").maxLength = !$("specialist").disabled && $("specialist").value ? 3000 : 4096;
  $("mode-note").textContent = mode === "computer" ?
    "Try: show system info · open https://example.com · read /path · list files in /path · run command: pwd. Exact operation approval is required." :
    mode === "task" ?
    "Request a scoped execution plan. Nothing runs until you review, approve and run it. Memory is never included." :
    mode === "plan" ?
    "Offline structured planning. No agent is launched and no files are changed." :
    mode === "nebius_plan" ?
    "Sends this goal to Nebius for a validated, review-only dependency plan. No memory, history or execution. Invalid suggestions use the offline template." :
    mode === "nebius_stream" ?
    "Streamed Nebius answer (paid). Only this prompt leaves your device. No saved memory, prior conversation, tools or automatic retries. Do not include private data." :
    mode === "nebius" ?
    "Only this prompt and optional specialist guidance leave your device. No saved memory, prior conversation, tools or automatic retries. Do not include private data." :
    "Local Ollama only. Recall includes relevant global and active-project memories; recalled replies are excluded from later model context.";
}
$("mode").addEventListener("change", () => { $("allow-cloud").checked = false; updateComposerMode(); });
$("temporary-conversation").addEventListener("change", () => { if (current?.temporary) $("temporary-conversation").checked = true; updateComposerMode(); });
$("specialist").addEventListener("change", updateComposerMode);
$("voice").addEventListener("click", () => action(() => speech.set({enabled: !speech.on})));
addEventListener("keydown", event => { if (event.key === "Escape" && speech.speaking) { spoken = null; speech.stop(); } });
$("stop").addEventListener("click", () => action(async () => {
  spoken = null; speech.halt();
  const id = selected, epoch = ++generation, turn = state(current);
  const response = await api("/sessions/" + id + "/stop","POST",{turn_id:turn.id});
  if (id === selected && epoch === generation) { current = response; renderTranscript(); }
}));
$("new-session").addEventListener("click", () => action(create));
$("search").addEventListener("input", renderSessions);
$("refresh").addEventListener("click", () => action(async () => { await refreshSessions(); await refreshOverview(); await refreshWork(); }));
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
  // Not action(): that clears the notice, and a background sync must not erase a message the person has not read.
  (async () => {
    await refreshSessions();
    if (selected && !sending && !polling && !active(state(current))) {
      const id = selected, epoch = generation;
      if (!sessionRows.some(row => row.id === id)) { current = selected = currentWork = null; renderTranscript(); return; }
      const response = await api("/sessions/" + id);
      if (id === selected && epoch === generation && !sending && JSON.stringify(current) !== JSON.stringify(response)) { current = response; renderTranscript(); }
      await refreshWork();
    }
  })().catch(error => notice(error.message));
}, 3500);
setInterval(() => { if (token && view === "computer") refreshComputerStatus().catch(error => notice(error.message)); }, 2000);
setInterval(() => { if (token) refreshOverview(false).catch(error => notice(error.message)); }, 10000);
if (token) connect().catch(error => { if (!token) $("auth-error").textContent = error.message; else notice(error.message); });
else $("auth").showModal();
