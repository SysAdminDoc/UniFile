"""UniFile -- ``unifile undo``: list recent runs and take one back."""
from __future__ import annotations

import json
import sys
from datetime import datetime
from typing import Any

EXIT_OK, EXIT_FAILED, EXIT_USAGE = 0, 1, 2
_LISTED = 20


def add_parser(subparsers: Any) -> None:
    text = "List recent runs, or undo one. Folder rules have their own: unifile folder-rules undo"
    parser = subparsers.add_parser("undo", help="List recent runs, or undo one", description=text)
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--last", action="store_true", help="Undo the newest run that can still be undone")
    which.add_argument("--run", type=int, metavar="ID", help="Undo the run with this id")
    parser.add_argument("--json", action="store_true", help="Print JSON")


def _undoable(batch: dict[str, Any]) -> bool:
    return batch["status"] in ("applied", "partial")


def _summary(batch: dict[str, Any]) -> dict[str, Any]:
    return {"id": batch["operation_batch_id"], "time": batch["timestamp"], "status": batch["status"],
            "mode": batch["mode"], "source": batch["source_dir"], "files": len(batch["ops"])}


def _list(batches: list[dict[str, Any]], as_json: bool) -> int:
    rows = [_summary(batch) for batch in reversed(batches)]
    if as_json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
    elif not rows:
        print("Nothing to undo yet.")
    else:
        for row in rows:
            when = datetime.fromisoformat(row["time"]).strftime("%Y-%m-%d %I:%M %p")
            print(f"{row['id']:>6}  {when}  {row['files']:>6} files  {row['status']:<8} {row['mode']:<14} {row['source']}")
        print("Undo the newest with: unifile undo --last")
    return EXIT_OK


def run(args: Any) -> int:
    from unifile.cache import load_operation_batches, replay_operation_log
    from unifile.journal import recover

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # a file name the console can't show must not stop an undo
            stream.reconfigure(errors="replace")
    recover()  # a run that was cut off can be undone too
    if args.run is None:
        batches = load_operation_batches(limit=None if args.last else _LISTED)
    else:
        batches = load_operation_batches(batch_ids=[args.run])
    if not args.last and args.run is None:
        return _list(batches, args.json)
    # A run whose other files can't be found any more must not keep --last from the one before it.
    batch = next((item for item in reversed(batches) if _undoable(item) and (item["left"] or not args.last)), None)
    if batch is None:
        print("error: there's nothing to undo" if args.last else f"error: run {args.run} can't be undone",
              file=sys.stderr)
        return EXIT_USAGE
    result = replay_operation_log(batch_ids=[batch["operation_batch_id"]])
    if args.json:
        print(json.dumps({**_summary(batch), "restored": result["restored"], "problems": result["problems"]},
                         indent=2, ensure_ascii=False))
    else:
        print(f"Undid run {batch['operation_batch_id']} ({batch['mode']}): {result['restored']} "
              f"{'file' if result['restored'] == 1 else 'files'} put back.")
        for problem in result["problems"]:
            print(f"  {problem}", file=sys.stderr)
    return EXIT_FAILED if result["problems"] else EXIT_OK
