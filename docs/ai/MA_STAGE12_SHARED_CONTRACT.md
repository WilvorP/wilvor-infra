# Stage 1 + Stage 2 shared contract

Schema: `wilvor.ai.stage12.shared_contract.v1`

Status: architecture and contract freeze for six parallel implementation agents. This document does not authorize production execution, grant issuance, source authentication, or a factual Master answer.

Section 19 is an additive amendment, schema `wilvor.ai.stage12.shared_contract.amendment.nonproduction_multi_invocation.v1`. Sections 1–18 remain in force. Section 19 names the only future shared-module edits this amendment authorizes. It does not change a closed flag, a public signature, or CP7.

Inspection baseline: `ai/stage12-integration` at `8c8a4b2`. The freeze was taken from the current Python and Terraform in that tree. `functions/shared/wilvor_ai/SPRINT3C_SHARED_INTEGRATION_CONTRACT.md` remains the I1–I8 freeze. `functions/shared/wilvor_ai/MA5_MA7_INTERFACE_CONTRACT.md` remains the MA5/MA6/MA7 shared-interface freeze. Where a later sprint module disagrees with those contracts, this document records the disagreement and leaves it unresolved. It does not pick a new trust boundary.

Stage 1 is MA6 trusted execution plus MA3 native specialist orchestration (Agents A–D). Stage 2 is MA4 authenticated evidence and reconciliation plus MA5 grounded response (Agents E–F). MA1 contracts and MA2 `authorize_route` stay upstream inputs. MA7 stays the existing offline safety handoff. No seventh implementation agent is created.

## 1. Standing rule for every agent

A locally simulated grant, an injected or mock AWS client, a copied timestamp, a matching identifier, a serialized dataclass, `bounds_accepted=True`, `ready_to_execute=True`, `ALL_VERIFIED`, a Live Ops verifier result, a Historical verifier result, a Decision verifier result, or an in-process seal is not trusted production evidence.

These objects stay what their constructors already force them to be:

| Object | Forced value in current code |
| --- | --- |
| `MasterRouteExecutionAuthority` | `DENIED` only |
| `MasterProductionAuthority` on Master constructors | `DENIED` |
| `MasterSourceAuthenticity` | `NOT_ESTABLISHED` only. Any other value raises `source_authenticity_not_established` |
| `MasterRequestCoverage` | `NOT_ESTABLISHED` only |
| `MasterAdmissionStatus` | `REJECTED`, `CONTRACT_ONLY`, `BINDING_UNRESOLVED`. There is no `ADMITTED` member |
| `MasterResponsePolicyHandoff.claims_admitted` | `False`. `True` raises `operational_claim_not_admitted` |
| `MasterResponsePolicyState` | `NOT_EVALUATED`, `UNSUPPORTED`, `UNAVAILABLE`, `INSUFFICIENT_EVIDENCE` |
| `DurableConsumedAttempt` | `production_grant`, `verified_aws_provenance`, `specialist_executed`, `execution_permitted`, and `dispatch_permitted` are false. `distributed_exactly_once` is false. `__bool__` is false |
| `ReadReceiptCandidate` | `approved_source_adapter`, `production_grant_issued`, `aviation_evidence_admitted`, `verified_zero_minted`, and `geographic_impact_verified` are false. `source_authenticity` is `NOT_ESTABLISHED`. A caller-built instance raises `forged_read_receipt` |
| `required_atomic_single_use_interface()` | `implemented` is false and `distributed_exactly_once` is false |
| `route_enablement_permitted` | returns false |
| `envs/dev/main.tf` | `enable_ai_query_route = false` and `module.ai_host` `enable_invoke = false` |
| `modules/operational_api/variables.tf` | `enable_ai_query_route` default `false` |
| `modules/ai_host/variables.tf` | `enable_invoke` default `false` |

`sprint3d_source_evidence.SourceAuthenticity.ESTABLISHED` is a separate enum. It records that `SourceEvidenceHost` executed an in-process callable it had sealed. It is not `MasterSourceAuthenticity`. It does not satisfy `MasterProvenanceRequirement`. It does not set `claims_admitted`.

`docs/ai/architecture.md` says no `master_*.py` module dispatches a specialist. That sentence is stale. `sprint3c_specialist_orchestration.py` and `sprint4_master_runtime.py` call native `run` methods under closed production flags. Source code is the authority for this freeze. Those calls remain offline orchestration. They do not change the table above.

## 2. Mandatory safety restrictions

Parallel implementation preserves the current fail-closed behavior.

- Master production execution remains `DENIED`.
- `enable_ai_query_route` stays false in `envs/dev` and as the Terraform variable default.
- `enable_invoke` stays false on `module.ai_host` and as the `ai_host` variable default.
- No Terraform apply, AWS deployment, live network call, live model call, or `boto3` client construction against a real endpoint.
- No weakening of existing security or contract tests, including Sprint 3B.2, 3B.2X, 3C, 3D, 4, and 5 tests.
- No production grant issuance through offline fixtures, injected signing keys, or `LocalHarnessGrantIssuer`.
- No synthetic evidence, scripted worker result, or local receipt promoted to an authenticated aviation fact.
- No change to current application behavior, dashboard routes, Operational API behavior, or closed public function signatures.
- Production authority activation is outside this phase and requires a separate review. It is not an exit criterion for Agents A–F.

Closed public functions keep raising. The list includes `issue_application_principal`, `issue_production_application_principal`, `issue_production_execution_grant`, `bind_production_grant_to_master_ledger`, `issue_production_read_invocation`, `open_production_executor`, `open_production_scoped_read`, `open_production_source_authenticator`, `invoke_specialist`, `admit_evidence`, `construct_decision_native_request`, `release_master_decision_target`, `mint_sprint3c_production_principal`, `open_production_aws_execution`, `apply_iam_delta`, `apply_sprint5_iam_delta`, `execute_live_ledger_write`, `execute_sprint5_live_reads`, `execute_sprint5_ledger_plan`, and `activate_public_ai_query_route`.

Closed constants stay false, including every `PRODUCTION_*`, `*_AVAILABLE`, and `*_ENABLED` flag already defined on the modules named in this document. New stage12 modules may add their own enable flags only as constants fixed to false, with tests that fail if a constructor assigns them.

## 3. What already exists

Reuse these. Do not wrap them in a second interface family, and do not edit them in this parallel phase.

### MA6 execution chain

| Concern | Existing module | Reuse |
| --- | --- | --- |
| Gateway observation | `master_gateway_identity` | `assess_master_gateway_identity`, `observe_untrusted_gateway_claims`, `reject_claimed_principal`. `InvocationProvenanceStanding.NOT_ATTESTED`. `PRODUCTION_GATEWAY_ISSUANCE_AVAILABLE` is false |
| Deployed route boundary | `master_gateway_runtime_boundary` | `assess_gateway_runtime_boundary`, `current_disabled_route_manifest`, `ISSUANCE_CONTROL_IDS` (twelve ids, all unsatisfied). `RUNTIME_BOUNDARY_ISSUANCE_AVAILABLE` is false |
| Application principal | `master_application_principal` | `ServerOwnedPrincipalDescriptor`, `PrincipalScopeBinding`, `HostIngressProofRequirement`, `NonproductionPrincipalProofPort`. `record_kind` for a minted descriptor is `SYNTHETIC_TEST_ADMISSION`. `production_principal` and `execution_permitted` are false |
| Runtime policy | `master_runtime_policy` | `evaluate_master_runtime_policy` returns `MasterRuntimePolicyEvaluation` with `decision=DENY`, `authority_origin=NOT_ESTABLISHED`, `principal_ref=None`. `ALLOW` is reachable only from the private hypothetical harness. `promote_policy_evaluation_to_permit` raises `policy_evaluation_is_not_a_permit` |
| Planning session | `master_planning_session` | `MasterPlanningSessionRecord.session_id` is planning identity. It is not authentication |
| Sprint 3C ingress composition | `sprint3c_ingress_principal` | `Sprint3CPrincipalPolicyHandoff`, `Sprint3CIngressPrincipalPort`. `SPRINT3C_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED` is false |
| Sprint 3D bearer review | `sprint3d_auth_grants` | `authenticate_bearer`, `establish_trusted_principal`, `review_lambda_invoke_paths`. `route_enablement_permitted` returns false. A reviewed document is not live AWS inspection |
| Sprint 5 identities | `sprint5_identity` | `mint_host_owned_identities` mints pairwise-distinct planning labels. Those labels are not a production principal |
| Grant envelope | `master_execution_grants` | `MasterExecutionGrantEnvelope` is descriptive: `lifecycle=DESCRIPTIVE`, `production_grant=False`, `establishes_authority=False`. `LogicalReadOperation` accepts `GET_ITEM` and `QUERY` only. `issue_production_execution_grant` raises `production_grant_issuance_closed`. `PRODUCTION_GRANT_ISSUANCE_AVAILABLE`, `PRODUCTION_SIGNING_KEY_STORE_INTEGRATED`, and `HMAC_PREVENTS_REPLAY` are false |
| Local grant | `master_execution_grants` | `LocalHarnessGrantIssuer.issue` / `verify` / `consume`. Lifecycle values are `DESCRIPTIVE`, `EVALUATED`, `HOST_ISSUED_LOCAL_HARNESS`, `CONSUMED_LOCAL_HARNESS`. Production is not a member |
| Ledger | `master_execution_ledger` | `MasterExecutionLedger.reserve_once`, `mark_started`, `complete`, `fail`, `cancel`, `fenced_attempt_matches`. `DynamoDbMasterExecutionLedgerStore` takes an injected client and table `wilvor_master_execution_ledger`. `get_item` uses `ConsistentRead=True`. `MAX_LEASE_SECONDS` is 120. `RETENTION_AFTER_DEADLINE` is 30 days. `CONDITIONAL_PUT_ABSENT` and `conditional_replace_expression` stay the published expressions. `GRANT_NONCE_ROTATES_ON_TAKEOVER` and `PROCESS_LOCAL_LOCK_IS_DISTRIBUTED_ATOMICITY` are false |
| Grant/ledger join | `master_host_grant_ledger_integration`, `sprint3c_grant_ledger` | `NonproductionHostGrantLedger`, `Sprint3CDurableGrantLedger`, `DurableConsumedAttempt`, `DurableConsumeResult`. `bind_production_grant_to_master_ledger` raises `ledger_not_integrated` |
| Sprint 4 ledger port | `sprint4_security_ledger` | `Sprint4SecurityLedgerPort`. `SPRINT4_LEDGER_WRITES_ENABLED`, `SPRINT4_LIVE_AWS_ENABLED`, `SPRINT4_DISTRIBUTED_EXACTLY_ONCE`, and `SPRINT4_ATOMIC_ADMISSION_IS_NATIVE_EXECUTION` are false |
| Scope, budget, guard, journal | `master_authorized_scope`, `master_runtime_budget`, `master_read_resource_guard`, `master_runtime_read_journal` | `resolve_master_authorized_scope`, `server_read_budget`, `RuntimeBudgetSession`, `server_read_tools`, `server_read_argument_names`, `server_read_resources`. Promotion helpers stay closed. `EXECUTION_GRANT_AVAILABLE` and `DEPLOYED_HOST_ENABLED` are false |
| Trusted read | `master_trusted_read_executor`, `sprint3c_scoped_read` | `UntrustedReadRequest`, `ReadReceiptCandidate`, `MasterTrustedReadExecutor.execute`, `Sprint3CScopedReadPort`, `ConsumedAttemptReadBinding`. `HostAuthorityKind` is `NONPRODUCTION_TEST_ADAPTER` or `ABSENT`. `PRODUCTION_READ_EXECUTOR_ENABLED` and `PRODUCTION_SCOPED_AWS_READ_ENABLED` are false |
| Later read ports | `sprint4_live_ops_tools`, `sprint4_live_ops_authorization`, `sprint5_decision_reads` | Offline Live Ops tool execution and Decision readers that reject `Scan`. `PRODUCTION_LIVE_OPS_AWS_READ_ENABLED` and `LIVE_AWS_OPERATION_PERMITTED` are false |

### MA3 specialist orchestration

