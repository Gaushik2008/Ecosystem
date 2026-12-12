// SDK output may contain a content array or full messages. Do not print
// message history, tool arguments or reasoning alongside the final answer.
function assistantText(value) {
  if (typeof value === 'string') return value
  if (!Array.isArray(value)) return ''
  const messages = value.filter(item => item?.role === 'assistant')
  if (messages.length) return assistantText(messages.at(-1).content)
  return value.filter(item => item?.type === 'text' && typeof item.text === 'string')
    .map(item => item.text).join('')
}

export async function runAgent(Client, { cwd, prompt }, apiKey) {
  const client = new Client({ apiKey, cwd })
  let progress = ''
  const result = await client.run({
    agent: 'codebuff/base@0.0.16',
    prompt,
    maxAgentSteps: 20,
    handleEvent(event) {
      if (event?.type === 'text' && typeof event.text === 'string' && progress.length < 100001) {
        progress += event.text.slice(0, 100001 - progress.length)
      }
    },
  })
  const output = result?.output
  if (output?.type === 'error') throw new Error(output.message || 'Freebuff run failed')
  if (output?.type === 'structuredOutput' && output.value != null) return JSON.stringify(output.value)
  if (output?.type === 'lastMessage' || output?.type === 'allMessages') {
    const text = assistantText(output.value)
    if (text.trim()) return text
  }
  if (output && progress.trim()) return progress
  throw new Error('Freebuff returned no usable output')
}
