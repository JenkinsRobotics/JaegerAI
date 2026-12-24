# Wave 4 Pilot 06 — 7-Day Software-Only Hermes Replacement Trial Kit

- **Scope:** Full 7-day daily-driver software trial of **Jaeger AI** as primary personal & engineering assistant (`software_hermes` track), keeping **Hermes completely intact as a zero-friction fallback**.
- **Registry Alignment:** Drives sustained operational proof (`sustained_proven` = 100%) across Categories **A–D** in `docs/requirements/master_registry.json` and converts every real fallback into a tracked requirement/blocker.
- **Trial Data Directory (outside repo):** `~/.jaeger/pilots/seven_day_hermes_trial/`
- **Golden Rule:** **Do NOT disable, uninstall, or destructively migrate Hermes before Day 7 passes.** Hermes stays running and available so any friction is captured honestly without interrupting real work.

---

## 1. Trial Ground Rules & Graduation Gate

1. **Jaeger-First Default:** Start every task (coding, debugging, research, daily planning, phone check-ins, personal ops, routines) in Jaeger first.
2. **Honest Fallback Logging:** Whenever Jaeger blocks, lags, misses a capability, produces a broken UI/render, or forces you to open Hermes instead, switch to Hermes immediately to finish your work—and log the exact fallback within 5 minutes using the template in Section 3.
3. **Zero Silent Metered Spillover:** Verify quota/model route daily; any unexpected metered API fallback is an automatic **P0** finding.
4. **Graduation Criteria (Day 7 Review):**
   - **0 P0 fallbacks** (data loss, secret leak, silent metered billing, unrecoverable crash, broken safety gate).
   - **0 unresolved P1 fallbacks** (core daily task impossible in Jaeger without Hermes).
   - **>= 90% of daily workflows completed end-to-end in Jaeger** across Days 5–7.
   - All `software_hermes` requirements in `docs/requirements/master_registry.json` exceed **80.0%** in both Implementation and Operational Readiness via `scripts/score_readiness.py`.

---

## 2. Read-Only Daily Health Check (Run Each Morning — Zero Mutations)

```bash
set -euo pipefail
DAY="${1:-day1}"
OUT="$HOME/.jaeger/pilots/seven_day_hermes_trial"
mkdir -p "$OUT"
KEY="$(cat "$HOME/.jaeger/run/gateway-client.key")"
TS="$(date -u +%Y%m%dT%H%M%SZ)"

# Read-only Gateway health, models billing check & readiness snapshot
curl -fsS -H "Authorization: Bearer $KEY" -H "X-Jaeger-Local-Key: $KEY" \
  http://127.0.0.1:33418/v1/health > "$OUT/${DAY}_health_${TS}.json"

curl -fsS -H "Authorization: Bearer $KEY" -H "X-Jaeger-Local-Key: $KEY" \
  http://127.0.0.1:33418/v1/models > "$OUT/${DAY}_models_${TS}.json"

"$HOME/.jaeger/venv/bin/python" -B scripts/score_readiness.py --json \
  > "$OUT/${DAY}_readiness_${TS}.json"

echo "[trial] Captured read-only snapshot for $DAY in $OUT"
```

---

## 3. Concrete 7-Day Daily Trial Protocol

| Day | Primary Focus | Minimum Tasks Exercised in Jaeger | Required Evidence |
|---|---|---|---|
| **Day 1** | **Core Coding & Workbench** | Multi-file edit with LSP diagnostics, git diff review in Nexus, terminal verification, slash commands | Session ID + 0 unverified edits |
| **Day 2** | **Mobile & Messaging Continuity** | Physical iPhone Wi-Fi ↔ cellular session continuation + `>=2` messaging channels (Pilot 01) | Phone screenshots + channel receipts |
| **Day 3** | **Model Switching & Long Context** | Switch between local oMLX and cloud subscription mid-session; survive at least 1 context compaction cleanly | Compaction receipt + 0 metered spillover |
| **Day 4** | **Personal Ops & Mail/PIM** | Morning briefing, Calendar/Reminders/Notes, Mail Steward sandboxed triage + undo, Finance/Travel query (Pilot 02) | Briefing text + ledger snapshot |
| **Day 5** | **Research, Knowledge & YouTube KB** | Deep web/doc research with citations, YouTube playlist KB retrieval (Pilot 03), project/memory recall from Days 1–4 | Cited answers from prior days' memory |
| **Day 6** | **Multi-Agent Delegation & Routines** | Delegate bounded parallel subagent tasks, steer/cancel mid-run, verify scheduled routine survives restart | Subagent receipts + restart recovery log |
| **Day 7** | **Full Unassisted Workday & Audit** | Run full normal day Jaeger-first; classify every fallback from Days 1–7 into `docs/requirements/master_registry.json` | Final 7-day scorecard + updated registry |

---

## 4. Structured Hermes Fallback Failure-Capture Log Template

Copy this file to `~/.jaeger/pilots/seven_day_hermes_trial/fallback_log.jsonl` (one JSON object per fallback) or keep a readable table in `~/.jaeger/pilots/seven_day_hermes_trial/fallback_log.md`.

### Markdown Log Table