| Specialist | Native signature, verified in source | Host lineage to reuse |
| --- | --- | --- |
| Live Ops | `LiveOpsSpecialist.run(request: LiveOpsRunRequest, context: LiveOpsTrustedContext) -> LiveOpsRunResult` | `prepare_master_live_ops_native_bridge`, `accept_native_live_ops_result`, `Sprint3CNativeSpecialistOrchestrator`. `LiveOpsRunResult` does not carry `master_request_id`, `planning_session_id`, `step_id`, `invocation_id`, or `specialist_request_id`. The bridge keeps them |
| Historical Analytics | `HistoricalAnalyticsSpecialist.run(request: SpecialistRequest, context: HistoricalSpecialistTrustedContext) -> HistoricalSpecialistRunResult` | `prepare_master_historical_native_invocation`, `correlate_master_historical_native_result`, `assess_master_historical_execution_readiness`, `historical_native_result_correlation_gaps`. Final artifact type remains `SpecialistResult` from `finalize_historical_specialist_run`. The readiness report forces `dispatch_permitted=False`, `finalization_performed=False`, `evidence_issued=False`, and `stops_before_execution_authorization=True` |
| Decision | `DecisionSpecialist.run(request: DecisionSpecialistRequest, runtime: DecisionToolsRuntime) -> DecisionSpecialistRunResult` | `resolve_master_decision_target`, `assess_master_decision_execution_readiness`. `MasterDecisionTargetResolution.decision_request` is typed `None`. `native_request_built` and `trusted_target_issued` are false. `HOST_PROOF_ISSUER` is `"unavailable"`. Required proofs are `SOURCE_CURRENTNESS`, `ALLOWED_TARGET_POPULATION`, and `SEPARATE_PERSISTED_RECOMMENDATION_AUTHORIZATION`. `read_origin` for the catalog this resolver accepts is `INJECTED_FAKE` |

`invoke_specialist` in `master_specialist_runtime_contract` still raises `specialist_invocation_not_granted`. `PRODUCTION_DISPATCH_ENABLED` is false. `execution_preflight_for` still returns `BLOCKED_BY_AUTHORIZATION` when the plan has any step, and it never returns `CONTRACT_READY_FOR_FUTURE_INTEGRATION`.

Allowed specialist pairs, unchanged:

- Live Ops: `DISCOVERY` or `ANSWER` with `RETRIEVE_DETERMINISTIC_OPERATIONAL_CONTEXT`, temporal `(CURRENT,)`.
- Historical: `ANSWER` with `RETRIEVE_HISTORICAL_ANALYTICS`, temporal `(HISTORICAL,)`, window at most 7 days.
- Decision: `ANSWER` with `EXPLAIN_EXISTING_RISK` or `EXPLAIN_EXISTING_RECOMMENDATIONS`, temporal `(CURRENT,)`, `(PERSISTED,)`, or `(CURRENT, PERSISTED)`. `MAX_DECISION_STEPS` is 1. `MAX_ROUTE_STEPS` is 4.

Identity that every stage preserves, from the Sprint 3C contract and `DurableConsumedAttempt`:

`master_request_id`, `planning_session_id`, `step_id`, `invocation_id`, `specialist_request_id`, `correlation_id`, `specialist`, `purpose`, `capability`.

Those six strings are pairwise distinct. `idempotency_key` is distinct from them. `principal_ref` and `policy_revision` travel with the sealed principal and the policy evaluation. They are authority only when the issuing component sealed them. A copied field is a hint.

Clock roles stay separate. Equal text does not merge them.

| Role | Field |
| --- | --- |
| Application request | `accepted_at_utc` / `application_request_time_utc` |
| Deadline | `deadline_utc` |
| Requested evaluation | `requested_evaluation_time_utc` |
| Source observation | `source_observation_time_utc`, `source_reported_observed_at_utc`, `observation_clock_utc` |
| Evaluation | `evaluation_time_utc`, `evaluation_clock_utc`, native `evaluated_as_of_utc` |
| Independent host observation | `independent_observation_time_utc`, `ledger_observed_at_utc` |
| Live Ops runtime | `LiveOpsTrustedContext.now_epoch` |
| Historical trusted context | `HistoricalSpecialistTrustedContext.as_of_utc` |

`evaluation_copied_from_request` stays false. `evaluated_as_of_utc` is not backfilled from `requested_evaluation_time_utc`.

### MA4 evidence and MA5 response

| Concern | Existing module | Reuse |
| --- | --- | --- |
| Read receipt verification | `master_authenticated_read_receipt` | `verify_read_receipt`. `SOURCE_AUTHENTICATED_READ_AVAILABLE`, `LIVE_READS_ENABLED`, and `AWS_CONNECTION_IMPLEMENTED` are false |
| Evidence join | `master_host_evidence_integration` | `integrate_host_read_evidence`. `PRODUCTION_SOURCE_AUTHENTICATOR_INTEGRATED` is false. Port id `wilvor.production_host_source_authenticator.unavailable` |
| Admission | `master_evidence_admission` | `admit_master_evidence`, `MasterEvidenceAdmissionInput`, `LiveOpsAdmissionSources`, `MasterEvidenceAdmissionCollection` |
| Corroboration | `master_evidence_corroboration` | `corroborate_master_evidence`. `CONSISTENT_WITH_SUPPLIED_EVIDENCE` is a finding about supplied material. It is not an authenticated read |
| Comparability | `master_evidence_comparability` | `assess_master_evidence_comparability`. Eligibility stays inside `BLOCKED`, `UNSUPPORTED`, `NOT_ESTABLISHED`, and `CONTRACT_CHECKABLE_ONLY` |
| Local source assessment | `sprint3d_source_evidence` | `evaluate_source_evidence`, `shared_contract_blockers`, `FACTUAL_RECORD_ADMISSION_PREREQUISITES`. `GLOBAL_EVIDENCE_ADMISSION_ENABLED`, `EMPTY_PAGE_CREATES_VERIFIED_ZERO`, `ABSENT_RISK_IS_LOW_RISK`, `SOURCE_LABEL_ESTABLISHES_GEOGRAPHY`, `REGIONAL_TEXT_ESTABLISHES_POLYGON_INTERSECTION`, `OPERATIONAL_ADVICE_ENABLED`, and `IMPACT_COUNT_ADMITTED` are false |
| Sprint 3C join | `sprint3c_evidence_response` | `join_sprint3c_evidence_response` remains a combined offline join. Stage 12 does not extend it. Agent E and Agent F call the underlying functions from their own modules |
| Shared bundle | `master_parallel_contracts` | `MasterParallelContractBundle`, `MasterResponsePolicyHandoff`, `response_policy_for`. Schema `wilvor.ai.master_parallel_contracts.v1` |
| Response | `master_response_policy`, `master_response_renderer`, `sprint4_master_runtime` | `evaluate_master_response_policy`, `render_master_response`, `synthesize_grounded_response`. All three keep `claims_admitted` false |

`shared_contract_blockers()` already returns this list. Stage 12 does not delete any item from it:

- `MasterSourceAuthenticity` has only `NOT_ESTABLISHED`
- `MasterAdmissionStatus` has no `ADMITTED` member
- `MasterResponsePolicyState` has no factual member
- `render_master_response` keeps `claims_admitted` false
- `PRODUCTION_MA4_ADMISSION_AVAILABLE` stays false
- `SOURCE_AUTHENTICATED_READ_AVAILABLE` stays false
- `PRODUCTION_SOURCE_AUTHENTICATOR_INTEGRATED` stays false
- Agent C `approved_source_adapter` stays false
- verified zero still requires the existing missing-proof behavior
- `HistoricalSpecialistRunResult` still omits `source_version` and `query_id`
- an empty page is not a verified zero
- missing risk is not LOW
- a source label or California text is not geographic proof

## 4. Ownership matrix

No two agents own the same implementation file. Existing modules in section 3 are frozen shared dependencies. A parallel agent imports them and does not edit them. Tests that already exist are frozen. An agent may add the one new test module named for that agent.

| Agent | New implementation file | New test file | Frozen interfaces |
| --- | --- | --- | --- |
| A | `functions/shared/wilvor_ai/stage12_ingress_principal.py` | `tests/contracts/test_stage12_ingress_principal.py` | I1, policy half of I2 |
| B | `functions/shared/wilvor_ai/stage12_grant_ledger.py` | `tests/contracts/test_stage12_grant_ledger.py` | I2, I3 |
| C | `functions/shared/wilvor_ai/stage12_scoped_read.py` | `tests/contracts/test_stage12_scoped_read.py` | I5, receipt candidate half of I6 |
| D | `functions/shared/wilvor_ai/stage12_specialist_orchestration.py` | `tests/contracts/test_stage12_specialist_orchestration.py` | I4, native half of I7 |
| E | `functions/shared/wilvor_ai/stage12_evidence_reconciliation.py` | `tests/contracts/test_stage12_evidence_reconciliation.py` | I6 verification, I7 admission |
| F | `functions/shared/wilvor_ai/stage12_grounded_response.py` | `tests/contracts/test_stage12_grounded_response.py` | I8 |

The integration owner, after CP1–CP6 and not in parallel, adds only:

- `tests/contracts/test_stage12_vertical_slice.py`

That test imports the six new modules. It does not flip a closed flag and it does not edit the six implementation files.

`docs/ai/MA_STAGE12_SHARED_CONTRACT.md` is this freeze. Implementation agents do not edit it.

### Frozen for every agent

No parallel agent edits these:

- every existing `master_*.py`, `sprint3*.py`, `sprint4*.py`, and `sprint5*.py`
- `contracts.py`, `specialist_contracts.py`, `specialist_runtime_contracts.py`, `live_ops_public_contracts.py`, `live_ops_model_contracts.py`, `decision_contracts.py`, `decision_model_contracts.py`, `decision_specialist_runtime_contracts.py`, `persisted_airport_contracts.py`, `model_contracts.py`
- `live_ops_specialist.py`, `historical_specialist.py`, `decision_specialist.py`, `decision_tools.py`, `historical_answer_renderer.py`, `live_ops.py`
- `master_specialist_runtime_contract.py`, `master_parallel_contracts.py`, `master_contracts.py`, `master_routing.py`, `master_orchestration.py`
- `master_host_ingress_policy_integration.py`, `master_host_grant_ledger_integration.py`, `master_host_scoped_read_integration.py`, `master_host_scheduler_integration.py`, `master_host_evidence_integration.py`
- `modules/**`, `envs/**`, dashboard sources, Operational API sources
- every existing `test_sprint*.py`, `test_master*.py`, `test_ma*.py`, and `test_sprint3b2*.py`

`sprint3d_native_specialists.py` is an existing module whose docstring says "Sprint 3D Agent E". That historical label is not Stage 12 Agent E and is not Stage 12 Agent D ownership. Neither agent edits it. See blocker B2.

## 5. Agent A — MA6 trusted ingress, principal identity, and runtime policy

### Responsibilities

Compose the existing ingress, principal, and policy evaluators into one stage12 handoff for a single planning session.

- Classify the Lambda event, `Authorization`, `requestContext`, `authorizer.jwt`, Lambda context, and `trusted=True` as untrusted observations.
- Evaluate `ServerOwnedGatewayManifest` and `MasterGatewayIdentityConfiguration` only from server-owned or operator-owned inputs.
- Record all twelve `ISSUANCE_CONTROL_IDS` as unsatisfied unless the caller supplies an operator-owned manifest that the existing boundary still marks unsatisfied. Agent A does not mark a control satisfied from event fields.
- Return the sealed synthetic principal, when the existing nonproduction port admits one, beside `MasterRuntimePolicyEvaluation`.
- Record that the public policy decision is `DENY` and `authority_origin` is `NOT_ESTABLISHED`.

### Existing components to reuse

`assess_master_gateway_identity`, `assess_gateway_runtime_boundary`, `current_disabled_route_manifest`, `observe_untrusted_gateway_claims`, `reject_claimed_principal`, `reject_untrusted_authority`, `open_nonproduction_ingress_policy_port`, `NonproductionPrincipalProofPort`, `Sprint3CIngressPrincipalPort`, `evaluate_master_runtime_policy`, `MasterPlanningSessionRegistry`.

`authenticate_bearer` and `establish_trusted_principal` may be called only as already-closed review functions. Their output is not a production principal while `route_enablement_permitted` returns false.

### Exclusive file ownership

- `functions/shared/wilvor_ai/stage12_ingress_principal.py`
- `tests/contracts/test_stage12_ingress_principal.py`

### Input and output contracts

Input: server-owned `MasterGatewayIdentityConfiguration` or `ServerOwnedGatewayManifest`, plus the Lambda event as untrusted material. `IndependentlyHostAuthenticatedIdentityInput` is accepted only behind the existing `NonproductionContractSeal`.

