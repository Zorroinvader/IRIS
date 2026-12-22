/** The line above the prompt. `face` is drawn in `color`, the rest dimmed. */
export type Line = { face: string; text: string; color: 'success' | 'warning' | 'error' }

/** What the last answer meant for the memory. */
export type Verdict = 'checking' | 'updated' | 'unneeded' | 'failed'

declare module 'claude-code' {
  interface PluginState {
    'iris-status': { line: Line | null; verdict: Verdict | null }
  }
}
