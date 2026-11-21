# Stage 12 Wave 2 — Two-step integration plan

Schema: `wilvor.ai.stage12.two_step_preflight.v1`

Status: preparation only. This document does not implement two-step execution. `assess_two_step_preflight` does not admit a dependent proof, consume a grant, read a table, or dispatch a specialist. `two_step_execution_completed` stays false.

Branch observed: `ai/stage12-w2-f-multistep`. Membership methods are present. Retained-member ingress methods are absent. `Stage12IntegrationHost.run_nonproduction_multistep` still seals one invocation.

## 1. Current readiness

A candidate with one retained `AUTHORIZED_PLAN`, two original Live Ops invocation objects, a valid dependency, distinct identities, and the wired aircraft read can pass the structural checks in `functions/shared/wilvor_ai/stage12_two_step_preflight.py`. That candidate stays blocked.

| Check | Present state |
| --- | --- |
| `MasterPlanningSessionRegistry.associate_plan_invocations` | Present. Retains original objects by `is`. Does not set `selected_invocation`. |
| `MasterPlanningSessionRegistry.retained_plan_invocations` | Present. Returns those objects in plan order. |
| `NonproductionIngressPolicyPort.bind_retained_member` | Absent. |
| `Sprint3CIngressPrincipalPort.evaluate_retained_member` | Absent. |
| `Stage12IngressPrincipalPort.evaluate_retained_member` | Absent. |
| Host call to those methods | Absent. `run_nonproduction_multistep`, `_evaluate`, `_bind_ingress`, and `Stage12MultiStepCoordinator.present_invocation` do not call them. |
| `two_step_execution_completed` | False. The preflight assessment rejects a true value. |
| Production authority | Denied. The closed issuers still raise. |

`integration_prerequisites_met` becomes true only when every structural check passes and all three retained-member methods are real functions on the shipping classes. A caller flag, a patched-in function from another module, an alias of `evaluate` or `bind`, or a body that only forwards to `evaluate` / `bind` does not pass. The probe is `retained_member_callable_is_independent`.

The probe does not call the new methods. A call for the dependent step would admit a proof before the prerequisite's native run. Section 19.4 forbids that. Signature, defining module, and attribute calls are the check that can run before Agent A merges.

`host_still_seals_one_invocation` remains a blocker until `run_nonproduction_multistep` calls `evaluate_retained_member`. Membership plus a passing ingress probe is the signal that the host edit may start. It is not a completed two-step run.

## 2. Missing interfaces

Add these methods in the modules section 19.2 names. Do not change the listed legacy methods.

`NonproductionIngressPolicyPort.bind_retained_member(self, *, manifest: ServerOwnedGatewayManifest, event: object, host_identity: IndependentlyHostAuthenticatedIdentityInput, registry: MasterPlanningSessionRegistry, planning_record: MasterPlanningSessionRecord, invocation: MasterInvocationAuthorization, server: ServerPolicyInputs, evaluation_epoch: int, lambda_context: object | None = None, trusted: object | None = None, policy_step: MasterRouteStepPlan | None = None, policy_invocation: MasterInvocationAuthorization | None = None, envelope_overrides: Mapping[str, object] | None = None) -> NonproductionIdentityPolicyBinding`

Same keyword parameters as `NonproductionIngressPolicyPort.bind`. Call `registry.retained_plan_invocations(planning_record)` and accept `invocation` only when `invocation is` one of those objects and `invocation is step.invocation` on the retained plan. Do not call `associate_invocation` or `_selected_invocation`. An unretained plan member raises `invocation_not_retained`. The binding stays `NONPRODUCTION`, `redeemable=False`, public decision `DENY`, `authority_origin=NOT_ESTABLISHED`, `execution_authority=DENIED`, and `production_authority=DENIED`.

`Sprint3CIngressPrincipalPort.evaluate_retained_member` takes the same keyword parameters as `Sprint3CIngressPrincipalPort.evaluate` and returns `Sprint3CIngressPrincipalResult`. Those parameters are `manifest`, `event`, `host_identity`, `registry`, `planning_record`, `invocation`, `server`, `evaluation_epoch`, `operator_controls`, `lambda_context`, `trusted`, `claimed_principal`, `policy_step`, `policy_invocation`, and `envelope_overrides`. The body calls `self._inner.bind_retained_member` instead of `self._inner.bind`. Keep the closed-flag checks, untrusted-event classification, and `present_again`.