Output: a stage12 handoff that holds, without copying new authority into them:

- `MasterGatewayIdentityAssessment`
- `GatewayRuntimeBoundaryReport`
- `ServerOwnedPrincipalDescriptor` with `record_kind=SYNTHETIC_TEST_ADMISSION`, `production_principal=False`, `execution_permitted=False`, bound to `PrincipalScopeBinding` when the existing port admits one
- `MasterRuntimePolicyEvaluation` with `decision=DENY`, `authority_origin=NOT_ESTABLISHED`, `principal_ref=None`
- the planning identity `master_request_id`, `planning_session_id`, `step_id`, `invocation_id`, `purpose`, `policy_revision`, `accepted_at_utc`, `deadline_utc`, `correlation_id`, `gateway_request_id`

Fields preserved from I1: `issuer`, `audience`, `subject`, `scopes`, `route_key=POST /ai/query`, `authorization_provenance`, lifetime epochs, `application_request_time_utc`, `proof_id`.

The handoff's enable flag stays false. `decision=ALLOW` from the hypothetical harness is not copied onto the handoff.

### Dependencies

None on Agents B–F. MA2 `authorize_route` may already have produced the planning session. Agent A does not call `authorize_route` and does not own `master_routing.py`.

### Required tests

- Forged `requestContext`, forged `authorizer.jwt`, forged `Authorization`, direct-invoke Lambda context, and `trusted=True` do not change `principal_ref`.
- `current_disabled_route_manifest(...).enable_ai_query_route` is false.
- `issue_production_application_principal` and `mint_sprint3c_production_principal` still raise.
- Public `evaluate_master_runtime_policy` remains `DENY` / `NOT_ESTABLISHED`.
- `Sprint5HostOwnedIdentities` are not accepted as `ServerOwnedPrincipalDescriptor`.
- Existing ingress import-isolation tests are not edited and still pass.

### Acceptance criteria

The handoff Agent B consumes carries a DENY evaluation and a non-production principal. Agent A does not call `issue_production_execution_grant`.

### Forbidden changes

Grant, ledger, read, scheduler, specialist, evidence, response, Terraform, and every frozen file in section 4. Agent A does not add a `PrincipalRecordKind` member and does not set `ProductionPrincipalRecordKind.REVIEWED_HOST_ADMISSION` on a returned handle.

## 6. Agent B — MA6 execution grants, durable ledger, idempotency, and fencing

### Responsibilities

Bind Agent A's identity and DENY policy to the existing grant envelope and the existing conditional ledger.

- Refuse to issue any grant when the policy decision is `DENY` or `authority_origin` is `NOT_ESTABLISHED`.
- Evaluate bounds with `evaluate_grant_envelope`. A `bounds_accepted=True` result stays `lifecycle=DESCRIPTIVE` and `establishes_authority=False`.
- Exercise `LocalHarnessGrantIssuer` only inside tests that already treat the result as `production_grant=False`.
- Consume through the existing ledger conditional expressions on an injected client double.
- Return `DurableConsumeResult` / `DurableConsumedAttempt` with the fence fields and with `distributed_exactly_once=False`.

### Existing components to reuse

`MasterExecutionGrantEnvelope`, `LogicalReadOperation`, `evaluate_grant_envelope`, `LocalHarnessGrantIssuer.verify`, `parse_execution_grant`, `refuse_production_grant_issuance`, `MasterExecutionLedger.for_durable`, `DynamoDbMasterExecutionLedgerStore`, `ledger_item_key`, `fenced_attempt_matches`, `required_atomic_single_use_interface`, `Sprint3CDurableGrantLedger`, `bind_recorded_deny_identity`, `Sprint4SecurityLedgerPort`.

### Exclusive file ownership

- `functions/shared/wilvor_ai/stage12_grant_ledger.py`
- `tests/contracts/test_stage12_grant_ledger.py`

### Input and output contracts

Input from A: the stage12 principal/policy handoff. A missing peer in unit tests is a fixture with the same fields as `Sprint3CIdentityBinding` produced by `bind_recorded_deny_identity`. The fixture is not a production grant.

Input bounds: `MasterExecutionGrantEnvelope` fields `tool_name`, `resource_scope`, `argument_names`, `region_scope`, `temporal_scopes`, `historical_window`, `decision_target_scope`, `accepted_at_utc`, `deadline_utc`, `expires_at_utc`, `idempotency_key`, `max_model_turns`, `max_tool_calls`, `correlation_id`.

Ledger input: signed local claim when a test uses the local issuer, `MasterExecutionLedgerEnvelope`, `owner_id`, `attempt_token`, `fence_epoch`, `now_utc`, and `lease_seconds` at most `MAX_LEASE_SECONDS` (120).

Output agreed with C and D: `DurableConsumedAttempt` fields `owner_id`, `attempt_token`, `fence_epoch`, `grant_nonce`, `idempotency_key`, `payload_fingerprint`, `state`, identity tuple, `principal_ref`, `policy_revision`, `resource_scope`, `region_scope`, `deadline_utc`, `correlation_id`, `lease_expires_at_utc`, `accepted_at_utc`, `ledger_observed_at_utc`. `production_grant`, `verified_aws_provenance`, `specialist_executed`, `execution_permitted`, `dispatch_permitted`, and `distributed_exactly_once` stay false.

`GrantLifecycle` on any public envelope Agent B returns stays `DESCRIPTIVE` or, inside a local-harness test only, `HOST_ISSUED_LOCAL_HARNESS` / `CONSUMED_LOCAL_HARNESS`. Agent B does not add a production lifecycle member.

The signed grant nonce and the ledger nonce stay independent. Agent B does not claim they are one atomic production consume. `required_atomic_single_use_interface().implemented` stays false.

### Dependencies

Depends on Agent A's handoff shape. Can start against `bind_recorded_deny_identity` / `agent_a_identity_fixture`. Does not import Agent C, D, E, or F modules.

### Required tests

- `DENY` is not passed to `issue_production_execution_grant`.
- Signature mismatch and mutated envelope fail `LocalHarnessGrantIssuer.verify`.
- Cross-principal and cross-session envelopes fail.
- First consume of a fingerprint returns a fence. Replay of the same fingerprint is `MasterExecutionLedgerOutcome.REPLAYED` and does not open a second start.
- Stale `fence_epoch` fails `MasterExecutionAttemptFenceCheck`.
- Lease expiry is not a new grant nonce and not a new start. `GRANT_NONCE_ROTATES_ON_TAKEOVER` stays false.
- TTL deletion is not first use.
- Conditional expressions used by the module are the existing `CONDITIONAL_PUT_ABSENT` and `conditional_replace_expression`. Scan and Delete are rejected.
- `bind_production_grant_to_master_ledger` still raises `ledger_not_integrated`.
- The client is an injected double. The test does not call AWS.

### Acceptance criteria

Agents C and D can read one consumed-attempt record. That record fences one ledger attempt. It does not execute a specialist and it is not distributed exactly-once specialist execution.

### Forbidden changes

Ingress, policy, scheduler, read executor, specialists, evidence, response, `master_host_grant_ledger_integration.py`, and `LocalHarnessGrantIssuer.consume`. Agent B does not set `HMAC_PREVENTS_REPLAY` or `DURABLE_MASTER_LEDGER_CONSUMPTION_AVAILABLE`.

## 7. Agent C — MA6 authorized DynamoDB reads, scope enforcement, budgets, and read receipts

### Responsibilities

Execute one allowlisted keyed read under a consumed attempt and return the existing receipt candidate.

- Accept `GET_ITEM` and `QUERY` only.
- Reject `Scan`, writes, SQL argument names `sql`, `statement`, and `query_string`, wildcards, and raw ARNs.
- Server scope, server budget, and server deadline win over `UntrustedReadRequest` caller fields.
- Inject scope arguments from `server_read_argument_names` and `server_read_resources`.
- A repeated `idempotency_key` invokes the adapter once.
- Populate pagination, `source_name`, `source_version`, and `query_id` only when the injected source returns them. Absence stays absence.
- Return `ReadReceiptCandidate` from `MasterTrustedReadExecutor.execute` or the equivalent fields already projected by the Sprint 3C port. Do not construct a receipt with a caller seal.

"Read receipts" in this workstream means that candidate. It does not mean source authentication. `approved_source_adapter` stays false. `source_authenticity` stays `NOT_ESTABLISHED`. `verified_zero_minted` stays false. `geographic_impact_verified` stays false.

### Existing components to reuse

`resolve_master_authorized_scope`, `server_read_budget`, `RuntimeBudgetSession.begin_read`, `record_source_observation`, `UntrustedReadRequest`, `ReadReceiptCandidate`, `NonproductionReadPage`, `ReadOperation.GET_ITEM`, `ReadOperation.QUERY`, `MasterTrustedReadExecutor.execute`, `Sprint3CScopedReadPort`, `describe_consumed_attempt_read_binding`, `plan_server_owned_aws_read`, `interpret_server_owned_aws_page`, `wrap_authorized_tables`, `wrap_decision_tables_reject_scan`.

`ReadOperation.SCAN` remains defined so callers can be rejected. It is not an allowed operation.

### Exclusive file ownership

- `functions/shared/wilvor_ai/stage12_scoped_read.py`
- `tests/contracts/test_stage12_scoped_read.py`

### Input and output contracts

Input from B: `DurableConsumedAttempt` or `ConsumedAttemptReadBinding` with matching `owner_id`, `attempt_token`, `fence_epoch`, `grant_nonce`, `idempotency_key`, resource scope, region scope, and `deadline_utc`. An unconsumed grant is rejected.

Input from the caller: `UntrustedReadRequest`. These fields are untrusted and are not authority: `caller_scope`, `caller_policy_decision`, `caller_authorized`, `caller_deadline_utc`, `caller_max_tool_calls`, `caller_callable`, `caller_tool_result`, `principal_label`.

Output agreed with E: `ReadReceiptCandidate` or `ScopedAwsReadResult` already produced by the Sprint 3C port, including `tool_name`, `tool_call_id`, `resource_id`, `operation`, `principal_ref`, `policy_revision`, `executed_arguments`, `record_ids`, `source_name`, `source_version`, `query_id`, `rows_returned`, `page_index`, `has_more`, `truncated`, `page_empty`, both application clocks, and `source_reported_observed_at_utc` when the page has one.

`HostAuthorityKind` remains `NONPRODUCTION_TEST_ADAPTER` for any invocation this module can seal. Agent C does not add a production authority kind.

Historical windows longer than 7 days are rejected. They are not clipped. Decision aircraft and recommendation ids on the receipt are the server scope, not caller arguments.

### Dependencies

Depends on Agent B's consumed-attempt shape. Can start against a `DurableConsumedAttempt` fixture. Does not import Agent D, E, or F. Live Ops pages consumed by Agent D are data passed at the checkpoint, not an import from Agent D.

### Required tests

- One `GET_ITEM` or `QUERY` on an allowlisted resource.
- `Scan`, SQL, writes, wildcards, and ARN targets fail with the existing denial codes (`scan_not_permitted`, `resource_not_allowlisted`, `wildcard_resource`, `arbitrary_table_arn`, `arbitrary_sql`).
- Caller scope does not expand server scope.
- Interval over 7 days is rejected rather than clipped.
- Cancellation and deadline stop the read before the adapter.
- A repeated idempotency key hits the adapter once.
- An empty page sets `page_empty` and leaves `verified_zero_minted=False`.
- Source observation time stays a different field from `deadline_utc` and from `accepted_at_utc`.
- `open_production_executor` and `issue_production_read_invocation` still raise.
- `PRODUCTION_LIVE_OPS_AWS_READ_ENABLED` and `LIVE_AWS_OPERATION_PERMITTED` stay false.

### Acceptance criteria

Agent E can see one receipt candidate whose identity equals the fence and whose authenticity fields are the closed false/`NOT_ESTABLISHED` values. The candidate is not a `TrustedAwsSourceReceipt` and is not aviation evidence.

### Forbidden changes

Grant ledger, scheduler, specialists, `master_evidence_admission.py`, `master_authenticated_read_receipt.py`, response policy, Terraform. Agent C does not set `approved_source_adapter` and does not compute SIGMET polygon intersection.

## 8. Agent D — MA3 native specialist orchestration, scheduling, dependencies, and execution outcomes

### Responsibilities

