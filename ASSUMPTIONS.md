# Assumptions

- The application uses SQLite locally and stores sample invoice JSON alongside the generated PDFs; production can swap storage through `DATABASE_URL`.
- The compact implementation keeps the durable pipeline in a single SQLite schema while preserving the module boundaries from the build brief.
- LLM providers are optional. `AGENT_MODE=fallback` is the deterministic, offline-safe mode and is the default when no API key is configured.
- The sample invoice generator uses ReportLab when available and writes a readable placeholder PDF otherwise.