`Stage12IngressPrincipalPort.evaluate_retained_member` takes the same keyword parameters as `Stage12IngressPrincipalPort.evaluate` and returns `Stage12IngressPrincipalResult`. Those parameters are the Sprint 3C list plus `browser_ids` and `client_subject`. Keep `_require_same_request`, browser-id rejection, client-subject rejection, and `_confirm_public_deny`. Then call `self._inner.evaluate_retained_member`. Do not call `self._inner.evaluate`.

Leave these unchanged: `associate_invocation`, `selected_invocation`, `bind`, both existing `evaluate` methods, `admit`, `present`, and `lifecycle`.

## 3. Supported two-step scenario

Both steps are Live Ops. The second depends on the first.

| Step | Specialist | Tool | Resource | Argument |
| --- | --- | --- | --- | --- |
| `live-1` | `LIVE_OPS` / `ANSWER` | `get_aircraft_operational_context` | `aircraft` `GET_ITEM` | `aircraft_id=AC1` |
| `live-2` | `LIVE_OPS` / `ANSWER`, `depends_on=("live-1",)` | `get_aircraft_operational_context` | `aircraft` `GET_ITEM` | `aircraft_id=AC2` |

`describe_live_ops_tool_support("get_aircraft_operational_context")` returns `None`. That is the only Live Ops tool `Stage12LiveOpsToolAdapter.invoke` will read. The resource scope is `aircraft:GET_ITEM` (`WIRED_RESOURCE_SCOPE`).

No additional tool support is required for this pair. Each step gets its own `Stage12LiveOpsToolAdapter` and its own consumed attempt. The adapter executes one read per attempt.

These tools are allowlisted and are not executable through the current adapter. A step that names one fails the preflight with the code `describe_live_ops_tool_support` returns:

| Tool | Why the adapter refuses it |
| --- | --- |
| `search_current_hazards` | `multi_resource_tool` |
| `search_current_impacts` | `multi_resource_tool` |
| `search_current_encounters` | `multi_resource_tool` |
| `get_hazard_operational_context` | `tool_not_wired` (`hazards:GET_ITEM`) |
| `get_airport_operational_context` | `multi_resource_tool` |
| `find_aircraft_by_callsign` | `tool_not_wired` (`aircraft:QUERY`) |
| `get_observed_network_state` | `unbounded_population` |

Do not add a SIGMET intersection tool, a second specialist framework, or a path through `execute_historical_native`, `execute_sprint5_historical_athena`, `execute_decision_native`, or `execute_sprint4_decision_live`. Historical and Decision steps stay on the B2 readiness stops. A readiness stop is not a native completion.

The offline client key is the `aircraft_id` string, without case folding (`_key_token`). Put `("aircraft", "AC1")` and `("aircraft", "AC2")` in `bind_offline_aws_read_client(get_items=...)`. The existing helper `_aircraft_client` stores `ac1` while `_success_script` asks for `AC1`; a two-step test that needs an observed page per aircraft should use the same string in the script and the map.

`_argument_failure` rejects an empty aircraft id and any value containing `*`, an ARN, or `:table/`. The second step's population is the second aircraft, not a wildcard and not the first step's id.

## 4. Future call sequence

Edit only `stage12_multistep_orchestration.py` and `stage12_integration_host.py` for the host side, plus Agent A's three ingress modules. Do not edit `stage12_grant_ledger.py`, the native specialist, or Terraform.

Keep `SHARED_CONTRACT_BLOCKER` and `Stage12MultiStepResult.__post_init__` as they are. The result still requires that exact blocker string, `claims_admitted=False`, `plan_coverage_complete=False`, and `production_grant_issued=False`. Completion is `two_step_execution_completed`, which the result already sets only when at least two steps are `COMPLETED`, `native_live_ops_invoked`, and have distinct grant keys and invocation ids.

