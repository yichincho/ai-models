# ai-models

Shared model list (`models.json`), probe script, and reusable Kotlin AI client used by yichincho's apps.

- Any request about checking, adding or replacing models: follow `.claude/skills/ai-model-check/SKILL.md`.
- `models.json` is read live by apps at `https://raw.githubusercontent.com/yichincho/ai-models/main/models.json`.
  Keep `schemaVersion: 1` fields compatible; adding fields is fine, renaming or removing them breaks apps.
- Real probing runs in GitHub Actions (`probe.yml`) with repo secrets; this container usually cannot reach the providers.
- Tests: `python3 -m unittest discover tests` and `./gradlew :kotlin:test`. Run both before pushing.
- User-facing text (README, error messages) is Traditional Chinese (Taiwan).
