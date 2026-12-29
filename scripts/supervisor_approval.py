"""Separate demo-only CLI for configured fictional supervisor decisions."""
import argparse
from getpass import getpass
import os
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config.settings import settings
from memory.application import PersistentMemoryApplication
from services.approval_service import ApprovalDecision, ApprovalService
from services.portal import PortalAuthorization
from services import llm_service


def _services(supervisor_id):
    config = settings
    auth = PortalAuthorization(config, lambda: "local-cli", "Supervisor")
    passcode = getpass("Supervisor passcode: ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\r\n")
    try:
        supervisor = auth.login(supervisor_id, passcode)
        auth.require_supervisor(supervisor)
    except PermissionError:
        raise SystemExit("Supervisor authentication failed.") from None
    approvals = ApprovalService(config.database_path, authorization=auth)
    return config, auth, supervisor, approvals


def _print(record):
    print(json.dumps(record.model_dump(), indent=2, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--supervisor-id", default=os.getenv("SUPERVISOR_UI_ID", "SUP-DEMO-001"),
                        help="Must match a fictional ID in SUPERVISOR_IDS")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="List pending approval requests")
    show = commands.add_parser("show", help="Show one approval request")
    show.add_argument("approval_id")
    for name in ("approve", "reject"):
        action = commands.add_parser(name, help=f"Record a supervisor {name} decision")
        action.add_argument("approval_id")
        action.add_argument("--reason", required=True, help="Supervisor-only decision reason")
        action.add_argument("--decide-only", action="store_true", help="Persist decision without resuming; useful for restart recovery")
    resume = commands.add_parser("resume", help="Resume a previously decided, checkpointed workflow")
    resume.add_argument("approval_id")
    args = parser.parse_args()

    config, _, supervisor, approvals = _services(args.supervisor_id)
    if args.command == "list":
        print(json.dumps([item.model_dump() for item in approvals.list_pending(supervisor)], indent=2, sort_keys=True))
        return
    if args.command == "show":
        _print(approvals.get(args.approval_id, supervisor))
        return
    if args.command in {"approve", "reject"}:
        record = approvals.decide(args.approval_id,
                                  ApprovalDecision(decision="approved" if args.command == "approve" else "rejected",
                                                   reason=args.reason), supervisor)
        print(f"Persisted {record.approval_status} decision for {record.approval_id}.")
        if args.decide_only:
            print("Workflow was left checkpointed for a later resume.")
            return
    else:
        record = approvals.get(args.approval_id, supervisor)
    if record.approval_status not in {"approved", "rejected"}:
        parser.error("A durable approve/reject decision is required before resume")
    with PersistentMemoryApplication(llm_service=llm_service, configuration=config,
                                     authorization_service=approvals.authorization) as app:
        result = app.resume_approval(record.approval_id, supervisor)
    print(json.dumps({"approval_id": result.approval_id, "approval_status": result.approval_status,
                      "case_status": result.case_status, "refund_id": result.refund_id,
                      "action_execution_status": result.action_execution_status,
                      "ticket_id": result.ticket_id, "customer_response": result.final_response}, indent=2))


if __name__ == "__main__":
    main()