Schedule native specialist work against a consumed attempt and return native outcomes beside host identity.

- Live Ops, first vertical slice: call `LiveOpsSpecialist.run` only through `Sprint3CNativeSpecialistOrchestrator`, with `LiveOpsRunRequest` and `LiveOpsTrustedContext`, and an injected provider that is not a network client. Pair the result with `accept_native_live_ops_result`.
- Read pages used by that run are injected data. They are Agent C outputs when the checkpoint wires them. Unit tests use a fake page.
- Historical: call `prepare_master_historical_native_invocation`, `correlate_master_historical_native_result`, and `assess_master_historical_execution_readiness`. Stop on that readiness report. `dispatch_permitted` is false. `finalization_performed` is false. `evidence_issued` is false.
- Decision: call `resolve_master_decision_target` and `assess_master_decision_execution_readiness`. Stop on that resolution. `decision_request` is `None`.
- Honor host cancellation and `deadline_utc` before `run`.
- Reject an unconsumed grant, a second dispatch of the same fence, and a stale `fence_epoch`.
- Dependencies on the MA2 plan are planning edges. A dependency does not authorize the downstream specialist. `MAX_ROUTE_STEPS` is 4 and `MAX_DECISION_STEPS` is 1.

The readiness report stays false even when the existing Live Ops orchestrator invokes an injected `run`. Agent D records both facts. The orchestrator call is not production dispatch and is not readiness permission.

### Existing components to reuse

`Sprint3CNativeSpecialistOrchestrator`, `authority_from_durable_attempt`, `BoundedDispatchContext`, `NonproductionHostSchedulerPort.dispatch_consumed`, `prepare_master_live_ops_native_bridge`, `accept_native_live_ops_result`, `prepare_master_historical_native_invocation`, `correlate_master_historical_native_result`, `assess_master_historical_execution_readiness`, `historical_native_result_correlation_gaps`, `resolve_master_decision_target`, `assess_master_decision_execution_readiness`, `MasterLiveOpsBinding`, `MasterHistoricalBinding`, `MasterDecisionBinding`.

Native `run` modules stay unmodified. `invoke_specialist` stays closed.

### Exclusive file ownership

- `functions/shared/wilvor_ai/stage12_specialist_orchestration.py`
- `tests/contracts/test_stage12_specialist_orchestration.py`

### Input and output contracts

Input from B: `DurableConsumedAttempt` or `Sprint3CConsumedDispatchAuthority` with the current `owner_id`, `attempt_token`, and `fence_epoch`.

Output agreed with E:

- Live Ops: `MasterLiveOpsNativeResult` whose bridge identity matches the consumed attempt, plus the untouched `LiveOpsRunResult`, plus `LiveOpsAdmissionSources` (`request`, `context`, `result`) for admission. `specialist_invoked_by_bridge` stays false when the bridge only accepts an already produced result. The orchestrator is what calls `run`.
- Historical: the existing bridge envelope with `finalization_performed=False` and `evidence_issued=False`, plus the readiness report with `dispatch_permitted=False`.
- Decision: `MasterDecisionTargetResolution` with `decision_request is None`, `native_request_built=False`, `trusted_target_issued=False`.

`NativeSpecialistExecutionResult` in the runtime contract stays an observation with `result_retained=False`. It is not the native object.

### Dependencies

Depends on Agent B's fence. Live Ops read data may be an Agent C page at the integration checkpoint. Agent D's unit tests do not import `stage12_scoped_read.py`. Agent D does not import Agent E or Agent F.

### Required tests

- Unconsumed grant does not call `run`.
- Second dispatch fails. Stale fence fails. Deadline and cancellation fail before `run`.
- Live Ops `run` is invoked only with `LiveOpsRunRequest` and `LiveOpsTrustedContext`.
- Provider is injected and is not a vendor SDK client.
- Historical path does not call `finalize_historical_specialist_run`, `execute_historical_native`, or `execute_sprint5_historical_athena`.
- Decision path does not call `DecisionSpecialist.run`, `execute_decision_native`, or `execute_sprint4_decision_live`.
- `PRODUCTION_DISPATCH_ENABLED` stays false. `invoke_specialist` still raises.
- A scripted `SyntheticWorkerResult` is refused as a native result.
- Readiness `dispatch_permitted` remains false on the Historical and Decision reports returned by this module.

### Acceptance criteria

The Live Ops bridge identity equals the fence identity. Historical and Decision arms stop at the existing gates. Selector hints on `LiveOpsRunRequest` are not authorization. `reject_unauthorized_selectors` stays in force.

### Forbidden changes

`live_ops_specialist.py`, `historical_specialist.py`, `decision_specialist.py`, `decision_tools.py`, `historical_answer_renderer.py`, specialist contract modules, evidence modules, grant ledger, read executor, and `sprint3d_native_specialists.py`. Agent D does not add host-correlation fields to native result types. `source_version` stays on `SourceRecord`. `query_id` stays on `QueryExecutionTrace`.

## 9. Agent E — MA4 source authentication, provenance, evidence admission, and reconciliation

### Responsibilities

Join the Live Ops native artifact and the read-receipt candidate, then call the existing MA4 functions.

- Verify the receipt with `verify_read_receipt` and `integrate_host_read_evidence`. A copied candidate, a tool result, and a caller trace are not receipts. `TOOL_RESULT_IS_READ_RECEIPT` and `CALLER_SUPPLIED_TRACE_ADMITTED` stay false.
- Accept a receipt for admission only when the invocation id, step id, and consumed-attempt identity match I3 and I5. A mismatch is a rejection, not a new invocation.
- Call `admit_master_evidence` with `MasterEvidenceAdmissionInput`. The Live Ops artifact is `LiveOpsAdmissionSources`, not a bare `LiveOpsRunResult`.
- Call `corroborate_master_evidence` and `assess_master_evidence_comparability` only on supplied artifacts. Their findings stay findings about supplied material.
- Call `evaluate_source_evidence` only as a local assessment. Copy its `MasterSourceAuthenticity` relationship from `shared_contract_blockers()`: the shared enum stays `NOT_ESTABLISHED`.
- Keep `source_version` and `query_id` on their owning types. Do not add them to `HistoricalSpecialistRunResult` or `SpecialistResult`.

`SourceAuthenticity.ESTABLISHED` on a `SourceEvidenceAssessment` means the in-process host ran its sealed callable. Agent E stores that assessment beside the Master admission. Agent E does not write it into `MasterEvidenceAdmission.source_authenticity`.

### Existing components to reuse

`verify_read_receipt`, `integrate_host_read_evidence`, `admit_master_evidence`, `corroborate_master_evidence`, `assess_master_evidence_comparability`, `evaluate_source_evidence`, `classify_master_provenance`, `assess_source_read_trace`, `join_sprint3c_evidence_response` for comparison in tests only. The stage12 module calls the MA4 functions directly so response rendering stays in Agent F.

### Exclusive file ownership

- `functions/shared/wilvor_ai/stage12_evidence_reconciliation.py`
- `tests/contracts/test_stage12_evidence_reconciliation.py`

### Input and output contracts

Input from D: `MasterLiveOpsNativeResult` and `LiveOpsAdmissionSources` for the slice. Historical envelope and Decision resolution for the negative paths. A `HistoricalSpecialistRunResult` admitted directly still gets `HISTORICAL_RUN_NOT_FINAL_ARTIFACT`.

Input from C: `ReadReceiptCandidate` and the clocks on that candidate. Optional `ExpectedObservationClocks`, expected source version, aircraft id, step id, and tool-call id, using the existing `verify_read_receipt` parameters.

Output agreed with F:

- `HostEvidenceIntegration`
- `MasterEvidenceAdmissionCollection` with `source_authenticity=NOT_ESTABLISHED`, `evidence_verified=False`, `production_authority=DENIED`, `request_coverage=NOT_ESTABLISHED`
- `MasterEvidenceCorroborationInput` values for the bundle, not a caller-built `MasterEvidenceAdmission` used as a certificate
- the local `SourceEvidenceAssessment` when the host seal path is exercised, kept as a separate object whose `__bool__` is false

Admission reason codes that must still surface when their conditions hold: `SOURCE_AUTHENTICITY_NOT_ESTABLISHED`, `LIVE_OPS_ALL_VERIFIED_NOT_SOURCE_AUTHENTICATION`, `VERIFIED_ZERO_NOT_INFERRED`, `VERIFIED_ZERO_CLAIM_NOT_AUTHENTICATED`, `GEOGRAPHIC_PROVENANCE_ABSENT`, `HISTORICAL_RUN_NOT_FINAL_ARTIFACT`, `NATIVE_CORRELATION_ABSENT`, `DECISION_TARGET_CANDIDATE_ABSENT`.

`MasterTemporalLimitation.FRESHNESS_UNKNOWN` stays on every admission the existing constructor accepts.

### Dependencies

Depends on Agent C's receipt shape and Agent D's Live Ops artifact shape. Can start against fixtures that match those types. Does not import Agent F. Does not render a response.

### Required tests

- A local `HostIssuedReadReceipt` and a `ReadReceiptCandidate` stay `NOT_ESTABLISHED` at `admit_master_evidence`.
- Forged receipt, clock mismatch, source-version mismatch, and incomplete pagination fail closed.
- Empty page is not a verified zero. Missing risk is not LOW. A stored LOW label is not turned into a safety statement.
- California text, a region name, a census label, and `source_name` containing those words do not establish polygon overlap or an impacted-aircraft count. `REGIONAL_TEXT_ESTABLISHES_POLYGON_INTERSECTION` and `SOURCE_LABEL_ESTABLISHES_GEOGRAPHY` stay false.
- Live Ops `ALL_VERIFIED` is not source authentication.
- Historical run is not a final artifact. Decision comparison ids are not a target.
- `SourceAuthenticity.ESTABLISHED` on a local assessment does not change `MasterEvidenceAdmission.source_authenticity`.
- `admit_evidence` still raises. `GLOBAL_EVIDENCE_ADMISSION_ENABLED` stays false.
- `shared_contract_blockers()` still contains every item listed in section 3.

### Acceptance criteria

Agent F receives admissions whose authenticity is `NOT_ESTABLISHED` and whose invocation ids are a subset of the MA2 plan. A result cannot create a step.

### Forbidden changes

Ingress, grants, ledger, read executor, scheduler, native specialists, `contracts.py` (`SourceRecord`, `QueryExecutionTrace`, `Evidence`, `ToolResult`), `master_parallel_contracts.py`, and `master_evidence_admission.py`. Agent E does not add `ADMITTED` to `MasterAdmissionStatus` and does not add a member to `MasterSourceAuthenticity`. Those changes are blocked. See B1.

## 10. Agent F — MA5 verified claims, grounded answer composition, and response safety

### Responsibilities

Map Agent E's admissions onto the existing MA5 policy and renderer.

- Build `MasterParallelContractBundle` from the existing MA2 plan plus Agent E's evidence inputs and comparison requests. The bundle constructors already reject synthetic result types, mismatched request ids, more than `MAX_ROUTE_STEPS` evidence inputs, more than `MAX_DECISION_STEPS` Decision invocations, and more than `MAX_COMPARISON_REQUESTS` comparison requests.
- Call `evaluate_master_response_policy` and `render_master_response`.
- Preserve the fixed status sentences. There is no answer field on `MasterResponsePolicyHandoff`.
- Keep `claims_admitted` false.
- Keep the required limitations: `SOURCE_AUTHENTICITY_NOT_ESTABLISHED`, `PRODUCTION_AUTHORITY_DENIED`, `NO_OPERATIONAL_CLAIM`, `EXECUTION_DENIED`.
- Do not copy `sprint3d_source_evidence._admitted_text` or `SourceEvidenceAssessment.status_text` into `status_text`. Local geometry sentences are not Master response text.
- Do not drop `SOURCE_AUTHENTICITY_NOT_ESTABLISHED` when a local `SourceAuthenticity.ESTABLISHED` is present. `sprint3d_source_evidence._limitations` omits that code in that case. `MasterResponsePolicyHandoff` requires the code. Agent F follows the handoff constructor. See blocker B1.

`synthesize_grounded_response` may be called only as the existing Sprint 4 function that already forces `claims_admitted` false. Agent F does not widen it.

### Existing components to reuse

