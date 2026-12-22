import { expect, mock, test } from 'claude-code/testing'

const LINE = '( •‿• ) IRIS · Projekt: IRIS · 2 offen · gesichert 17:37'

const USAGE = { input_tokens: 1, output_tokens: 1, cache_read_input_tokens: 0, cache_creation_input_tokens: 0 }

const BAND = {
  plugin: 'iris-status',
  component: 'AbovePrompt',
  surface: 'terminal',
  props: {
    hasSurvey: false,
    isCollapsed: false,
    isWorking: false,
    maxRows: 10,
    bodyColumns: 80,
    scroll: { offset: 0, bodyRows: 10 },
    view: {},
  },
} as const

for (const { name, tools, exitCode, shown } of [
  { name: 'shows the line of iris-session', tools: ['mcp__iris__get_context'], exitCode: 0, shown: /2 offen · gesichert 17:37/ },
  { name: 'says when the server is missing', tools: ['Bash'], exitCode: 0, shown: /not connected/ },
  { name: 'says when the command fails', tools: ['mcp__iris__get_context'], exitCode: 1, shown: /failed/ },
]) {
  test(name, async ($, on) => {
    on('session.id', () => ({ value: 'a' }))
    on('session.cwd', () => ({ value: '/' }))
    on('process.run', () => ({
      value: { exitCode, stdout: `${LINE}\n`, stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
    }))
    on('tool.list', () => ({ value: tools.map(tool => ({ name: tool, description: '', mcp: true })) }))
    on('tool.call', () => ({ result: {} }))

    await $.tool.call({ tool: 'mcp__iris__save_session_summary' })
    const ui = await $.ui.mount(BAND)
    // The line is written after the tool's answer: look until it is there
    let row = await ui.find({ type: 'Text', text: shown })
    for (let i = 0; i < 100 && !row; i += 1) {
      row = await ui.find({ type: 'Text', text: shown })
    }
    expect(row?.text).toMatch(shown)
    await ui.unmount()
  })
}

const ANSWER = { answer: 'x'.repeat(1000), durationMs: 1, isAborted: false, turnId: 't', reason: 'answer' } as const
const entry = (title: string) => ({ kind: 'project', title, summary: 'Done.' })
const MISSING = JSON.stringify({ entries: [entry('IRIS')] })
const LEARNED = JSON.stringify({ entries: [], observations: [{ action: 'confirm', id: 'a1' }] })
const SWITCHED = JSON.stringify({ entries: [entry('IRIS'), entry('Theia')] })

for (const { name, answer = ANSWER.answer, saved = false, env = {}, reply = '', result = 'Saved (project): IRIS', shown, forks, saves } of [
  { name: 'green when Claude saved', saved: true, reply: '{"entries": []}', shown: /^update$/, forks: 1, saves: 1 },
  { name: 'no check after a short saved answer', saved: true, answer: 'ok', shown: /^update$/, forks: 0, saves: 1 },
  { name: 'learns a habit', reply: LEARNED, result: 'Learned: new [a1]', shown: /^update$/, forks: 1, saves: 1 },
  { name: 'yellow when the habit was known', reply: LEARNED, result: 'Learned: nothing new', shown: /^no need to update$/, forks: 1, saves: 1 },
  { name: 'red when IRIS refuses the habit', reply: LEARNED, result: 'Error', shown: /^update failed$/, forks: 1, saves: 1 },
  { name: 'never forgets by itself', reply: '{"entries": [], "observations": [{"action": "forget", "id": "a1"}]}', shown: /^no need to update$/, forks: 1, saves: 0 },
  { name: 'yellow after a short answer', answer: 'ok', shown: /^no need to update$/, forks: 0, saves: 0 },
  { name: 'yellow when nothing is missing', reply: '{"entries": []}', shown: /^no need to update$/, forks: 1, saves: 0 },
  { name: 'saves what is missing', reply: MISSING, shown: /^update$/, forks: 1, saves: 1 },
  { name: 'saves each project after a switch', reply: SWITCHED, shown: /^update$/, forks: 1, saves: 2 },
  { name: 'red when an entry is incomplete', reply: '{"entries": [{"kind": "project"}]}', shown: /^update failed$/, forks: 1, saves: 0 },
  { name: 'red when IRIS refuses', reply: MISSING, result: 'Not stored', shown: /^update failed$/, forks: 1, saves: 1 },
  { name: 'red when the reply is unusable', reply: 'Sure!', shown: /^update failed$/, forks: 1, saves: 0 },
  { name: 'no check when autosave is off', env: { IRIS_AUTOSAVE: 'off' }, shown: null, forks: 0, saves: 0 },
]) {
  test(name, async ($, on) => {
    let forked = 0
    let asked = ''
    let stored = 0
    mock.env(on, { ...env } as Record<string, string>)
    on('session.id', () => ({ value: 'a' }))
    on('session.cwd', () => ({ value: '/' }))
    on('process.run', (_, e) => ({
      value: {
        exitCode: 0,
        stdout: e.argv.includes('--habits') ? '- [a1] Known habit' : e.argv.includes('--chats') ? '' : LINE,
        stderr: '',
        isStdoutTruncated: false,
        isStderrTruncated: false,
      },
    }))
    on('tool.list', () => ({ value: [{ name: 'mcp__iris__get_context', description: '', mcp: true }] }))
    on('turn.start', (_, e) => ({ turnId: e.turnId }))
    on('turn.complete', (_, e) => ({ text: e.answer }))
    on('tool.call', () => {
      stored += 1

      return { result: result, text: result }
    })
    on('model.fork', (_, e) => {
      forked += 1
      asked = e.prompt

      return { value: { isAnswered: true, text: reply, usage: USAGE } }
    })

    await $.turn.start({ text: 'hi', turnId: 't' })
    if (saved) {
      await $.tool.call({ tool: 'mcp__iris__save_session_summary' })
    }
    await $.turn.complete({ ...ANSWER, answer })
    const ui = await $.ui.mount(BAND)
    const wanted = shown ?? /^(update.*|no need to update|checking)$/
    let row = await ui.find({ type: 'Text', text: wanted })
    for (let i = 0; i < 100 && !row; i += 1) {
      row = await ui.find({ type: 'Text', text: wanted })
    }
    expect(row === undefined || row === null).toBe(shown === null)
    expect(forked).toBe(forks)
    expect(asked.includes('Known habit')).toBe(forks > 0)
    expect(stored).toBe(saves)
    await ui.unmount()
  })
}

for (const { name, env = {}, isAnswered = true, asks, learns } of [
  { name: 'learns from chat notes once per session', asks: 2, learns: 2 },
  { name: 'stops when the model does not answer', isAnswered: false, asks: 1, learns: 0 },
  { name: 'leaves chat notes alone when autosave is off', env: { IRIS_AUTOSAVE: 'off' }, asks: 0, learns: 0 },
]) {
  test(name, async ($, on) => {
    const left = ['first', 'second']
    const prompts: string[] = []
    const learned: string[] = []
    let lines = 0
    mock.env(on, { ...env } as Record<string, string>)
    on('session.id', () => ({ value: 'a' }))
    on('session.cwd', () => ({ value: '/' }))
    on('process.run', (_, e) => {
      let stdout = LINE
      if (e.argv.includes('--chats')) {
        const prompt = left.shift()
        stdout = prompt ? JSON.stringify({ batch: [prompt], prompt }) : ''
      } else if (e.argv.includes('--learn-chats')) {
        learned.push(e.init?.stdin ?? '')
      } else {
        lines += 1
      }

      return { value: { exitCode: 0, stdout, stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
    })
    on('tool.list', () => ({ value: [{ name: 'mcp__iris__get_context', description: '', mcp: true }] }))
    on('turn.start', (_, e) => ({ turnId: e.turnId }))
    on('turn.complete', (_, e) => ({ text: e.answer }))
    on('model.complete', (_, e) => {
      prompts.push(String(e.prompt))

      return { value: isAnswered ? { isAnswered, text: '{}', usage: USAGE } : { isAnswered, reason: 'empty-reply' } } as never
    })

    for (const turnId of ['t', 'u']) {
      await $.turn.start({ text: 'hi', turnId })
      await $.turn.complete({ ...ANSWER, answer: 'ok', turnId })
      const ui = await $.ui.mount(BAND)
      for (let i = 0; i < 100; i += 1) {
        await ui.find({ type: 'Text', text: /never/ })
      }
      await ui.unmount()
    }
    expect(prompts.length).toBe(asks)
    expect(learned.length).toBe(learns)
    expect(learned.every(text => JSON.parse(text).reply === '{}')).toBe(true)
    expect(lines > 0).toBe(true)
  })
}
