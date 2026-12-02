"""Offline administrative CLI. Use an explicit founder-controlled runtime."""
import argparse
import getpass
import json
import os
import sqlite3
import sys
import warnings
from contextlib import closing
from pathlib import Path

from .backup import restore, snapshot, verify_backup
from . import security
from .council_roles import charter
from .council_dashboard import council_dashboard
from .dashboard import dashboard
from .engine import Engine
from .policy import ROLES, require
from .runtime import local_root
from .storage import verify


def private(name):
    value = os.environ.get(name)
    if value is not None:
        return value
    require(sys.stdin.isatty(), "Use a private terminal or supply the required secret via the process environment")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(name + ": ")
        except getpass.GetPassWarning:
            raise ValueError("A non-echoing private prompt is required") from None


def main():
    p = argparse.ArgumentParser(prog="python -m nexora")
    p.add_argument("--runtime", default=os.environ.get("NEXORA_RUNTIME"))
    sub = p.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init")
    init.add_argument("principal")
    init.add_argument("--authorize", action="store_true", required=True)
    sub.add_parser("roles")
    sub.add_parser("council-roles")
    action = sub.add_parser("act")
    action.add_argument("operation")
    action.add_argument("input", type=Path, help="UTF-8 JSON arguments")
    sub.add_parser("verify")
    sub.add_parser("inspect").add_argument("task")
    report = sub.add_parser("dashboard")
    report.add_argument("output", type=Path)
    sub.add_parser("council-dashboard").add_argument("output", type=Path)
    back = sub.add_parser("backup")
    back.add_argument("directory", type=Path)
    recover = sub.add_parser("restore")
    recover.add_argument("folder", type=Path)
    recover.add_argument("sha256")
    for op in ("verify-backup", "migrate", "recover-backup"):
        cmd = sub.add_parser(op)
        cmd.add_argument("folder", type=Path)
        cmd.add_argument("sha256")
        if op != "verify-backup":
            cmd.add_argument("--authorize", action="store_true", required=True)
    for op in ("rotate", "revoke-founder", "recover-founder"):
        cmd = sub.add_parser(op)
        cmd.add_argument("--authorize", action="store_true", required=True)
        if op == "revoke-founder":
            cmd.add_argument("--backup-to", type=Path)
    args = p.parse_args()
    if args.command == "init":
        Engine.initialize(args.runtime, args.principal, private("NEXORA_TOKEN"), private("NEXORA_RECOVERY"),
                          authorized=args.authorize)
        return {"initialized": True, "schema": 2}
    if args.command == "roles":
        return {"simulated_role_catalog": ROLES}
    if args.command == "council-roles":
        return {"council": charter()}
    if args.command == "verify-backup":
        return verify_backup(args.runtime, args.folder, args.sha256)
    token = private("NEXORA_RECOVERY" if args.command in {"recover-founder", "recover-backup"} else "NEXORA_TOKEN")
    if args.command in {"migrate", "recover-backup"}:
        return restore(args.runtime, args.folder, args.sha256, token, new_token=private("NEXORA_NEW_TOKEN"),
                       new_recovery=private("NEXORA_NEW_RECOVERY"), authorized=args.authorize,
                       operation="migrate" if args.command == "migrate" else "recover_founder")
    if args.command == "restore":
        return restore(args.runtime, args.folder, args.sha256, token)
    with closing(Engine(args.runtime)) as engine:
        if args.command in {"rotate", "revoke-founder", "recover-founder"}:
            grant = security.change(engine.db, args.command.replace("-", "_"), token, authorized=args.authorize,
                            new_token=private("NEXORA_NEW_TOKEN") if args.command != "revoke-founder" else None,
                            new_recovery=private("NEXORA_NEW_RECOVERY") if args.command == "recover-founder" else None)
            if args.command == "revoke-founder" and args.backup_to:
                return snapshot(engine, grant, args.backup_to)
            return {"completed": args.command}
        if args.command == "inspect":
            return engine.inspect(token, args.task)
        if args.command == "act":
            data = json.loads(args.input.read_text(encoding="utf-8-sig"))
            require(isinstance(data, dict), "Expected JSON object")
            if args.operation == "enroll":
                require("agent_credential" not in data, "Supply credentials through the private input channel")
                data["agent_credential"] = private("NEXORA_AGENT_TOKEN")
            result = engine.perform(token, args.operation, **data)
            if isinstance(result, dict):
                result.pop("token", None)
            return result
        if args.command == "backup":
            return snapshot(engine, token, args.directory)
        if args.command in {"dashboard", "council-dashboard"}:
            renderer = council_dashboard if args.command == "council-dashboard" else dashboard
            body = renderer(engine, token)
            with local_root(args.output).open("x", encoding="utf-8") as f:
                f.write(body)
            return {"output": str(args.output)}
        engine.authenticate(token)
        engine.db.execute("BEGIN")
        return {"audit_head": verify(engine.db)}


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=True))
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