`run_nonproduction_live_ops` stays on `evaluate` and `bind`. A two-step plan passed to that method still stops at `ingress_binds_one_selected_invocation`.

### 4.1 Retain membership before any admission

Inside `Stage12IntegrationHost.run_nonproduction_multistep`, after `coordinator.retained_plan` and `coordinator.order`:

```text
registry.associate_plan_invocations(
    record,
    tuple(step.invocation for step in plan.steps),
)
```

Use the invocation objects already on `plan.steps`. Do not call `associate_invocation` for the second step. Do not call `present_invocation` for the second step; that method is `associate_invocation`.

### 4.2 Per step, in `execution_order`

For each `step_id` in `order`:

1. If any `step.depends_on` entry is not a `COMPLETED` step with `native_live_ops_invoked` under this same plan, record `BLOCKED_DEPENDENCY` and continue. Do not call `evaluate_retained_member`, `bind_retained_member`, `consume_local_grant`, `Stage12ScopedRead.execute`, or `Stage12SpecialistOrchestrator.execute` for that step. A failed, canceled, stale, expired, or readiness-stopped prerequisite takes this branch.

2. Re-read membership. `registry.state(record)` must be `MasterPlanningSessionState.OPEN`. `registry.require_retained_plan(record, plan) is plan`. `step.invocation is` one of `registry.retained_plan_invocations(record)`. These methods take the registry lock and release it. If any check fails, do not admit and do not consume.

3. Admit one step. Build the same keyword mapping `_evaluate` builds today (`registry`, `planning_record`, `invocation=step.invocation`, plus the host material). Call `port.evaluate_retained_member(**values)` instead of `port.evaluate(**values)`. Keep the DENY checks already in `_evaluate`: `policy_decision is DENY`, `authority_origin is NOT_ESTABLISHED`, and `grant_eligible`, `execution_permitted`, and `production_principal` are false.

4. Re-read membership again with the same three calls as step 2. If the session was closed or invalidated after `admit`, do not consume. Leave the proof consumed on the port. Do not clear `_proofs` or `_consumed`.

5. Consume that step only, through the existing `_consume_step(ingress, step, tool_name="get_aircraft_operational_context", foreign_master_request_id=None, foreign_planning_session_id=None)`. That method already does, in order:
   - `boundary.issue_from_policy(ingress.recorded_deny_handoff)` — a DENY record, not a grant
   - `bind_recorded_deny_identity(ingress.recorded_deny_handoff)`
   - `MasterExecutionGrantEnvelope` with `idempotency_key=f"grant-{planning_session_id}-{step.step_id}"`, `step_id`, `invocation_id`, and `principal_ref` from that handoff
   - `issuer.seal_principal(handoff.principal_ref)`
   - `issuer.issue(issuer.prepare(envelope, principal))`
   - `boundary.consume_local_grant(grant, envelope=envelope, principal=principal, identity=identity, owner_id=owner_id, now_utc=now_utc, lease_seconds=lease_seconds)`
   - `ledger_envelope_from_grant(envelope, principal_ref=handoff.principal_ref)`
   - `authority_from_durable_attempt(...)` only when the disposition is `NEWLY_CONSUMED`

   The ledger sort key remains `{invocation_id}#{purpose}`. Nonce, attempt token, and fence epoch come from that consume. Do not copy them from the previous step.

6. Dispatch that step only. `_bind_live_ops_runtime` installs Agent C only when the sealed tuple contains exactly one Live Ops attempt:

```text
if len(live) != 1 or live[0].attempt is None:
    return live_ops_runtime, None
```

Pass `(sealed,)`, not the accumulated attempts. The adapter is constructed as `Stage12LiveOpsToolAdapter(attempt, read_client, now_utc=..., observation_utc=..., evaluation_utc=..., population_entity_ids=..., region_scope=..., callsign_aircraft_ids=..., cancelled=live_ops_runtime.cancelled)`. `replace(live_ops_runtime, handlers=adapter.handlers())` installs `invoke` for this attempt. Build a new adapter for the next attempt. The adapter spends itself after one read.

