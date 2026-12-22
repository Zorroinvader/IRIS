---
name: startIris
description: Start IRIS onboarding to create user profile for personalized interactions
---

# /startIris — IRIS Onboarding

Starts the IRIS onboarding flow to create a user profile for personalized LLM interactions.

## What This Does

IRIS (Knowledge & Interaction Manager) personalizes your LLM interactions by learning:
- Communication style preferences
- Tone and format preferences
- Professional boundaries
- Work context

This takes ~5 minutes (10 questions).

## Flow

1. Load the onboarding MCP tools (if not already available)
2. Call `start_onboarding(user_id)` (the server uses the system user, any value works)
3. Present the first question conversationally; show the options if there are any
4. After each answer call `store_answer(user_id, target_id, answer)`:
   - `target_id`: from the question
   - `answer`: `{"chosen_option": "<value>"}` for questions with options, else `{"answer": "<text>"}`
   - The reply contains `next_question`
5. Ask until `next_question` is empty, then call `complete_onboarding(user_id)`. Only if the
   user wants to stop earlier: `complete_onboarding(user_id, skip_remaining=true)`
6. Confirm with `get_context()` that the profile exists

## Example Interaction

```
User: /startIris

You: Let's set up your IRIS profile! This takes about 5 minutes.

First question: When you ask me to write an email, what tone do you prefer?
- Professional and formal
- Friendly but professional
- Casual and conversational
- Varies by recipient

User: Friendly but professional

You: [stores answer, gets next question...]
```

## Tools Required

Load these MCP tools via ToolSearch:
- `mcp__iris__start_onboarding`
- `mcp__iris__store_answer`
- `mcp__iris__get_next_question`
- `mcp__iris__complete_onboarding`
- `mcp__iris__get_context` (to verify profile after)

## If Profile Already Exists

Running the onboarding again replaces the profile. Single preferences are changed with
`apply_feedback_change`, or by hand in `~/.iris/data/profiles/<id>.json`.

## Notes

- The profile belongs to the current system user
- Onboarding state is saved between questions and resumes if interrupted
