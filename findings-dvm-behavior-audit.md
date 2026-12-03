# DVM In-Depth Behavior Audit — Findings

Branch: `restore-alerts` @ `40b973e`. Date: 2026-12-02.
Executed phase-by-phase with one subagent per phase, each writing discriminating
tests. Every HIGH/MEDIUM finding below was **independently re-verified against the
source and the live telliot-feeds 0.5.0 registry** before being written here.

Baseline: `53 passed, 2 skipped` (pre-audit). After 6 audit phases added 87
discriminating tests: **`140 passed, 2 skipped`** (2 skips = `test_demo.py` demo-only).

## Findings table

`phase | site | intended | actual | discriminated-by | verdict | severity`

| # | phase | site | intended | actual | discriminated-by | verdict | severity |
|---|---|---|---|---|---|---|---|---|
| 1 | 1 | data.py:540/568/589, :611/615; disputer.py:75/79 | prefixed vs unprefixed query-id forms agree under hexbytes 1.x | match (`feed_qid == query_id[2:]`); no divergence | test_audit_p1_hex_ids.py (4); existing `test_configured_feed_thresholds_applied_after_qid_match` | intended | — |
| 2 | 2 | config.py:111-117 | missing alrt/disp amount → `-c` confidence fallback | works | test_config.py; test_audit_p2_config.py | intended | — |
| 3 | 2 | config.py:125 (Thresholds data.py:96-101) | a negative amount skips only its own feed (fail-soft) | `ValueError` from `__post_init__` is uncaught (only AttributeError/TypeError/KeyError handled) → crashes the WHOLE config build → monitor outage | test_negative_alrt_amount_crashes_entire_config_build | **bug** | medium |
| 4 | 2 | config.py:111/116 | explicit `alrt_amount: 0` survives as a real threshold | `x if x else self.confidence` treats 0 as missing → silently replaced by `-c` | test_zero_alrt_amount_falls_back_to_confidence | **bug** | low |
| 5 | 2 | cli.py:199-206 | broken/empty config retries, no log spam | retries harmlessly but `logger.error` every poll (~500/h at 7s) | code review (no fork needed) | needs-decision | low |
| 6 | 3 | data.py:606-608 + get_query_from_data:471-477 | ALWAYS_ALERT_QUERY_TYPES short-circuit force-alerts AutopayAddresses/TellorOracleAddress | UNREACHABLE: neither legacy type is in `Registry.registry` (telliot-feeds 0.5.0), so `get_query_from_data` returns None at :532 and parse bails at :534 before :606; such reports are **dropped, not alerted** | test_always_alert_query_types_are_unreachable | **bug** | high |
| 7 | 3 | data.py:532 / get_query_from_data | malformed queryData → dropped with log, no crash | truncation raises `eth_abi` `DecodingError` (parent of InsufficientDataBytes/InvalidPointer), NOT `ValueError`; the `except ValueError` misses it → escapes parse, caught only by cli.py:250 broad except | test_malformed_querydata_raises_not_gracefully_dropped | discrepancy/bug | medium |
| 8 | 3 | data.py:560-604 | match loop picks intended feed | no `break` → duplicate query_id resolves silently to the LAST entry's thresholds | test_duplicate_query_id_later_entry_wins | needs-decision | medium |
| 9 | 3 | data.py:595-602 | non-SpotPrice else branch correct for every configured type | `get_source_from_data` indexes `DATAFEED_BUILDER_MAPPING[query_type]`; `Snapshot`(→SnapshotOracle) and `FileCIDQuery`(→FileCID) KeyError → matched report crashes parse | test_get_source_from_data_keyerror_for_snapshot_catalog_type | **bug** | medium |
| 10 | 4 | data.py:220-221 (and :124-125) | undecodable EVMCall value → `None` (unevaluated NEW VALUE) | returns `True` for a non-tuple reported value, skipping any trusted-value fetch → `disputable=True` on garbage | test_evmcall_non_tuple_reported_returns_true; test_is_disputable_true_for_undecodable_evmcall_value | **bug** (live-money) | high |
| 11 | 4 | data.py:144 vs :240 | one trusted snapshot per report | `is_alertable` and `is_disputable` each do their own `fetch_new_datapoint` → two prices can flip a value across a band | test_two_independent_fetches_can_flip_bands | race | low–medium |
| 12 | 4 | data.py:171/266, :184/279 | `>=` inclusive boundary (README "diff >= set %") | matches README; boundary inclusive at both alert and dispute | test_percentage_*_boundary_is_inclusive, test_range_boundary_is_inclusive | intended (see standing decision b) | — |
| 13 | 5 | discord.py:102 | only boot is fatal (missing webhook URL) | bot1 `.execute()` is unwrapped and runs FIRST every send; a mid-run network/parse failure propagates out of `start()`'s `while True`, killing the poll loop | test_bot1_failure_propagates | **bug** | high |
| 14 | 5 | discord.py:65-67 | all_values surfaces every report accurately | `all_values=True` ignores `alertable`; `alertable=None` labeled "DEVIANT (ALERTABLE)" instead of NEW VALUE | test_alert_routing_matrix[True-None-None-*] | needs-decision | low |
| 15 | 6 | disputer.py:58-232 | dispute() re-validates the value before spending | `dispute()` never inspects `new_report.value`; `beginDispute` never decodes value either → an undecodable EVMCall value reaches `beginDispute` once eligible | test_dispute_reaches_approve_despite_garbage_value | needs-decision (live-money) | high |
| 16 | 6 | disputer.py:281-311 | fee doubles per round, keyed keccak(qid,ts); cap at stake | replicates on-chain round-increment correctly (open_disputes+1 / vote_rounds+1; >4 → stake) | test_fee_*_round_matches_onchain_* | intended (fixed) | — |
| 17 | 6 | disputer.py:46 | mined revert never rebroadcast; unconfirmed resends | `status.ok or tx_receipt is not None` discriminates correctly (receipt presence is the signal) | test_submit_tx_with_retries_no_retry_on_revert vs transient | intended | — |