Then call the existing `_dispatch((sealed,), runtime, decision_catalog, now_utc=self._now_utc, stale=False, selected_step_id=step.step_id)`.

`_dispatch` puts `sealed.authority` in `authorities[step.step_id]` and calls:

```text
Stage12SpecialistOrchestrator.execute(
    now_utc=now_utc,
    authorities={step.step_id: authority},
    live_ops_runtime=runtime,
    decision_catalog=decision_catalog,
    selected_step_id=step.step_id,
)
```

`execute`'s `selected_step_id` default is `None`, and `_selected_steps` then returns every plan step. Do not use that default while more than one authority exists. Do not pass both authorities in one `execute` call.

`_execute_live_ops` calls `Sprint3CNativeSpecialistOrchestrator.execute_live_ops(step.invocation, binding, authority, runtime, now_utc=now_utc)`. That method calls `LiveOpsSpecialist.run(bridge.request, trusted)` with `LiveOpsRunRequest` and `LiveOpsTrustedContext`. The handler for `get_aircraft_operational_context` calls `Stage12ScopedRead.execute(attempt, request, host, tool_call_id=call.tool_call_id, action_id=f"action-{attempt.step_id}", expected_owner_id=attempt.owner_id, expected_attempt_token=attempt.attempt_token, expected_fence_epoch=attempt.fence_epoch, expected_grant_nonce=attempt.grant_nonce, cancellation=...)`.

7. Reconcile that step's original objects. The existing `_join` already calls, per outcome:

```text
reconcile_stage12_evidence(
    Stage12EvidenceReconciliationRequest(
        authorization=step.invocation,
        consumed_attempt=sealed.attempt,
        receipt=read.receipt,
        native_artifact=outcome.live_ops.mapped,
        native_live_ops=outcome.live_ops.native_result,
        live_ops_sources=outcome.live_ops.admission_sources,
        expected_tool_call_id=adaptation.tool_call_id,
        caller_region_text=...,
        caller_risk_label=...,
        caller_impact_count=...,
        caller_verified_zero=...,
    )
)
```

`authorization` must be the original `step.invocation`, compared by `is`. Keep both reconciliations. Do not attach step 1's receipt to step 2.

8. After both native runs, render once:

```text
build_stage12_response_bundle(context, plan, evidence_inputs, ())
compose_stage12_grounded_response(bundle, proposed_claims=proposed_claims, provenance=provenance)
```

`compose_stage12_grounded_response` keeps `claims_admitted` false. `promote_stage12_claim_to_production` still raises `operational_claim_not_admitted`. `MasterSourceAuthenticity` stays `NOT_ESTABLISHED`. Do not infer a count, a verified zero, a SIGMET impact, or LOW risk from either receipt.

9. Set `two_step_execution_completed` only with the expression already in `run_nonproduction_multistep`: at least two steps are `COMPLETED`, `native_live_ops_invoked`, and have distinct `grant_idempotency_key` values and invocation ids. Two grant objects, two scheduled steps, or a blocked second step leave it false.

Remove the `sealed_one` branch that calls `_evaluate` and records `BLOCKED_AUTHORIZATION` on `wrong_invocation` / `multiple_invocations_rejected`. That branch is the current correct behavior and stays correct until `evaluate_retained_member` exists.

### 4.3 What the second step must not receive early

`live-2` gets no `evaluate_retained_member`, no `consume_local_grant`, and no `execute` until `live-1` has a native `LiveOpsSpecialist.run` completion on this plan. Dependency output is data. It is not a proof, a grant, or a dispatch permit. The preflight rejects `authority_before_prerequisite=True`.

## 5. Fixtures that can be reused

These helpers already build offline objects. None of them is production authority.