`MasterParallelContractBundle`, `response_policy_for`, `evaluate_master_response_policy`, `render_master_response`, `MasterResponseRender`, `synthesize_grounded_response`, `project_ma5_to_copilot` only if a test already covers that projection. Copilot projection does not admit claims. `SPRINT4_CLAIMS_ADMITTED` and `SPRINT5_CLAIMS_ADMITTED` stay false.

### Exclusive file ownership

- `functions/shared/wilvor_ai/stage12_grounded_response.py`
- `tests/contracts/test_stage12_grounded_response.py`

### Input and output contracts

Input: `MasterParallelContractBundle` whose evidence inputs are the MA4 admission inputs from Agent E, not a caller-built admission used as proof that admission ran. `evaluate_master_response_policy` calls the MA4 functions itself. Agent F does not skip that call by storing a previous result as a certificate.

Output: `MasterResponsePolicyHandoff`, then `MasterResponseRender` with `state`, `status_text`, `limitation_codes` / `limitations`, and `claims_admitted=False`.

Fixed sentences, from `master_parallel_contracts.py`:

- `NOT_EVALUATED`: "Response policy has not been evaluated."
- `UNSUPPORTED`: "The request is unsupported. No operational conclusion is available."
- `UNAVAILABLE`: "Required evidence is unavailable. No count or zero is inferred."
- `INSUFFICIENT_EVIDENCE`: "Supplied evidence is not sufficient for an operational claim."

Precedence stays the order in `master_response_policy.py`. `UNAVAILABLE` is not used for an empty collection. An empty collection is `INSUFFICIENT_EVIDENCE`. Absence is not zero.

### Dependencies

Depends on Agent E's admission inputs and on an MA2 `MasterRoutePlan` from `authorize_route`. Can start against the existing parallel-contract fixtures. Does not import Agents A–D except through objects those agents already return at the checkpoint. Does not issue grants, receipts, or authenticity.

### Required tests

- Missing invocation, non-uniform native evidence, and unauthenticated source become `INSUFFICIENT_EVIDENCE`, `UNAVAILABLE`, or `UNSUPPORTED` with `claims_admitted=False`.
- `claims_admitted=True` is rejected by the handoff constructor.
- Status text is exactly the fixed sentence for the state.
- Response text does not add safety instructions, diversion instructions, altitude instructions, landing instructions, ATC instructions, or reroute instructions. `PROHIBITED_V1_CAPABILITIES` stays the authority list.
- A local `SourceEvidenceAssessment` with `factual_claims_admitted=True` does not change the render.
- Regional text is not an impacted-aircraft count and is not a verified zero.
- `execution_authority` on the handoff stays `DENIED`. `end_to_end_fulfilled` stays false.

### Acceptance criteria

The vertical slice render is a closed MA5 handoff. It does not contain an operational aircraft count, a SIGMET impact conclusion, or a risk conclusion presented as a Master claim.

### Forbidden changes

`master_parallel_contracts.py`, `master_response_policy.py`, `master_response_renderer.py`, admission modules, and every upstream execution module. Agent F does not add a response state and does not add an answer field.

## 11. Interface freeze I1–I8

Existing functions keep their signatures and their closed failure behavior. Stage12 modules call them. They do not retarget the closed stubs.

### I1. Verified ingress to trusted application principal

| Item | Contract |
| --- | --- |
| Producer | Agent A |
| Consumer | Agent B |
| Input | Server-owned `MasterGatewayIdentityConfiguration` or `ServerOwnedGatewayManifest`, plus the Lambda event as untrusted material |
| Output | `MasterGatewayIdentityAssessment`, `GatewayRuntimeBoundaryReport`, `ServerOwnedPrincipalDescriptor`, `PrincipalScopeBinding`, `MasterRuntimePolicyEvaluation` |
| Identity binding | `planning_session_id`, `master_request_id`, `correlation_id`, `gateway_request_id`, `proof_id`, `policy_revision`, `purpose`, `application_request_time_utc`. `principal_ref` on the public policy evaluation is `None` |
| Authorization binding | Edge JWT is an edge control. It is not the issuer. The reviewed application host is not wired. `PRODUCTION_GATEWAY_ISSUANCE_AVAILABLE`, `RUNTIME_BOUNDARY_ISSUANCE_AVAILABLE`, and `PRODUCTION_PRINCIPAL_ISSUANCE_AVAILABLE` are false |
| Failure | Forged gateway material is `RejectedInvocationProof`. `issue_application_principal` and `issue_production_application_principal` keep raising. `route_enablement_permitted` returns false |
| Trust boundary | `SYNTHETIC_TEST_ADMISSION` is not a production principal. `Sprint5HostOwnedIdentities` are not a principal. Twelve `ISSUANCE_CONTROL_IDS` stay unsatisfied |
| Tests | Agent A tests plus existing `test_sprint3c_ingress_principal.py` and `test_sprint3b2x_ingress_policy.py` |
| Implementation | Offline evaluators and `Sprint3CIngressPrincipalPort` are present. Production principal issuance is missing |

### I2. Trusted principal and policy to execution grant

| Item | Contract |
| --- | --- |
| Producer | Agent A for the policy evaluation. Agent B for the grant envelope and any local-harness claim |
| Consumer | Agent B consumes the policy. Agents C and D consume only a consumed attempt, not a descriptive envelope |
| Input | Sealed descriptor plus `MasterRuntimePolicyEvaluation` for the same `master_request_id`, `planning_session_id`, `step_id`, `invocation_id`, `policy_revision`. Bounds from `MasterExecutionGrantEnvelope` |
| Output | `MasterExecutionGrantEvaluation` with `lifecycle=DESCRIPTIVE` and `establishes_authority=False`, or a test-only `LocalHarnessExecutionGrant` with `production_grant=False` |
| Identity binding | Envelope identity, `principal_ref`, `policy_revision`, `idempotency_key`, `correlation_id` |
| Authorization binding | A DENY evaluation is not issued as a grant. `PRODUCTION_GRANT_ISSUANCE_AVAILABLE` and `PRODUCTION_SIGNING_KEY_STORE_INTEGRATED` are false. Injected Sprint 3D signing keys are not a production key store |
| Failure | Cross-principal, cross-session, mutated bounds, expired deadline, and caller-supplied allow labels return `GrantRejectionReason`. `issue_production_execution_grant` raises `production_grant_issuance_closed` |
| Trust boundary | Matching ids, a serialized dataclass, and `bounds_accepted=True` do not verify a production grant. `HMAC_PREVENTS_REPLAY` is false |
| Tests | Agent B tests plus existing `test_sprint3c_grant_ledger.py` and `test_sprint3d_auth_grants.py` |
| Implementation | Envelope evaluation and local issuer are present. Production grant issuance is missing |

### I3. Execution grant to atomic ledger consumption

| Item | Contract |
| --- | --- |
| Producer | Agent B |
| Consumer | Agents C and D |
| Input | Local signed claim when a harness test has one, `MasterExecutionLedgerEnvelope`, `owner_id`, `attempt_token`, `fence_epoch`, `now_utc`, `lease_seconds` ≤ 120 |
| Output | `GrantConsumption` and `MasterExecutionLedgerResult`, joined as `DurableConsumeResult` / `DurableConsumedAttempt` |
| Identity binding | Partition key `(principal_ref, planning_session_id, master_request_id)`. Sort `(invocation_id, purpose)`. Fence `state`, `fence_epoch`, `attempt_token`, `owner_id`, `payload_fingerprint`, `grant_nonce`. `idempotency_key` is stored |
| Authorization binding | Ledger writer issues the fence and the ledger nonce. Grant signer issues the signed nonce. Those nonces are independent. `specialist_executed` on `DurableConsumedAttempt` stays false |
| Failure | `LedgerStoreUnavailable` on transport or missing table. Conditional conflict returns `REJECTED` or `REPLAYED`, not a second start. Stale fence fails `MasterExecutionAttemptFenceCheck` |
| Trust boundary | One conditional write fences one attempt. It is not exactly-once specialist execution. `required_atomic_single_use_interface().implemented` is false. `verified_aws_provenance` is false. `GRANT_NONCE_ROTATES_ON_TAKEOVER` is false. TTL absence is not first use. An injected client does not prove the AWS account or the table |
| Tests | Agent B tests with a fake client. No AWS call |
| Implementation | Conditional-write adapter and `Sprint3CDurableGrantLedger` are present. The single production conditional consume named by `required_atomic_single_use_interface` is missing. Verified account and table provenance is missing |

### I4. Consumed grant to native specialist dispatch

| Item | Contract |
| --- | --- |
| Producer | Agent D |
| Consumer | Agent E |
| Input | Consumed attempt with matching `owner_id`, `attempt_token`, `fence_epoch`, and `BoundedDispatchContext` |
| Output | Live Ops `MasterLiveOpsNativeResult` beside `LiveOpsRunResult`. Historical readiness envelope with `finalization_performed=False`. Decision `MasterDecisionTargetResolution` with `decision_request is None` |
| Identity binding | Identity tuple, `correlation_id`, ceilings, `accepted_at_utc`, `deadline_utc`, fence fields. Live Ops bridge also keeps `specialist_request_id` and `application_request_time_utc` |
| Authorization binding | Dispatch in the existing orchestrator requires a consumed local grant and a current fence. The scheduler does not issue the grant. `PRODUCTION_DISPATCH_ENABLED` is false. Readiness `dispatch_permitted` stays false |
| Failure | `consumed_grant_required`, `specialist_execution_not_granted`, `execution_authority_not_granted`, `production_dispatch_disabled`, `model_origin_dispatch_rejected`. `invoke_specialist` raises `specialist_invocation_not_granted`. Cancellation and deadline fail before `run` |
| Trust boundary | A Live Ops `run` under an injected provider is offline orchestration. It is not production dispatch and not source authentication. Historical and Decision `run` stay behind the readiness gates in the stage12 module. See blocker B2 |
| Tests | Agent D tests |
| Implementation | `Sprint3CNativeSpecialistOrchestrator` Live Ops path is present and closed. Production dispatcher is missing. Historical finalization and Decision request construction remain unavailable on the readiness and resolver types |

### I5. Consumed grant to authorized read invocation

| Item | Contract |
| --- | --- |
| Producer | Agent C |
| Consumer | Agent E, and Agent D only as injected page data |
| Input | Consumed attempt plus `UntrustedReadRequest` |
| Output | `ReadReceiptCandidate` from `MasterTrustedReadExecutor.execute`, or the Sprint 3C `ScopedAwsReadResult` produced by that port |
| Identity binding | Identity, `tool_name`, `tool_call_id`, `resource_id`, `operation`, `principal_ref`, `policy_revision`, `grant_nonce`, `idempotency_key` |
| Authorization binding | `HostAuthorityKind.NONPRODUCTION_TEST_ADAPTER` only. Server tools, argument names, resources, budget, deadline, and cancellation. `allowlist_status_is_not_a_permit` rejects `WITHIN_ALLOWLIST`. Caller ceilings are ignored |
| Failure | `scan_not_permitted`, `resource_not_allowlisted`, `wildcard_resource`, `arbitrary_table_arn`, `arbitrary_sql`, `historical_interval_escalation`, `cancellation_not_host_issued`, deadline and budget denials. `issue_production_read_invocation` raises `production_grant_issuer_not_integrated` |
| Trust boundary | `approved_source_adapter` is false. `geographic_impact_verified` is false. `verified_zero_minted` is false. A fake page is not a production read. `PRODUCTION_READ_EXECUTOR_ENABLED` and `PRODUCTION_HOST_SCOPED_READ_ENABLED` are false |
| Tests | Agent C tests |
| Implementation | Offline `GET_ITEM` / `QUERY` adapter is present. Approved AWS adapter with account and table provenance is missing |

### I6. Authorized read to authenticated source evidence

| Item | Contract |
| --- | --- |
| Producer | Agent C produces the candidate. Agent E verifies it |
| Consumer | Agent E |
| Input | `ReadReceiptCandidate` or a raw observation dict, plus `MasterInvocationAuthorization`, optional expected clocks, expected source version, aircraft id, step id, and tool-call id |
| Output | `ReadReceiptVerification` and `HostEvidenceIntegration`. Local host receipt remains `HostIssuedReadReceipt` with production methods returning false |
| Identity binding | Adapter identity, `query_id` when the adapter returned one, `source_version` when the row or `SourceRecord` has one, request clock, observation clock, evaluation clock, pagination, population conditions |
| Authorization binding | Verifier is `verify_read_receipt` and `integrate_host_read_evidence`. The grant nonce copied onto a candidate does not authenticate the source. `PRODUCTION_SOURCE_AUTHENTICATOR_INTEGRATED` is false |
| Failure | `forged_read_receipt`, `read_observation_is_not_source_authentication`, clock mismatch, source-version mismatch, incomplete pagination. `open_production_source_authenticator` fails |
| Trust boundary | Local and nonproduction receipts remain `MasterSourceAuthenticity.NOT_ESTABLISHED`. `SourceAuthenticity.ESTABLISHED` is not this interface's output. See blocker B1 |
| Tests | Agent C tests for candidate fields. Agent E tests for verification. A receipt is trusted production evidence only if both the candidate came from the sealed executor and the existing verifier establishes authenticity. The verifier does not establish it today |
| Implementation | Verification that rejects promotion is present. Production source authenticator is missing |

