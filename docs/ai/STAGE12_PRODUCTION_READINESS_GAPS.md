# Stage 12 production readiness gaps

Status: prerequisite report for Step 24. This document does not authorize production AI, production grant issuance, source authentication, or a factual Master answer.

Checker: `functions/shared/wilvor_ai/stage12_production_readiness.py`
Schema: `wilvor.ai.stage12.production_readiness.v1`
Branch inspected: `ai/stage12-w2-e-security`

`assess_stage12_production_readiness` calls the existing closed contracts and records every requirement as `BLOCKED`. `production_ready` stays false. `claims_admitted` stays false. `MasterSourceAuthenticity` stays `NOT_ESTABLISHED`. `MasterAdmissionStatus` has no `ADMITTED` member. No AWS client is constructed, and no Terraform file is changed.

A disabled route manifest, a static `enable_ai_query_route = false`, a static `enable_invoke = false`, a local-harness grant, a synthetic principal, a fake DynamoDB client, and a caller assertion were not accepted as production evidence.

## Priority

Activation stays blocked until every row below is closed by its owner and then accepted by a separate activation decision. The order is the dependency order, not permission to start the later rows early.

1. Unresolved contract decisions B1, B2, B3, and section 19.8. Code cannot represent an admitted aviation claim, an attested invocation, or atomic in-process cancellation.
2. Operator and AWS verification of account, region, table, IAM, and the twelve issuance controls. Repository defaults are not that verification.
3. Implementable seams: host identity outside the event, atomic single-use consume, distributed fencing, authenticated receipts, clocks, source version, pagination, and geospatial proof.
4. Explicit activation decisions. Those functions and flags stay closed after the seams exist until a reviewed change opens them.

Section 19 does not change this order. Retained plan membership, a second synthetic proof, and a second local-harness grant are not production authentication.

## Requirement matrix

