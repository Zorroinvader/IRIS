# Learning from Conversations

IRIS learns what the user wants to see, what they ask for next, and how they answer, and uses it in
later sessions. Code: `src/memory/habits.py`, `src/memory/chats.py`, `plugins/iris-status/hooks/`.

## The loop

1. **Use:** a session starts with the habits that have enough evidence.
2. **Observe:** after a substantial answer, the check of `iris-status` reads the user's messages:
   corrections, rephrased requests, follow-up questions, praise.
3. **Judge:** it also gets all known habits and reports which ones helped or missed.
4. **Update:** IRIS changes single entries by fixed rules. The next session starts with the result.

So the loop checks its own results. It improves the notes about the user, not the model or IRIS's code.

## Chats in the Claude app

Their notes (`iris-sync inbox`, see the README) are a second source. Once per session, `iris-status` lets
Claude read up to 30 new or changed notes next to the known habits, apart from the conversation. Every finding has to quote its note
word for word, and a new habit needs two chats. Notes marked private are left out unless the user shared them.
The device with the inbox learns, and the habits reach all devices.

Notes also show taste, interests and how the user thinks and decides (`cares_about`). A session starts with
the topics of these only; `get_context(query)` brings the sentences.

Old notes matter most for lasting convictions. Gaia keeps them as knowledge and does not turn a chat older
than 30 days into a Theia appointment or leftover task.

A change of mind in a newer note ends a habit at once. In two runs over 401 notes the model
confirmed again and again and never contradicted, even when asked to, so outdated plans stayed. So new
notes are followed by a review: one request compares each taste with the 12 latest notes on its topic
(a reflective step as in Bi-Mem).

A local model (qwen3.5:9b) was tried first and took single orders for habits.

## Convictions

Files named `_ueberzeugung_*.md` in the same folder each hold one conviction the user checked. No model reads
them; `src/memory/convictions.py` takes them over word for word. Only chats with the user's own or confirmed
words count, one chat alone is a candidate and not used, and `privat: ja` is left out. At most 3 are used for
a question, and only those about its topic. To delete one for good, delete its file.

## Rules, and the research behind them

| Rule | Why |
|------|-----|
| Habits are readable sentences with the kind of task they apply to; the user can see and delete them | CIPHER infers preferences per context as text, which works without training and stays editable ([Gao et al., NeurIPS 2024](https://arxiv.org/abs/2404.15269)) |
| Entries are changed one by one, with sessions for and against | Rewriting the whole context again and again loses details ([ACE, Zhang et al., ICLR 2026](https://arxiv.org/abs/2510.04618)) |
| A habit counts after two sessions, or at once if the user stated it. Several signals in one session count once | Implicit feedback is frequent but noisy: learning from it helped on short questions, not on complex ones ([Liu et al., EMNLP 2025](https://arxiv.org/abs/2507.23158)) |
| At most 4 habits per aspect, only where they fit the message; those of another project are left out | Assistants overuse memories even when they are not needed ([OP-Bench](https://arxiv.org/abs/2601.13722)) |
| Habits shape what is shown, never the judgment; no opinions or sensitive traits | User profiles caused the largest increase in agreeing too much ([Jain et al.](https://arxiv.org/abs/2509.12517)) |
| Tastes wait until a conversation is about their topic | In PersistBench, 18 models failed on a median of 53% of the cases where memories of another topic did not belong ([2602.01146](https://arxiv.org/abs/2602.01146)) |
| A short readable memory instead of whole histories | In PersonaMem-v2 a 2k-token memory reached 55%, with 16x fewer tokens than the full histories; frontier models got 37-48% on implicit preferences ([2512.06688](https://arxiv.org/abs/2512.06688)) |
| Findings from notes need a word-for-word quote | Errors grow when memories are summed up again and again ([Bi-Mem](https://arxiv.org/abs/2601.06490)); the quote as a check is our choice |
| As much against as for it: not used. Not seen for 120 days: not used | Preferences change |

The numbers (2 sessions, 4 habits, 12 tastes, 30 days, 120 days) are our choice, not taken from the papers.

## Limits

- Without the plugin, habits are only learned when the LLM calls `record_observations` itself.
- The check costs one extra model request per substantial answer, also when Claude already saved.
- Whether answers really get better is not measured yet. A first measure would be how often the user
  has to correct or ask again per session.

## See and delete

`/iris-profile` lists what came from chats in the Claude app. Ask "What has IRIS learned about me?" or "Forget that I ...". File: `~/.iris/data/habits/`.
Nothing is learned or used if the privacy answer does not allow storing.
