import { runAgent } from './run.mjs'

const apiKey = process.env.CODEBUFF_API_KEY
if (!apiKey) {
  console.error('CODEBUFF_API_KEY is not set')
  process.exit(2)
}
// Only the SDK client needs this value. Keep it out of tool environments.
delete process.env.CODEBUFF_API_KEY
const redact = text => text.replaceAll(apiKey, '[redacted]')

try {
  const chunks = []
  for await (const chunk of process.stdin) chunks.push(chunk)
  const input = JSON.parse(Buffer.concat(chunks).toString('utf8'))
  if (typeof input?.prompt !== 'string' || !input.prompt.trim() || typeof input.cwd !== 'string') {
    throw new Error('Expected a prompt and working directory')
  }
  const { CodebuffClient } = await import('@codebuff/sdk')
  console.log(redact(await runAgent(CodebuffClient, input, apiKey)))
} catch (error) {
  const message = error?.code === 'ERR_MODULE_NOT_FOUND'
    ? 'Freebuff SDK missing. Run npm ci --ignore-scripts in the runner directory.'
    : error?.message || 'Freebuff run failed'
  console.error(redact(message))
  process.exitCode = 1
}
