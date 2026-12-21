import test from "node:test";
import assert from "node:assert/strict";
import http from "node:http";
import {createCompanion} from "../src/jarvis_hub/runners/doit/client.mjs";

const token = "a".repeat(43);
const id = "d9eea580-1b87-4db1-b423-bcf883f4c0a6";

async function mock(fn, handler) {
  const server = http.createServer(handler);
  await new Promise(resolve => server.listen(0,"127.0.0.1",resolve));
  try { await fn(createCompanion({port:server.address().port,token})); }
  finally { await new Promise(resolve => server.close(resolve)); }
}

test("DO.IT bridge sends scoped bearer-authenticated planning request", async () => {
  await mock(async client => {
    assert.equal((await client.createSession()).id,id);
    const reply = await client.submit(id,"Fix the tests");
    assert.equal(reply.mode,"plan");
    assert.equal(new URL(client.dashboardLink(id)).search,"");
    assert.match(new URL(client.dashboardLink(id)).hash, /session=/);
    assert.throws(() => client.getSession("../../etc/passwd"), /Invalid/);
  }, async (req,res) => {
    assert.equal(req.headers.authorization,"Bearer "+token);
    assert.equal(req.method,"POST");
    const chunks=[]; for await (const c of req) chunks.push(c);
    const payload=JSON.parse(Buffer.concat(chunks));
    if(req.url==="/v1/sessions"){ assert.deepEqual(payload,{}); res.end(JSON.stringify({id})); }
    else { assert.equal(req.url,`/v1/sessions/${id}/turns`); assert.deepEqual(payload,{text:"Fix the tests",mode:"plan"}); res.end(JSON.stringify(payload)); }
  });
});

test("DO.IT bridge never follows redirects or exposes raw upstream errors", async () => {
  await mock(async client => {
    await assert.rejects(client.listSessions(), /HTTP 302/);
  }, (req,res) => { res.writeHead(302,{Location:"http://example.com/"}); res.end("private"); });
  await mock(async client => {
    await assert.rejects(client.overview(), /Invalid dashboard response/);
  }, (req,res) => res.end("not json"));
});

test("DO.IT bridge rejects invalid configuration and oversized responses", async () => {
  assert.throws(() => createCompanion({port:0,token}));
  assert.throws(() => createCompanion({port:8765,token:"bad"}));
  await mock(async client => {
    await assert.rejects(client.overview(), /exceeds limit/);
  }, (req,res) => res.end("X".repeat(2 * 1024 * 1024 + 1)));
});

test("DO.IT bridge supports explicit scoped memory without changing default planning", async () => {
  const mid = "1234567890abcdef", seen = [];
  await mock(async client => {
    await client.listMemory(2);
    await client.saveMemory("Database uses SQLite.", "decision", "demo");
    await client.correctMemory(mid, "Database uses PostgreSQL.");
    await client.submit(id, "Which database?", "chat", true);
    await client.deleteMemory(mid);
    assert.throws(() => client.submit(id,"Recall","plan",true), /explicit/);
    assert.throws(() => client.deleteMemory("../session"), /Invalid/);
    assert.throws(() => client.listMemory(-1), /Invalid/);
    assert.deepEqual(seen, [
      ["GET", "/v1/memory/page/2", null],
      ["POST", "/v1/memory", {content:"Database uses SQLite.",category:"decision",scope:"project",project:"demo"}],
      ["POST", "/v1/memory/"+mid+"/correct", {content:"Database uses PostgreSQL."}],
      ["POST", "/v1/sessions/"+id+"/turns", {text:"Which database?",mode:"chat",use_memory:true}],
      ["DELETE", "/v1/memory/"+mid, null],
    ]);
  }, async (req,res) => {
    assert.equal(req.headers.authorization,"Bearer "+token);
    const chunks=[]; for await (const c of req) chunks.push(c);
    seen.push([req.method,req.url,chunks.length?JSON.parse(Buffer.concat(chunks)):null]);
    res.end("{}");
  });
});

test("DO.IT requests and executes computer operations only with conversation-bound consent", async () => {
  const seen = [];
  await mock(async client => {
    await client.requestComputer(id,"show system info");
    await client.sessionWork(id);
    await client.approveToolApproval(id,"a".repeat(64));
    await client.executeTool(id,id);
    assert.throws(()=>client.requestComputer("../../etc/passwd","show system info"),/Invalid/);
    assert.deepEqual(seen,[
      ["POST","/v1/sessions/"+id+"/computer-request",{text:"show system info"}],
      ["GET","/v1/sessions/"+id+"/work",null],
      ["POST","/v1/tools/approvals/"+id+"/approve",{scope_digest:"a".repeat(64)}],
      ["POST","/v1/tools/execute",{approval_id:id,session_id:id}],
    ]);
  },async (req,res)=>{
    assert.equal(req.headers.authorization,"Bearer "+token);
    const parts=[];for await(const c of req)parts.push(c);
    seen.push([req.method,req.url,parts.length?JSON.parse(Buffer.concat(parts)):null]);
    res.end("{}");
  });
});

test("DO.IT bridge requires explicit consent for each Nebius turn", async () => {
  await mock(async client => {
    assert.throws(() => client.submit(id,"Design an API","nebius"), /explicit/);
    assert.throws(() => client.submit(id,"Design an API","nebius",true,true), /explicit/);
    assert.throws(() => client.submit(id,"Design an API","chat",false,true), /explicit/);
    await client.submit(id,"Design an API","nebius",false,true);
  }, async (req,res) => {
    const parts=[]; for await (const c of req) parts.push(c);
    assert.deepEqual(JSON.parse(Buffer.concat(parts)), {text:"Design an API",mode:"nebius",allow_cloud:true});
    res.end("{}");
  });
});
