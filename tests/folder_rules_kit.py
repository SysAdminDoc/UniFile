"""A sandbox for the folder rules tests: folders, storage and a pretend Recycle Bin."""
import os
import time
from pathlib import Path

from unifile.folder_rules import fileops, model, planner, service
from unifile.folder_rules.activity import Activity


def make_box(tmp_path, monkeypatch):
    """A folder to organize, with history, storage and the Recycle Bin kept inside the test."""
    # Temporary folders sit in AppData, which UniFile protects on a real system.
    for module in (model, planner):
        monkeypatch.setattr(module, "is_protected", lambda path: "protected" in Path(path).parts)
    trash = tmp_path / "trash"
    trash.mkdir()

    def recycle(path):
        if not os.path.lexists(path):
            raise fileops.StepError("The file isn't there any more.")
        os.rename(path, trash / f"{len(list(trash.iterdir()))}-{os.path.basename(path)}")

    monkeypatch.setattr(fileops, "recycle", recycle)
    return Box(tmp_path, trash)


class Box:
    def __init__(self, root: Path, trash: Path):
        self.root, self.trash = root, trash
        self.inbox = root / "inbox"
        self.inbox.mkdir()
        self.service = service.FolderRules(
            model.RuleStore(str(root / "app" / "rules.json")), Activity(str(root / "app" / "rules.sqlite")))

    def file(self, name, text="x", *, days_old=0, folder=None):
        path = (folder or self.inbox) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        when = time.time() - days_old * 86400
        os.utime(path, (when, when))
        return path

    def rules(self, *rules, tags=(), **options):
        ruleset = model.normalize_set({"id": "set1", "name": "Inbox", "folder": str(self.inbox),
                                       "rules": list(rules), **options})
        self.service.store.save({"sets": [ruleset], "tags": list(tags)})
        return self.service.document()["sets"][0]

    def run(self, *rules, redo=False, trigger="you", **options):
        ruleset = self.rules(*rules, **options)
        return self.service.organize(ruleset, redo=redo, trigger=trigger)

    def tree(self, root=None):
        root = root or self.inbox
        return sorted(str(p.relative_to(root)).replace("\\", "/") for p in root.rglob("*") if p.is_file())


def rule(conditions, *actions, name="Rule", **extra):
    rows = [dict(zip(("field", "op", "value", "value2"), row, strict=False)) for row in conditions]
    return {"name": name, "conditions": rows, "actions": list(actions), **extra}


def move(folder, clash="number"):
    return {"type": "move", "folder": folder, "clash": clash}


def rename(name, clash="number"):
    return {"type": "rename", "name": name, "clash": clash}


ANY = [("any", "always")]
