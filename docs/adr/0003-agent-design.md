# 3. Agent design

- Status: **proposed — to be decided**
- Date: 2026-12-10

Open questions to settle before implementing `packages/agents`:

1. Orchestration: fixed pipeline with one agent per stage vs. a planner agent.
2. Split between LLM work and deterministic tools for each stage.
3. Tools per agent and their permissions (read-only vs. write).
4. Structured outputs and validation; retry policy when a check fails.
5. Human approval gates and how overrides re-trigger downstream stages.
6. State, persistence and live streaming of agent events.
7. Model choice per stage, cost and token limits, prompt-injection defences for uploaded files.
8. Evaluation set (Senus PLC, BLK Global PLC) and metrics.
