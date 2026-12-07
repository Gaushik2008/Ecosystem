// Minimal bridge: read {prompt, cwd} JSON from stdin, run one Codebuff/Freebuff agent turn
// via @codebuff/sdk, print the final text. Requires CODEBUFF_API_KEY.
// UNTESTED against a live account: verify before relying on it.
import { CodebuffClient } from '@codebuff/sdk'

const chunks = []
for await (const c of process.stdin) chunks.push(c)
const { prompt, cwd } = JSON.parse(Buffer.concat(chunks).toString('utf8'))

if (!process.env.CODEBUFF_API_KEY) {
  console.error('CODEBUFF_API_KEY is not set')
  process.exit(2)
}

const client = new CodebuffClient({ apiKey: process.env.CODEBUFF_API_KEY, cwd })
let text = ''
await client.run({
  agent: 'codebuff/base@0.0.16',
  prompt,
  handleEvent: (e) => {
    if (e && e.type === 'text' && typeof e.text === 'string') text += e.text
  },
})
console.log(text)
