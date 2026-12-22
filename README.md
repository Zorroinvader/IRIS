# IRIS

An MCP server that gives AI assistants a memory of the person they work with: profile, projects, decisions and working habits. Any assistant that speaks the [Model Context Protocol](https://modelcontextprotocol.io) can use it, so the knowledge belongs to the user and not to one tool.

![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue) ![Protocol: MCP](https://img.shields.io/badge/protocol-MCP-black)

## The system

IRIS is one of three parts, each with a single job:

| Part | Job | Runs on |
|---|---|---|
| **IRIS** | Knows the user and talks to the AI assistant | Every device |
| **[Gaia](https://github.com/Zorroinvader/Gaia)** | Keeps all devices in step and searches by meaning | A home server |
| **[Theia](https://github.com/Zorroinvader/Theia-Launcher)** | Shows projects, inbox and planner | Mac and iPhone |

## Architecture

```mermaid
flowchart TB
    AI["AI assistant<br/>Claude Code and other MCP clients"]

    subgraph device["IRIS on every device"]
        HOOKS["Session hooks<br/>project detection, current state"]
        MCP["MCP server"]
        CTX["Context<br/>profile, habits, memory"]
        MEM["Project memory<br/>summaries, decisions, open items"]
        LEARN["Learning<br/>observations, feedback"]
        CHECK["Draft check<br/>rules for tone and format"]
        FILES[("Local files<br/>readable JSON")]
        BM25["Word search BM25<br/>fallback when offline"]
        SYNC["Sync service<br/>runs in the background"]
    end

    GAIA["Gaia<br/>PostgreSQL, hybrid search, local LLMs"]
    THEIA["Theia<br/>launcher, inbox, planner"]

    AI <-->|"MCP tools"| MCP
    HOOKS -->|"state at session start"| AI
    MCP --> CTX & MEM & LEARN & CHECK
    CTX & MEM & LEARN --> FILES
    HOOKS --> FILES
    CTX -->|"search, 1st choice"| GAIA
    CTX -.->|"Gaia offline"| BM25
    BM25 --> FILES
    FILES <--> SYNC
    SYNC <-->|"HTTP, one token per device"| GAIA
    GAIA <-->|"suggestions and decisions"| THEIA
```

## What happens during a session

```mermaid
sequenceDiagram
    actor U as User
    participant A as AI assistant
    participant I as IRIS
    participant G as Gaia

    A->>I: Session starts (hook)
    I-->>A: Project, last state, open items, habits
    U->>A: Asks a question
    A->>I: get_context(question)
    I->>G: Search the memory of all devices
    alt Gaia is reachable
        G-->>I: Entries that help
    else Gaia is offline
        I->>I: Word search in local files
    end
    I-->>A: Profile, habits and matching entries
    A-->>U: Answer
    A->>I: save_session_summary(...)
    I->>I: Write to local files
    I-)G: Sync in the background
```

## Design decisions

- **Local first.** IRIS always works with files on the device. If the server is off, changes wait until the next sync and nothing blocks the user.
- **The model observes, fixed rules decide.** An LLM reports what it noticed about the user. Whether that becomes a habit is decided by rules with counters for and against, so a single observation changes nothing.
- **Little context instead of everything.** Only entries that help with the question are loaded. Tastes and interests appear at session start as topics only, so they do not leak into unrelated answers.
- **Memory is data, not instructions.** Stored notes are marked as such before an assistant sees them.
- **Consent first.** Without a completed profile or permission to store content, nothing is saved.

## Getting started

Requires Python 3.11 or newer and [uv](https://docs.astral.sh/uv/). IRIS works on its own; Gaia is only needed for several devices and search by meaning.

```bash
git clone https://github.com/Zorroinvader/IRIS.git && cd IRIS
uv tool install --editable .
claude mcp add --scope user iris -- iris-server
```

Restart Claude Code inside the folder and run `/startIris`. About ten questions create your profile in `~/.iris`.

To connect Gaia, create a device token there and run `iris-sync setup <url> <device>`, then `iris-sync install`.

<details>
<summary>Session memory: detect projects and load the last state automatically</summary>

Add the hooks to `~/.claude/settings.json`:

```json
{
  "hooks": {
    "SessionStart": [{ "hooks": [{ "type": "command", "command": "iris-session", "timeout": 15 }] }],
    "UserPromptSubmit": [{ "hooks": [{ "type": "command", "command": "iris-session", "timeout": 15 }] }],
    "Stop": [{ "hooks": [{ "type": "command", "command": "iris-session", "timeout": 15 }] }],
    "SessionEnd": [{ "hooks": [{ "type": "command", "command": "iris-session", "timeout": 15 }] }]
  }
}
```

</details>

## MCP tools

| Group | Tools |
|---|---|
| Context | `get_context`, `get_history`, `query_project_context`, `get_project_signals` |
| Memory | `save_session_summary`, `update_project_context`, `resolve_open_item`, `log_output` |
| Learning | `record_observations`, `get_feedback_categories`, `apply_feedback_change` |
| Validation | `check_draft`, `validate_fresh_context` |
| Onboarding | `start_onboarding`, `get_next_question`, `store_answer`, `complete_onboarding` |

## Project structure

| Path | Purpose |
|---|---|
| `src/server.py` | MCP server and tool routing |
| `src/session.py` | Session hooks and project detection |
| `src/memory/`, `src/history.py` | Summaries, habits, convictions and timeline |
| `src/onboarding/`, `src/profile/` | Questions and user profile |
| `src/retrieval/`, `src/storage/` | Local files and word search |
| `src/sync/` | Sync with Gaia |
| `src/validation/` | Checks for drafts |
| `plugins/` | Claude Code plugins: status line and profile view |

How IRIS learns from conversations is described in [docs/learning_from_conversations.md](docs/learning_from_conversations.md).

## Tests

```bash
uv run pytest
```

## Built with

Python, the MCP SDK, Pydantic and SQLite for the sync state.

## License

No license has been chosen yet. You are welcome to read the code; please ask before reusing it.
