# fin_engine

**Deterministic** financial engine. Statements, forecasts and scenarios are computed here, never
inside an LLM. No external dependencies, `Decimal` throughout, and every accounting rule is
covered by tests.

- `historicals.py`: integrated 3-year statements from reported figures (identities, derived
  lines, visible plugs, checks, overrides).
- `kpis.py`: corporate finance metrics from the historicals.
- `drivers.py`: baseline forecast drivers with their sources, document values and overrides.
- `statements.py`, `checks.py`: base statement types and integrity checks.