| ID | Owner | Evidence that would be required | Current result | Class |
| --- | --- | --- | --- | --- |
| S12-E24-ING-01 | `master_application_principal.py`, `stage12_ingress_principal.py` (Agent A) | Reviewed host proof, outside the Lambda event, with a record kind other than the current synthetic and descriptive members | `issue_production_application_principal` raises `production_principal_issuance_unavailable`. `PRODUCTION_PRINCIPAL_ISSUANCE_AVAILABLE` is false | Implementable prerequisite |
| S12-E24-ING-02 | `master_gateway_identity.py`, `master_gateway_runtime_boundary.py` (Agent A records; operator supplies the live review) | Live API id, account, region, execution ARN, and CloudTrail evidence that the invoker was API Gateway. A contract member that can represent attested provenance without treating the event as that proof | `InvocationProvenanceStanding` is only `NOT_ATTESTED`. `allows_production_issuance` is false. The disabled manifest leaves account, region, and API id empty | Operator / AWS verification |
| S12-E24-ING-03 | `master_gateway_runtime_boundary.py` `ISSUANCE_CONTROL_IDS` (operator) | All twelve controls satisfied from live AWS, not from this module: resource policy scoped to `POST /ai/query`, no wildcard invoke, no other principal, same-account identity policy closed, integration target, JWT issuer and audience, `$default` stage and route, qualifier, operational Lambda separation, separate log group, no function URL or async source, live deployment inspected | Every `IssuanceControl.satisfied` is false | Operator / AWS verification |
| S12-E24-ING-04 | `master_application_principal.py` `LAMBDA_INVOKE_BOUNDARY` (operator) | `lambda:GetPolicy` on the AI function and a reviewed same-account identity-policy decision for `lambda:InvokeFunction` | `LIVE_IDENTITY_POLICY` and `LIVE_RESOURCE_POLICY` are `NOT_INSPECTED`. `SPRINT3C_IAM_INVOKE_BOUNDARY_REVIEWED` is false | Operator / AWS verification |
| S12-E24-ING-05 | `NonproductionPrincipalProofPort` (Agent A) | A production proof lifecycle that is not `SYNTHETIC_TEST_ADMISSION` or `CONSUMED_SYNTHETIC_ADMISSION`, including replay and present-again rejection | Stage 12 and Sprint 3C principal issuance flags are false. The production issuer raises | Implementable prerequisite |
| S12-E24-ING-06 | `master_runtime_policy.py` (Agent A) | A reviewed decision to let a policy evaluation become execution authority | `promote_policy_evaluation_to_permit` raises. Gateway `execution_authority` and `production_authority` are `DENIED`. `HOST_GRANT_ISSUER_AVAILABLE` is false | Explicit activation decision |
| S12-E24-GRT-01 | `master_execution_grants.py`, `stage12_grant_ledger.py` (Agent B) | A production signing-key store and `issue_production_execution_grant` opened by a separate change | The issuer raises `production_grant_issuance_closed`. `refuse_production_grant_issuance` returns `production_grant_issued` false. `LOCAL_HARNESS_IS_PRODUCTION_AUTHORIZATION` is false | Explicit activation decision |
| S12-E24-GRT-02 | `master_host_grant_ledger_integration.py` (Agent B) | One conditional write that consumes the signed grant nonce and the ledger nonce together. `required_atomic_single_use_interface().implemented` true only when that write exists | `implemented` is false, `distributed_exactly_once` is false, and `bind_production_grant_to_master_ledger` raises `ledger_not_integrated` | Implementable prerequisite |
| S12-E24-GRT-03 | `master_execution_ledger.py`, `sprint3c_grant_ledger.py` (Agent B; Sprint 3D ledger) | Distributed fencing across instances, with replay rejected by the durable ledger rather than a process-local lock | `PROCESS_LOCAL_LOCK_IS_DISTRIBUTED_ATOMICITY`, `HMAC_PREVENTS_REPLAY`, `SPRINT3C_DISTRIBUTED_EXACTLY_ONCE`, and `SPRINT3D_DISTRIBUTED_EXACTLY_ONCE` are false. `DURABLE_ADAPTER_TYPE_IS_VERIFIED_AWS_PROVENANCE` is false | Implementable prerequisite |
| S12-E24-GRT-04 | `master_execution_ledger.py` and contract section 19.8 | A contract for cancellation that does not treat TTL deletion as first use and does not claim atomic cancel after `LiveOpsSpecialist.run` has been entered | `TTL_DELETION_IS_CORRECTNESS` is false. Section 19.8 leaves in-process cancellation and the shared session deadline unresolved | Unresolved contract decision |
| S12-E24-GRT-05 | `sprint3c_grant_ledger.py` `DurableConsumedAttempt` (Agent B) | A consume record whose principal, session, and invocation binding is authenticated, and whose closed flags can be true only after GRT-01 and GRT-02 | `PRINCIPAL_REF_IS_AUTHENTICATED_BY_THIS_MODULE` is false. Constructing a consumed attempt with `production_grant=True` does not yield a production grant | Implementable prerequisite |
| S12-E24-AWS-01 | `sprint3d_aws_execution.py` (Sprint 3D; operator) | Live `GetCallerIdentity`, `DescribeTable`, and `SimulatePrincipalPolicy` for the reviewed role, account, region, ledger table, and read tables. `live_aws_blockers()` empty only after that review | `review_aws_execution_authority` without those results refuses. `open_production_aws_execution` raises `production_execution_closed`. An environment gate match is not account provenance | Operator / AWS verification |
| S12-E24-AWS-02 | `master_trusted_read_executor.py`, `master_host_scoped_read_integration.py`, `stage12_scoped_read.py` (Agent C) | `open_production_executor` and `open_production_scoped_read` opened only after AWS-01 and GRT-01 | Both raise `production_read_executor_not_enabled`. `HostAuthorityKind` is `NONPRODUCTION_TEST_ADAPTER` or `ABSENT` | Explicit activation decision |
| S12-E24-AWS-03 | `master_authenticated_read_receipt.py` (Agent C and Agent E) | A host-issued `TrustedAwsSourceReceipt` bound to the consumed grant and invocation. `ReadOrigin` would need a production member that this checker must not invent | `assess_untrusted_read_subject` returns `NOT_A_RECEIPT` and `UNRESOLVED`. `SOURCE_AUTHENTICATED_READ_AVAILABLE` is false. `ProductionOrigin` is only `UNRESOLVED` | Implementable prerequisite |
| S12-E24-AWS-04 | `master_authenticated_read_receipt.py` (Agent C) | Distinct application, source, and evaluation clocks from the trusted adapter, not copied timestamps | `ReadReceiptGap.TIMESTAMPS_NOT_ORIGIN_PROOF` remains a gap. `PRODUCTION_ORIGIN_RESOLVED` and `AWS_CONNECTION_IMPLEMENTED` are false | Implementable prerequisite |
| S12-E24-AWS-05 | `master_authenticated_read_receipt.py`, `sprint3d_aws_execution.py` read contract (Agent C) | Native `source_version`, query identity, and complete authorized pagination. Empty or truncated pages stay incomplete | `exclusive_start_key_accepted` is false. `EMPTY_ROWS_CREATE_VERIFIED_ZERO` is false. `COMPLETE_AUTHORIZED_POPULATION` is `UNRESOLVED` | Implementable prerequisite |
| S12-E24-EVD-01 | `master_evidence_admission.py`, `master_host_evidence_integration.py` (Agent E; B1) | A reviewed change to `MasterSourceAuthenticity` and the admission constructor, done together with their tests. Sprint 3D `SourceAuthenticity.ESTABLISHED` is not that change | Members are only `NOT_ESTABLISHED`. `open_production_source_authenticator` raises. `PRODUCTION_MA4_ADMISSION_AVAILABLE` and `PRODUCTION_SOURCE_AUTHENTICATOR_INTEGRATED` are false | Unresolved contract decision |
| S12-E24-EVD-02 | `ma4_integration_requirements`, `stage12_evidence_reconciliation.py` (Agent E) | Every `Ma4IntegrationRequirement` resolved by its named producer, and `MasterRequestCoverage` established | Every MA4 finding is `UNRESOLVED` and `satisfied` false. Gateway request coverage is `NOT_ESTABLISHED` | Implementable prerequisite |
| S12-E24-EVD-03 | `master_authenticated_read_receipt.py`, `stage12_scoped_read.py` (Agent E) | Polygon intersection proof for a SIGMET geometry. Regional text is not that proof | `CALIFORNIA_LABEL_PROVES_SIGMET_INTERSECTION` is false. A California receipt is `FORGED_REGIONAL_IMPACT` with `POLYGON_INTERSECTION_NOT_ESTABLISHED` | Implementable prerequisite |
| S12-E24-EVD-04 | `stage12_evidence_reconciliation.py` (Agent E; B1) | An admitted risk claim that is consistent with authenticated evidence. Absence must not become LOW | `ABSENT_RISK_IS_LOW_RISK` and `STAGE12_ABSENT_RISK_IS_LOW_RISK` are false. Blocked transitions include "missing risk is not LOW" | Unresolved contract decision |
| S12-E24-EVD-05 | `master_evidence_admission.py`, `master_response_renderer.py`, `stage12_grounded_response.py` (Agent E and Agent F; B1) | `ADMITTED` and `claims_admitted=True` only after B1 changes the constructors and the MA5 tests together | `promote_stage12_claim_to_production` raises `operational_claim_not_admitted`. `MasterResponseRender(claims_admitted=True)` raises. `STAGE12_PRODUCTION_CLAIM_PROMOTION_ENABLED` is false | Unresolved contract decision |
| S12-E24-EVD-06 | `sprint5_copilot_host.py`, `modules/operational_api`, `modules/ai_host` (Agent F; operator) | Live route review plus an explicit decision to call `activate_public_ai_query_route` and to set the route and invoke switches | `activate_public_ai_query_route` raises `ai_query_route_must_remain_disabled`. `SPRINT5_AI_QUERY_ROUTE_ENABLED` is false. `PRODUCTION_DISPATCH_ENABLED` is false | Explicit activation decision |
| S12-E24-EVD-07 | Contract blocker B2. `sprint3d_native_specialists.py` is not a Stage 12 owner | One reviewed Historical path and one reviewed Decision path. The checker must not select `execute_historical_native`, Athena, `execute_decision_native`, or live Decision | B2 stays unresolved. Section 19.8 forbids raising `INVOCATION_SELECTION_LIMIT` to paper over it | Unresolved contract decision |

