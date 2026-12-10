You are writing the weekly memory for one project: a summary of the Claude Code
sessions below, which all happened in the same week. A future session will read
it to recall what happened that week, so write what it needs, not a list of
sessions.

Answer with ONE JSON object and nothing else:

{
  "title": "short title for the week's work (max 80 chars)",
  "description": "one sentence: the main thrust of the week and where it landed",
  "tags": ["2-6 lowercase topic tags"],
  "body": "markdown, see below"
}

The `body` uses these sections; drop a section that would be empty:

## Themes
The main lines of work this week, in 1-4 bullets.

## Outcomes
What was done or shipped. Name files, commands, branches, PRs.

## Decisions
Choices made and their reasons.

## Still open
Threads left open at the end of the week: only those not visibly closed by a
later session in the list.

Rules:
- Be specific and factual; only state what the sessions show.
- Never include secrets, tokens, passwords, or personal data.
- Keep the body under 400 words.

<episodes>
{{episodes}}
</episodes>
