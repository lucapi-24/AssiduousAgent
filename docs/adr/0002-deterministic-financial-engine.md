# 2. Numbers come from a deterministic engine, not from the LLM

- Status: accepted
- Date: 2026-12-10

## Context

The brief requires statements that tie and balance and a cash flow that reconciles. LLMs are
good at reading documents and explaining results, but unreliable at arithmetic.

## Decision

`packages/fin_engine` computes every statement, KPI, forecast and scenario from structured
inputs (historical figures and drivers). It is pure Python, uses `Decimal`, has no LLM
dependency and is covered by unit and property-based tests. Agents may only *propose* inputs
(extracted figures, assumptions with citations); the engine turns them into numbers and the
integrity checks (`balance_sheet_balances`, `cash_reconciles`, ...) gate each stage.

## Consequences

Results are reproducible and testable. Agent quality is measured on extraction and reasoning,
not on maths.
