import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { runAgent } from '../src/jarvis_hub/runners/freebuff/run.mjs'

const input = { cwd: process.cwd(), prompt: 'add tests' }

function fixture(output, chunks = []) {
  return class Client {
    constructor({ apiKey, cwd }) {
      assert.equal(apiKey, 'synthetic')
      assert.equal(cwd, input.cwd)
    }

    async run({ agent, prompt, maxAgentSteps, handleEvent }) {
      assert.equal(agent, 'codebuff/base@0.0.16')
      assert.equal(prompt, input.prompt)
      assert.equal(maxAgentSteps, 20)
      for (const text of chunks) handleEvent({ type: 'text', text })
      return { output }
    }
  }
}

test('an SDK error overrides partial progress', async () => {
  const Client = fixture({ type: 'error', message: 'service unavailable' }, ['partial'])
  await assert.rejects(runAgent(Client, input, 'synthetic'), /service unavailable/)
})

test('final text wins over progress events', async () => {
  const Client = fixture({ type: 'lastMessage', value: [{ type: 'text', text: 'done' }] }, ['working'])
  assert.equal(await runAgent(Client, input, 'synthetic'), 'done')
})

test('allMessages returns only the final assistant response', async () => {
  const Client = fixture({ type: 'allMessages', value: [
    { role: 'user', content: 'prompt' },
    { role: 'assistant', content: [{ type: 'text', text: 'answer' }] },
  ] })
  assert.equal(await runAgent(Client, input, 'synthetic'), 'answer')
})

test('structured results and event fallback are supported', async () => {
  const structured = fixture({ type: 'structuredOutput', value: { count: 1 } })
  assert.equal(await runAgent(structured, input, 'synthetic'), '{"count":1}')
  const events = fixture({ type: 'lastMessage', value: [] }, ['one', ' two'])
  assert.equal(await runAgent(events, input, 'synthetic'), 'one two')
})

test('missing output cannot silently succeed', async () => {
  await assert.rejects(runAgent(fixture(undefined), input, 'synthetic'), /output/)
})

test('missing API key is reported without requiring an SDK installation', () => {
  const bridge = fileURLToPath(new URL('../src/jarvis_hub/runners/freebuff/index.mjs', import.meta.url))
  const result = spawnSync(process.execPath, [bridge], { input: JSON.stringify(input), env: {}, encoding: 'utf8' })
  assert.equal(result.status, 2)
  assert.match(result.stderr, /CODEBUFF_API_KEY/)
})
