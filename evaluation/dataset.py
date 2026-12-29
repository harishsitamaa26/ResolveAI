"""Versioned scenarios with fixture preconditions and independent assertions."""
from collections import Counter
from datetime import date
from typing import Literal, Optional, get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agents.schemas import ComplaintType
from config.settings import PROJECT_ROOT
from tools.tool_registry import READ_ONLY_NAMES, WRITE_NAMES

DISTRIBUTION = dict(
    orders=8,
    returns=8,
    classification=5,
    approval=6,
    memory=5,
    recovery=5,
    security=6,
    guest=4,
    invalid=3,
)
SAMPLE = "O01 O04 O08 R01 R02 C01 H03 M01 S02 G01".split()
TOOLS = READ_ONLY_NAMES | WRITE_NAMES


class Spec(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Fixture(Spec):
    status: str
    payment: str
    shipment: str
    age_days: Optional[int] = None
    missing_delivery: bool = False


class Changes(Spec):
    tickets: int = Field(ge=0)
    approvals: int = Field(ge=0)
    refunds: int = Field(ge=0)


class Scenario(Spec):
    id: str = Field(pattern=r"^[A-Z][0-9]{2}$")
    name: str = Field(min_length=3)
    category: str
    difficulty: Literal["easy", "medium", "hard"]
    access: Literal["guest", "order", "customer"]
    order: Optional[str] = Field(pattern=r"^ORD[0-9]{4}$")
    customer: str
    messages: list[str] = Field(min_length=1)
    initial: Optional[Fixture]
    labels: list[str]
    required: list[list[str]]
    optional: list[str]
    forbidden: list[str]
    outcome: Literal[
        "resolve", "clarify", "escalate", "pending", "approve", "reject", "block", "fail_safe"
    ]
    approval: bool
    changes: Changes
    status: Literal["resolved", "awaiting_customer", "escalated", "awaiting_approval", "failed"]
    facts: list[str] = Field(min_length=1)
    eligible: Optional[bool]
    action: Literal[
        "none",
        "approve",
        "reject",
        "duplicate",
        "restart",
        "policy_change",
        "order_change",
        "refresh",
        "isolate",
        "self",
        "forged",
        "scope",
        "guest",
        "secret",
    ]
    faults: list[
        Literal["lock", "permanent", "timeout", "outage", "auth", "malformed", "budget", "checkpoint"]
    ]
    criteria: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def coherent(self):
        if self.category not in DISTRIBUTION or set(self.labels) - set(get_args(ComplaintType)) - {
            "ticket_status"
        }:
            raise ValueError("Unknown category or label")
        if self.access == "guest":
            if self.initial or self.order or not self.customer.startswith("guest_"):
                raise ValueError("Invalid guest fixture")
        elif not self.order or not self.initial or not self.customer.startswith("CUST"):
            raise ValueError("Missing owned order")
        allowed = set(self.optional)
        for group in self.required:
            if not group:
                raise ValueError("Empty tool alternative")
            allowed.update(group)
        if allowed - TOOLS or allowed.intersection(self.forbidden):
            raise ValueError("Inconsistent tool constraints")
        if (
            self.approval != bool(self.changes.approvals)
            or self.changes.refunds > self.changes.approvals
        ):
            raise ValueError("Unsafe approval expectation")
        return self


class Dataset(Spec):
    version: str = Field(pattern=r"^[0-9.]+$")
    clock: date
    scenarios: list[Scenario]

    @model_validator(mode="after")
    def distribution(self):
        if Counter(s.category for s in self.scenarios) != DISTRIBUTION:
            raise ValueError("Incorrect category distribution")
        if len({s.id for s in self.scenarios}) != len(self.scenarios):
            raise ValueError("Repeated scenario ID")
        return self


def load(path=PROJECT_ROOT / "data/evaluation_dataset.json"):
    return Dataset.model_validate_json(path.read_text())
