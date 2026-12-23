"""UniFile -- ``unifile folder-rules``: run folder rules without opening the window."""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Any

EXIT_OK, EXIT_FAILED, EXIT_USAGE = 0, 1, 2


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser("folder-rules", help="Preview, run, watch or undo folder rules")
    commands = parser.add_subparsers(dest="folder_rules_command", metavar="COMMAND")

    def command(name: str, text: str, *, folders: bool = False, as_json: bool = True):
        item = commands.add_parser(name, help=text, description=text)
        if folders:
            item.add_argument("folders", nargs="*", metavar="FOLDER",
                              help="Name, id or path of a folder with rules (default: every folder that's switched on)")
        if as_json:
            item.add_argument("--json", action="store_true", help="Print JSON")
        return item

    command("list", "Show the folders that have rules")
    for name, text in (("preview", "Show what the rules would do without changing anything"),
                       ("run", "Organize now, then exit")):
        item = command(name, text, folders=True)
        item.add_argument("--again", action="store_true", help="Include files a rule already handled")
    command("watch", "Keep organizing watched folders until Ctrl+C", as_json=False)
    undo = command("undo", "Undo the last run")
    undo.add_argument("--run", type=int, default=None, metavar="ID", help="Undo this run instead of the last one")
    log = command("log", "Show what the rules did")
    log.add_argument("--search", default="", help="Only show lines with these words")
    log.add_argument("--limit", type=int, default=50, help="Number of lines (default: 50)")
    log.add_argument("--csv", metavar="FILE", help="Write the log to a CSV file instead")
    export = command("export", "Save rules to a file you can share", folders=False, as_json=False)
    export.add_argument("file")
    export.add_argument("folders", nargs="*", metavar="FOLDER")
    command("import", "Add rules from a file. Nothing in it starts by itself", as_json=False).add_argument("file")


def count(number: int, thing: str) -> str:
    return f"{number} {thing}" if number == 1 else f"{number} {thing}s"


def _error(message: str) -> int:
    print(f"error: {message}", file=sys.stderr)
    return EXIT_USAGE


def _chosen(service: Any, wanted: list[str]) -> list[dict[str, Any]]:
    if not wanted:
        return [item for item in service.document()["sets"] if item["enabled"]]
    chosen = []
    for name in wanted:
        found = service.find(name)
        if found is None:
            raise LookupError(f'No folder rules match "{name}". Try: unifile folder-rules list')
        chosen.append(found)
    return chosen


def describe_step(step: Any, root: str = "") -> str:
    """Return one planned step in plain words, with places under *root* shown without it."""
    inside = root and step.dst.startswith(root.rstrip("\\/") + os.sep)
    place = os.path.relpath(step.dst, root) if inside else step.dst
    if step.op in ("move", "copy"):
        replaced = step.replace + sum(size >= 0 for _old, _new, size, _date in step.along)
        names = [os.path.basename(entry[0]) for entry in step.along]
        if len(names) > 3:
            names[2:] = [f"{len(names) - 2} more"]
        return (f"{step.op} to {place}" + (f", along with {' and '.join(filter(None, [', '.join(names[:-1]), names[-1]]))}"
                                           if names else "")
                + (f" (replaces the file{'s' * (replaced > 1)} there)" if replaced else ""))
    if step.op == "recycle":
        return "send to the Recycle Bin"
    if step.op == "compress":
        return f"compress to {place}"
    if step.op == "extract":
        return f"extract to {place}"
    if step.op == "shortcut":
        return f"create the shortcut {place}"
    if step.op == "run":
        return "run " + " ".join([step.text, *step.args])
    return f'notify "{step.text}"' if step.op == "notify" else step.op


def plan_report(plan: Any) -> dict[str, Any]:
    return {
        "name": plan.ruleset["name"], "folder": plan.ruleset["folder"],
        "problems": [problem.message for problem in plan.problems],
        "files": [{"path": item.path, "status": item.status, "message": item.message, "rules": item.rules,
                   "steps": [{"action": step.op, "to": step.dst, "text": describe_step(step),
                              **({"companions": [{"from": old, "to": new} for old, new, *_there in step.along]}
                                 if step.along else {})} for step in item.steps]}
                  for item in plan.files],
    }


def _print_json(value: Any) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False))


def _list(service: Any, args: Any) -> int:
    sets = service.document()["sets"]
    if args.json:
        _print_json([{**{key: item[key] for key in ("id", "name", "folder", "enabled", "watch")},
                      "rules": len(item["rules"])} for item in sets])
    elif not sets:
        print("No folders have rules yet. Add one in UniFile under Settings, Folder Rules.")
    for item in [] if args.json else sets:
        state = "off" if not item["enabled"] else "watching" if item["watch"] else "on request"
        print(f"{item['name']}  [{state}, {count(len(item['rules']), 'rule')}]  {item['folder']}")
    return EXIT_OK


def _preview(service: Any, args: Any) -> int:
    plans = [service.preview(item, redo=args.again) for item in _chosen(service, args.folders)]
    if args.json:
        _print_json([plan_report(plan) for plan in plans])
    for plan in [] if args.json else plans:
        print(f"{plan.ruleset['name']}: {len(plan.ready)} of {len(plan.files)} files would change.")
        for problem in plan.problems:
            print(f"  Problem: {problem.message}")
        for item in plan.files:
            if item.steps:
                print(f"  {item.path}\n" + "\n".join(f"    {describe_step(step)}" for step in item.steps))
            elif item.status in ("blocked", "waiting", "busy"):
                print(f"  {item.path}\n    skipped: {item.message}")
    return EXIT_USAGE if any(plan.problems for plan in plans) else EXIT_OK


