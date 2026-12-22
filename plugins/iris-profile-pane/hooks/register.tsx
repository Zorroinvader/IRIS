import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import { parseLearned, parseProfile } from './parse'
import type { Learned } from '../types'

const PANE = 'iris-profile-pane'
const profileState = atom({ plugin: 'iris-profile-pane', key: 'profile' } as const, null)
const learnedState = atom({ plugin: 'iris-profile-pane', key: 'learned' } as const, null)
const loadingState = atom({ plugin: 'iris-profile-pane', key: 'loading' } as const, false)
const errorState = atom({ plugin: 'iris-profile-pane', key: 'error' } as const, null)
const exportedState = atom({ plugin: 'iris-profile-pane', key: 'exported' } as const, null)

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await $.command.register({
      name: 'iris-profile',
      description: 'Show IRIS profile pane',
    })

    return next(e)
  })

  on('command.run', { command: 'iris-profile' }, async $ => {
    await $.ui.open({ id: PANE, title: 'IRIS Profile' })
    await loadProfile($)

    return { text: 'IRIS profile pane opened.' }
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Button, Text } = $.ui.resolve(e)
    const profile = await read($, profileState)
    const learned = await read($, learnedState)
    const isLoading = await read($, loadingState)
    const error = await read($, errorState)
    const exported = await read($, exportedState)

    return (
      <Box flexDirection="column" padding={1} gap={1}>
        <Text bold>( •‿• ) IRIS Profile</Text>
        {isLoading && <Text dimColor>Loading profile...</Text>}
        {error !== null && <Text color="error">{error}</Text>}
        {profile !== null && !isLoading && (
          <Box flexDirection="column" gap={1}>
            <Text>Language: {profile.language}</Text>
            <Text>Tone: {profile.tone}</Text>
            <Text>Format: {profile.format}</Text>
            {profile.boundaries.length > 0 && (
              <Box flexDirection="column">
                <Text bold>Boundaries</Text>
                {profile.boundaries.map(({ name, rule }) => (
                  <Text>
                    • {name}: {rule}
                  </Text>
                ))}
              </Box>
            )}
            {profile.projects.length > 0 && (
              <Box flexDirection="column">
                <Text bold>Current Projects</Text>
                {profile.projects.map(project => (
                  <Text>• {project}</Text>
                ))}
              </Box>
            )}
            {learned !== null && learned.convictions.length > 0 && (
              <Box flexDirection="column">
                <Text bold>Convictions</Text>
                {learned.convictions.map(({ text, sure }) => (
                  <Text dimColor={!sure}>
                    • {text}
                    {sure ? '' : ' (not sure yet: one chat)'}
                  </Text>
                ))}
              </Box>
            )}
            {learned !== null && learned.total + learned.learned.length > 0 && (
              <Box flexDirection="column">
                <Text bold>Learned from your Claude chats</Text>
                {/* The notes are on one device only, what was learned is on all */}
                {learned.total > 0 && (
                  <Text dimColor>
                    {learned.read} of {learned.total} chats read
                  </Text>
                )}
                {learned.learned.length === 0 && <Text>Nothing learned yet</Text>}
                {learned.learned.map(({ topic, text }) => (
                  <Text>
                    • {topic === '' ? '' : `${topic}: `}
                    {text}
                  </Text>
                ))}
              </Box>
            )}
          </Box>
        )}
        {exported !== null && <Text>{exported}</Text>}
        <Box gap={2}>
          <Button key="reload" label="Reload" onPress={() => loadProfile($)} />
          <Button key="export" label="Export everything" onPress={() => exportContext($)} />
        </Box>
      </Box>
    )
  })
}

async function loadProfile($: EngineInterface) {
  await update($, loadingState, () => true)
  await update($, errorState, () => null)

  try {
    await waitForServer($)
    const ran = await $.tool.call({
      tool: 'mcp__iris__get_context',
      query: 'profile overview',
    })
    const text = ran.text ?? ''

    if (ran.deny !== undefined || ran.isError === true) {
      await update($, errorState, () => `Failed to load profile: ${ran.deny ?? text}`)
    } else if (text.includes('ONBOARDING_REQUIRED')) {
      await update($, profileState, () => null)
      await update($, errorState, () => 'Onboarding required. Run /startIris to set up your profile.')
    } else {
      const profile = parseProfile(text)
      const learned = await loadLearned($)
      await update($, learnedState, () => learned)
      await update($, profileState, () => profile)
    }
  } catch (error) {
    await update($, errorState, () => `Failed to load profile: ${String(error)}`)
  } finally {
    await update($, loadingState, () => false)
  }
}

/** The profile is still worth showing if this part fails, e.g. with an older IRIS. */
async function loadLearned($: EngineInterface): Promise<Learned | null> {
  try {
    const ran = await $.process.run(['iris-profile', 'learned'], { timeoutMs: 10_000 })

    return ran.exitCode === 0 ? parseLearned(ran.stdout) : null
  } catch {
    return null
  }
}

/** Writes the whole context to the Downloads folder, for another computer. */
async function exportContext($: EngineInterface) {
  await update($, errorState, () => null)
  await update($, exportedState, () => null)

  try {
    const ran = await $.process.run(['iris-profile', 'export', '--all', '~/Downloads'], { timeoutMs: 30_000 })
    if (ran.exitCode === 0) {
      await update($, exportedState, () => ran.stdout.trim())
    } else {
      await update($, errorState, () => `Export failed: ${ran.stderr.trim()}`)
    }
  } catch (error) {
    await update($, errorState, () => `Export failed: ${String(error)}`)
  }
}

/** Right after the start of a session the MCP server is still connecting. */
async function waitForServer($: EngineInterface) {
  for (let second = 0; second < 15; second += 1) {
    if ((await $.tool.list()).some(tool => tool.name === 'mcp__iris__get_context')) {
      return
    }
    await $.clock.sleep(1000)
  }
  throw new Error('IRIS is not connected, see /mcp')
}
