"""The operator's tool (02 4.2, 9): accounts, limits and usage, with every action written to an
audit log. It never prints a transcript.

    python -m server.cli accounts
    python -m server.cli invite person@company.com [--minutes 1800]
    python -m server.cli disable ACCOUNT | enable ACCOUNT
    python -m server.cli usage [ACCOUNT]
    python -m server.cli audit
    python -m server.cli live                      (meetings listening now; empty when none)
    python -m server.cli backup DIR                (a consistent copy while the server runs)
    python -m server.cli check [DIR] [--save FILE] [--against FILE]   (the restore drill)
"""

import argparse
import getpass
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from server import auth, backup, db, meetings, settings


def _audit(action, target=""):
    with db.control() as connection:
        connection.execute("INSERT INTO audit(at, actor, action, target) VALUES (?,?,?,?)",
                           (time.time(), getpass.getuser(), action, target))


def _accounts():
    with db.control() as connection:
        return db.rows(connection.execute("SELECT id, email, status, minutes_limit, retention_days, created FROM accounts"
                                          " ORDER BY created"))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m server.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("accounts")
    invite = commands.add_parser("invite")
    invite.add_argument("email")
    invite.add_argument("--minutes", type=int, default=None, help=f"monthly limit (default {settings.MONTHLY_MINUTES})")
    for name in ("disable", "enable"):
        commands.add_parser(name).add_argument("account")
    commands.add_parser("usage").add_argument("account", nargs="?")
    commands.add_parser("audit")
    commands.add_parser("live")
    commands.add_parser("backup").add_argument("dest")
    check = commands.add_parser("check")
    check.add_argument("folder", nargs="?", default=None, help="default: the server's data folder")
    check.add_argument("--save", help="write the counts to this file")
    check.add_argument("--against", help="counts saved before (or a backup's manifest.json)")
    args = parser.parse_args(argv)
    out = sys.stdout.write

    if args.command == "accounts":
        _audit("accounts")
        for row in _accounts():
            out(f"{row['id']}\t{row['email'] or '-'}\t{row['status']}\t"
                f"{row['minutes_limit'] or settings.MONTHLY_MINUTES}분\t보관 {row['retention_days'] or '삭제할 때까지'}\n")
    elif args.command == "invite":
        account_id = auth.invite(args.email, args.minutes)
        _audit("invite", account_id)
        out(f"{account_id}\t{args.email.strip().lower()}\n")
    elif args.command in ("disable", "enable"):
        auth.set_status(args.account, "disabled" if args.command == "disable" else "active")
        _audit(args.command, args.account)
        out(f"{args.account}\t{args.command}d\n")
    elif args.command == "usage":
        targets = [args.account] if args.account else [row["id"] for row in _accounts()]
        _audit("usage", args.account or "*")
        for account_id in targets:
            used = meetings.minutes_this_month(account_id)
            limit = meetings.minutes_limit(account_id)
            out(f"{account_id}\t이번 달 {used:.0f}분 / {limit}분\n")
    elif args.command == "audit":
        with db.control() as connection:
            for row in connection.execute("SELECT at, actor, action, target FROM audit ORDER BY at DESC LIMIT 200"):
                out(f"{datetime.fromtimestamp(row['at']):%Y-%m-%d %H:%M}\t{row['actor']}\t{row['action']}\t{row['target']}\n")
    elif args.command == "live":
        for row in _accounts():
            if (busy := meetings.in_progress(row["id"])):
                out(f"{row['id']}\t진행 중 {busy}\n")
    elif args.command == "backup":
        _audit("backup", args.dest)
        made = backup.copy(settings.DATA_DIR, args.dest)
        out(f"{args.dest}\t데이터베이스 {len(made['databases'])}개, 덱 파일 {made['deck_files']}개\n")
    elif args.command == "check":
        found, problems = backup.counts(args.folder or settings.DATA_DIR)
        if args.against:
            problems += backup.compare(found, json.loads(Path(args.against).read_text(encoding="utf-8")))
        if args.save:
            Path(args.save).write_text(json.dumps(found, indent=1), encoding="utf-8")
        totals = {}
        for tables in found["databases"].values():
            for table, rows in tables.items():
                totals[table] = totals.get(table, 0) + rows
        out(f"데이터베이스 {len(found['databases'])}개, 덱 파일 {found['deck_files']}개\n")
        out("".join(f"  {table}\t{rows}\n" for table, rows in sorted(totals.items())))
        out("".join(f"문제: {problem}\n" for problem in problems) or "문제 없음\n")
        return 1 if problems else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
