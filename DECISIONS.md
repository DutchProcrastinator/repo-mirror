# Decisions

- One central repository instead of a workflow in every repository: one place for tokens, new repositories included automatically. Cost: mirrors can lag up to a day.
- GitLab only. Codeberg's terms (July 2026 vote) bar projects that mostly consist of AI-generated code.
- Push only branches and tags: `git push --mirror` would also send GitHub's `refs/pull/*`, which are rejected.
- Only repositories whose description starts with the mirror marker are overwritten.