### I7. Native specialist result and evidence to MA4 admission

| Item | Contract |
| --- | --- |
| Producer | Agent D for the native artifact. Agent E for admission |
| Consumer | Agent F |
| Input | `MasterEvidenceAdmissionInput` holding `MasterInvocationAuthorization` and one native artifact. Live Ops artifact is `LiveOpsAdmissionSources` |
| Output | `MasterEvidenceAdmissionCollection` |
| Identity binding | `master_request_id`, `invocation_id`, `specialist`, `reason_codes`, `binding_defects`, `temporal_limitations`, `source_authenticity` |
| Authorization binding | MA4 admits only after I6 reports the adapter result. `admit_evidence` in the runtime contract is not the issuer. Specialist verifier success is not source authentication |
| Failure | Serialized records, route plans, mismatched invocation ids, and the reason codes listed for Agent E |
| Trust boundary | Admission status cannot be `ADMITTED`. `source_authenticity` cannot leave `NOT_ESTABLISHED`. Adding either is an integration-owner contract change, not a stage12 edit. See blocker B1 |
| Tests | Agent E tests plus existing `test_sprint3c_evidence_response.py` and `test_sprint3b2x_ma4_evidence.py` |
| Implementation | `admit_master_evidence` is present and fail-closed. A production admission status is missing |

### I8. MA4 admission to MA5 safe response

| Item | Contract |
| --- | --- |
| Producer | Agent F |
| Consumer | The vertical-slice test and any later MA7 reader of `MasterSafetyHandoff` |
| Input | `MasterParallelContractBundle` whose evidence inputs are the MA4 inputs |
| Output | `MasterResponsePolicyHandoff`, then `MasterResponseRender` |
| Identity binding | `master_request_id`, invocation ids, `source_authenticity`, `production_authority`, `execution_authority`, `request_coverage`, limitation codes |
| Authorization binding | Response policy does not issue grants, authenticity, or operational instructions. The renderer copies the handoff and does not promote `claims_admitted` |
| Failure | Missing invocation, non-uniform native evidence, and unauthenticated source become the closed states with `claims_admitted=False` |
| Trust boundary | No policy state means "safe operational claim". Local assessment sentences are not `status_text`. `claims_admitted=True` raises |
| Tests | Agent F tests plus existing response-policy tests |
| Implementation | Closed handoff and renderer are present. A handoff that can set `claims_admitted` from an authenticated I7 admission is missing, and it stays missing until B1 is reviewed |

## 12. Dependency matrix

| Agent | Needs before its checkpoint | Can start now with | Must not import |
| --- | --- | --- | --- |
| A | Nothing from B–F | Existing ingress and policy modules | B, C, D, E, F modules |
| B | A's handoff shape | `bind_recorded_deny_identity` fixture | C, D, E, F modules |
| C | B's consumed-attempt shape | `DurableConsumedAttempt` fixture | D, E, F modules |
| D | B's fence shape | `authority_from_durable_attempt` fixture and a fake page | C, E, F modules |
| E | C's receipt shape and D's Live Ops artifact | Frozen-type fixtures | F module |
| F | E's admission inputs and an MA2 plan | Existing parallel-contract fixtures | A, B, C, D implementation modules |

C and D proceed in parallel after B's shape is frozen. E starts when C and D shapes are frozen. F starts when E's admission-input shape is frozen. Agents do not wait for all six branches before writing their own module.

## 13. Integration checkpoints

Run these while other agents continue. A missing peer is a fake object that matches the frozen fields. A fake is not a production grant and is not authenticated evidence.

| Checkpoint | When it can run | Assert |
| --- | --- | --- |
| CP0 | Immediately | Existing Sprint 3B.2X import-isolation, `test_sprint3b2x_cross_agent_end_to_end.py`, Sprint 3C vertical slice, Sprint 3D closed-flag tests, and Sprint 4/5 closed-flag tests still pass. Constants named in this document stay false. `enable_ai_query_route` and `enable_invoke` stay false |
| CP1 | Agent A module exists | Forged event does not change `principal_ref`. Policy output is the sealed `MasterRuntimePolicyEvaluation`. `decision=DENY` is not passed to `issue_production_execution_grant` |
| CP2 | Agent B module exists, using A's identity fixture | Same identity and idempotency key. First consume returns a fence. Replay is `REPLAYED`. Stale fence is rejected. `distributed_exactly_once` is false. `verified_aws_provenance` is false. Fake DynamoDB client only |
| CP3 | Agent D module exists, using B's fence fixture | `LiveOpsSpecialist.run` sees `LiveOpsRunRequest` and `LiveOpsTrustedContext`. Bridge identity equals the fence identity. Historical report has `dispatch_permitted=False` and `finalization_performed=False`. Decision resolution has `decision_request is None`. Readiness false is recorded beside the offline Live Ops call |
| CP4 | Agent C module exists, using B's scope fixture | One `GET_ITEM` or `QUERY`. Scan rejected. Empty page is `page_empty` with `verified_zero_minted=False` and `geographic_impact_verified=False`. Receipt identity equals the fence. `approved_source_adapter` is false |
| CP5 | Agent E module exists, using D's Live Ops result and C's receipt | `admit_master_evidence` keeps `SOURCE_AUTHENTICITY_NOT_ESTABLISHED`. Local `SourceAuthenticity.ESTABLISHED` does not change that field. Regional text is not polygon overlap |
| CP6 | Agent F module exists, using E's admissions | Renderer `claims_admitted` is false. Status text is a fixed sentence. Local geometry sentences are absent from `status_text`. Required limitations include `SOURCE_AUTHENTICITY_NOT_ESTABLISHED` |
| CP7 | CP1–CP6 fixtures exist | `test_stage12_vertical_slice.py` runs the Live Ops chain on fakes: principal, grant consume, ledger fence, Live Ops `run`, scoped read, MA4, MA5. One `invocation_id` throughout. Historical and Decision arms stop at their gates in the same test. No closed flag flips |
| CP8 | Separate review | Operator-supplied reviewed manifest, twelve issuance controls, verified AWS provenance, and an explicit decision to change Terraform. CP8 is not a parallel-agent exit |

The first end-to-end vertical slice is Live Ops only. Historical and Decision integration is the native-interface stop in CP3, CP5, and CP7. It does not bypass `assess_master_historical_execution_readiness`, `assess_master_decision_execution_readiness`, or `resolve_master_decision_target`.

## 14. Target scenario: California SIGMET impact and stored risk

The scenario under test is: identify aircraft impacted by California SIGMETs and report their stored risk.

The parallel phase can retrieve Live Ops pages for aircraft, hazards, hazard coordinates, encounters, and risk through I5 `GET_ITEM` or `QUERY` on allowlisted resources. It cannot report the scenario as a Master operational claim. The gates below are the existing ones. All of them have to hold before a later reviewed contract could treat a sentence as geographic impact, a complete population, or a verified zero. This phase does not add that contract.

Geographic impact, from `evaluate_source_evidence`:

- `expected_aircraft_id` and `expected_hazard_id` are both present.
- One observed record for that aircraft has both `longitude` and `latitude`.
- One observed record for that hazard has a ring of at least 4 points, closed (`ring[0] == ring[-1]`), with at least 3 distinct vertices, and a valid polygon.
- Coverage is `GeographicCoverage.INTERSECTION` or `NON_INTERSECTION` only when `_ring_intersects_point` returns a boolean. Any other geometry result is `NOT_ESTABLISHED`.
- Basis is `GeographicBasis.COMPUTED_GEOMETRY`. `SOURCE_LABEL_ESTABLISHES_GEOGRAPHY` and `REGIONAL_TEXT_ESTABLISHES_POLYGON_INTERSECTION` stay false.
- California text, the word SIGMET, a region name, a census label, and a source name are ignored as proof. They select `RejectedClaim.REGIONAL_TEXT_GEOGRAPHY` or `SOURCE_LABEL_GEOGRAPHY` when a caller also claims an intersection.
- Every item in `FACTUAL_RECORD_ADMISSION_PREREQUISITES` is met: approved executed adapter, consumed-grant binding, invocation binding, source identity, query or record identity, source version present and consistent, distinct clocks, scope match, pagination complete, population complete, freshness current, and records consistent.
- The adapter that produced the page is the sealed production authenticator. An injected client, a local seal, and `SourceAuthenticity.ESTABLISHED` do not meet that prerequisite for Master admission. See B1.

Complete population:

- `CompletenessVerdict.COMPLETE` requires `truncated` false, `has_more` false, `page_index` 0, `page_count` 1, no contradictory rows, and `rows_returned` equal to the record count, with at least one record.
- `POPULATION_COMPLETE` is unmet for `EMPTY_PAGE` and for `PARTIAL`.
- Sprint 5 records that the existing aircraft geographic collection is limited and statewide completeness is not established. A California label does not fill that gap.
- `IMPACT_COUNT_ADMITTED` is false. An impact count is `RejectedClaim.IMPACT_COUNT`.

Verified zero:

- An empty page is `CompletenessVerdict.EMPTY_PAGE`, not a verified zero.
- `EMPTY_PAGE_CREATES_VERIFIED_ZERO` is false.
- `verified_zero_minted` on the receipt stays false.
- Admission uses `VERIFIED_ZERO_NOT_INFERRED` and `VERIFIED_ZERO_CLAIM_NOT_AUTHENTICATED`.
- MA5 `UNAVAILABLE` text states that no count or zero is inferred. An empty evidence collection uses `INSUFFICIENT_EVIDENCE`, not a zero.

Stored risk:

- Report a risk level only when that level is present on an observed source record that met the record prerequisites above.
- `ABSENT_RISK_IS_LOW_RISK` is false. `RiskRecordObservation.MISSING` is not LOW.
- A missing `risk_level` is not a low risk and is not a verified zero.
- `RejectedClaim.LOW_RISK` is the existing rejection for an absent level, a LOW label, and an untrusted claimed risk. This module does not convert LOW into "safe".
- There is no `SupportedFactualClaim` for stored risk. `SupportedFactualClaim` is only `OBSERVED_SOURCE_RECORD`, `GEOMETRY_INTERSECTION`, and `GEOMETRY_NON_INTERSECTION`.
- Master response still cannot carry that record as `claims_admitted`. The vertical-slice user-visible Master text stays the fixed MA5 sentence.

Operational advice stays rejected. Markers already listed in `sprint3d_source_evidence` include recommend, divert, diversion, evacuate, descend, climb immediately, avoid the area, and safety instruction. `OPERATIONAL_ADVICE_ENABLED` is false. `PROHIBITED_V1_CAPABILITIES` remains in force.

## 15. Tests required before the parallel phase exits

Offline, in the new test files, no network:

- A: forged gateway event, direct-invoke context, untrusted `trusted=True`, synthetic principal remains non-production, public policy evaluation remains `DENY`.
- B: sign and verify, reject mutated envelope, consume once, replay, stale fence, lease expiry, TTL deletion, fake client conditional failure, `distributed_exactly_once` false, DENY not issued.
- C: allowlisted `GET_ITEM` and `QUERY`, reject Scan and SQL, reject out-of-scope resource, reject interval over 7 days without clipping, idempotent second call, cancellation, timeout, empty page, source clock distinct from deadline, receipt authenticity fields closed.
- D: Live Ops path with fake provider and fake page; reject unconsumed grant; reject second dispatch; historical correlation without finalize and without the Sprint 3D or Sprint 5 historical executors; decision resolver without `DecisionSpecialist.run`; conflicting decision targets rejected.
- E: local receipt rejected as production evidence; empty read; missing risk; California text; Live Ops all-verified is not source authentication; local `ESTABLISHED` does not change `MasterSourceAuthenticity`; historical run is not a final artifact; decision comparison ids are not a target.
- F: MA5 limitations present; `claims_admitted` false; fixed status sentence; local factual sentences excluded; prohibited capability text absent.
- CP7 vertical slice joins the six fakes on one invocation id and stops Historical and Decision at their gates.

