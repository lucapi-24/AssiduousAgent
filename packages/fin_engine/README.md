# fin_engine

**Deterministic** financial engine. Statements, forecasts and scenarios are computed here, never
inside an LLM. No external dependencies, `Decimal` throughout, and every accounting rule is
covered by tests.

Current state: base statement types and integrity checks (balance sheet balances, cash reconciles).