| Helper | Module | Use |
| --- | --- | --- |
| `_context`, `_proposal`, `_work`, `_step`, `_live`, `LIVE` | `tests/contracts/test_master_planning_session.py` | Open one retained plan. |
| `_open_two` | `tests/contracts/test_nonproduction_plan_invocation_membership.py` | Two original members without a dependency. |
| `_open_dependent` | `tests/contracts/test_stage12_two_step_preflight.py` | `live-2` depends on `live-1`. |
| `requirements_for_two_live_ops_steps` | `wilvor_ai.stage12_two_step_preflight` | Distinct requirement labels. The idempotency key is `grant-{session_id}-{step_id}`. Labels are not admissions. |
| `assess_two_step_preflight` | `wilvor_ai.stage12_two_step_preflight` | Readiness gate before and after Agent A merges. |
| `_integration`, `_material`, `_aircraft_client`, `_runtime`, `_success_script`, `_ids`, `FakeProvider`, `RecordingFakeHandlers` | `tests/contracts/test_stage12_integration_host.py` | Offline host, ingress material, provider script, and fake handlers. |
| `_chain`, `_dependent`, `_run` | `tests/contracts/test_stage12_multistep_orchestration.py` | Current one-seal multistep path. |
| `bind_offline_aws_read_client` | `wilvor_ai.sprint3c_scoped_read` | Two `get_item` rows, one per aircraft id. |

For the future positive test, extend `_success_script` so each step's provider turn requests `get_aircraft_operational_context` with that step's aircraft id. Give each step its own `tool_call_id` from `_ids()`. Pass `population_entity_ids` that include the aircraft for the step being read. Call `run_nonproduction_multistep` with `selected` behavior inside the host, not with a new public flag.

## 6. Future end-to-end test

Extend `tests/contracts/test_stage12_multistep_orchestration.py`. Add the section 19.6 file `tests/contracts/test_nonproduction_plan_invocation_membership.py` cases only in Agent A's modules; that file already covers membership. Do not delete or weaken `test_master_planning_session.py`, `test_sprint*.py`, `test_master*.py`, or `test_sprint3b2*.py`.

Positive case, one retained plan, two original invocations:

- `associate_plan_invocations` returns both objects by `is`. `selected_invocation` stays unset unless a legacy test called `associate_invocation`.
- Two `evaluate_retained_member` results on one proof port. Different `proof_id` and synthetic `principal_ref`. Same `master_request_id`, `planning_session_id`, `correlation_id`, and `gateway_request_id`.
- Two `NEWLY_CONSUMED` attempts. Different idempotency keys (`grant-{session}-{live-1}` and `grant-{session}-{live-2}`), grant nonces, attempt tokens, and fence epochs. Neither attempt is accepted for the other invocation. Ledger sort keys differ by `invocation_id`.
- Two `LiveOpsSpecialist.run` completions through `execute_live_ops`, each with `selected_step_id` set to that step and `authorities` containing only that step.
- Two `Stage12ScopedRead.execute` calls, one per attempt, tool `get_aircraft_operational_context`, resources `AC1` and `AC2`.
- Two original read receipts. `reconcile_stage12_evidence` is called with `authorization is` that step's invocation. Receipt identity matches that invocation, not the other one.
- `build_stage12_response_bundle` then `compose_stage12_grounded_response`. `claims_admitted` is false. `source_authenticity` is `NOT_ESTABLISHED`. No count, verified zero, aircraft impact, or LOW risk.
- `two_step_execution_completed` is true only when both `native_live_ops_invoked` flags are true. It is false when two grant objects exist, both steps were only scheduled, or the second step was blocked.
- The second `evaluate_retained_member` and the second `consume_local_grant` are invoked only after the first native run returns. Assert call order with the offline provider and read client.

Negative cases:

