#!/usr/bin/env python3
"""List, take, and submit research-assistant jobs using JSON files.

Run from the repository root with the backend on PYTHONPATH:

  PYTHONPATH=backend python3 scripts/research_assistant.py list --out waiting.json
  PYTHONPATH=backend python3 scripts/research_assistant.py take --job 12 --assistant bot --out job-12.json
  PYTHONPATH=backend python3 scripts/research_assistant.py submit --job 12 --results results-12.json --out receipt-12.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core.database import SessionLocal
from app.services.research.assistant import list_waiting, submit_results, take_job


def _write(path: str | None, payload: dict) -> None:
    text = json.dumps(payload, indent=2)
    if path:
        Path(path).write_text(text + "\n")
    else:
        print(text)


def main() -> None:
    parser = argparse.ArgumentParser(description="Hand research jobs to an outside assistant.")
    sub = parser.add_subparsers(dest="command", required=True)
    listed = sub.add_parser("list")
    listed.add_argument("--out")
    taken = sub.add_parser("take")
    taken.add_argument("--job", type=int, required=True)
    taken.add_argument("--assistant", default="assistant")
    taken.add_argument("--out")
    submitted = sub.add_parser("submit")
    submitted.add_argument("--job", type=int, required=True)
    submitted.add_argument("--results", required=True)
    submitted.add_argument("--out")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        if args.command == "list":
            _write(args.out, {"jobs": list_waiting(db)})
        elif args.command == "take":
            _write(args.out, take_job(db, args.job, args.assistant))
        else:
            payload = json.loads(Path(args.results).read_text())
            _write(args.out, submit_results(db, args.job, payload))
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    finally:
        db.close()


if __name__ == "__main__":
    main()
