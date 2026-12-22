import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import { parseReply, PROMPT } from './check'
import type { Line, Verdict } from '../types'

const line = atom({ plugin: 'iris-status', key: 'line' } as const, null)
const verdict = atom({ plugin: 'iris-status', key: 'verdict' } as const, null)

const VERDICTS = {
  checking: { text: 'checking', color: undefined },
  updated: { text: 'update', color: 'success' },
  unneeded: { text: 'no need to update', color: 'warning' },
  failed: { text: 'update failed', color: 'error' },
} as const

const SAVE = 'mcp__iris__save_session_summary'
const LEARN = 'mcp__iris__record_observations'
const SAVING_TOOLS: readonly string[] = [SAVE, 'mcp__iris__update_project_context']
const EDITING_TOOLS: readonly string[] = ['Edit', 'Write', 'NotebookEdit']

/** Characters from which an answer may be worth keeping. */
const LONG_ANSWER = 600

/** Tools that change what the line shows. */
const CHANGES = [
  'mcp__iris__save_session_summary',
  'mcp__iris__update_project_context',
  'mcp__iris__resolve_open_item',
  'mcp__iris__complete_onboarding',
] as const

const CONNECT_ATTEMPTS = 15

/** Requests per session to learn from notes about chats in the Claude app. */
const CHAT_BATCHES = 3

export const register: Register = on => {
  // The main conversation's current turn
  let turn = { hasSaved: false, hasEdited: false }
  let hasLearnedFromChats = false

  on('turn.start', async ($, e, next) => {
    if (e.agentId === undefined) {
      turn = { hasSaved: false, hasEdited: false }
      await update($, verdict, () => null)
    }

    return next(e)
  })

  on('tool.call', async ($, e, next) => {
    const current = turn
    const ran = await next(e)
    if (e.agentId === undefined && ran.deny === undefined && ran.isError !== true) {
      current.hasSaved ||= SAVING_TOOLS.includes(e.tool)
      current.hasEdited ||= EDITING_TOOLS.includes(e.tool)
    }

    return ran
  })

  on('session.start', async ($, e, next) => {
    const started = await next(e)
    // Not awaited: the MCP server may still be connecting
    void showStatus($, CONNECT_ATTEMPTS).catch(() => undefined)

    return started
  })

  on('turn.complete', async ($, e, next) => {
    const done = await next(e)
    if (e.agentId === undefined) {
      const ended = turn
      if (!hasLearnedFromChats && e.reason === 'answer') {
        hasLearnedFromChats = true
        // On its own: a failure waits for another session and must not turn the line red
        void learnFromChats($).catch(() => undefined)
      }
      const isWorthChecking = ended.hasEdited || e.answer.length >= LONG_ANSWER
      // A new turn may start during the check: its verdict must not be overwritten
      const show = async (result: Verdict) => {
        if (turn === ended) {
          await update($, verdict, () => result)
        }
      }
      // Not awaited: the check must not hold up the prompt
      void (async () => {
        await showStatus($)
        if (e.reason !== 'answer' || (await read($, line))?.color !== 'success') {
          return
        }
        // Also after Claude saved: the user's habits are learned only here
        if (isWorthChecking && (await isAutosaveOn($))) {
          await show('checking')
          await show(await checkMemory($, ended.hasSaved))
          await showStatus($)
        } else if (ended.hasSaved) {
          await show('updated')
        } else if (!isWorthChecking) {
          await show('unneeded')
        }
      })().catch(() => show('failed'))
    }

    return done
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const shown = await read($, line)
    if (shown === null || e.props.hasSurvey) {
      return next(e)
    }
    const { Box, Text } = $.ui.resolve(e)
    const current = await read($, verdict)
    const result = current && VERDICTS[current]

    return (
      <Box gap={1}>
        <Text color={shown.color}>{shown.face}</Text>
        <Text dimColor wrap="truncate">
          {shown.text}
        </Text>
        {result && (
          <Box flexShrink={0}>
            <Text color={result.color} dimColor={result.color === undefined}>
              {result.text}
            </Text>
          </Box>
        )}
      </Box>
    )
  })

  for (const tool of CHANGES) {
    on('tool.call', { tool }, async ($, e, next) => {
      const ran = await next(e)
      void showStatus($).catch(() => undefined)

      return ran
    })
  }
}