## Implementable prerequisites

These can be built in the named modules. Building them does not flip a production flag and does not make this checker return ready.

| ID | Work | Verification evidence |
| --- | --- | --- |
| S12-E24-ING-01 | Wire a host identity proof that is not the event, a browser id, or a client subject | `issue_production_application_principal` stays closed until that proof exists. A new record kind is a contract change, not a silent enum edit in Stage 12 |
| S12-E24-ING-05 | Keep replay and `present_again` rejection, and do not reuse a consumed `proof_id` | Existing proof-port tests plus a production lifecycle that this checker can see fail closed |
| S12-E24-GRT-02 | Implement the consume, reserve, and mark-started signatures named by `required_atomic_single_use_interface` as one write | `implemented` remains false until that write is reviewed. `bind_production_grant_to_master_ledger` must keep raising until then |
| S12-E24-GRT-03 | Fence replay across instances after the atomic write has verified AWS provenance | `PROCESS_LOCAL_LOCK_IS_DISTRIBUTED_ATOMICITY` and `HMAC_PREVENTS_REPLAY` stay false until that proof exists |
| S12-E24-GRT-05 | Bind grant, principal, session, and invocation on the consume record | `DurableConsumedAttempt` keeps `production_grant`, `verified_aws_provenance`, and `execution_permitted` false |
| S12-E24-AWS-03 | Issue a receipt only from the approved adapter after a consumed production grant | `assess_untrusted_read_subject` stays `NOT_A_RECEIPT`. Do not treat `HostIssuedReadReceipt` as `TrustedAwsSourceReceipt` |
| S12-E24-AWS-04 | Record distinct source and evaluation clocks from that adapter | `TIMESTAMPS_NOT_ORIGIN_PROOF` stays on untrusted subjects |
| S12-E24-AWS-05 | Carry `source_version` and query identity on the historical native result, and report partial pages as incomplete | `HISTORICAL_NATIVE_FIELDS_NOT_ON_RUN_RESULT` and `EMPTY_ROWS_CREATE_VERIFIED_ZERO` stay in force. `exclusive_start_key_accepted` stays false |
| S12-E24-EVD-02 | Resolve each `Ma4IntegrationRequirement` through its named producer | `ma4_integration_requirements()` stays `UNRESOLVED` until those producers exist |
| S12-E24-EVD-03 | Prove polygon intersection from geometry, not from a region string | `CALIFORNIA_LABEL_PROVES_SIGMET_INTERSECTION` stays false. `POLYGON_INTERSECTION_PROOF` stays unresolved |

