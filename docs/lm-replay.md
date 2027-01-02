# Redacted offline repair verdict

This optional Python adapter is for independent reviewers. It reads a trusted
local store. It launches no agent, judge, model or patch. The existing
`verify` command, claim levels, history and exit codes are unchanged.

## Procedure

1. Keep the case directory, original recordings, outcomes and masking policy
   outside the candidate workspace. Review each criterion and the original
   evidence hash. Include at least one approved guard on a different trace.
   Before running either build, save `fixture_revision(config, case_id)`
   from `langreplay.lm_replay` in the independent review record.
2. Use non-production doubles. Store each replay via the usual replay API.
   Set the roles to `baseline` and `candidate` and the environment to
   `local` or `test`. Give both builds labels `base_commit` (full commit
   ID) and `fixture_revision`. The candidate alone also carries
   `patch_ref` (SHA-256 of the reviewed patch bytes, prefixed with
   `sha256:`). Derive these labels independently. A label supplied by the
   candidate is insufficient evidence of provenance.
3. Pass explicit run IDs from that store and the original pins to the adapter.

```python
from langreplay.lm_replay import export_verdict

verdict = export_verdict(
    config, store, case_id=case_id, fixture_revision=approved_revision,
    base_commit=base, patch_ref=patch_digest, baseline_id=before, candidate_id=after,
)
```

Only approved deterministic checks contribute. The baseline must reproduce
the original pattern of failed and passing criteria. All candidate checks
and every guard must pass. Guard evidence hashes must be identical across
the three traces. An unchanged failure, an already passing baseline or
control drift yields `fail`. A skipped check, unsupported judge, missing
guard, changed fixture or unmatched run yields `not_evaluated` with OS
verdict `uncertain`. A zero CLI exit code can coexist with uncertainty.

## Export boundary

For evaluated results the adapter emits only statuses, version, reviewed
pins and pseudonymous IDs. IDs use SHA-256 over stable JSON arrays
`["case", case_id]`, `["run", run_id]` and `[case_id, criterion_id]`.
Keep the mapping private. No titles, answers, criteria text, artifacts,
local paths or exception details are exported. If masking would change
an identifier, the adapter withholds the result.

The receiver must match the independent case, base, candidate, scope and
patch before using a result. A passing comparison confers no runtime,
publication or merge authority. Stop calling this adapter to roll back.
Run `python -m pytest -q tests/test_lm_replay_verdict.py` for the synthetic
recordings and negative controls.
