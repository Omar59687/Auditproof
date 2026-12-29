# AGENTS.md — Shared Engineering Rules for AuditProof

This repository is built by **two parallel threads** in a strict monorepo. Read this file before touching any code.

## 1. Strict Folder Ownership (No Collisions)

| Thread | Owns (Read/Write) | Read-Only | Never Modify |
| :--- | :--- | :--- | :--- |
| **Thread 1 (Backend + Evals)** | `backend/`, `evals/`, `docs/`, `data/` | `web/` | `web/**` |
| **Thread 2 (Auditor Web UI)** | `web/` | `docs/API_CONTRACT.md`, `docs/SPEC.md` | `backend/**`, `evals/**`, `data/**` |

- **Single Source of Truth:** `docs/API_CONTRACT.md` defines every endpoint, status code, and JSON schema. Neither thread may invent undocumented fields. If a field must change, update `docs/API_CONTRACT.md` first.

---

## 2. Core Engineering Discipline (Poteto + Ponytail)

1. **Evidence Before Confidence:**
   - Read the actual code and data before diagnosing or proposing changes.
   - Never claim a feature "works" based on type checks or code reading alone. Run the actual tests, CLI, or endpoint and observe the output.
2. **Strict TDD (Red → Green → Refactor):**
   - Write a failing test first (`pytest` for `backend/`, Vitest/Playwright for `web/`).
   - Prove the test fails for the right reason.
   - Write the minimum code needed to make it pass.
3. **Prove-It Debugging:**
   - Never patch symptoms or wrap broken code in broad `try/except` blocks.
   - Reproduce every bug with a minimal failing regression test first, then fix the root cause.
4. **Ponytail Rule (Anti-Over-Engineering / YAGNI):**
   - No premature abstractions, no heavy frameworks (no LangChain/LlamaIndex in `backend/`), no unused config flags.
   - Prefer Python standard library (`sqlite3`, `ast`, `json`, `pathlib`) before adding dependencies.
   - Never compromise on trust boundaries: input validation, AST math sandboxing, citation verification, and hard abstention are non-negotiable.

---

## 3. AuditProof Non-Negotiables (Domain Rules)

1. **Zero Mental Math:** The LLM is forbidden from computing financial ratios, sums, percentages, or differences in text. Every calculation must run through the AST-restricted Python math sandbox and include a verifiable `math_trace`.
2. **Zero Unverified Citations:** Every numeric claim must trace back to an exact `[doc_id, page, bbox, source_type]` or a verified sandbox output.
3. **Chart Honesty:** Anything extracted by a Vision-Language Model (`source_type: "chart_vlm"`) is tagged `INFERRED` / `AMBIGUOUS` and never treated as an exact audited table figure unless corroborated by a `table` or `text` source.
4. **Hard Abstention:** When evidence is missing, conflicting, or fails the Two-Stage Verification Gate, return `verdict: "ABSTAINED"` with what was checked—never guess.

---

## 4. Teaching & Mentorship Workflow (Matt Pocock `/teach` Style)

- Work in small vertical slices (one milestone at a time).
- Explain the **why** behind each design decision before writing code.
- Include short comprehension checks or targeted implementation tasks for the user before advancing milestones.
