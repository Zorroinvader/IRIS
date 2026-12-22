import type { Learned, Profile } from '../types'

/** Reads the profile out of the markdown that get_context answers. */
export function parseProfile(text: string): Profile {
  return {
    language: field(text, 'Language'),
    tone: field(text, 'Tone'),
    format: field(text, 'Format Preference'),
    boundaries: items(text, 'Boundaries').flatMap(item => {
      const match = item.match(/^\*\*(.+?):\*\*\s*(.*)$/)

      return match ? [{ name: match[1] ?? '', rule: match[2] ?? '' }] : []
    }),
    projects: items(text, 'Current Projects').filter(item => item !== 'None active'),
  }
}

/** Reads the answer of `iris-profile learned`, null if it is something else. */
export function parseLearned(text: string): Learned | null {
  try {
    const { read, total, learned, convictions = [] } = JSON.parse(text)

    return typeof read === 'number' && typeof total === 'number' && Array.isArray(learned) && Array.isArray(convictions)
      ? {
          read,
          total,
          learned: learned.map(({ topic, text }) => ({ topic: String(topic), text: String(text) })),
          convictions: convictions.map(({ text, sure }) => ({ text: String(text), sure: sure === true })),
        }
      : null
  } catch {
    return null
  }
}

function field(text: string, name: string): string {
  return text.match(new RegExp(`\\*\\*${name}:\\*\\*[ \\t]*(.+)`))?.[1]?.trim() ?? 'N/A'
}

function items(text: string, heading: string): string[] {
  const section = text.split(`### ${heading}\n`)[1]?.split(/\n#{2,3} /)[0] ?? ''

  return [...section.matchAll(/^\s*- (.+)$/gm)].map(match => (match[1] ?? '').trim())
}
