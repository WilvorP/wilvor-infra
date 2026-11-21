"""Stage 12 central integration host.

The denied path and the sealed local-harness path stay separate.
A completed offline composition is not production authorization.
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from pathlib import Path

from wilvor_ai.contracts import AgentCapability, ContractValidationError
from wilvor_ai.live_ops_model_contracts import (
    LiveOpsModelDecision,
    LiveOpsModelDecisionKind,
    LiveOpsProviderFailureKind,
)
from wilvor_ai.live_ops_specialist import LiveOpsProviderError
from wilvor_ai.master_application_principal import (
    IndependentlyHostAuthenticatedIdentityInput,
    mint_nonproduction_contract_seal,
)
from wilvor_ai.master_authorized_scheduler_adapter import (
    MasterAuthorizedSchedulerAdapter,
    open_nonproduction_scheduler_seal,
)
from wilvor_ai.master_contracts import MasterPurpose, MasterRequirement, MasterSpecialist
from wilvor_ai.master_decision_target_resolver import FakeDecisionReadCatalog
from wilvor_ai.master_evidence_admission import MasterSourceAuthenticity
from wilvor_ai.master_execution_grants import (
    PRODUCTION_GRANT_ISSUANCE_AVAILABLE,
    GrantEvaluationClock,
    GrantRejectionReason,
    LocalHarnessGrantIssuer,
    parse_execution_grant,
)
from wilvor_ai.master_execution_ledger import DYNAMODB_LEDGER_TABLE_NAME
from wilvor_ai.master_gateway_identity import MasterGatewayIdentityConfiguration
from wilvor_ai.master_gateway_runtime_boundary import (
    InvokePermissionStatement,
    current_disabled_route_manifest,
    expected_execution_arn,
    expected_invoke_arn,
    expected_source_arn,
)
from wilvor_ai.master_planning_session import MasterPlanningSessionRegistry
from wilvor_ai.master_read_resource_guard import ReadOperation
from wilvor_ai.master_response_policy import MasterResponsePolicyState
from wilvor_ai.master_routing import (
    MasterPlanningContext,
    MasterProposedCapability,
    MasterProposedStep,
    MasterRouteExecutionAuthority,
    MasterRouteOutcome,
    MasterRouteProposal,
    MasterRouteTemporalIntent,
)
from wilvor_ai.master_runtime_policy import (
    POLICY_REVISION,
    MasterRuntimePolicyDecision,
    PolicyAuthorityOrigin,
)
from wilvor_ai.model_contracts import ProposedToolCall
from wilvor_ai.sprint3c_scoped_read import bind_offline_aws_read_client
from wilvor_ai.sprint3c_specialist_orchestration import Sprint3CLiveOpsRuntimeInjection
from wilvor_ai.sprint3d_auth_grants import route_enablement_permitted
from wilvor_ai.stage12_evidence_reconciliation import Stage12CorrelationDefect
from wilvor_ai.stage12_grant_ledger import Stage12AttemptDisposition
from wilvor_ai.stage12_grounded_response import (
    STATUS_TEXT_INSUFFICIENT_EVIDENCE,
    Stage12ClaimCandidate,
    Stage12ClaimDisposition,
    Stage12ClaimKind,
    Stage12EvidenceProvenance,
    Stage12Freshness,
)
from wilvor_ai.stage12_ingress_principal import open_stage12_ingress_principal_port
from wilvor_ai.stage12_integration_host import (
    INGRESS_SINGLE_INVOCATION_SEAM,
    SCOPED_READ_EXECUTED_BY_NATIVE_TOOL,
    SCOPED_READ_TO_NATIVE_TOOL_SEAM,
    Stage12IntegrationHost,
    production_boundaries,
)
from wilvor_ai.stage12_scoped_read import PagePopulation, Stage12ReadRefusal
from wilvor_ai.stage12_specialist_orchestration import Stage12StepDisposition
from wilvor_ai import live_ops as live_ops_module
from tests.fixtures import live_ops_domain_fixtures as fixtures


REPO = Path(__file__).resolve().parents[2]
ACCEPTED = "2026-01-15T00:00:00Z"
OBSERVED = "2026-01-15T00:01:00Z"
NOW = "2026-01-15T00:02:00Z"
EVALUATION = "2026-01-15T00:03:00Z"
DEADLINE = "2026-01-15T00:05:00Z"
HIST_START = "2026-01-08T00:00:00Z"
HIST_END = "2026-01-14T00:00:00Z"
TEXT = "Which aircraft are currently affected by hazards?"
MASTER_REQUEST = "master-req-stage12-int"
CORRELATION = "corr-stage12-int"
GATEWAY_REQUEST = "gw-req-stage12-int"
ISSUER = "https://idp.wilvor.test/realms/ops"
AUDIENCE = "wilvor-master-ai"
SUBJECT = "subject-stage12-int"
SCOPE = "wilvor.ai.query"
ROUTE_KEY = "POST /ai/query"
PROOF_ID = "proof-stage12-int"
PROVENANCE = "wilvor-host-stage12-nonproduction"
OWNER = "worker-stage12-int"
EVALUATION_EPOCH = 1_767_225_600
ISSUED_AT = EVALUATION_EPOCH - 30
NOT_BEFORE = EVALUATION_EPOCH - 10
EXPIRES_AT = EVALUATION_EPOCH + 300
ACCOUNT = "123456789012"
API_ID = "abc123def0"
REGION = "us-west-1"
PARTITION = "aws"
NAME_PREFIX = "wilvor-dev"
FUNCTION_ARN = f"arn:{PARTITION}:lambda:{REGION}:{ACCOUNT}:function:wilvor-ai-query"
LIVE = AgentCapability.RETRIEVE_DETERMINISTIC_OPERATIONAL_CONTEXT
HISTORY = AgentCapability.RETRIEVE_HISTORICAL_ANALYTICS
RISK = AgentCapability.EXPLAIN_EXISTING_RISK
_TOOL_NAMES = (
    "search_current_hazards",
    "search_current_impacts",
    "search_current_encounters",
    "get_observed_network_state",
    "get_aircraft_operational_context",
    "get_hazard_operational_context",
    "get_airport_operational_context",
    "find_aircraft_by_callsign",
)


class _DirectInvokeContext:
    function_name = "wilvor-ai-query"
    aws_request_id = "direct-invoke-not-gateway"
    invoked_function_arn = FUNCTION_ARN


class Sequence:
    def __init__(self) -> None:
        self._n = 0
        self._lock = threading.Lock()

    def __call__(self) -> str:
        with self._lock:
            self._n += 1
            return f"tokenseq{self._n:04d}"


class TransactionCanceledException(Exception):
    def __init__(self) -> None:
        super().__init__("transaction canceled")
        self.response = {"Error": {"Code": "TransactionCanceledException"}}


class ConditionalCheckFailedException(Exception):
    pass


class FakeDynamoClient:
    """Injected ledger double. It is not an AWS account."""

    def __init__(self) -> None:
        self.items: dict[tuple[str, str], dict[str, dict[str, object]]] = {}
        self.operations: list[str] = []
        self._lock = threading.Lock()

    def get_item(self, **kwargs: object) -> dict[str, object]:
        with self._lock:
            self.operations.append("get_item")
            assert kwargs["ConsistentRead"] is True
            assert kwargs["TableName"] == DYNAMODB_LEDGER_TABLE_NAME
            key = _item_key(kwargs["Key"])
            item = self.items.get(key)
            if item is None:
                return {}
            return {"Item": dict(item)}

    def put_item(self, **kwargs: object) -> dict[str, object]:
        with self._lock:
            self.operations.append("put_item")
            item = kwargs["Item"]
            assert isinstance(item, dict)
            key = (_text(item["pk"]), _text(item["sk"]))
            current = self.items.get(key)
            names = kwargs["ExpressionAttributeNames"]
            values = kwargs.get("ExpressionAttributeValues", {})
            assert isinstance(names, dict)
            if not _condition_holds(current, str(kwargs["ConditionExpression"]), names, values):
                raise ConditionalCheckFailedException()
            self.items[key] = dict(item)
            return {}

    def transact_write_items(self, **kwargs: object) -> dict[str, object]:
        with self._lock:
            self.operations.append("transact_write_items")
            items = kwargs["TransactItems"]
            assert isinstance(items, list) and items
            planned: list[tuple[tuple[str, str], dict[str, dict[str, object]]]] = []
            for entry in items:
                assert isinstance(entry, dict) and set(entry) == {"Put"}
                put = entry["Put"]
                assert put["TableName"] == DYNAMODB_LEDGER_TABLE_NAME
                item = put["Item"]
                assert isinstance(item, dict)
                key = (_text(item["pk"]), _text(item["sk"]))
                names = put["ExpressionAttributeNames"]
                values = put.get("ExpressionAttributeValues", {})
                if not _condition_holds(self.items.get(key), str(put["ConditionExpression"]), names, values):
                    raise TransactionCanceledException()
                planned.append((key, dict(item)))
            for key, item in planned:
                self.items[key] = item
            return {}

    def scan(self, **_kwargs: object) -> dict[str, object]:
        raise AssertionError("scan")

    def query(self, **_kwargs: object) -> dict[str, object]:
        raise AssertionError("query")

    def delete_item(self, **_kwargs: object) -> dict[str, object]:
        raise AssertionError("delete_item")


def _text(attribute: object) -> str:
    assert isinstance(attribute, dict)
    value = attribute["S"]
    assert isinstance(value, str)
    return value


def _item_key(key: object) -> tuple[str, str]:
    assert isinstance(key, dict)
    return _text(key["pk"]), _text(key["sk"])


def _decode(attribute: object) -> object:
    assert isinstance(attribute, dict)
    if "S" in attribute:
        return attribute["S"]
    if "N" in attribute:
        return int(str(attribute["N"]))
    if "BOOL" in attribute:
        return attribute["BOOL"]
    if "NULL" in attribute:
        return None
    raise AssertionError(attribute)


def _condition_holds(current, expression, names, values) -> bool:
    for part in expression.split(" AND "):
        clause = part.strip()
        if clause.startswith("attribute_not_exists(") and clause.endswith(")"):
            attribute = names[clause[len("attribute_not_exists(") : -1]]
            if current is not None and attribute in current and "NULL" not in current[attribute]:
                return False
            continue
        if " <= " in clause:
            left, right = clause.split(" <= ")
            if current is None or _decode(current[str(names[left])]) > _decode(values[right]):
                return False
            continue
        if " > " in clause:
            left, right = clause.split(" > ")
            if current is None or not _decode(current[str(names[left])]) > _decode(values[right]):
                return False
            continue
        if " = " in clause:
            left, right = clause.split(" = ")
            if current is None or _decode(current[str(names[left])]) != _decode(values[right]):
                return False
            continue
        raise AssertionError(clause)
    return True


class FakeProvider:
    def __init__(self, steps) -> None:
        self.steps = list(steps)
        self.requests: list[object] = []

    def complete(self, turn):
        self.requests.append(turn)
        if not self.steps:
            raise RuntimeError("script exhausted")
        step = self.steps.pop(0)
        if isinstance(step, BaseException):
            raise step
        if callable(step):
            return step(turn)
        return step


class RepeatingProvider(FakeProvider):
    def __init__(self, factory) -> None:
        super().__init__(())
        self._factory = factory

    def complete(self, turn):
        if not self.steps:
            self.steps = list(self._factory())
        return super().complete(turn)


class RecordingFakeHandlers(dict):
    def __init__(self, log) -> None:
        super().__init__()
        self.log = log
        for name in _TOOL_NAMES:
            self[name] = self._wrap(getattr(live_ops_module, name), name)

    def _wrap(self, function, name):
        log = self.log

        def handler(call, **kwargs):
            log.append((name, dict(kwargs)))
            return function(call, **kwargs)

        return handler


def _ids():
    state = {"n": 0}

    def factory() -> str:
        state["n"] += 1
        return "tool-" + str(state["n"])

    return factory


def _tools(*calls):
    proposed = tuple(
        item if isinstance(item, ProposedToolCall) else ProposedToolCall(item[0], item[1]) for item in calls
    )
    return LiveOpsModelDecision(kind=LiveOpsModelDecisionKind.TOOL_CALLS, tool_calls=proposed)


def _coverage_from_turn(turn):
    from wilvor_ai.live_ops_claims import CoverageLimitationClaim, LiveOpsLimitationCode

    projection = turn.tool_results[-1]
    return LiveOpsModelDecision(
        kind=LiveOpsModelDecisionKind.FINAL_CLAIMS,
        claims=(
            CoverageLimitationClaim(
                tool_call_id=projection.tool_call_id,
                tool_name=projection.tool_name,
                code=LiveOpsLimitationCode.FRESHNESS_NOT_ESTABLISHED,
            ),
        ),
    )


def _success_script():
    return [
        _tools(("get_aircraft_operational_context", {"aircraft_id": "AC1"})),
        _coverage_from_turn,
    ]


def _configuration():
    return MasterGatewayIdentityConfiguration(
        issuer=ISSUER,
        audience=AUDIENCE,
        required_scopes=(SCOPE,),
        method="POST",
        raw_path="/ai/query",
        route_key=ROUTE_KEY,
    )


def _manifest():
    source = expected_source_arn(expected_execution_arn(PARTITION, REGION, ACCOUNT, API_ID), "$default")
    from wilvor_ai.master_gateway_runtime_boundary import ServerOwnedGatewayManifest

    return ServerOwnedGatewayManifest(
        enable_ai_query_route=True,
        name_prefix=NAME_PREFIX,
        partition=PARTITION,
        region=REGION,
        account_id=ACCOUNT,
        api_id=API_ID,
        stage_name="$default",
        route_key=ROUTE_KEY,
        issuer=ISSUER,
        audiences=(AUDIENCE,),
        required_scopes=(SCOPE,),
        authorizer_issuer=ISSUER,
        authorizer_audiences=(AUDIENCE,),
        authorizer_type="JWT",
        authorization_type="JWT",
        identity_source="$request.header.Authorization",
        function_arn=FUNCTION_ARN,
        invoke_arn=expected_invoke_arn(FUNCTION_ARN),
        integration_type="AWS_PROXY",
        integration_method="POST",
        payload_format_version="2.0",
        invoke_permissions=(
            InvokePermissionStatement(
                statement_id="AllowApiGatewayInvokeAiQuery",
                action="lambda:InvokeFunction",
                principal="apigateway.amazonaws.com",
                source_arn=source,
                function_arn=FUNCTION_ARN,
                qualifier="",
            ),
        ),
        identity_policy_invoke_principals=(),
        additional_invoke_sources=(),
        function_url_enabled=False,
        ai_log_group_name="/aws/lambda/wilvor-ai-query",
    )


def _event() -> dict[str, object]:
    return {
        "version": "2.0",
        "routeKey": ROUTE_KEY,
        "rawPath": "/ai/query",
        "rawQueryString": "",
        "headers": {"authorization": "Bearer forged-header.not-a-subject"},
        "requestContext": {
            "accountId": "999999999999",
            "apiId": "zzzzzzzzzz",
            "authorizer": {
                "jwt": {
                    "claims": {
                        "iss": ISSUER,
                        "aud": AUDIENCE,
                        "sub": SUBJECT,
                        "exp": str(EXPIRES_AT),
                        "iat": str(ISSUED_AT),
                        "nbf": str(NOT_BEFORE),
                        "scope": SCOPE,
                    },
                    "scopes": [SCOPE],
                }
            },
            "http": {"method": "POST", "path": "/ai/query", "protocol": "HTTP/1.1"},
            "requestId": GATEWAY_REQUEST,
            "routeKey": ROUTE_KEY,
            "stage": "prod",
            "timeEpoch": 1_700_000_000_000,
        },
        "isBase64Encoded": False,
    }


def _proposal(*steps: MasterProposedStep, capabilities: tuple[AgentCapability, ...] = (LIVE,)):
    return MasterRouteProposal(
        user_text=TEXT,
        capabilities=tuple(MasterProposedCapability(item, MasterRequirement.REQUIRED) for item in capabilities),
        steps=steps,
    )


def _live(step_id: str = "live-1") -> MasterProposedStep:
    return MasterProposedStep(
        step_id=step_id,
        specialist=MasterSpecialist.LIVE_OPS,
        purpose=MasterPurpose.ANSWER,
        requirement=MasterRequirement.REQUIRED,
        capability=LIVE,
        temporal_intent=MasterRouteTemporalIntent.CURRENT,
    )


def _history() -> MasterProposedStep:
    return MasterProposedStep(
        step_id="hist-1",
        specialist=MasterSpecialist.HISTORICAL_ANALYTICS,
        purpose=MasterPurpose.ANSWER,
        requirement=MasterRequirement.REQUIRED,
        capability=HISTORY,
        temporal_intent=MasterRouteTemporalIntent.HISTORICAL,
        historical_start_utc=HIST_START,
        historical_end_utc=HIST_END,
    )


def _decision() -> MasterProposedStep:
    return MasterProposedStep(
        step_id="dec-1",
        specialist=MasterSpecialist.DECISION,
        purpose=MasterPurpose.ANSWER,
        requirement=MasterRequirement.REQUIRED,
        capability=RISK,
        temporal_intent=MasterRouteTemporalIntent.CURRENT,
    )


def _context(**overrides: object) -> MasterPlanningContext:
    values: dict[str, object] = {
        "master_request_id": MASTER_REQUEST,
        "correlation_id": CORRELATION,
        "application_request_time_utc": ACCEPTED,
        "canonical_user_text": TEXT,
    }
    values.update(overrides)
    return MasterPlanningContext(**values)  # type: ignore[arg-type]


def _host_identity(record, *, proof_id: str = PROOF_ID) -> IndependentlyHostAuthenticatedIdentityInput:
    return IndependentlyHostAuthenticatedIdentityInput(
        issuer=ISSUER,
        audience=AUDIENCE,
        subject=SUBJECT,
        scopes=(SCOPE,),
        gateway_request_id=GATEWAY_REQUEST,
        master_request_id=MASTER_REQUEST,
        planning_session_id=record.session_id,
        correlation_id=CORRELATION,
        method="POST",
        raw_path="/ai/query",
        route_key=ROUTE_KEY,
        purpose=MasterPurpose.ANSWER,
        policy_revision=POLICY_REVISION,
        authorization_provenance=PROVENANCE,
        proof_id=proof_id,
        issued_at_epoch=ISSUED_AT,
        not_before_epoch=NOT_BEFORE,
        expires_at_epoch=EXPIRES_AT,
        application_request_time_utc=ACCEPTED,
    )


def _server():
    from wilvor_ai.master_runtime_policy import TargetObligationKind, seal_server_policy_inputs

    return seal_server_policy_inputs(
        evaluation_utc=NOW,
        accepted_at_utc=ACCEPTED,
        deadline_utc=DEADLINE,
        executions_used=0,
        model_turns_used=0,
        tool_calls_used=0,
        cancelled=False,
        region_codes=frozenset(),
        tool_name="get_aircraft_operational_context",
        resource_id="aircraft",
        operation=ReadOperation.GET_ITEM,
        arguments=(("aircraft_id", "AC1"),),
        target_kind=TargetObligationKind.NOT_APPLICABLE,
        target_id=None,
        idempotency_key="idem-stage12-int",
    )


def _material(record) -> dict[str, object]:
    return {
        "manifest": _manifest(),
        "event": _event(),
        "host_identity": _host_identity(record),
        "server": _server(),
        "evaluation_epoch": EVALUATION_EPOCH,
        "lambda_context": _DirectInvokeContext(),
        "trusted": True,
    }


def _session(*steps: MasterProposedStep, capabilities: tuple[AgentCapability, ...] = (LIVE,), **context_overrides: object):
    registry = MasterPlanningSessionRegistry()
    record = registry.open_session(_proposal(*steps, capabilities=capabilities), _context(**context_overrides))
    decision = registry.decision_for(record)
    assert decision.outcome is MasterRouteOutcome.AUTHORIZED_PLAN
    assert decision.execution_authority is MasterRouteExecutionAuthority.DENIED
    adapter = MasterAuthorizedSchedulerAdapter(
        registry,
        record,
        deadline_utc=DEADLINE,
        integration_seal=open_nonproduction_scheduler_seal(),
    )
    return registry, record, adapter


def _issuer() -> LocalHarnessGrantIssuer:
    return LocalHarnessGrantIssuer(GrantEvaluationClock(datetime(2026, 1, 15, 0, 2, tzinfo=timezone.utc)))


def _integration(
    *steps: MasterProposedStep,
    capabilities: tuple[AgentCapability, ...] = (LIVE,),
    now_utc: str = NOW,
    **context_overrides: object,
):
    registry, record, adapter = _session(*steps, capabilities=capabilities, **context_overrides)
    client = FakeDynamoClient()
    host = Stage12IntegrationHost(
        registry=registry,
        record=record,
        adapter=adapter,
        issuer=_issuer(),
        ledger_client=client,
        token_source=Sequence(),
        owner_id=OWNER,
        now_utc=now_utc,
    )
    return host, client, open_stage12_ingress_principal_port(
        _configuration(),
        authorization_provenance=PROVENANCE,
        seal=mint_nonproduction_contract_seal(),
    )


def _runtime(provider, log=None) -> Sprint3CLiveOpsRuntimeInjection:
    return Sprint3CLiveOpsRuntimeInjection(
        provider=provider,
        tables=fixtures.california_tables(),
        now_epoch=fixtures.NOW,
        handlers=RecordingFakeHandlers([] if log is None else log),
        tool_call_id_factory=_ids(),
    )


def _aircraft_client(**item: object):
    payload = {
        "aircraft_id": "ac1",
        "source_version": "aircraft-v1",
        "observed_at_utc": OBSERVED,
    }
    payload.update(item)
    return bind_offline_aws_read_client(get_items={("aircraft", "ac1"): payload})


def _closed_response(response) -> None:
    assert response.claims_admitted is False
    assert response.execution_authority is MasterRouteExecutionAuthority.DENIED
    assert response.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert response.aircraft_count_admitted is False
    assert response.sigmet_impact_admitted is False
    assert response.verified_zero_minted is False
    assert response.low_risk_assumed is False
    assert response.end_to_end_fulfilled is False
    assert response.handoff.claims_admitted is False
    assert "SOURCE_AUTHENTICITY_NOT_ESTABLISHED" in response.limitation_codes
    assert response.status_text in {
        STATUS_TEXT_INSUFFICIENT_EVIDENCE,
        "Required evidence is unavailable. No count or zero is inferred.",
        "The request is unsupported. No operational conclusion is available.",
        "Response policy has not been evaluated.",
    }


def test_agent_a_deny_prevents_downstream_execution():
    host, client, port = _integration(_live())
    provider = FakeProvider(_success_script())
    result = host.assess_denied_authority(port, _material(host._record))
    assert result.deny_outcomes[0].disposition is Stage12AttemptDisposition.BLOCKED
    assert result.deny_outcomes[0].grant_reason is GrantRejectionReason.EVALUATION_NOT_A_GRANT
    assert result.ingress[0].policy_evaluation.decision is MasterRuntimePolicyDecision.DENY
    assert result.ingress[0].policy_evaluation.authority_origin is PolicyAuthorityOrigin.NOT_ESTABLISHED
    assert result.ingress[0].policy_evaluation.principal_ref is None
    assert result.ingress[0].grant_eligible is False
    assert result.ledger_write_attempted is False
    assert result.read_attempted is False
    assert result.specialist_attempted is False
    assert client.operations == []
    assert provider.requests == []
    assert result.response.state is MasterResponsePolicyState.INSUFFICIENT_EVIDENCE
    _closed_response(result.response)
    assert bool(result) is False


def test_sealed_local_attempt_is_consumed_once_and_is_not_a_production_grant():
    host, client, port = _integration(_live())
    provider = FakeProvider(_success_script())
    result = host.run_nonproduction_live_ops(
        port,
        _material(host._record),
        live_ops_runtime=_runtime(provider),
        read_client=_aircraft_client(),
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        population_entity_ids=frozenset({"ac1"}),
    )
    sealed = result.sealed_attempts[0]
    assert sealed.deny_outcome.disposition is Stage12AttemptDisposition.BLOCKED
    assert sealed.consume.disposition is Stage12AttemptDisposition.NEWLY_CONSUMED
    assert sealed.consume.fresh_consumption is True
    assert sealed.consume.production_grant is False
    assert sealed.consume.distributed_exactly_once is False
    assert sealed.consume.verified_aws_provenance is False
    assert sealed.attempt is not None
    assert sealed.attempt.state.value == "STARTED"
    assert sealed.attempt.grant_nonce
    assert sealed.attempt.idempotency_key.startswith("grant-")
    parsed = parse_execution_grant(sealed.grant.serialized_claim())
    assert parsed.production_grant is False
    assert parsed.establishes_authority is False
    assert parsed.execution_permitted is False
    assert "transact_write_items" in client.operations
    assert result.scoped_read_fed_native_tools is True
    assert result.scoped_read_to_native_tool_seam.code == SCOPED_READ_EXECUTED_BY_NATIVE_TOOL
    assert result.scoped_read_to_native_tool_seam.blocked is False


def test_authorized_read_keeps_receipt_identity_and_source_metadata():
    host, _client, port = _integration(_live())
    provider = FakeProvider(_success_script())
    result = host.run_nonproduction_live_ops(
        port,
        _material(host._record),
        live_ops_runtime=_runtime(provider),
        read_client=_aircraft_client(region="California", hazard_text="SIGMET California"),
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        population_entity_ids=frozenset({"ac1"}),
        caller_region_text="California SIGMET",
        caller_impact_count=4,
        caller_risk_label="LOW",
    )
    read = result.reads[0]
    attempt = result.sealed_attempts[0].attempt
    assert attempt is not None
    assert read.refusal is None
    assert read.adapter_invoked is True
    assert read.population_complete is False
    assert read.verified_zero is False
    assert read.geographic_impact_verified is False
    assert read.approved_source_adapter is False
    assert read.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    receipt = read.receipt
    assert receipt.invocation_id == attempt.invocation_id
    assert receipt.step_id == attempt.step_id
    assert receipt.grant_nonce == attempt.grant_nonce
    assert receipt.idempotency_key == attempt.idempotency_key
    assert receipt.master_request_id == attempt.master_request_id
    assert receipt.planning_session_id == attempt.planning_session_id
    assert read.fence_epoch == attempt.fence_epoch
    assert receipt.source_name == "aircraft"
    assert receipt.source_version == "aircraft-v1"
    assert receipt.source_reported_observed_at_utc == OBSERVED
    assert receipt.source_reported_observed_at_utc != EVALUATION
    assert receipt.source_reported_observed_at_utc != ACCEPTED
    assert receipt.deadline_utc == DEADLINE
    assert result.reconciliations[0].source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert result.reconciliations[0].geographic_impact_established is False
    assert result.reconciliations[0].impact_count_admitted is False
    assert result.reconciliations[0].low_risk_admitted is False
    assert result.response is not None
    assert result.response.provenance[0].source_observation_time_utc == OBSERVED
    assert result.response.provenance[0].evaluation_time_utc == EVALUATION
    assert result.response.provenance[0].pagination_complete is False
    _closed_response(result.response)


def test_complete_nonproduction_live_ops_path_uses_stage12_components():
    host, _client, port = _integration(_live())
    log: list[object] = []
    provider = FakeProvider(_success_script())
    result = host.run_nonproduction_live_ops(
        port,
        _material(host._record),
        live_ops_runtime=_runtime(provider, log),
        read_client=_aircraft_client(),
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        population_entity_ids=frozenset({"ac1"}),
        proposed_claims=(
            Stage12ClaimCandidate(
                claim_id="claim-count",
                kind=Stage12ClaimKind.AIRCRAFT_COUNT,
                evidence_refs=(f"{MASTER_REQUEST}-1",),
                statement="Four aircraft are impacted by the California SIGMET.",
            ),
        ),
    )
    assert result.composition_completed is True
    assert result.live_ops_native_invoked is True
    assert result.scoped_read_fed_native_tools is True
    assert result.scoped_read_to_native_tool_seam.code == SCOPED_READ_EXECUTED_BY_NATIVE_TOOL
    assert provider.requests
    assert log == []
    report = result.orchestration
    assert report is not None
    outcome = report.steps[0]
    assert outcome.disposition is Stage12StepDisposition.LIVE_OPS_INVOKED
    assert outcome.live_ops is not None
    assert outcome.live_ops.live_ops_run_invoked is True
    assert outcome.live_ops.native_result is outcome.live_ops.admission_sources.result
    assert outcome.live_ops.mapped.specialist_invoked_by_bridge is False
    assert outcome.dispatch_permitted is False
    assert report.production_dispatch_enabled is False
    assert result.reconciliations[0].live_ops_sources is outcome.live_ops.admission_sources
    assert result.reconciliations[0].consumed_attempt is result.sealed_attempts[0].attempt
    assert result.response is not None
    assert result.response.candidates[0].disposition == Stage12ClaimDisposition.REJECTED_INCOMPLETE_PAGINATION
    assert result.response.aircraft_count_admitted is False
    _closed_response(result.response)


def test_duplicate_attempt_does_not_dispatch_twice():
    host, client, port = _integration(_live())
    provider = FakeProvider(_success_script())
    runtime = _runtime(provider)
    read_client = _aircraft_client()
    result = host.run_nonproduction_live_ops(
        port,
        _material(host._record),
        live_ops_runtime=runtime,
        read_client=read_client,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        population_entity_ids=frozenset({"ac1"}),
    )
    calls = len(provider.requests)
    writes = client.operations.count("transact_write_items")
    replay = host.replay_sealed(result.sealed_attempts[0])
    assert replay.disposition is Stage12AttemptDisposition.REPLAYED
    assert replay.fresh_consumption is False
    assert replay.downstream.opens_second_start is False
    assert client.operations.count("transact_write_items") == writes
    code = host.reject_second_dispatch(result.sealed_attempts, runtime)
    assert code == "duplicate_dispatch"
    assert len(provider.requests) == calls
    assert read_client.operations == ["get_item"]


def test_stale_fence_prevents_read_and_specialist_execution():
    host, _client, port = _integration(_live())
    provider = FakeProvider(_success_script())
    read_client = _aircraft_client()
    result = host.run_nonproduction_live_ops(
        port,
        _material(host._record),
        live_ops_runtime=_runtime(provider),
        read_client=read_client,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        population_entity_ids=frozenset({"ac1"}),
        present_stale_fence=True,
    )
    assert result.failure_code == "stale_fence"
    assert result.live_ops_native_invoked is False
    assert result.composition_completed is False
    assert result.reads[0].refusal is Stage12ReadRefusal.STALE_ATTEMPT
    assert result.reads[0].adapter_invoked is False
    assert read_client.operations == []
    assert provider.requests == []


def test_canceled_and_expired_attempts_do_not_execute():
    host, _client, port = _integration(_live())
    provider = FakeProvider(_success_script())
    read_client = _aircraft_client()
    cancelled = host.run_nonproduction_live_ops(
        port,
        _material(host._record),
        live_ops_runtime=_runtime(provider),
        read_client=read_client,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        population_entity_ids=frozenset({"ac1"}),
        cancel_before_execution=True,
    )
    assert cancelled.failure_code == "CANCELED"
    assert cancelled.specialist_attempted is False
    assert cancelled.read_adapter_invoked is False
    assert read_client.operations == []
    assert provider.requests == []

    expired_host, _ledger, expired_port = _integration(_live())
    expired_provider = FakeProvider(_success_script())
    expired_read = _aircraft_client()
    expired = expired_host.run_nonproduction_live_ops(
        expired_port,
        _material(expired_host._record),
        live_ops_runtime=_runtime(expired_provider),
        read_client=expired_read,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        population_entity_ids=frozenset({"ac1"}),
        execute_after_deadline=True,
    )
    assert expired.failure_code == "deadline_expired"
    assert expired.reads[0].refusal in {
        Stage12ReadRefusal.DEADLINE_EXPIRED,
        Stage12ReadRefusal.STALE_ATTEMPT,
    }
    assert expired.reads[0].adapter_invoked is False
    assert expired_read.operations == []
    assert expired_provider.requests == []


def test_mismatched_request_and_session_fail_closed():
    host, client, port = _integration(_live())
    provider = FakeProvider(_success_script())
    foreign_request = host.run_nonproduction_live_ops(
        port,
        _material(host._record),
        live_ops_runtime=_runtime(provider),
        read_client=_aircraft_client(),
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        foreign_master_request_id="master-req-other",
    )
    assert foreign_request.failure_code == "REJECTED"
    assert foreign_request.sealed_attempts[0].consume.grant_reason is GrantRejectionReason.MASTER_REQUEST_MISMATCH
    assert foreign_request.specialist_attempted is False
    assert "transact_write_items" not in client.operations
    assert provider.requests == []

    session_host, session_client, session_port = _integration(_live())
    session_provider = FakeProvider(_success_script())
    foreign_session = session_host.run_nonproduction_live_ops(
        session_port,
        _material(session_host._record),
        live_ops_runtime=_runtime(session_provider),
        read_client=_aircraft_client(),
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        foreign_planning_session_id="session-other",
    )
    assert foreign_session.sealed_attempts[0].consume.grant_reason is GrantRejectionReason.SESSION_MISMATCH
    assert foreign_session.specialist_attempted is False
    assert "transact_write_items" not in session_client.operations

    identity_host, _ledger, identity_port = _integration(_live())
    identity_provider = FakeProvider(_success_script())
    identity_read = _aircraft_client()
    completed = identity_host.run_nonproduction_live_ops(
        identity_port,
        _material(identity_host._record),
        live_ops_runtime=_runtime(identity_provider),
        read_client=identity_read,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        population_entity_ids=frozenset({"ac1"}),
    )
    before = len(identity_read.operations)
    foreign = identity_host.read_with_foreign_identity(
        completed.sealed_attempts[0],
        identity_read,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        population_entity_ids=frozenset({"ac1"}),
        foreign_master_request_id="master-req-other",
    )
    assert foreign.refusal is Stage12ReadRefusal.IDENTITY_MISMATCH
    assert foreign.adapter_invoked is False
    assert len(identity_read.operations) == before


def test_incomplete_pagination_cannot_produce_a_count_or_verified_zero():
    host, _client, port = _integration(_history(), capabilities=(HISTORY,))
    read_client = bind_offline_aws_read_client(
        query_pages={
            "historical.encounters": [
                {
                    "Items": [
                        {
                            "record_id": "enc-1",
                            "aircraft_id": "AC1",
                            "source_version": "enc-v1",
                            "observed_at_utc": OBSERVED,
                        }
                    ],
                    "LastEvaluatedKey": {"record_id": {"S": "page-token"}},
                    "query_id": "source-query-partial",
                }
            ]
        }
    )
    invocation_id = f"{MASTER_REQUEST}-1"
    result = host.run_nonproduction_live_ops(
        port,
        _material(host._record),
        live_ops_runtime=None,
        read_client=read_client,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        population_entity_ids=frozenset({"AC1"}),
        tool_name="list_historical_encounters",
        requested_arguments=(
            ("aircraft_id", "AC1"),
            ("start_utc", HIST_START),
            ("end_utc", HIST_END),
        ),
        proposed_claims=(
            Stage12ClaimCandidate(
                claim_id="claim-page-count",
                kind=Stage12ClaimKind.AIRCRAFT_COUNT,
                evidence_refs=(invocation_id,),
                statement="The page is the full impacted population.",
            ),
            Stage12ClaimCandidate(
                claim_id="claim-page-zero",
                kind=Stage12ClaimKind.VERIFIED_ZERO,
                evidence_refs=(invocation_id,),
                statement="Zero aircraft are impacted.",
            ),
        ),
    )
    read = result.reads[0]
    assert read.refusal is Stage12ReadRefusal.HISTORICAL_INTERVAL_ESCALATION
    assert read.adapter_invoked is False
    assert read.population is PagePopulation.NOT_OBSERVED
    assert read.population_complete is False
    assert read.verified_zero is False
    assert result.response is not None
    assert all(item.pagination_complete is False for item in result.response.provenance)
    assert {item.disposition for item in result.response.candidates} <= {
        Stage12ClaimDisposition.REJECTED_INCOMPLETE_PAGINATION,
        Stage12ClaimDisposition.REJECTED_REFERENCE_MISMATCH,
        Stage12ClaimDisposition.REJECTED_UNAUTHENTICATED,
    }
    assert Stage12ClaimDisposition.CANDIDATE_ONLY not in {item.disposition for item in result.response.candidates}
    assert result.response.aircraft_count_admitted is False
    assert result.response.verified_zero_minted is False
    _closed_response(result.response)


def test_conflicting_specialist_evidence_produces_no_factual_conclusion():
    blocked_host, blocked_client, blocked_port = _integration(_live("live-1"), _live("live-2"))
    blocked_provider = FakeProvider(_success_script())
    blocked = blocked_host.run_nonproduction_live_ops(
        blocked_port,
        _material(blocked_host._record),
        live_ops_runtime=_runtime(blocked_provider),
        read_client=_aircraft_client(),
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        population_entity_ids=frozenset({"ac1"}),
    )
    assert blocked.failure_code == INGRESS_SINGLE_INVOCATION_SEAM
    assert blocked.sealed_attempts == ()
    assert blocked.specialist_attempted is False
    assert blocked.composition_completed is False
    assert "transact_write_items" not in blocked_client.operations
    assert blocked_provider.requests == []

    def _risk_run(level: str):
        host, _client, port = _integration(_live())
        invocation_id = f"{MASTER_REQUEST}-1"
        result = host.run_nonproduction_live_ops(
            port,
            _material(host._record),
            live_ops_runtime=_runtime(FakeProvider(_success_script())),
            read_client=_aircraft_client(),
            observation_utc=OBSERVED,
            evaluation_utc=EVALUATION,
            population_entity_ids=frozenset({"ac1"}),
            provenance=(
                Stage12EvidenceProvenance(
                    evidence_ref=invocation_id,
                    source_name="aircraft",
                    source_version="aircraft-v1",
                    source_observation_time_utc=OBSERVED,
                    evaluation_time_utc=EVALUATION,
                    observed_aircraft_ids=("AC1",),
                    observed_risk_levels=(level,),
                    pagination_complete=True,
                ),
            ),
            proposed_claims=(
                Stage12ClaimCandidate(
                    claim_id="claim-risk",
                    kind=Stage12ClaimKind.STORED_RISK,
                    evidence_refs=(invocation_id,),
                    statement="Aircraft AC1 is LOW risk and clear of every hazard.",
                    aircraft_ids=("AC1",),
                    risk_level="LOW",
                    risk_observed_on_record=True,
                ),
            ),
        )
        return host, result

    left_host, left = _risk_run("HIGH")
    _right_host, right = _risk_run("LOW")
    assert left.composition_completed is True
    assert right.composition_completed is True
    assert left.response is not None and right.response is not None
    assert left.response.candidates[0].disposition == Stage12ClaimDisposition.REJECTED_UNSUPPORTED_RISK
    assert right.response.candidates[0].disposition == Stage12ClaimDisposition.REJECTED_UNSUPPORTED_RISK
    assert left.response.low_risk_assumed is False
    assert right.response.low_risk_assumed is False
    _closed_response(left.response)
    _closed_response(right.response)
    refusal = left_host.reject_foreign_evidence(left.reconciliations, right.reconciliations)
    assert refusal == "duplicate_invocation_id"


def test_provider_failure_and_missing_evidence_are_preserved():
    host, _client, port = _integration(_live())
    provider = FakeProvider([LiveOpsProviderError(LiveOpsProviderFailureKind.MALFORMED_OUTPUT)])
    empty = bind_offline_aws_read_client(get_items={})
    result = host.run_nonproduction_live_ops(
        port,
        _material(host._record),
        live_ops_runtime=_runtime(provider),
        read_client=empty,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        population_entity_ids=frozenset({"ac1"}),
        proposed_claims=(
            Stage12ClaimCandidate(
                claim_id="claim-missing-zero",
                kind=Stage12ClaimKind.VERIFIED_ZERO,
                evidence_refs=(f"{MASTER_REQUEST}-1",),
                statement="No aircraft are impacted.",
            ),
        ),
    )
    assert provider.requests
    assert result.orchestration is not None
    assert result.orchestration.steps[0].disposition is Stage12StepDisposition.LIVE_OPS_PROVIDER_FAILED
    assert result.reads == ()
    assert empty.operations == []
    assert result.scoped_read_fed_native_tools is False
    assert result.response is not None
    assert result.response.verified_zero_minted is False
    assert result.response.aircraft_count_admitted is False
    assert result.reconciliations[0].verified_zero_established is False
    assert result.reconciliations[0].evidence_verified is False
    _closed_response(result.response)
    assert Stage12CorrelationDefect.PRODUCTION_ADMISSION_CLOSED in result.reconciliations[0].correlation_defects


def test_historical_and_decision_remain_blocked():
    historical_host, _historical_client, historical_port = _integration(
        _history(),
        capabilities=(HISTORY,),
    )
    historical = historical_host.run_nonproduction_live_ops(
        historical_port,
        _material(historical_host._record),
        live_ops_runtime=None,
        read_client=None,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
    )
    historical_report = historical.orchestration
    assert historical_report is not None
    historical_step = historical_report.steps[0]
    assert historical_step.disposition is Stage12StepDisposition.BLOCKED_HISTORICAL_READINESS
    assert historical_step.historical is not None
    assert historical_step.historical.dispatch_permitted is False
    assert historical_step.historical.finalization_performed is False
    assert historical_step.historical.native_run_invoked is False
    assert historical_report.dispatch_permitted is False
    assert historical.live_ops_native_invoked is False
    assert historical.composition_completed is False

    decision_host, _decision_client, decision_port = _integration(
        _decision(),
        capabilities=(RISK,),
        target_candidate_aircraft_id="AC1",
    )
    decision = decision_host.run_nonproduction_live_ops(
        decision_port,
        _material(decision_host._record),
        live_ops_runtime=None,
        read_client=None,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        decision_catalog=FakeDecisionReadCatalog(aircraft=()),
    )
    decision_report = decision.orchestration
    assert decision_report is not None
    decision_step = decision_report.steps[0]
    assert decision_step.disposition is Stage12StepDisposition.BLOCKED_DECISION_TARGET
    assert decision_step.decision is not None
    assert decision_step.decision.resolution.decision_request is None
    assert decision_step.decision.native_request_built is False
    assert decision_step.decision.trusted_target_issued is False
    assert decision_report.dispatch_permitted is False
    assert decision_report.readiness_dispatch_permitted is False
    assert decision.composition_completed is False


def test_production_flags_remain_disabled():
    flags = production_boundaries()
    assert flags["enable_ai_query_route"] is False
    assert flags["route_enablement_permitted"] is False
    assert flags["production_grant_issuance_available"] is False
    assert flags["stage12_production_grant_issuance_enabled"] is False
    assert flags["stage12_production_principal_issuance_enabled"] is False
    assert flags["stage12_production_authorization_enabled"] is False
    assert flags["production_dispatch_enabled"] is False
    assert flags["native_production_dispatch_available"] is False
    assert flags["stage12_production_dispatch_enabled"] is False
    assert flags["production_read_executor_enabled"] is False
    assert flags["production_stage12_scoped_read_enabled"] is False
    assert flags["source_authentication_enabled"] is False
    assert flags["source_authenticated_read_available"] is False
    assert flags["production_live_ops_aws_read_enabled"] is False
    assert flags["live_aws_operation_permitted"] is False
    assert route_enablement_permitted() is False
    assert current_disabled_route_manifest(name_prefix=NAME_PREFIX).enable_ai_query_route is False
    assert PRODUCTION_GRANT_ISSUANCE_AVAILABLE is False
    dev = (REPO / "envs" / "dev" / "main.tf").read_text(encoding="utf-8")
    assert "enable_ai_query_route = false" in dev
    assert "enable_invoke      = false" in dev
    operational = (REPO / "modules" / "operational_api" / "variables.tf").read_text(encoding="utf-8")
    ai_host = (REPO / "modules" / "ai_host" / "variables.tf").read_text(encoding="utf-8")
    assert 'variable "enable_ai_query_route"' in operational
    assert "default     = false" in operational
    assert 'variable "enable_invoke"' in ai_host
    assert "default     = false" in ai_host
    with __import__("pytest").raises(ContractValidationError):
        from wilvor_ai.master_execution_grants import issue_production_execution_grant

        issue_production_execution_grant()


def test_native_tool_call_executes_agent_c_and_agent_e_uses_that_receipt():
    host, _ledger, port = _integration(_live())
    order: list[str] = []

    class OrderingProvider(FakeProvider):
        def complete(self, turn):
            order.append("provider")
            return super().complete(turn)

    provider = OrderingProvider(_success_script())
    log: list[object] = []
    read_client = bind_offline_aws_read_client(
        get_items={
            ("aircraft", "ac1"): {
                "aircraft_id": "ac1",
                "source_version": "aircraft-v1",
                "observed_at_utc": OBSERVED,
                "region": "California",
                "hazard_text": "SIGMET California",
            }
        },
        on_call=lambda: order.append("dynamodb"),
    )
    runtime = Sprint3CLiveOpsRuntimeInjection(
        provider=provider,
        tables=object(),
        now_epoch=fixtures.NOW,
        handlers=RecordingFakeHandlers(log),
        tool_call_id_factory=_ids(),
    )
    result = host.run_nonproduction_live_ops(
        port,
        _material(host._record),
        live_ops_runtime=runtime,
        read_client=read_client,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        population_entity_ids=frozenset({"ac1"}),
    )
    assert order == ["provider", "dynamodb", "provider"]
    assert log == []
    assert read_client.operations == ["get_item"]
    assert result.scoped_read_fed_native_tools is True
    assert result.scoped_read_to_native_tool_seam.blocked is False
    adaptation = result.tool_adaptations[0]
    assert adaptation.blocked is False
    assert adaptation.read is result.reads[0]
    assert adaptation.tool_result.tool_call_id == "tool-1"
    assert adaptation.read.receipt.tool_call_id == "tool-1"
    assert result.reconciliations[0].receipt is adaptation.read.receipt
    assert provider.requests[1].tool_results[0].tool_call_id == "tool-1"
    rendered = adaptation.tool_result.to_dict()
    assert rendered["data"]["found"] is True
    assert rendered["data"]["aircraft"] == {"aircraft_id": "ac1"}
    assert "aircraft_is_current" not in rendered["data"]
    assert "encounters" not in rendered["data"]
    assert "California" not in str(rendered)
    assert "SIGMET" not in str(rendered)
    assert "latitude" not in str(rendered)
    assert result.response is not None
    _closed_response(result.response)


def test_evidence_join_preserves_closed_master_semantics():
    host, _client, port = _integration(_live())
    result = host.run_nonproduction_live_ops(
        port,
        _material(host._record),
        live_ops_runtime=_runtime(FakeProvider(_success_script())),
        read_client=_aircraft_client(),
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        population_entity_ids=frozenset({"ac1"}),
        caller_verified_zero=True,
        caller_region_text="California",
    )
    reconciliation = result.reconciliations[0]
    assert reconciliation.claims_admitted is False
    assert reconciliation.local_authenticity_promoted is False
    assert reconciliation.production_authority.value == "DENIED"
    assert reconciliation.request_coverage.value == "NOT_ESTABLISHED"
    assert result.response is not None
    assert result.response.handoff.execution_authority is MasterRouteExecutionAuthority.DENIED
    assert result.response.render.claims_admitted is False
    assert result.response.provenance[0].freshness == Stage12Freshness.UNKNOWN
    assert "california" not in result.response.status_text.casefold()
    assert "sigmet" not in result.response.status_text.casefold()
