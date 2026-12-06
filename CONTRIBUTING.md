# Contributing

All commit messages, pull request titles, and pull request descriptions must be in English. Product copy and project documentation may remain in Chinese.

## Commits

Follow [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/):

```text
<type>[optional scope][!]: <description>

[optional body]

[optional footers]
```

Use `feat` for a new feature and `fix` for a bug fix. Other supported types are `docs`, `refactor`, `test`, `ci`, `build`, `perf`, `style`, `chore`, and `revert`. A breaking change requires `!` or a `BREAKING CHANGE:` footer with a useful description.

Repository preferences: use lowercase types and scopes, an imperative description, and no final period in the subject. Aim for a subject of 72 characters or fewer as a readability practice. Explain the reason and material compatibility effects in the body when they are not clear from the diff.

```text
fix(assets): reject incomplete idempotency results

Require a complete persisted result so retries can replay the original
response while preserving SQL failure evidence and regression checks.
```

Keep each commit focused. Stage explicit paths and inspect the staged diff before committing. Do not rewrite published history merely to reword existing commit messages.

## Pull requests

Use a Conventional Commit title describing the final change. Keep the pull request description in English, leading with the concrete problem and resulting behavior, followed by relevant validation commands, observed results, and material limitations. For any check that failed or was not run, state that outcome and follow-up action accurately.

Use descriptive topic branches and verify the intended remote and base branch before pushing. Keep generated fixtures explicitly distinguishable in provenance metadata even when no visible UI watermark is rendered.

## Review and validation

Implement the change before validating it. Use incremental validation by default during active development, choosing checks that cover the modified modules and cross-boundary callers:

- Run the relevant backend test modules or cases, frontend checks, contract generation checks, formatting checks, and type checks affected by the change. When a change crosses the frontend/backend boundary, verify the live HTTP/storage/queue contract path against real services.
- Record the tested revision, covered behavior, exact commands, and actual outputs accurately. Never present mock responses, local runs, or configuration checks as production verification or expert field signoff.
- For documentation-only changes, verify accuracy against actual code, scripts, and internal links.
