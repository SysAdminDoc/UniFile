"""Qt-free scan planning and rule application for the command line."""
from __future__ import annotations

import os
import re
from collections.abc import Sequence
from datetime import datetime
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from unifile import companions as belonging
from unifile.action_plan import action_plan_from_scan_result
from unifile.config import is_protected
from unifile.engine import RuleEngine, apply_rule_delta
from unifile.fileops import StepError
from unifile.files import (
    _build_ext_map,
    _classify_pc_item,
    _load_pc_categories,
    default_pc_destination,
    load_directory_config,
    load_directory_rules,
    merge_categories,
)
from unifile.journal import Journal
from unifile.walker import Walk

SCAN_SCHEMA_VERSION = "1"
MAX_SCAN_ITEMS = 10_000
DEFAULT_MIN_CONFIDENCE = 80

_INVALID_CATEGORY_CHARS = re.compile(r'[<>:"/\\|?*]')


def _inside(path: str | os.PathLike[str], root: str | os.PathLike[str]) -> bool:
    """Return whether *path* is inside *root*, including equality."""
    try:
        candidate = os.path.realpath(os.path.abspath(os.fspath(path)))
        base = os.path.realpath(os.path.abspath(os.fspath(root)))
        return os.path.commonpath([candidate, base]) == base
    except (OSError, ValueError):
        return False


def _category_folder_name(category: str) -> str:
    """Turn a user-configured category into one safe destination segment."""
    cleaned = _INVALID_CATEGORY_CHARS.sub("_", str(category or "")).strip(" .")
    return (cleaned or "Other")[:120]


def _effective_categories(source: Path) -> list[dict[str, Any]]:
    categories = _load_pc_categories()
    local = load_directory_config(str(source))
    return merge_categories(categories, local) if local else categories


def _effective_rules(source: Path) -> list[dict[str, Any]]:
    """Load library rules, preferring a source-local rules file when present."""
    local_rules = RuleEngine.load_rules(str(source))
    base_rules = local_rules or RuleEngine.load_rules()
    return apply_rule_delta(base_rules, load_directory_rules(str(source)))


def _destination_for_category(
    category: str,
    categories: list[dict[str, Any]],
    source: Path,
    destination_root: Path | None,
) -> Path:
    if destination_root is not None:
        return destination_root / _category_folder_name(category)

    definition = next(
        (item for item in categories if str(item.get("name", "")).casefold() == category.casefold()),
        {},
    )
    configured = str(definition.get("custom_dst") or definition.get("output_dir") or "").strip()
    if configured:
        path = Path(configured).expanduser()
        return path if path.is_absolute() else source / path
    return Path(default_pc_destination(_category_folder_name(category))).expanduser()


def _collision_safe_moves(
    src: str, path: Path, companions: Sequence[str], reserved: set[str],
) -> list[tuple[str, str]]:
    """Return (from, to) for a file and its companions, all under names that are free, and reserve those."""
    for number in count(1):
        target = str(path.with_name(f"{path.stem} ({number}){path.suffix}") if number > 1 else path)
        moves = [(src, target), *belonging.targets(src, target, companions)]
        keys = {os.path.normcase(os.path.realpath(new)) for _old, new in moves}
        if not keys & reserved and not any(os.path.lexists(new) for _old, new in moves):
            reserved |= keys
            return moves
        if number == 1 and belonging.keeps_name(companions):
            raise OSError("something with that name is already there, and a saved page can't be renamed")
        if number > 10_000:
            raise OSError(f"could not find a free destination for {path.name}")
    raise AssertionError("unreachable")


def _walk(source: Path, destination_roots: list[Path]) -> Walk:
    """List what a scan may sort. The folders things are sorted into are left alone."""
    def leave(path: str, _name: str, is_folder: bool) -> str | None:
        return "destination" if is_folder and any(_inside(path, root) for root in destination_roots) else None

    return Walk(source, cloud=True, protected=is_protected, leave=leave, together=lambda _path, _main: True)


def _apply_rule_classification(
    filepath: Path,
    category: str,
    confidence: float,
    method: str,
    rules: list[dict[str, Any]],
) -> tuple[str, float, str]:
    if not rules:
        return category, confidence, method
    item = SimpleNamespace(
        name=filepath.name,
        full_src=str(filepath),
        size=filepath.stat().st_size,
        metadata={},
        category=category,
        confidence=confidence,
    )
    result = RuleEngine.evaluate(item, rules)
    if not result:
        return category, confidence, method
    rule_category, _rename_template, rule_confidence = result
    rule_category = str(rule_category or "").strip()
    try:
        rule_confidence = float(rule_confidence)
    except (TypeError, ValueError):
        rule_confidence = 0
    if rule_category and rule_confidence > confidence:
        return rule_category, rule_confidence, "rule"
    return category, confidence, method


