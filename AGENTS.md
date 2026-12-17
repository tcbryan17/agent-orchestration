# Repository instructions

## Subagent routing

| Task | First pass | Review |
|---|---|---|
| Coding across multiple parts of a very large repository | Delegate bounded implementation tasks to Terra. | Have Sol review the resulting changes and verification. |
| Routine coding in a straightforward monorepo | Implement with the primary model. | Have Sol review the result. |
| Simple fetches, internet searches, or targeted checks of related repositories | Use Luna. Ask for only the needed facts and source links. | Have Sol verify the findings against the relevant sources. |

Use Sol for implementation or rework when an initial coding pass looks incorrect or the
code quality is poor. Keep delegation and review scoped to the specific question or diff to
save time, tokens, and cost.

## Repository scope

- Consult the portfolio website repository only when the task needs it. Inspect the relevant
  files or sections and avoid scanning the whole repository.
- Carry these rules into any new `AGENT.md` or `AGENTS.md` in this repository. See
  [CLAUDE.md](CLAUDE.md) for project workflow, secrets handling, and verification commands.