```markdown
| Fallback ID | Timestamp (UTC) | Day | Surface (Nexus/iOS/Channel/CLI) | Task Attempted | Severity (P0/P1/P2/P3) | Root-Cause Category | What Failed in Jaeger | How Hermes Handled It | Repro Steps / Session ID | Mapped Registry ID |
|---|---|---|---|---|---|---|---|---|---|---|
| FB-001 | 2026-12-XXT00:00Z | Day 1 | Nexus | Example task | P1 | UI / Streaming | Exact symptom observed | What Hermes did instead | `session_id=...` | `B-06` (or `NEW`) |
```

### Structured JSONL Schema (for automated triage)

```json
{
  "fallback_id": "FB-001",
  "timestamp_utc": "2026-12-25T15:30:00Z",
  "day": 1,
  "surface": "nexus_web | hermes_ios | channel_telegram | channel_other | cli",
  "task_attempted": "Concise description of real task",
  "severity": "P0 | P1 | P2 | P3",
  "category": "A | B | C | D",
  "root_cause_bucket": "routing_quota | coding_tools | compaction_recovery | mobile_compat | messaging_channel | ui_rendering | mail_pim | personal_ops | knowledge_memory | subagents_routines | auth_security",
  "jaeger_symptom": "Exact observed failure, error message, or missing capability",
  "hermes_behavior": "Exact reason Hermes succeeded where Jaeger fell short",
  "session_id": "",
  "evidence_path": "~/.jaeger/pilots/seven_day_hermes_trial/FB-001.png",
  "mapped_registry_id": "B-02 or NEW"
}
```

### Severity Definitions

- **P0 (Stop-Ship):** Data loss, privacy/secret leak, silent metered billing, unapproved destructive side effect, or Gateway unrecoverable crash.
- **P1 (Hermes Blocker):** Required daily workflow could not be completed in Jaeger and forced fallback to Hermes.
- **P2 (Friction / Workaround):** Completed in Jaeger only after manual retry, reload, or awkward workaround.
- **P3 (Polish):** Minor UX paper cut that did not block completion.

---

## 5. Mandatory Conversion Rules: Fallback → `docs/requirements/master_registry.json`

Every logged fallback (`P0`, `P1`, or repeated `P2`) MUST be converted into `docs/requirements/master_registry.json` during the Day 7 triage (or immediately for `P0`) using these exact rules so nothing is forgotten across waves:

### Rule 1 — Existing Requirement Match
If the fallback maps to an existing requirement ID (e.g., `B-02`, `B-06`, `C-01`, `A-09`):
1. Append a concrete, dated blocker string to `remaining_blockers`:
   `"7-Day Trial FB-00X (<severity>): <concise root cause>"`
2. Apply **anti-inflation downgrade** if needed:
   - If `severity` is `P0` or `P1` and `maturity_ops` was `"live_verified"` or `"sustained_proven"`, downgrade `maturity_ops` to `"integration_tested"` until a regression test + live re-verification passes.
   - Set `owner_acceptance` to `"pending"` if it was `"accepted"`.
3. Never delete prior blockers that are still unresolved (`preserve_unfinished_across_waves: true`).

### Rule 2 — Brand-New Capability Gap (No Existing ID Matches)
Add a new entry to `requirements` in `docs/requirements/master_registry.json` conforming strictly to `jaeger-master-requirements/v1` (all 18 required fields validated by `scripts/score_readiness.py`):

```json
{
  "id": "B-12",
  "requirement": "<Clear user-facing capability gap exposed by FB-00X>",
  "source": "7-Day Hermes Replacement Trial (FB-00X)",
  "category": "B",
  "initiative": "hermes_parity_replacement",
  "qualification_track": "software_hermes",
  "priority": "critical",
  "weight": 8,
  "dependencies": ["A-01"],
  "workstream": "W4-Trial-Triage",
  "implementation_status": "not_started",
  "integration_status": "pending",
  "maturity_impl": "missing",
  "maturity_ops": "missing",
  "test_evidence": [],
  "runtime_verification": "",
  "owner_acceptance": "pending",
  "remaining_blockers": ["7-Day Trial FB-00X (P1): <exact failure description & repro>"]
}
```

### Rule 3 — Mandatory Validation & Dashboard Refresh After Every Update
After converting fallbacks into `docs/requirements/master_registry.json`, ALWAYS validate schema integrity, anti-inflation rules, dependency links, and recompute weighted readiness:

```bash
"$HOME/.jaeger/venv/bin/python" -B scripts/score_readiness.py \
  --registry docs/requirements/master_registry.json \
  --write-dashboard docs/vision-recovery/DASHBOARD.md
```

Any validation error (missing required field, `maturity_ops > maturity_impl`, or `live_verified` without `runtime_verification`) fails closed with a non-zero exit code.

---

## 6. Day 7 Sign-Off Summary Template

```markdown
## 7-Day Software-Only Hermes Replacement Trial — Owner Sign-Off
- **Trial Window:** YYYY-MM-DD to YYYY-MM-DD
- **Total Fallbacks Logged:** P0 = __ | P1 = __ | P2 = __ | P3 = __
- **Days 5–7 Jaeger-First Completion Rate:** __%
- **All P0/P1 Fallbacks Converted into `master_registry.json`:** [ ] Yes
- **`scripts/score_readiness.py` Validation:** [ ] Passed (`software_hermes` Impl __% / Ops __%)
- **Decision:** [ ] Ready to retire Hermes as primary  |  [ ] Keep Hermes fallback & execute targeted fix wave
```