Existing tests stay as they are. New tests do not delete, skip, or weaken them.

AWS nonproduction, IAM changes, Terraform apply, and live model calls stay in CP8. They are not part of parallel exit.

## 16. Security invariants

- The principal is server-owned. Caller JWT-looking fields are observations.
- Lambda invoke path stays the reviewed API Gateway source ARN for `POST /ai/query` plus `apigateway.amazonaws.com`. Wildcard invoke, the operational Lambda, function URLs, and other principals stay issuance blockers.
- Session, invocation, and principal ids match across I1–I8 or the stage fails closed.
- Grants are signed when a local harness test signs them, time-bounded, and bound to one principal, one session, one invocation, and one resource scope. The local signature is not production issuance.
- Ledger consumption is a conditional write with a fence. Retries and concurrent attempts replay or reject.
- Exactly-once specialist execution is not claimed from that write.
- Reads are `GET_ITEM` and `QUERY` on allowlisted resources.
- Budgets and deadlines are the server values. Caller ceilings are ignored.
- Cancellation and timeout are host-owned.
- Application, source, and evaluation clocks stay distinct fields.
- Pagination reports `has_more`, `truncated`, and row counts. A partial page is not complete coverage.
- An empty page does not create a verified-zero claim.
- A missing risk record does not become a low risk.
- California text does not establish aircraft-SIGMET polygon intersection or an impacted-aircraft count.
- Response text does not add safety instructions or diversion instructions.
- `MasterRouteExecutionAuthority` stays `DENIED`. `enable_ai_query_route` stays false. `enable_invoke` stays false.

## 17. Unresolved blockers

These items prevent safe parallel completion of the named behavior. Agents must not resolve them by editing a shared enum, flipping a flag, or choosing one of the conflicting paths inside a stage12 module.

### B1. Master authenticity and factual response cannot represent an admitted aviation claim

`MasterEvidenceAdmission.__post_init__` rejects every `source_authenticity` other than `NOT_ESTABLISHED` and requires `SOURCE_AUTHENTICITY_NOT_ESTABLISHED` in `reason_codes`. `MasterAdmissionStatus` has no `ADMITTED`. `MasterResponsePolicyHandoff` rejects `claims_admitted=True` and rejects any `status_text` other than the four fixed sentences. It also requires `SOURCE_AUTHENTICITY_NOT_ESTABLISHED` in `limitations`.

`sprint3d_source_evidence.SourceAuthenticity` has `ESTABLISHED`. `SourceEvidenceAssessment.factual_claims_admitted` can be true. `_admitted_text` can emit observed-record and geometry sentences. `_limitations` omits `SOURCE_AUTHENTICITY_NOT_ESTABLISHED` when the local enum is `ESTABLISHED`. `shared_contract_blockers()` lists the shared-contract gap and leaves the constants closed.

This freeze does not add an authenticity member, an admission status, or a response state. Until a separate review changes those constructors and their tests together, the California SIGMET scenario cannot be returned as a Master factual claim. CP7 asserts the closed handoff.

### B2. Historical and Decision execution paths disagree, and the readiness gates stay closed

`assess_master_historical_execution_readiness` forces `dispatch_permitted=False`, `finalization_performed=False`, `evidence_issued=False`, and `stops_before_execution_authorization=True`.

`sprint3d_native_specialists.execute_historical_native` calls `HistoricalAnalyticsSpecialist.run` and `finalize_historical_specialist_run`, and reads through `Sprint3CScopedReadPort` (DynamoDB `QUERY`). `sprint4_integration_host.SPRINT4_UNRESOLVED_SEAMS` says that path is not the authorized historical fact path. `sprint4_historical_query_runtime` and `sprint5_master_runtime.execute_sprint5_historical_athena` are the Athena/S3 path. `SPRINT4_HISTORICAL_DYNAMODB_QUERY_SUBSTITUTED` and `SPRINT5_HISTORICAL_DYNAMODB_QUERY_SUBSTITUTED` are false. `PRODUCTION_HISTORICAL_ATHENA_ENABLED` is false. `HISTORICAL_QUERY_IAM_ATTACHED` is not an attached live policy for this phase.

`resolve_master_decision_target` forces `decision_request=None`. `HOST_PROOF_ISSUER` is `"unavailable"`. `sprint3d_native_specialists.execute_decision_native` can call `DecisionSpecialist.run` after an injected catalog. `sprint4_integration_host` says the LangGraph Decision path still requires `FakeDecisionReadCatalog` and does not call `execute_sprint4_decision_live`. `PRODUCTION_DECISION_LIVE_AWS_ENABLED` is false.

Agent D's stage12 module uses the readiness and resolver stops. It does not call `execute_historical_native`, `execute_sprint5_historical_athena`, `execute_decision_native`, or `execute_sprint4_decision_live`. Selecting one of those as the Stage 12 path would be a trust-boundary change. It is not made here. Historical and Decision remain supported at their native interfaces and do not pass those gates in this phase.

### B3. Production consume, provenance, and route activation stay outside this phase

`required_atomic_single_use_interface().implemented` is false. The signed nonce and the ledger nonce differ. `DynamoDbMasterExecutionLedgerStore` has no verified account or table provenance. `InvocationProvenanceStanding` for the public gateway path is `NOT_ATTESTED`. All twelve `ISSUANCE_CONTROL_IDS` are unsatisfied, including same-account `lambda:InvokeFunction` and absent `authorization_scopes` review. `enable_ai_query_route` and `enable_invoke` stay false.

No agent flips these. CP8 is a separate review.

### B4. Stale documentation must not be implemented

`docs/ai/architecture.md` and `docs/ai/master-agent.md` still describe Master execution as having no specialist dispatch from `master_*.py`, and they cite a historical verification commit. The current tree contains Sprint 3C, 3D, 4, and 5 orchestrators that call native `run` methods while production flags stay false. Implementation follows this freeze and the source modules named here.

## 18. Parallel launch

| Agent | Ready to implement in parallel | Ready to change a trust boundary |
| --- | --- | --- |
| A. Ingress and principal | Yes. New module only. Closed issuers stay closed | No |
| B. Grant and ledger | Yes. New module, fake DynamoDB client, existing conditional expressions | No. Atomic production consume and AWS provenance stay missing |
| C. Scoped reads and receipt candidates | Yes. New module behind the existing denials | No. Source authentication stays off |
| D. Specialist orchestration | Yes. Live Ops through the existing orchestrator. Historical and Decision stop at the current gates | No. B2 stays unresolved |
| E. Evidence and reconciliation | Yes. Existing admission, with local assessments kept beside it | No. B1 stays unresolved |
| F. Grounded response | Yes. Existing renderer and fixed sentences | No. `claims_admitted` stays false |

All six agents can launch at the same time. None of the six is ready for production. The parallel phase leaves authentication, ledger fencing, read scope, geographic claims, and aviation-evidence rules at their current closed settings.

## 19. Stage 12 — Nonproduction Multi-Invocation Membership Extension

Schema: `wilvor.ai.stage12.shared_contract.amendment.nonproduction_multi_invocation.v1`

Status: contract amendment only. This section authorizes a later implementation. It does not implement that change, and it does not authorize production execution, production grant issuance, source authentication, or a factual Master answer.

### 19.1 Reason

`MasterRoutePlan` already retains up to `MAX_ROUTE_STEPS` (4) planned invocations, and at most `MAX_DECISION_STEPS` (1) Decision step. `MasterPlanningSessionRegistry.associate_invocation` and `NonproductionIngressPolicyPort.bind` select one invocation object. A second original plan member raises `multiple_invocations_rejected` or `wrong_invocation` before a proof is admitted and before a local-harness grant is consumed.

The current Stage 12 scheduler records that second step as `BLOCKED_AUTHORIZATION`. That behavior stays correct until the methods in this section exist. This amendment does not treat the existing block as a defect in the production controls.

### 19.2 What this amendment changes, and what it leaves frozen

Sections 1–18 stay as written. In particular:

- Section 4 still freezes every shared module for every purpose other than the future additive edits named below.
- Section 5 still defines `Stage12IngressPrincipalPort.evaluate` as the one-invocation handoff. That method stays one-invocation.
- Section 13 CP7 stays the original single-invocation vertical slice: one `invocation_id` through principal, grant, fence, Live Ops `run`, scoped read, MA4, and MA5. CP7 is not this extension and is not replaced by it.
- Sections 16 and 17 stay in force. B1, B2, and B3 stay unresolved. This amendment does not add an authenticity member, an `ADMITTED` status, or a factual response state.

The only future implementation this amendment authorizes is an additive, nonproduction membership and bind path in these modules:

| Module | Future change |
| --- | --- |
| `functions/shared/wilvor_ai/master_planning_session.py` | Add the two methods in section 19.3. Do not change `associate_invocation` or `selected_invocation` |
| `functions/shared/wilvor_ai/master_host_ingress_policy_integration.py` | Add `bind_retained_member`. Do not change `bind` or `present_again` |
| `functions/shared/wilvor_ai/sprint3c_ingress_principal.py` | Add `evaluate_retained_member`. Do not change `evaluate` |
| `functions/shared/wilvor_ai/stage12_ingress_principal.py` | Add `evaluate_retained_member`. Do not change `evaluate` |
| `functions/shared/wilvor_ai/stage12_multistep_orchestration.py` | Call the new membership API from the multi-step scheduler only |
| `functions/shared/wilvor_ai/stage12_integration_host.py` | Call the new Stage 12 evaluate method from `run_nonproduction_multistep` only |

`run_nonproduction_live_ops` stays on `evaluate` and `bind`. No existing single-invocation method becomes a multi-invocation method by default, by an optional flag, or by a silent change of rejection behavior.

The only authorized callers of the new methods are `stage12_multistep_orchestration.py` and `stage12_integration_host.py`. `bind_retained_member` does not observe specialist outcomes. The dependency gate in section 19.4 is therefore an obligation on those callers, and section 19.6 case 12 is the check that a dependent received no proof and no grant. A caller outside those two modules is outside this amendment.

Every other module stays frozen, including `master_application_principal.py`, `stage12_grant_ledger.py`, `master_execution_integration.py`, `master_session_origin_boundary.py`, `master_routing.py`, `master_parallel_contracts.py`, native specialists, Terraform, CI, and deployment settings. Historical and Decision readiness gates stay the gates in B2. This amendment does not select `execute_historical_native`, `execute_sprint5_historical_athena`, `execute_decision_native`, or `execute_sprint4_decision_live`.

### 19.3 Additive public interfaces

Ownership of the future methods follows the modules in section 19.2. The planning-session methods own membership only. The ingress methods own one synthetic admission and one public `DENY` evaluation per call. None of these methods issues a grant, consumes a ledger attempt, or dispatches a specialist.

`MasterPlanningSessionRegistry.associate_plan_invocations(self, record: MasterPlanningSessionRecord, invocations: tuple[MasterInvocationAuthorization, ...]) -> tuple[MasterInvocationAuthorization, ...]`

Retain invocation objects that are already on the one retained plan. Return those retained objects in plan order, not caller order. The same object presented again is idempotent and does not create a second entry. An empty tuple raises `invalid_invocation_authorization` and does not clear membership. A string, a nested collection, or any object whose type is not `MasterInvocationAuthorization` raises `copied_invocation_identifier` for a string and `forged_invocation_rejected` otherwise. A copy or `from_dict` reconstruction with the same `invocation_id` raises `copied_invocation_identifier`. An invocation from another plan or session raises `wrong_invocation`. A substituted or deserialized plan fails through the existing `require_retained_plan` codes `reconstructed_plan_rejected`, `deserialized_plan_rejected`, and `forged_plan_rejected`. Membership length cannot exceed `len(plan.steps)`, which cannot exceed 4. A closed or invalidated session raises `session_closed` or `session_invalidated`. This method does not write `selected_invocation` and does not call `associate_invocation`.

`MasterPlanningSessionRegistry.retained_plan_invocations(self, record: MasterPlanningSessionRecord) -> tuple[MasterInvocationAuthorization, ...]`

Return the retained member objects in plan order. An empty result is an empty tuple, not a selected invocation. This method does not authenticate the caller and does not authorize execution.