def plan_file_action(
    filepath: Path,
    *,
    source_path: Path,
    destination_path: Path | None,
    categories: list[dict[str, Any]],
    ext_map: dict[str, str],
    rules: list[dict[str, Any]],
    min_confidence: int,
    reserved: set[str],
    companions: Sequence[str] = (),
) -> dict[str, Any]:
    """Classify one file and build the same safe action used by ``scan``.

    The watch daemon uses this narrow helper so a settled file is handled by
    the exact category, confidence, rule, and collision policy as a batch scan.
    """
    stat = filepath.stat()
    category, confidence, method = _classify_pc_item(
        str(filepath), ext_map, is_folder=False, categories=categories
    )
    category, confidence, method = _apply_rule_classification(
        filepath, category, confidence, method, rules
    )
    category = str(category or "Other")
    confidence = float(confidence or 0)
    eligible = bool(category and category.casefold() != "other" and confidence >= min_confidence)
    status = "Pending" if eligible else "Skip"
    reason = "" if eligible else "below confidence threshold or unclassified"
    target = ""
    along: list[tuple[str, str]] = []
    selected = False
    if eligible:
        destination_dir = _destination_for_category(
            category, categories, source_path, destination_path
        ).resolve()
        target_path = destination_dir / filepath.name
        if _inside(destination_dir, source_path):
            status = "Unsafe destination"
            reason = "destination is inside the source directory"
        elif is_protected(str(destination_dir)):
            status = "Protected destination"
            reason = "destination is protected"
        elif os.path.normcase(os.path.realpath(str(target_path))) == os.path.normcase(
            os.path.realpath(str(filepath))
        ):
            status = "Already organized"
            reason = "source is already at the planned destination"
            target = str(target_path)
        else:
            (_src, target), *along = _collision_safe_moves(str(filepath), target_path, companions, reserved)
            selected = True

    item: dict[str, Any] = {
        "name": filepath.name,
        "src": str(filepath),
        "dst": target,
        "category": category,
        "confidence": int(confidence),
        "method": method,
        "size": stat.st_size,
        "selected": selected,
        "status": status,
        "reason": reason,
    }
    if companions:
        item["companions"] = [{"src": src, "dst": dst} for src, dst in along or [(path, "") for path in companions]]
    return item


def move_item(journal: Journal, item: dict[str, Any]) -> None:
    """Move a planned file with its companions, and note in *item* where they really went."""
    along = item.get("companions", [])
    (_src, item["dst"]), *moved = journal.move_set(
        item["src"], item["dst"], [other["src"] for other in along],
        category=item["category"], confidence=item["confidence"])
    if along:
        item["companions"] = [{"src": src, "dst": dst} for src, dst in moved]


def scan_directory(
    source: str | os.PathLike[str],
    *,
    destination: str | os.PathLike[str] | None = None,
    limit: int = MAX_SCAN_ITEMS,
    apply_rules: bool = False,
    dry_run: bool = False,
    min_confidence: int = DEFAULT_MIN_CONFIDENCE,
) -> dict[str, Any]:
    """Build a deterministic file move plan and optionally apply it.

    The scan is review-first: without ``apply_rules`` it never writes to the
    source or destination. Applying always uses collision-safe names, skips
    protected paths, and never treats a low-confidence ``Other`` result as a
    move candidate.
    """
    source_path = Path(source).expanduser().resolve()
    if not source_path.is_dir():
        raise ValueError(f"not a directory: {source_path}")
    bounded_limit = max(1, min(MAX_SCAN_ITEMS, int(limit)))
    confidence_floor = max(0, min(100, int(min_confidence)))
    destination_path = (
        Path(destination).expanduser().resolve() if destination is not None else None
    )
    if destination_path is not None and _inside(destination_path, source_path):
        raise ValueError("destination must be outside the source directory")

    categories = _effective_categories(source_path)
    ext_map = _build_ext_map(categories)
    rules = _effective_rules(source_path)

    destination_roots = [
        _destination_for_category(str(category.get("name", "Other")), categories, source_path, destination_path)
        for category in categories
    ]
    items: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    reserved: set[str] = set()
    cloud_only = 0

    walk = _walk(source_path, destination_roots)
    for found in walk:
        if len(items) >= bounded_limit:
            break
        filepath = Path(found.path)
        try:
            item = plan_file_action(
                filepath,
                source_path=source_path,
                destination_path=destination_path,
                categories=categories,
                ext_map=ext_map,
                rules=rules,
                min_confidence=confidence_floor,
                reserved=reserved,
                companions=found.companions,
            )
        except (OSError, TypeError, ValueError) as exc:
            errors.append({"src": str(filepath), "error": str(exc)})
            continue
        items.append(item)
        cloud_only += found.cloud

    moved = 0
    would_move = sum(1 for item in items if item["selected"])
    failed = 0
    result = {
        "version": SCAN_SCHEMA_VERSION,
        "timestamp": datetime.now().isoformat(),
        "source": str(source_path),
        "destination": str(destination_path) if destination_path else "",
        "mode": "headless-rule-apply" if apply_rules else "headless-rule-based",
        "apply_rules": bool(apply_rules),
        "dry_run": bool(dry_run and apply_rules),
        "min_confidence": confidence_floor,
        "rules_count": len(rules),
        "items": items,
        "count": len(items),
        "selected_count": sum(1 for item in items if item["selected"]),
        "would_move": would_move,
        "moved": moved,
        "failed": failed,
        "errors": errors,
        "left_alone": walk.skipped.to_dict(),
        "cloud_only": cloud_only,
    }
    if apply_rules:
        if dry_run:
            for item in items:
                if item["selected"]:
                    item["status"] = "Dry run"
        else:
            with Journal("scan", str(source_path)) as journal:
                for item in items:
                    if not item["selected"]:
                        continue
                    if is_protected(item["src"]):
                        item["selected"] = False
                        item["status"] = "Protected"
                        item["reason"] = "source is protected"
                        continue
                    try:
                        move_item(journal, item)
                    except StepError as exc:
                        failed += 1
                        item["status"] = "Error"
                        item["reason"] = str(exc)
                        errors.append({"src": item["src"], "error": str(exc)})
                        continue
                    item["status"] = "Done"
                    moved += 1

    result.update({
        "selected_count": sum(1 for item in items if item["selected"]),
        "moved": moved,
        "failed": failed,
        "errors": errors,
    })
    result["action_plan"] = action_plan_from_scan_result(result)
    return result