| Case | Expected stop |
| --- | --- |
| Replayed `proof_id` | `replayed_principal`. `present_again` rejects the first descriptor. |
| Replayed grant / same invocation consumed again | Ledger disposition `REPLAYED`. `replay_sealed` does not dispatch. `reject_second_dispatch` returns `duplicate_dispatch`. |
| Substituted invocation (`from_dict` or a copy with the same id) | `copied_invocation_identifier`. No retain, no proof, no consume. |
| Invocation from another session | `wrong_invocation`. |
| Substituted or deserialized plan | `reconstructed_plan_rejected` or `deserialized_plan_rejected` from `require_retained_plan`. |
| Cross-session evidence | `reject_foreign_evidence` returns a frozen bundle rejection (`invocation_not_in_plan`, `invocation_binding_mismatch`, `master_request_mismatch`, or `duplicate_invocation_id`). No factual response. |
| Stale second fence | `present_stale_fence` on step 2 fails the fence check. Step 2 does not read and does not run. It does not consume step 1's fence. |
| Failed first step | Provider failure leaves step 1 `FAILED` / `LIVE_OPS_PROVIDER_FAILED`. Step 2 is `BLOCKED_DEPENDENCY` with zero proofs, zero consumes, and zero specialist calls. |
| Expired second deadline | Shared plan deadline. `execute_after_deadline` fails step 2 with `deadline_expired` before read and run. No second deadline clock. |
| Cancellation | `cancel_attempt` before that step's dispatch. Fence unreadable. `host_cancelled` is observed at the start of `execute`. Cancelling step 1 does not cancel step 2's fence, and a canceled prerequisite blocks step 2 with no admission. |
| Duplicate specialist dispatch | Second `execute` for the same fence returns `duplicate_dispatch`. |
| Wrong resource or tool | `search_current_hazards` or `aircraft_id="*"` never reaches a second native success. Adapter refusal or `wildcard_resource`. |
| Incomplete population | Receipt `has_more`, `truncated`, or `partial_pagination` stays `INCOMPLETE_PAGE`. `STAGE12_POPULATION_COVERAGE_ASSUMED` stays false. MA5 keeps `POPULATION_COVERAGE_NOT_ESTABLISHED`. |
| Unauthenticated aviation claim | `caller_verified_zero`, a LOW risk claim, California text, or an impact count does not set `claims_admitted`, `sigmet_impact_admitted`, `aircraft_count_admitted`, or `verified_zero_minted`. |
| Legacy second bind | `associate_invocation`, `bind`, and both existing `evaluate` methods still reject a second invocation. `run_nonproduction_live_ops` on this plan still stops at `ingress_binds_one_selected_invocation`. |
| Production | `issue_production_execution_grant` raises `production_grant_issuance_closed`. `invoke_specialist` raises `specialist_invocation_not_granted`. `open_production_scoped_read` and `open_production_stage12_scoped_read` raise `production_read_executor_not_enabled`. `issue_production_application_principal` and `issue_stage12_production_principal` raise `production_principal_issuance_unavailable`. `promote_stage12_claim_to_production` raises `operational_claim_not_admitted`. `INVOCATION_SELECTION_LIMIT` stays 1. `AUTHORIZED_MULTI_INVOCATION_EXECUTION_AVAILABLE` stays false. `multi_invocation_execution_supported` stays false. |

## 7. Extension points

`EXTENSION_POINTS` in `stage12_two_step_preflight.py` lists the functions the host edit must call. The ones that change are:

- `Stage12IntegrationHost.run_nonproduction_multistep` — drop the one-seal gate after Agent A's methods exist; call `evaluate_retained_member` per ready step.
- `Stage12IntegrationHost._evaluate` — add a sibling that calls `evaluate_retained_member` with the same keyword arguments. Do not change the body of `_evaluate`. `run_nonproduction_live_ops` still uses `_evaluate`.
- `Stage12IntegrationHost._bind_ingress` — unchanged. It is the single-invocation path.
- `Stage12IntegrationHost._consume_step`, `_dispatch`, `_bind_live_ops_runtime`, `_join`, and `_render` — call them once per step with that step's objects. Their signatures stay as they are.
- `Stage12MultiStepCoordinator.present_invocation` — leave it on `associate_invocation`. The multistep host uses `associate_plan_invocations` directly.

## 8. When integration may proceed

Proceed with the host edit after Agent A merges and `assess_two_step_preflight` reports `retained_member_ingress_behavior_ready` true on the unmodified shipping classes. Until that probe passes, leave `run_nonproduction_multistep` on the one-seal path.

After the host edit, `two_step_execution_completed` may be true only in the end-to-end test that observed two native `LiveOpsSpecialist.run` results. This preflight still returns `execution_blocked` true and `two_step_execution_completed` false, because it does not run those steps.
