// Main-process-only Electron bridge for the Ecosystem dashboard.
// Do not expose the bearer token or arbitrary HTTP methods to a renderer.
import http from "node:http";

const LIMIT = 2 * 1024 * 1024;
const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
function id(value) {
  if (typeof value !== "string" || !UUID.test(value)) throw new Error("Invalid session or turn ID.");
  return value;
}

function memoryId(value) {
  if (typeof value !== "string" || !/^[0-9a-f]{16}$/.test(value)) throw new Error("Invalid memory ID.");
  return value;
}

export function createCompanion({ port, token }) {
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error("Invalid local port.");
  if (typeof token !== "string" || !/^[A-Za-z0-9_-]{43}$/.test(token)) throw new Error("Invalid local token.");
  const origin = `http://127.0.0.1:${port}`;

  function call(path, method = "GET", payload) {
    const body = payload === undefined ? null : Buffer.from(JSON.stringify(payload));
    if (body && body.length > 32 * 1024) return Promise.reject(new Error("Request exceeds limit."));
    return new Promise((resolve, reject) => {
      const headers = {Authorization: "Bearer " + token, Accept: "application/json"};
      if (body) Object.assign(headers, {"Content-Type":"application/json", "Content-Length": body.length});
      const req = http.request({hostname:"127.0.0.1", port, path:"/v1" + path, method, headers,
        agent:false}, res => {
        if (res.statusCode < 200 || res.statusCode >= 300) {
          res.destroy(); reject(new Error(`Dashboard rejected request (HTTP ${res.statusCode}).`)); return;
        }
        let length = 0;
        const chunks = [];
        res.on("data", chunk => {
          length += chunk.length;
          if (length > LIMIT) { res.destroy(); reject(new Error("Response exceeds limit.")); }
          else chunks.push(chunk);
        });
        res.on("end", () => {
          try {
            const result = JSON.parse(Buffer.concat(chunks).toString("utf8"));
            if (!result || typeof result !== "object" || Array.isArray(result)) throw new Error();
            resolve(result);
          } catch { reject(new Error("Invalid dashboard response.")); }
        });
        res.on("error", () => reject(new Error("Dashboard response failed.")));
      });
      const timer = setTimeout(() => req.destroy(new Error("Dashboard request timeout.")), 10000);
      req.on("error", () => reject(new Error("Dashboard connection failed.")));
      req.on("close", () => clearTimeout(timer));
      req.end(body || undefined);
    });
  }

  function streamTask(task, options = {}) {
    const path = "/v1/tasks/" + id(task) + "/events";
    const headers = {Authorization: "Bearer " + token, Accept: "text/event-stream"};
    if (options.lastEventId !== undefined) headers["Last-Event-ID"] = String(options.lastEventId);
    const timeout = options.timeout === undefined ? 30000 : options.timeout;
    return {
      async *[Symbol.asyncIterator]() {
        const response = await new Promise((resolve, reject) => {
          const request = http.request({hostname:"127.0.0.1", port, path, method:"GET", headers,
            agent:false}, res => {
            if (res.statusCode !== 200) { res.destroy(); reject(new Error(`Dashboard rejected request (HTTP ${res.statusCode}).`)); return; }
            resolve(res);
          });
          const timer = setTimeout(() => request.destroy(new Error("Task stream timeout.")), timeout);
          request.on("error", err => { clearTimeout(timer); reject(new Error("Dashboard stream failed.")); });
          request.on("close", () => clearTimeout(timer));
          request.end();
        });
        let buffer = "", total = 0, event = null, eventId = null, data = [];
        const emit = function* (block) {
          for (const line of block.split("\n")) {
            if (!line || line.startsWith(":")) continue;
            const colon = line.indexOf(":");
            const field = colon === -1 ? line : line.slice(0, colon);
            let value = colon === -1 ? "" : line.slice(colon + 1);
            if (value.startsWith(" ")) value = value.slice(1);
            if (field === "event") event = value;
            else if (field === "id") eventId = value;
            else if (field === "data") data.push(value);
          }
          if (!data.length) return;
          let parsed;
          try { parsed = JSON.parse(data.join("\n")); } catch { throw new Error("Invalid task event."); }
          const result = {event: event || "message", id: eventId, data: parsed};
          event = eventId = null; data = [];
          yield result;
        };
        try {
          for await (const chunk of response) {
            total += chunk.length;
            if (total > LIMIT) throw new Error("Task stream exceeds limit.");
            buffer += chunk.toString("utf8");
            let index;
            while ((index = buffer.indexOf("\n\n")) !== -1) {
              const block = buffer.slice(0, index).replace(/\r/g, "");
              buffer = buffer.slice(index + 2);
              const item = emit(block);
              for (const value of item) {
                yield value;
                if (value.event === "task_complete") return;
              }
            }
          }
        } finally { response.destroy(); }
      },
    };
  }

  function streamToolRun(run, options = {}) {
    const path = "/v1/tools/runs/" + id(run) + "/events";
    const headers = {Authorization: "Bearer " + token, Accept: "text/event-stream"};
    if (options.lastEventId !== undefined) headers["Last-Event-ID"] = String(options.lastEventId);
    const timeout = options.timeout === undefined ? 30000 : options.timeout;
    return {
      async *[Symbol.asyncIterator]() {
        const response = await new Promise((resolve, reject) => {
          const request = http.request({hostname:"127.0.0.1", port, path, method:"GET", headers,
            agent:false}, res => {
            if (res.statusCode !== 200) { res.destroy(); reject(new Error(`Dashboard rejected request (HTTP ${res.statusCode}).`)); return; }
            resolve(res);
          });
          const timer = setTimeout(() => request.destroy(new Error("Tool run stream timeout.")), timeout);
          request.on("error", err => { clearTimeout(timer); reject(new Error("Dashboard stream failed.")); });
          request.on("close", () => clearTimeout(timer));
          request.end();
        });
        let buffer = "", total = 0, event = null, eventId = null, data = [];
        const emit = function* (block) {
          for (const line of block.split("\n")) {
            if (!line || line.startsWith(":")) continue;
            const colon = line.indexOf(":");
            const field = colon === -1 ? line : line.slice(0, colon);
            let value = colon === -1 ? "" : line.slice(colon + 1);
            if (value.startsWith(" ")) value = value.slice(1);
            if (field === "event") event = value;
            else if (field === "id") eventId = value;
            else if (field === "data") data.push(value);
          }
          if (!data.length) return;
          let parsed;
          try { parsed = JSON.parse(data.join("\n")); } catch { throw new Error("Invalid tool run event."); }
          const result = {event: event || "message", id: eventId, data: parsed};
          event = eventId = null; data = [];
          yield result;
        };
        try {
          for await (const chunk of response) {
            total += chunk.length;
            if (total > LIMIT) throw new Error("Tool run stream exceeds limit.");
            buffer += chunk.toString("utf8");
            let index;
            while ((index = buffer.indexOf("\n\n")) !== -1) {
              const block = buffer.slice(0, index).replace(/\r/g, "");
              buffer = buffer.slice(index + 2);
              const item = emit(block);
              for (const value of item) {
                yield value;
                if (value.event === "tool_complete") return;
              }
            }
          }
        } finally { response.destroy(); }
      },
    };
  }

  return Object.freeze({
    createSession: () => call("/sessions", "POST", {}),
    listSessions: () => call("/sessions"),
    getSession: session => call("/sessions/" + id(session)),
    submit: (session, text, mode = "plan", useMemory = false, allowCloud = false) => {
      if (typeof useMemory !== "boolean" || (useMemory && mode !== "chat")) throw new Error("Memory recall requires explicit local chat.");
      if (typeof allowCloud !== "boolean" || allowCloud !== (["nebius","nebius_plan","nebius_stream"].includes(mode))) throw new Error("Nebius requires explicit per-request cloud consent.");
      return call("/sessions/" + id(session) + "/turns", "POST", {...(useMemory ? {text, mode, use_memory:true} : {text, mode}), ...(allowCloud ? {allow_cloud:true} : {})});
    },
    nebiusStatus: () => call("/nebius/status"),
    listMemory: (page = 0) => {
      if (!Number.isInteger(page) || page < 0 || page > 999999) throw new Error("Invalid memory page.");
      return call("/memory/page/" + page);
    },
    saveMemory: (content, category = "fact", project = null) =>
      call("/memory", "POST", {content, category, scope:project === null ? "global" : "project", project}),
    correctMemory: (memory, content) => call("/memory/" + memoryId(memory) + "/correct", "POST", {content}),
    deleteMemory: memory => call("/memory/" + memoryId(memory), "DELETE"),
    getMemory: memory => call("/memory/" + memoryId(memory)),
    searchMemory: (query, scope = null, project = null, limit = 20) => call("/memory/search?q=" + encodeURIComponent(String(query || "")) + (scope ? "&scope=" + encodeURIComponent(scope) : "") + (project ? "&project=" + encodeURIComponent(project) : "") + "&limit=" + limit),
    consolidateMemory: (scope = "global", project = null) => call("/memory/consolidate", "POST", {scope, project}),
    exportMemory: (scope = null, project = null, category = null) => call("/memory/export", "POST", {scope, project, category}),
    memoryConflicts: (content, scope = "global", project = null) => call("/memory/conflicts", "POST", {content, scope, project}),
    extractMemory: (text, scope = "global", project = null, optIn = false, persist = false) => call("/memory/extract", "POST", {text, scope, project, opt_in: optIn, persist}),
    stop: (session, turn) => call("/sessions/" + id(session) + "/stop", "POST", {turn_id:id(turn)}),
    overview: () => call("/overview"),
    health: () => call("/health"),
    diagnostics: () => call("/diagnostics"),
    getProviders: () => call("/providers"),
    getProvider: provider => call("/providers/" + encodeURIComponent(String(provider))),
    selectProvider: provider => call("/providers/select", "POST", {provider}),
    getModels: () => call("/models"),
    selectModel: model => call("/models/select", "POST", {model}),
    getProjects: () => call("/projects"),
    registerProject: (path, name) => call("/projects", "POST", name === undefined ? {path} : {path, name}),
    selectProject: name => call("/projects/select", "POST", {name}),
    sessionWork: session => call("/sessions/" + id(session) + "/work"),
    requestComputer: (session, text) => call("/sessions/" + id(session) + "/computer-request", "POST", {text}),
    createApproval: ({platform, task, ...options}) => call("/approvals", "POST", {platform, task, ...options}),
    listApprovals: () => call("/approvals"),
    getApproval: approval => call("/approvals/" + id(approval)),
    approve: (approval, scopeDigest) => call("/approvals/" + id(approval) + "/approve", "POST", {scope_digest: scopeDigest}),
    deny: approval => call("/approvals/" + id(approval) + "/deny", "POST", {}),
    submitTask: (approval, session) => call("/tasks", "POST", session === undefined ? {approval_id:id(approval)} : {approval_id:id(approval), session_id:id(session)}),
    listTasks: () => call("/tasks"),
    getTask: task => call("/tasks/" + id(task)),
    taskLogs: task => call("/tasks/" + id(task) + "/logs"),
    cancelTask: task => call("/tasks/" + id(task) + "/cancel", "POST", {}),
    taskArtifacts: task => call("/tasks/" + id(task) + "/artifacts"),
    getWorkflows: () => call("/workflows"),
    getWorkflow: workflow => call("/workflows/" + id(workflow)),
    workflowLogs: workflow => call("/workflows/" + id(workflow) + "/logs"),
    cancelWorkflow: workflow => call("/workflows/" + id(workflow) + "/cancel", "POST", {}),
    workflowArtifacts: workflow => call("/workflows/" + id(workflow) + "/artifacts"),
    streamTask,
    streamToolRun,
    toolCapabilities: () => call("/tools/capabilities"),
    listToolApprovals: () => call("/tools/approvals"),
    getToolApproval: approval => call("/tools/approvals/" + id(approval)),
    createToolApproval: ({tool, arguments: args, ...options}) =>
      call("/tools/approvals", "POST", {tool, arguments: args, ...options}),
    approveToolApproval: (approval, scopeDigest) =>
      call("/tools/approvals/" + id(approval) + "/approve", "POST", {scope_digest: scopeDigest}),
    denyToolApproval: approval => call("/tools/approvals/" + id(approval) + "/deny", "POST", {}),
    executeTool: (approval, session) => call("/tools/execute", "POST", session === undefined ? {approval_id: id(approval)} : {approval_id:id(approval), session_id:id(session)}),
    listToolRuns: () => call("/tools/runs"),
    getToolRun: run => call("/tools/runs/" + id(run)),
    cancelToolRun: run => call("/tools/runs/" + id(run) + "/cancel", "POST", {}),
    toolAudit: () => call("/tools/audit"),
    emergencyStop: () => call("/tools/emergency-stop", "POST", {}),
    resetEmergencyStop: () => call("/tools/emergency-stop/reset", "POST", {}),
    // Private URL: use only for shell.openExternal in the user's own browser.
    dashboardLink: session => origin + "/#" + new URLSearchParams({token, session:id(session)}),
  });
}