## Severity rationale (pressure-tested per repo convention)

Safeguards that actually bite, in order of relevance:

- **alerts-only mode** (`is_disputing=False`, the default/non-`-d` run): the single
  most effective safeguard. It neutralizes #10/#15 entirely, because cli.py:268
  (`if is_disputing and new_report.disputable`) never calls `dispute()`.
- **`meant_to_dispute` gate** (disputer.py:72/79): today it excludes the generic
  EVMCall template (all-None query) from `disputable_query_ids`, so #10/#15 are
  reachable only if an operator adds a *specific* (chainId+contractAddress+calldata)
  EVMCall entry. That turns #15 from "will dispute garbage" into "will dispute
  garbage only if you configured a specific EVMCall feed and the reported value is
  undecodable".
- **fee gate** (disputer.py:135) and **on-chain revert** ("no value at timestamp") are
  the last stops for #15; neither validates decodability.

Concrete risk picture:

- #10 + #15 (both "HIGH, live-money") are the same underlying defect viewed from
  threshold-eval and dispute-flow. Combined exposure = 0 under the shipped config +
  alerts-only mode, and rises to "unsolicited funded dispute on a value we could not
  decode" only in the specific-EVMCall + `-d` configuration.
- #13 (bot1 mid-run failure) affects alerts-only deployments too: a hard Discord
  network error mid-run (timeout/connection/JSON-parse, not a soft 404 "Unknown
  Webhook" which discord-webhook merely logs) kills the whole monitor with no restart.
- #6 (ALWAYS_ALERT dead code) is cheap-noise unreachable but loud in intent: the
  "VERY IMPORTANT DATA SUBMISSION" force-alert path does not exist for any live
  report type, so a TellorOracleAddress/AutopayAddresses submission is silently dropped.
- #3 (negative amount → total outage) is a config-time crash: executability impact is
  "monitor down" rather than "wrong alert", and it runs contrary to the repo's
  deliberate per-entry fail-soft design. #4 (0 fallback) and #5 (retry spam) are the
  low-severity config-quality siblings.

## Two standing decisions (not decided by the auditor)

- **(a) NEW VALUE alert volume.** The restored path surfaces every unevaluated report
  (trusted 0, fetch-fail, type-mismatch, unconfigured+uncataloged, undecodable) as
  "❗NEW VALUE❗" instead of dropping it. This is the intended behavior (decision #4),
  but the volume on busy chains has not been sized. Open: keep, or suppress
  `alertable=None` to display-only.
- **(b) `>=` at threshold.** Code and README both use inclusive `>=`, so a value
  sitting *exactly* at `alrt_amount` (or `disp_amount`) is flagged. This is what the
  README states, and the boundary tests lock it in. Open: confirm inclusive is desired
  for the **dispute** band specifically (a value exactly at the 75% line auto-disputes).

## Tests added (not yet committed — pending approval)

87 discriminating tests across six new files:
- `tests/test_audit_p1_hex_ids.py` (4)
- `tests/test_audit_p2_config.py` (7)
- `tests/test_audit_p3_parse.py` (13)
- `tests/test_audit_p4_thresholds.py` (13)
- `tests/test_audit_p5_routing.py` (42)
- `tests/test_audit_p6_dispute.py` (8)

Nothing has been committed or pushed. Existing test files were not modified.

## Phase 7 (live E2E) — COMPLETED 2026-12-02 21:29–21:50 UTC

Run live on Sepolia, alerts-only (`cli -w 15 -sc`, no `-d`). All three reports mined and
observed by the DVM's poll loop.

| step | action | DVM result | discriminates |
|---|---|---|---|
| 1 | start DVM | "Alerts sent!" (started_alert, bot1 real webhook) before any report | startup path |
| 2 | sepolia2 ETH/USD **+15%** (`0x506092f0…`) | `Alertable no ✔️ / Disputable no ✔️` — SILENT | **the fix**: pre-fix would alert at 0.1 default; post-fix silent at configured 0.25 |
| 3 | sepolia4 OETH/ETH normal (`0x38c02b5b…`) | `no ✔️ / no ✔️` — silent (unconfigured+cataged) | fallback evaluation path |
| 4 | sepolia2 ETH/USD **+30%** (`0xde73673f…`) | `yes ❗📲 / yes ❗📲` + "Alerts sent!" fired | deviant alert path |

Notes:
- The +30% report is both alertable and disputable in alerts-only mode (`disp=alrt=0.25`,
  decision #1), so `discord.alert` emits the "DISPUTABLE VALUE" header (disputable dominates
  `generate_alert_msg`), not "DEVIANT" — consistent with the intended decision, just worth
  noting the header text.
- Per-staker 15-min reporter lock was observed live: the first +30% attempt reverted with
  "Currently in reporter lock. Time left: 0:03:30". Spaced the retry past expiry.
- NEW VALUE (`alertable=None`) branch was not exercised live (no cheap uncataged custom
  type to report); it remains unit-covered (Phase 3 test_discord_sends_new_value_*,
  Phase 4 test_*_returns_none).
- DVM stopped after the run; `log.txt`/`table.csv` are gitignored (no repo pollution); only
  the 6 `tests/test_audit_pN_*.py` files are untracked.
