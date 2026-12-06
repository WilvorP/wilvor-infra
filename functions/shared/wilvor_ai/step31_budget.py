"""Request-scoped DynamoDB operation budget for Step 31.

This counts GetItem and Query operations. It is not the specialist
tool-call ceiling. A refusal before dispatch does not consume a slot.
Nothing here opens a table or calls AWS.
"""

from __future__ import annotations

from enum import Enum

from wilvor_ai.contracts import ContractValidationError


STEP31_OPERATION_BUDGET_SCHEMA = "wilvor.ai.step31.operation_budget.v1"
STEP31_OPERATION_LIMIT = 6


class Step31Operation(str, Enum):
    GET_ITEM = "GetItem"
    QUERY = "Query"


class Step31OperationBudget:
    """Six underlying reads for one region investigation.

    ``authorize`` counts the operation before the caller dispatches it.
    A later empty or failed read stays counted. A seventh call, a Scan,
    and any other operation are refused without incrementing the count.
    """

    def __init__(self) -> None:
        self.schema_version = STEP31_OPERATION_BUDGET_SCHEMA
        self.limit = STEP31_OPERATION_LIMIT
        self.attempted = 0
        self.budget_refusals = 0
        self.illegal_refusals = 0

    def authorize(self, operation: Step31Operation) -> bool:
        if operation not in (Step31Operation.GET_ITEM, Step31Operation.QUERY):
            self.illegal_refusals += 1
            return False
        if self.attempted >= STEP31_OPERATION_LIMIT:
            self.budget_refusals += 1
            return False
        self.attempted += 1
        return True

    @property
    def remaining(self) -> int:
        return STEP31_OPERATION_LIMIT - self.attempted

    @property
    def budget_exhausted(self) -> bool:
        return self.budget_refusals > 0

    def assert_closed(self) -> None:
        if self.limit != STEP31_OPERATION_LIMIT:
            raise ContractValidationError("step31_operation_limit_changed")
        if self.attempted < 0 or self.attempted > STEP31_OPERATION_LIMIT:
            raise ContractValidationError("step31_operation_count_out_of_range")
        if self.remaining != STEP31_OPERATION_LIMIT - self.attempted:
            raise ContractValidationError("step31_operation_remaining_mismatch")
        if self.budget_exhausted is not (self.budget_refusals > 0):
            raise ContractValidationError("step31_budget_exhausted_mismatch")


__all__ = [
    "STEP31_OPERATION_BUDGET_SCHEMA",
    "STEP31_OPERATION_LIMIT",
    "Step31Operation",
    "Step31OperationBudget",
]