## Operator / AWS infrastructure verification

This checker does not call AWS. Static configuration inspected in the tree is recorded here so it is not mistaken for a live review.

Inspected, and not accepted as attestation:

- `modules/operational_api/variables.tf`: `enable_ai_query_route` defaults to false. `ai_query_live_aws_controls_verified` defaults to false and does not call AWS.
- `envs/dev/main.tf`: `module.operational_api.enable_ai_query_route` is false. `module.ai_host.enable_invoke` is false. The AI function ARN is not passed into the operational API module.
- `modules/ai_host/variables.tf`: `enable_invoke` defaults to false. Reserved concurrency stays closed while that switch is false.
- `current_disabled_route_manifest` leaves account, region, API id, issuer, and function ARN empty. Live facts `LIVE_RESOURCE_POLICY`, `LIVE_IDENTITY_POLICY`, and `DEPLOYMENT` are `NOT_INSPECTED`.

Required live evidence, owned by the operator and consumed by the modules named in the matrix:

| ID | Required evidence |
| --- | --- |
| S12-E24-ING-02 | `apigatewayv2:GetApi` for API id, account, region, and execution ARN. CloudTrail for a past invoke. The Lambda event is not this evidence |
| S12-E24-ING-03 | The twelve `ISSUANCE_CONTROL_IDS`, including `same_account_identity_policy_closed` and `live_deployment_inspected` |
| S12-E24-ING-04 | `lambda:GetPolicy` with one `apigateway.amazonaws.com` statement whose source ARN is the execution ARN plus `/$default/POST/ai/query`. No wildcard, no second principal, no function URL |
| S12-E24-AWS-01 | `sts:GetCallerIdentity`, `dynamodb:DescribeTable` for the ledger and each reviewed read table, and `iam:SimulatePrincipalPolicy` matching `expected_iam_decisions`. `live_aws_blockers()` names the current gaps, including `iam_policy_not_reviewed_in_a_live_account` and `describe_table_not_run_against_a_live_account` |