/** Ask the model beside the chat what is missing in the memory and what the user's messages show, and save it. */
async function checkMemory($: EngineInterface, hasSaved: boolean): Promise<Verdict> {
  const reply = await $.model.fork({ prompt: PROMPT + (await knownHabits($)) })
  const found = reply.isAnswered ? parseReply(reply.text) : null
  if (found === null) {
    return 'failed'
  }
  const session_id = await $.session.id()
  let verdict: Verdict = hasSaved ? 'updated' : 'unneeded'
  // One after the other: the project saved last is the active one
  for (const entry of found.entries) {
    const ran = await $.tool.call({ tool: SAVE, ...entry, session_id })
    verdict = reports(ran, 'Saved (') && verdict !== 'failed' ? 'updated' : 'failed'
  }
  if (found.observations.length > 0) {
    const ran = await $.tool.call({ tool: LEARN, observations: found.observations, session_id })
    if (!reports(ran, 'Learned:')) {
      return 'failed'
    }
    if (verdict === 'unneeded' && !reports(ran, 'nothing new')) {
      return 'updated'
    }
  }

  return verdict
}

/** Once per session: let the model read new notes about chats in the Claude app. IRIS checks what it finds. */
async function learnFromChats($: EngineInterface): Promise<void> {
  const cwd = await $.session.cwd()
  for (let i = 0; i < CHAT_BATCHES && (await isAutosaveOn($)); i += 1) {
    const taken = await $.process.run(['iris-session', '--chats'], { cwd, timeoutMs: 10_000 })
    if (taken.exitCode !== 0 || taken.stdout.trim() === '') {
      return
    }
    const { batch, prompt } = JSON.parse(taken.stdout) as { batch: string[]; prompt: string }
    // Not a fork: the notes have nothing to do with this conversation
    const answer = await $.model.complete({ model: 'sonnet', prompt, maxTokens: 4000 })
    if (!answer.isAnswered) {
      return
    }
    await $.process.run(['iris-session', '--learn-chats'], {
      cwd,
      stdin: JSON.stringify({ batch, reply: answer.text }),
      timeoutMs: 10_000,
    })
  }
}

/** The tools report refusals as text. */
function reports(ran: { deny?: unknown; isError?: boolean; text?: string }, success: string): boolean {
  return ran.deny === undefined && ran.isError !== true && (ran.text ?? '').includes(success)
}

/** Read for each check: earlier checks of this session may have changed them. */
async function knownHabits($: EngineInterface): Promise<string> {
  const ran = await $.process.run(['iris-session', '--habits'], { cwd: await $.session.cwd(), timeoutMs: 10_000 })
  if (ran.exitCode !== 0) {
    throw new Error('iris-session --habits failed')
  }

  return ran.stdout.trim() || 'none'
}

/** IRIS_AUTOSAVE as in src/session.py: not in scripts unless "always". */
async function isAutosaveOn($: EngineInterface): Promise<boolean> {
  const mode = ((await $.env.get('IRIS_AUTOSAVE')) ?? '').toLowerCase()
  if (mode === 'off' || mode === 'always') {
    return mode === 'always'
  }

  return !((await $.env.get('CLAUDE_CODE_ENTRYPOINT')) ?? '').startsWith('sdk')
}

async function showStatus($: EngineInterface, attempts = 1) {
  const show = (next: Line) => update($, line, () => next)
  const fail = (text: string) => show({ face: '( ×_× )', text: `IRIS · ${text}`, color: 'error' })

  try {
    const session = await $.session.id()
    const cwd = await $.session.cwd()
    const ran = await $.process.run(['iris-session', '--status', session], { cwd, timeoutMs: 10_000 })
    if (ran.exitCode !== 0) {
      await fail('iris-session failed')

      return
    }
    await show(parseLine(ran.stdout.trim()))
  } catch {
    await fail('iris-session not found')

    return
  }

  for (let attempt = 1; !(await isConnected($)); attempt += 1) {
    if (attempt >= attempts) {
      await fail('not connected, see /mcp')

      return
    }
    await $.clock.sleep(1000)
  }
}

/** "( •‿• ) IRIS · ..." from iris-session: the smile means that it stores. */
function parseLine(output: string): Line {
  const end = output.indexOf(')') + 1
  const face = output.slice(0, end)

  return { face, text: output.slice(end).trim(), color: face.includes('‿') ? 'success' : 'warning' }
}

async function isConnected($: EngineInterface): Promise<boolean> {
  return (await $.tool.list()).some(tool => tool.name.startsWith('mcp__iris__'))
}
