# Assumptions

- The application uses one SQLite database at `api/resolveai.db`; `DATABASE_URL` is not currently supported.
- The compact implementation keeps the durable pipeline in a single SQLite schema while preserving the module boundaries from the build brief.
- LLM providers are optional. `AGENT_MODE=fallback` is the deterministic, offline-safe mode and is the default when no API key is configured.
- The sample invoice generator uses ReportLab when available and writes a readable placeholder PDF otherwise.