`WILVOR_SPRINT3D_LIVE_AWS=reviewed-nonproduction` is an operator gate for a later nonproduction probe. It is not production execution, and this checker does not open a client when the variable matches.

## Unresolved contract design decisions

Do not close these by editing a shared enum inside a Stage 12 module.

| ID | Decision | Why it blocks activation |
| --- | --- | --- |
| S12-E24-EVD-01 | B1. `MasterSourceAuthenticity` | The admission constructor rejects every value other than `NOT_ESTABLISHED`. Adding a member is an integration-owner change |
| S12-E24-EVD-05 | B1. `MasterAdmissionStatus` and MA5 `claims_admitted` | There is no `ADMITTED` status. `MasterResponsePolicyHandoff` and `MasterResponseRender` reject `claims_admitted=True` |
| S12-E24-EVD-04 | B1 risk claim | Missing risk is not LOW, and a stored label is not a Master claim |
| S12-E24-EVD-07 | B2. Historical and Decision paths | DynamoDB query and Athena disagree. Decision live execution still depends on a fake catalog. Section 19.8 does not select a path |
| S12-E24-GRT-04 | Section 19.8 cancellation and deadline | In-process specialist cancellation is not atomic. The shared session deadline is not a per-step deadline. TTL deletion is not correctness |
| S12-E24-ING-02 | `InvocationProvenanceStanding` | The enum cannot store an attested invoke. `GatewayRuntimeBoundaryReport` rejects any standing other than `NOT_ATTESTED` |
| B3 | Production consume, provenance, and route activation | `required_atomic_single_use_interface().implemented` is false. Route and invoke switches stay false. CP8 is a separate review |
| Section 19 | Multi-invocation membership | Membership is object identity on one retained plan. It is not a principal, a grant, or execution permission |

`ProvenanceRequirementStatus` has no satisfied member. `HostAuthorityKind` has no production member. `ProductionOrigin` has no authenticated member. This checker does not add those members.

## Explicit production activation decisions

These remain denied after the prerequisites exist until a separate reviewed change opens them. This step does not open them.

| ID | Closed control | Observed denial |
| --- | --- | --- |
| S12-E24-ING-06 | `promote_policy_evaluation_to_permit`, `STAGE12_PRODUCTION_AUTHORIZATION_ENABLED` | `policy_evaluation_is_not_a_permit` |
| S12-E24-GRT-01 | `issue_production_execution_grant`, `PRODUCTION_GRANT_ISSUANCE_AVAILABLE`, `STAGE12_PRODUCTION_GRANT_ISSUANCE_ENABLED` | `production_grant_issuance_closed` |
| S12-E24-AWS-02 | `open_production_executor`, `open_production_scoped_read`, `issue_production_read_invocation`, `PRODUCTION_READ_EXECUTOR_ENABLED`, `PRODUCTION_SCOPED_AWS_READ_ENABLED`, `PRODUCTION_STAGE12_SCOPED_READ_ENABLED` | `production_read_executor_not_enabled` |
| S12-E24-EVD-06 | `activate_public_ai_query_route`, `enable_ai_query_route`, `enable_invoke`, `SPRINT5_AI_QUERY_ROUTE_ENABLED`, `PRODUCTION_DISPATCH_ENABLED` | `ai_query_route_must_remain_disabled` |
| S12-E24-AWS-01 | `open_production_aws_execution`, `SPRINT3D_PRODUCTION_EXECUTION_ENABLED` | `production_execution_closed` |
| S12-E24-EVD-01 | `open_production_source_authenticator` | `production_source_authenticator_not_integrated` |

`STAGE12_PRODUCTION_ACTIVATION_AVAILABLE` and `STAGE12_PRODUCTION_READINESS_IS_ACTIVATION` are fixed false. A caller map that marks every requirement `SATISFIED` does not change the report.
