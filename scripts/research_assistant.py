#!/usr/bin/env python3
"""List, take, and submit research-assistant jobs using JSON files.

Run from the repository root with the backend on PYTHONPATH:

  PYTHONPATH=backend python3 scripts/research_assistant.py list --out waiting.json
  PYTHONPATH=backend python3 scripts/research_assistant.py take --job 12 --assistant bot --out job-12.json
  PYTHONPATH=backend python3 scripts/research_assistant.py submit --job 12 --results results-12.json --out receipt-12.json
  PYTHONPATH=backend python3 scripts/research_assistant.py extract --url https://example.org/page --out page.json

Relative --out, --results, and similar paths are resolved from the directory
where the command is run. The script then uses the repository root for the
database and application imports.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

CALLER_CWD = Path.cwd()
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.chdir(ROOT)

from app.core.database import SessionLocal
from app.services.research.assistant import extract_url, list_waiting, submit_results, take_job


def _resolve(path: str | None) -> Path | None:
    if not path:
        return None
    candidate = Path(path)
    if candidate.is_absolute():
        return candidate
    return CALLER_CWD / candidate


def _write(path: str | None, payload: dict) -> None:
    text = json.dumps(payload, indent=2)
    target = _resolve(path)
    if target:
        target.write_text(text + "\n")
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
    extracted = sub.add_parser("extract")
    extracted.add_argument("--url", required=True)
    extracted.add_argument("--out")
    args = parser.parse_args()

    if args.command == "extract":
        _write(args.out, extract_url(args.url))
        return

    db = SessionLocal()
    try:
        if args.command == "list":
            _write(args.out, {"jobs": list_waiting(db)})
        elif args.command == "take":
            _write(args.out, take_job(db, args.job, args.assistant))
        else:
            results = _resolve(args.results)
            payload = json.loads(results.read_text())
            _write(args.out, submit_results(db, args.job, payload))
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    finally:
        db.close()


if __name__ == "__main__":
    main()