`NonproductionIngressPolicyPort.bind_retained_member(self, *, manifest: ServerOwnedGatewayManifest, event: object, host_identity: IndependentlyHostAuthenticatedIdentityInput, registry: MasterPlanningSessionRegistry, planning_record: MasterPlanningSessionRecord, invocation: MasterInvocationAuthorization, server: ServerPolicyInputs, evaluation_epoch: int, lambda_context: object | None = None, trusted: object | None = None, policy_step: MasterRouteStepPlan | None = None, policy_invocation: MasterInvocationAuthorization | None = None, envelope_overrides: Mapping[str, object] | None = None) -> NonproductionIdentityPolicyBinding`

Bind one invocation that `retained_plan_invocations` already returned for this record. The invocation check is `is` against that retained object and against `step.invocation` on the retained plan. Do not call `associate_invocation` or `_selected_invocation`. An invocation that is on the plan but not yet retained raises `invocation_not_retained`. The returned binding uses the existing `NonproductionIdentityPolicyBinding` type: disposition `NONPRODUCTION`, `redeemable=False`, public policy decision `DENY`, `authority_origin=NOT_ESTABLISHED`, `execution_authority=DENIED`, and `production_authority=DENIED`. `present_again` on that binding still raises through the existing proof port.

`Sprint3CIngressPrincipalPort.evaluate_retained_member` takes the same keyword arguments as `Sprint3CIngressPrincipalPort.evaluate` and returns `Sprint3CIngressPrincipalResult`. It calls `bind_retained_member` instead of `bind`. It keeps the existing closed-flag checks, the untrusted-event classification, and `present_again`.

`Stage12IngressPrincipalPort.evaluate_retained_member` takes the same keyword arguments as `Stage12IngressPrincipalPort.evaluate` and returns `Stage12IngressPrincipalResult`. It keeps `_require_same_request`, browser-id and client-subject rejection, and the public `DENY` confirmation, then calls `Sprint3CIngressPrincipalPort.evaluate_retained_member`.

Existing methods that stay unchanged, including their signatures and their current rejections:

- `associate_invocation`
- `selected_invocation`
- `NonproductionIngressPolicyPort.bind`
- `Sprint3CIngressPrincipalPort.evaluate`
- `Stage12IngressPrincipalPort.evaluate`
- `NonproductionPrincipalProofPort.admit`
- `NonproductionPrincipalProofPort.present`
- `NonproductionPrincipalProofPort.lifecycle`

A second `associate_invocation` on one session still raises `multiple_invocations_rejected`. A second `bind` or `evaluate` for a different invocation still raises `wrong_invocation`.

### 19.4 Security invariants

#### Retained-plan identity

Every retained invocation is the original Python object on the one retained `MasterRoutePlan`. Comparison uses `is`. Matching `invocation_id` text is not membership. Copied objects, reconstructed objects, foreign-session invocations, substituted plans, and caller-supplied invocation id strings are rejected with the codes in section 19.3. Retained membership is not production authentication, not a principal, and not a grant. `AUTHORIZED_PLAN` remains a bounded planning outcome. It is not execution permission.

#### Independent per-step proof

Each step that is allowed to execute requires its own sealed nonproduction admission. The admission has its own `proof_id` and its own synthetic `principal_ref`, minted by the existing `NonproductionPrincipalProofPort` on the port already held by the ingress object. The host constructs `IndependentlyHostAuthenticatedIdentityInput` inside the trusted test harness. An event field, a browser id, a client subject, or an extra caller argument does not choose the proof and does not mint authority.

The proof port's replay set stays as it is. A repeated `proof_id` on that port raises `replayed_principal`. `present` consumes the descriptor by object identity. `present_again` rejects it. This amendment does not clear `_proofs` or `_consumed`, and it does not add a retry that reuses a consumed proof.

These fields stay aligned with the original request and the gateway observation: `master_request_id`, `planning_session_id`, `correlation_id`, `application_request_time_utc`, issuer, audience, subject, scopes, route, and `gateway_request_id`. `gateway_request_id` must still match the event observation. `purpose` on that identity must equal that invocation's `purpose`. A second step uses a new `proof_id`. It does not use a new gateway request id to represent the same request.

These fields are invocation-scoped: `proof_id`, `invocation_id`, `step_id`, `specialist_request_id`, `principal_ref`, grant idempotency key, grant nonce, attempt token, and fence epoch.

#### Independent execution authority

The future host calls the existing Agent B `consume_local_grant` once per admitted step. Each executable step has its own local-harness grant, grant nonce, idempotency key, ledger attempt, and fence. The ledger sort key remains `invocation_id#purpose`. A grant, a consumed attempt, a fence, or a read permission from one invocation is not presented for another. Replaying one invocation stays `REPLAYED` and does not open a second start.

A planned step does not authorize itself. A completed prerequisite does not authorize its dependent. Dependency output is data. It is not a proof, a grant, or a dispatch permit.

#### Dependency behavior

The scheduler may retain a dependent invocation object before that step runs. Membership of that object is not a proof and is not a grant. The host must not call `evaluate_retained_member`, `bind_retained_member`, or `consume_local_grant` for a step until every step named by that step's `depends_on` has completed a native specialist run under this same retained plan. A failed, canceled, stale, expired, or readiness-stopped prerequisite blocks the dependent with no proof admission, no ledger consume, and no specialist call.

Each specialist execution passes `selected_step_id` for that step and passes only that step's consumed authority. A call that omits `selected_step_id` while several authorities are present is not a legal use of this extension. The host must not dispatch every eligible step in one generic call merely because those authorities exist.

#### Concurrency and invalidation

Membership reads and writes use the existing `MasterPlanningSessionRegistry` lock. Distinct original plan members retained concurrently are both kept. Two retains of the same object leave one entry. The legacy `associate_invocation` race still has one winner and still rejects the second legacy call.

The registry lock is not held during `admit`, `present`, `consume_local_grant`, or specialist `execute`. After proof admission returns, and again immediately before `consume_local_grant`, the host re-acquires the lock and checks all of the following: the session is `OPEN`, the plan object `is` the retained plan, and the invocation `is` still a retained member. If any check fails, the host does not return an actionable binding and does not consume a grant.

If `admit` has already recorded the `proof_id` and a later check finds the session invalidated or closed, that proof stays consumed. The implementation must not remove it from the port to allow a retry. `_wipe` clears the new membership tuple together with `selected_invocation`. A closed or invalidated session produces no later binding.

Cancellation and revocation stay on the existing ledger and orchestrator boundaries. `cancel_attempt` before dispatch makes that attempt's fence unreadable and blocks that attempt's read and specialist entry. `host_cancelled` is observed at the start of `Stage12SpecialistOrchestrator.execute`, before the selected step runs. Neither control interrupts `LiveOpsSpecialist.run` after that call has entered. This amendment does not claim atomic cancellation of an in-process specialist. A cancel, deadline, or stale fence discovered after entry fails the next fence check and blocks any dependent step. Cancelling one invocation does not cancel another invocation's fence.

Both steps share the session deadline already stored on the retained plan. This amendment does not create a second deadline clock.

### 19.5 Controls that remain unchanged

These objects and flags stay at their current definitions and current forced values:

- `InvocationSelectionBoundary`
- `INVOCATION_SELECTION_LIMIT` of 1
- `MasterExecutionInspection`, including `selected_invocation_count` of 0 or 1 and `multi_invocation_execution_supported=False`
- `AUTHORIZED_MULTI_INVOCATION_EXECUTION_AVAILABLE` false
- `multi_invocation_execution_available` false
- Production grant issuers, including `issue_production_execution_grant`
- Production principal issuance, including `issue_application_principal` and `issue_production_application_principal`
- Production specialist dispatch and `invoke_specialist`
- Production AWS reads and `open_production_scoped_read`
- `MasterSourceAuthenticity.NOT_ESTABLISHED`
- MA5 `claims_admitted=False`

The future implementation must not report nonproduction multi-step execution by constructing `MasterExecutionInspection` or `InvocationSelectionBoundary` with a selection count above one, and it must not set `multi_invocation_execution_supported` or `AUTHORIZED_MULTI_INVOCATION_EXECUTION_AVAILABLE`. Those inspectors remain the legacy one-selection boundary. They are not evidence that this extension is authorized. A later reader who needs to show two offline Live Ops runs uses the Stage 12 multi-step result and the two native run objects, not those inspectors.

`MasterRouteExecutionAuthority` stays `DENIED`. `enable_ai_query_route` stays false. `enable_invoke` stays false. A local-harness grant remains not a production grant.

### 19.6 Tests the future implementation must add

Add `tests/contracts/test_nonproduction_plan_invocation_membership.py`. Extend `tests/contracts/test_stage12_multistep_orchestration.py`. Do not delete, skip, or weaken existing `test_master_planning_session.py`, `test_sprint*.py`, `test_master*.py`, or `test_sprint3b2*.py` assertions. Those tests must still pass, including the legacy one-winner `associate_invocation` tests.

Required cases:

1. Two distinct invocation objects from the same retained plan are both retained by `is`. `selected_invocation` stays unset unless the legacy method was called.
2. Two sealed admissions on one existing proof port have different `proof_id` values and different synthetic `principal_ref` values, and the same `master_request_id`, `planning_session_id`, `correlation_id`, and `gateway_request_id`.
3. Two consumed attempts have different idempotency keys, grant nonces, attempt tokens, and fence epochs. Neither attempt is accepted for the other invocation.
4. Reusing one `proof_id` raises `replayed_principal`. `present_again` rejects the first descriptor.
5. Reusing one invocation replays the ledger attempt and does not dispatch again.
6. A reconstructed invocation with the same id raises `copied_invocation_identifier`.
7. An invocation from another planning session raises `wrong_invocation`.
8. A reconstructed or substituted plan raises `reconstructed_plan_rejected` or `deserialized_plan_rejected`.
9. Concurrent retains of two distinct plan members both succeed. Concurrent legacy `associate_invocation` calls still have one winner.
10. Session invalidation clears membership. A proof consumed before that invalidation is observed stays consumed, and no actionable binding is returned.
11. An expired or canceled second step does not read and does not run, and it does not consume the first step's fence.
12. A failed prerequisite blocks the dependent with zero proof admissions, zero consumes, and zero specialist calls.
13. `associate_invocation`, `bind`, and both existing `evaluate` methods still reject a second invocation. `run_nonproduction_live_ops` on a two-step plan still stops at `ingress_binds_one_selected_invocation`.
14. Production issuance and dispatch stay `DENIED`. `issue_production_execution_grant()` still raises.
15. MA4 and MA5 still reject unauthenticated aviation facts. `claims_admitted` stays false. `MasterSourceAuthenticity` stays `NOT_ESTABLISHED`. No count, verified zero, aircraft impact, or LOW risk is inferred.

### 19.7 Acceptance criteria for the future implementation

The acceptance plan is one retained Master plan with two Live Ops steps, an explicit dependency, at most one Decision step elsewhere in the suite, and no new specialist framework. Both steps execute through the existing native `LiveOpsSpecialist.run` path and the existing Stage 12 scoped-read adapter. `two_step_execution_completed` may be true only when both of those native runs actually completed. It is false when two grant objects exist, two steps were only scheduled, or the second step was blocked.

Both completed steps have different invocation ids, `proof_id` values, synthetic principal handles, idempotency keys, grant nonces, consumed attempts, and fences. Each step independently passes the existing nonproduction identity check, public `DENY` policy, local-harness consume, ledger fence, deadline, cancellation, and allowlisted tool-read checks. The second step's proof is admitted and its grant is consumed only after the first step's native run has completed. Each dispatch passes that step's `selected_step_id` and that step's authority only.

Both original evidence receipts are correlated to their own invocation objects under the same retained plan. Receipt and native-artifact checks use object identity. MA4 and MA5 still refuse unauthenticated aviation facts.

Historical and Decision steps, if present, still stop at the existing readiness gates. A readiness stop is not a native completion and does not make `two_step_execution_completed` true.

### 19.8 Unresolved limit that implementation must not paper over

This amendment does not make Historical or Decision native execution available. B2 stays closed. It does not make a shared session deadline into a per-step deadline. It does not make in-process specialist cancellation atomic. An implementation that needs to raise `INVOCATION_SELECTION_LIMIT`, set `multi_invocation_execution_supported`, clear the proof replay set, or replace `associate_invocation` is outside this amendment and must be rejected.
