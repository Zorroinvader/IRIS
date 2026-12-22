import { expect, test } from 'claude-code/testing'

import { parseLearned, parseProfile } from './parse'

const CONTEXT = `## User Profile
- **Language:** de-DE
- **Tone:** technical, professional
- **Format Preference:** concise
- **Profile Confidence:** 86%

### Boundaries
  - **proactivity:** Only answer what's asked

### Current Projects
  - IRIS
  - Website

### Recent Context
Profile type: code_heavy
`

test('reads every field of the profile', () => {
  const profile = parseProfile(CONTEXT)

  expect(profile.language).toBe('de-DE')
  expect(profile.tone).toBe('technical, professional')
  expect(profile.format).toBe('concise')
  expect(profile.boundaries).toEqual([{ name: 'proactivity', rule: "Only answer what's asked" }])
  expect(profile.projects).toEqual(['IRIS', 'Website'])
})

test('reads what was learned, and nothing from a broken answer', () => {
  const learned = { read: 2, total: 5, learned: [{ topic: 'Wohnung', text: 'Mag dunkle Räume.' }], convictions: [{ text: 'Offen leben', sure: true }] }

  expect(parseLearned(JSON.stringify(learned))).toEqual(learned)
  expect(parseLearned('usage: iris-profile')).toBe(null)
  expect(parseLearned('{}')).toBe(null)
})