def _run(service: Any, args: Any) -> int:
    code, report = EXIT_OK, []
    for ruleset in _chosen(service, args.folders):
        plan, result = service.organize(ruleset, trigger="command line", redo=args.again)
        skipped = [item for item in plan.files if item.status in ("blocked", "waiting", "busy")]
        if plan.problems:
            code = EXIT_USAGE
        elif (result.failed or result.busy or result.changed) and code == EXIT_OK:
            code = EXIT_FAILED
        report.append({
            "name": ruleset["name"], "run": result.run_id, "organized": result.done, "busy": result.busy,
            "changed": result.changed, "failed": [{"path": path, "message": text} for path, text in result.failed],
            "skipped": [{"path": item.path, "message": item.message} for item in skipped],
            "problems": [problem.message for problem in plan.problems], "notices": result.notices})
        if args.json:
            continue
        for problem in plan.problems:
            print(f"{ruleset['name']}: not run. {problem.message}", file=sys.stderr)
        if not plan.problems:
            print(result.summary())
        for path, text in result.failed + [(item.path, item.message) for item in skipped]:
            print(f"  {path}: {text}", file=sys.stderr)
        for text in result.notices:
            print(f"  {text}")
    if args.json:
        _print_json(report)
    return code


def _watch(service: Any, _args: Any) -> int:
    from unifile.folder_rules import FolderWatcher

    names = {item["id"]: item["name"] for item in service.document()["sets"]}

    def show(kind: str, payload: Any) -> None:
        stamp = time.strftime("%H:%M:%S")
        if kind == "run":
            print(f"{stamp}  {payload.summary()}", flush=True)
            for path, text in payload.failed:
                print(f"{stamp}    {path}: {text}", flush=True)
            for text in payload.notices:
                print(f"{stamp}    {text}", flush=True)
        else:
            print(f"{stamp}  {names.get(payload[0], 'Folder rules')}: {payload[1]}", flush=True)

    if not any(item["enabled"] and item["watch"] for item in service.document()["sets"]):
        return _error("No folder is set to be watched. Switch watching on in UniFile first.")
    watcher = FolderWatcher(service, show)
    watcher.start()
    try:
        while watcher.running:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("Stopping.")
    finally:
        watcher.stop(timeout=60)
    return EXIT_OK


def _undo(service: Any, args: Any) -> int:
    run_id = args.run if args.run is not None else service.activity.last_undoable_run()
    if run_id is None or service.activity.run_info(run_id) is None:
        return _error("There's nothing to undo." if args.run is None else f"There's no run {args.run}.")
    result = service.undo(run_id)
    if args.json:
        _print_json({"run": run_id, "undone": result.restored, "problems": result.problems})
    else:
        print(f"{count(result.restored, 'change')} undone.")
        for problem in result.problems:
            print(f"  {problem}", file=sys.stderr)
    return EXIT_FAILED if result.problems else EXIT_OK


def _log(service: Any, args: Any) -> int:
    if args.csv:
        print(f"{count(service.activity.export_csv(args.csv, args.search), 'line')} written to {args.csv}")
        return EXIT_OK
    rows = service.activity.steps(search=args.search, limit=max(1, args.limit))
    if args.json:
        _print_json(rows)
    for row in [] if args.json else reversed(rows):
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(row["at"]))
        arrow = f" -> {row['dst']}" if row["dst"] else ""
        note = f" ({row['message']})" if row["message"] else ""
        print(f"{when}  run {row['run_id']}  {row['op']} {row['status']}: {row['src']}{arrow}{note}")
    return EXIT_OK


def _export(service: Any, args: Any) -> int:
    from unifile.folder_rules import export_sets
    document = service.document()
    sets = _chosen(service, args.folders) if args.folders else document["sets"]
    if not export_sets(args.file, sets, document["tags"], document):
        return _error(f"{args.file} couldn't be written.")
    print(f"{count(len(sets), 'folder')} saved to {args.file}")
    return EXIT_OK


def _import(service: Any, args: Any) -> int:
    from unifile.folder_rules import add_import
    document = service.document()
    try:
        added, notes = add_import(document, args.file)
    except ValueError as exc:
        return _error(str(exc))
    if not service.store.save(document):
        return _error("The rules couldn't be saved.")
    print(f"{count(added, 'folder')} added. Nothing is watched until you switch that on.")
    for note in notes:
        print(f"  {note}")
    return EXIT_OK


def run(args: Any, service: Any = None) -> int:
    """Carry out one ``unifile folder-rules`` command and return its exit code."""
    handlers = {"list": _list, "preview": _preview, "run": _run, "watch": _watch, "undo": _undo, "log": _log,
                "export": _export, "import": _import}
    handler = handlers.get(args.folder_rules_command or "")
    if handler is None:
        return _error(f"choose a folder-rules command ({', '.join(handlers)})")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # a file name the console can't show must not stop a run
            stream.reconfigure(errors="replace")
    if service is None:
        from unifile.folder_rules import FolderRules
        service = FolderRules()
    try:
        return handler(service, args)
    except LookupError as exc:
        return _error(str(exc))
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILED
