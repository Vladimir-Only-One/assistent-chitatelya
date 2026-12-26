"""Local operator commands. No command sends an external request."""

import argparse
import json
from pathlib import Path
from uuid import UUID

from .ai_usage import approve_retry, payload_digest, reconcile
from .config import Settings
from .db import Database
from .errors import Problem


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    digest = commands.add_parser("digest", help="Hash a reviewed local JSON request envelope")
    digest.add_argument("file", type=Path)
    commands.add_parser("list", help="Show accounting metadata only")
    retry = commands.add_parser("approve-retry")
    retry.add_argument("id", type=UUID)
    retry.add_argument("--confirm", action="store_true", required=True)
    check = commands.add_parser("reconcile")
    check.add_argument("id", type=UUID)
    check.add_argument("--input", type=int, required=True)
    check.add_argument("--output", type=int, required=True)
    check.add_argument("--cached", type=int, required=True)
    check.add_argument("--confirm", action="store_true", required=True)
    args = parser.parse_args()
    try:
        if args.command == "digest":
            envelope = json.loads(args.file.read_text(encoding="utf-8"))
            print(payload_digest(envelope["operation"], envelope["model"], envelope["payload"],
                                 envelope["max_output_tokens"]))
            return
        db = Database(Settings())
        if args.command == "list":
            with db.connect() as conn:
                for row in conn.execute("""SELECT id, pilot_id, operation, model, policy_version, price_version,
                    status, reserved_usd, accounted_usd, input_tokens, output_tokens, cached_tokens,
                    retry_authorized, created_at FROM ai_usage ORDER BY created_at"""):
                    print(json.dumps(row, default=str, ensure_ascii=False))
        elif args.command == "approve-retry":
            approve_retry(db, args.id)
            print("Повтор разрешён однократно. Запрос не отправлен.")
        elif args.command == "reconcile":
            reconcile(db, args.id, args.input, args.output, args.cached)
            print("Сведения сохранены.")
    except Problem as error:
        parser.exit(1, f"Операция отклонена: {error.code}\n")


if __name__ == "__main__":
    main()
