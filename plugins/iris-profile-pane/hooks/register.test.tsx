import { expect, test } from 'claude-code/testing'

const PANE = {
  plugin: 'iris-profile-pane',
  component: 'Pane',
  surface: 'terminal',
  requestId: 'iris-profile-pane',
  props: {
    title: 'IRIS Profile',
    isFocused: false,
    bodyColumns: 60,
    placement: 'dock',
    scroll: { offset: 0, bodyRows: 20 },
    view: {},
  },
} as const

const PROFILE = '- **Language:** de-DE\n- **Tone:** casual\n\n### Current Projects\n  - IRIS\n'

for (const { name, text, isError, shown } of [
  { name: 'shows the profile', text: PROFILE, isError: false, shown: /Language: de-DE/ },
  { name: 'asks for the onboarding', text: 'ONBOARDING_REQUIRED', isError: false, shown: /Onboarding required/ },
  { name: 'shows an error', text: 'broken', isError: true, shown: /Failed to load profile: broken/ },
]) {
  test(name, async ($, on) => {
    on('ui.open', () => ({ value: { isPlaced: true } }))
    on('tool.list', () => ({ value: [{ name: 'mcp__iris__get_context', description: '', mcp: true }] }))
    on('tool.call', () => (isError ? { result: {}, text, isError } : { result: {}, text }))

    const ui = await $.ui.mount(PANE)
    await ui.press({ key: 'reload' })
    expect((await ui.find({ type: 'Text', text: shown }))?.text).toMatch(shown)
    await ui.unmount()
  })
}

for (const { name, exitCode, shown } of [
  { name: 'exports everything', exitCode: 0, shown: /Written to/ },
  { name: 'says why the export failed', exitCode: 1, shown: /Export failed: no profile/ },
]) {
  test(name, async ($, on) => {
    let argv: readonly string[] = []
    on('process.run', (_, e) => {
      argv = e.argv

      return {
        value: {
          exitCode,
          stdout: exitCode === 0 ? 'Written to ~/Downloads/iris-context.json' : '',
          stderr: exitCode === 0 ? '' : 'no profile',
          isStdoutTruncated: false,
          isStderrTruncated: false,
        },
      }
    })

    const ui = await $.ui.mount(PANE)
    await ui.press({ key: 'export' })
    expect((await ui.find({ type: 'Text', text: shown }))?.text).toMatch(shown)
    expect(argv.join(' ')).toBe('iris-profile export --all ~/Downloads')
    await ui.unmount()
  })
}

for (const { name, learned, shown } of [
  { name: 'shows what was learned from chats', learned: [{ topic: 'Wohnung', text: 'Mag dunkle Räume.' }], shown: /Wohnung: Mag dunkle Räume\./ },
  { name: 'says when nothing was learned yet', learned: [], shown: /Nothing learned yet/ },
]) {
  test(name, async ($, on) => {
    on('tool.list', () => ({ value: [{ name: 'mcp__iris__get_context', description: '', mcp: true }] }))
    on('tool.call', () => ({ result: {}, text: PROFILE }))
    on('process.run', () => ({
      value: {
        exitCode: 0,
        stdout: JSON.stringify({ read: 2, total: 5, learned }),
        stderr: '',
        isStdoutTruncated: false,
        isStderrTruncated: false,
      },
    }))

    const ui = await $.ui.mount(PANE)
    await ui.press({ key: 'reload' })
    expect((await ui.find({ type: 'Text', text: shown }))?.text).toMatch(shown)
    expect((await ui.find({ type: 'Text', text: /2 of 5 chats read/ }))?.text).toMatch(/2 of 5/)
    await ui.unmount()
  })
}

test('shows no count on a device without the chat notes', async ($, on) => {
  on('tool.list', () => ({ value: [{ name: 'mcp__iris__get_context', description: '', mcp: true }] }))
  on('tool.call', () => ({ result: {}, text: PROFILE }))
  on('process.run', () => ({
    value: {
      exitCode: 0,
      stdout: JSON.stringify({ read: 0, total: 0, learned: [{ topic: 'Wohnung', text: 'Mag dunkle Räume.' }] }),
      stderr: '',
      isStdoutTruncated: false,
      isStderrTruncated: false,
    },
  }))

  const ui = await $.ui.mount(PANE)
  await ui.press({ key: 'reload' })
  expect((await ui.find({ type: 'Text', text: /Mag dunkle Räume/ }))?.text).toMatch(/Wohnung/)
  expect(await ui.find({ type: 'Text', text: /chats read/ })).toBeFalsy()
  await ui.unmount()
})

test('shows convictions and marks those of one chat', async ($, on) => {
  const convictions = [{ text: 'Offen leben', sure: true }, { text: 'Ein Buch schreiben', sure: false }]
  on('tool.list', () => ({ value: [{ name: 'mcp__iris__get_context', description: '', mcp: true }] }))
  on('tool.call', () => ({ result: {}, text: PROFILE }))
  on('process.run', () => ({
    value: {
      exitCode: 0,
      stdout: JSON.stringify({ read: 0, total: 0, learned: [], convictions }),
      stderr: '',
      isStdoutTruncated: false,
      isStderrTruncated: false,
    },
  }))

  const ui = await $.ui.mount(PANE)
  await ui.press({ key: 'reload' })
  expect((await ui.find({ type: 'Text', text: /Offen leben/ }))?.text).not.toMatch(/not sure/)
  expect((await ui.find({ type: 'Text', text: /Ein Buch schreiben/ }))?.text).toMatch(/not sure yet/)
  await ui.unmount()
})
