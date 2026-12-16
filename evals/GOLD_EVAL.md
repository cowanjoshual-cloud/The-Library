# Gold-standard memory eval — results

Mode: `paired — OpenRouter meta/muse-ember-1.1:free as answering + judge model (local brain :8888 down)` · Cases: 25

| case | category | injected/keyword coverage | judge OFF → ON |
|---|---|---|---|
| gold-ant-e-chassis | change_of_mind | 0.00 → 0.00 | 5 sources |
| gold-ant-e-deadline | temporal_state | 0.00 → 0.00 | 5 sources |
| gold-letterbox-grouping | change_of_mind | 0.00 → 0.00 | 5 sources |
| gold-kokoro-blend | config_debug | 0.00 → 0.00 | 5 sources |
| gold-bluegreen-mount-fix | config_debug | 0.00 → 0.00 | 5 sources |
| gold-bwrap-apparmor | config_debug | 0.00 → 0.00 | 5 sources |
| gold-review-limit-rootcause | config_debug | 0.00 → 0.00 | 5 sources |
| gold-brain-failover-chain | temporal_state | 0.00 → 0.00 | 5 sources |
| gold-transparency-rootcause | config_debug | 0.00 → 0.00 | 5 sources |
| gold-inner-lane | deprecated | 0.00 → 0.00 | 5 sources |
| gold-studio-ignores-models | config_debug | 0.00 → 0.00 | 5 sources |
| gold-wrong-env-name | config_debug | 0.00 → 0.00 | 5 sources |
| gold-home-service-launch | config_debug | 0.00 → 0.00 | 5 sources |
| gold-home-studio-tunnel | config_debug | 0.00 → 0.00 | 5 sources |
| gold-401-flap | config_debug | 0.00 → 0.00 | 5 sources |
| gold-thinking-suppressor | config_debug | 0.00 → 0.00 | 5 sources |
| gold-workstation-model-switch | change_of_mind | 0.00 → 0.00 | 5 sources |
| gold-kindi-failure | temporal_state | 0.00 → 0.00 | 5 sources |
| gold-memory-cycle-probe | superseded_claim | 0.00 → 0.00 | 5 sources |
| gold-general-bucket-split | temporal_state | 0.00 → 0.00 | 5 sources |
| gold-mesh-room-stop | config_debug | 0.00 → 0.00 | 5 sources |
| gold-morning-letter-timers | config_debug | 0.00 → 0.00 | 5 sources |
| gold-gpu-lease-pause | deprecated | 0.00 → 0.50 | 5 sources |
| gold-instance-lock | config_debug | 0.00 → 0.00 | 5 sources |
| gold-home-piper-fallback | deprecated | 0.00 → 0.00 | 5 sources |

## Summary

```json
{
  "cases": 25,
  "dry_injected_coverage_mean": 0.038,
  "keyword_off_mean": 0.051,
  "keyword_on_mean": 0.201,
  "judge_off_mean": 0.0,
  "judge_on_mean": 0.02,
  "judge_off_hallucinations": 0,
  "judge_on_hallucinations": 6,
  "judge_errors": 0
}
```

## Method notes (2026-12-14 run)

- Raw per-case answers + judge verdicts:
  `~/.hermes/library-upgrades/gold-paired-full.json` (batches gold-paired-1/2.json);
  dry retrieval run: `gold-dry-20261214.json`.
- The live concierge work lane queues onto the Librarian brain (:8888 was
  unreachable — kindi 1.1.0 rc=1), so this run injects the same channels the
  live path uses (ledger.search claims + memory.recall folios) into identical
  prompts for both arms. Re-run with `GOLD_EVAL_BASE_URL=http://127.0.0.1:8888/v1`
  once the brain lane is restored for the local-model numbers.
- Same model answered and judged (Ember free); judge empty-content flakes were
  retried from saved answers — final: 25/25 judged, 0 judge errors.
- Keyword coverage is a naive substring score and overstates ON: most ON hits
  are negated abstentions ("no folio discusses X") mentioning the terms.
  The judge scores are the real numbers: OFF 0.00, ON 0.02 (one case at 0.5).

## What the numbers mean

Memory ON gains ~nothing on real project-history questions because (1) the
queue-era history (Letterbox, Kokoro, Blue/Green fixes, ANT-E decisions…)
was never captured into folios or the typed ledger — it lives in TASKS.md,
INFRASTRUCTURE.md, and the vault, which recall does not index; and (2)
folio recall returns its top-5 regardless of relevance (bitcoin-price folios
surface for config questions), so the ON context is mostly noise the model
correctly abstains over. ON also hallucinated specifics in 6/25 cases vs 0/25
OFF — irrelevant injected folios get cited as if relevant. These two gaps are
what the remaining 8b items (sleep-time capture option — as a Librarian
option, hybrid retrieval, contextual headers, Tier-1 core block) must close;
re-run this eval after each.
