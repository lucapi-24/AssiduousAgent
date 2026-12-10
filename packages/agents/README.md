# agents

- `contracts.py`: pipeline stages and the input/output every stage shares.
- `llm.py`: the `StructuredLLM` boundary and its Claude implementation (structured outputs,
  refusal fallbacks, prompt caching). Agents never import the SDK directly.
- `ingestion/`: classify → triage → extract with the LLM, verify and reconcile in code.
- `testing.py`: `FakeLLM`, a scripted LLM for tests.

Design: `docs/adr/0003-agent-design.md`.
