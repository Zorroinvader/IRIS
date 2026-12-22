export type Profile = {
  language: string
  tone: string
  format: string
  boundaries: { name: string; rule: string }[]
  projects: string[]
}

/** What IRIS learned from chats in the Claude app, and how many of them it has read. */
export type Learned = {
  read: number
  total: number
  learned: { topic: string; text: string }[]
  /** Not sure: only one chat shows it so far. */
  convictions: { text: string; sure: boolean }[]
}

declare module 'claude-code' {
  interface PluginState {
    'iris-profile-pane': {
      profile: Profile | null
      learned: Learned | null
      loading: boolean
      error: string | null
      exported: string | null
    }
  }
}
