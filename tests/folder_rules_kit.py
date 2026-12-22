"""A sandbox for the folder rules tests: folders, storage and a pretend Recycle Bin."""
import ctypes
import os
import re
import string
import time
import zipfile
from pathlib import Path

from unifile import archive_indexer
from unifile.folder_rules import fileops, model, planner, runner, service
from unifile.folder_rules.activity import Activity


def make_box(tmp_path, monkeypatch):
    """A folder to organize, with history, storage and the Recycle Bin kept inside the test."""
    # Temporary folders sit in AppData, which UniFile protects on a real system.
    for module in (model, planner, runner):
        monkeypatch.setattr(module, "is_protected", lambda path: "protected" in Path(path).parts)
    monkeypatch.setattr(archive_indexer, "archive_temp_root", lambda: str(tmp_path / "temp"))
    trash = tmp_path / "trash"
    trash.mkdir()
    recycled = []

    def recycle(path):
        if not os.path.lexists(path):
            raise fileops.StepError("The file isn't there any more.")
        kept = trash / f"{len(recycled)}-{os.path.basename(path)}"
        os.rename(path, kept)
        recycled.append((path, kept))

    def restore(path, size=None, mtime_ns=None):
        """Follow the real one: matching size, date within 2 seconds, then the closest and newest."""
        found = []
        for number, (old, kept) in enumerate(recycled):
            info = os.lstat(kept) if old == path and kept.exists() else None
            if info and size in (None, info.st_size):
                off = abs(info.st_mtime_ns - mtime_ns) if mtime_ns is not None else 0
                found += [(off, -number, kept)] if off <= 2_000_000_000 else []
        if not found:
            raise fileops.StepError("it isn't in the Recycle Bin any more.")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        os.rename(min(found)[-1], path)

    monkeypatch.setattr(fileops, "recycle", recycle)
    monkeypatch.setattr(fileops, "restore_recycled", restore)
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

    def zip(self, name, members, *, mark="", folder=None):
        """Put a ZIP in the folder. *mark* is what Windows notes on it when it's a download."""
        path = (folder or self.inbox) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for member, text in members.items():
                archive.writestr(member, text)
        if mark:
            Path(f"{path}:Zone.Identifier").write_text(mark, encoding="utf-8")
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


class UsbDrive:
    """A drive that can be plugged in and pulled out: a spare letter on Windows, a mount point elsewhere."""

    def __init__(self, store: Path, monkeypatch):
        store.mkdir()
        self.store, self.name = store, str(store.parent / "usb")
        if os.name == "nt":
            self.name = next(f"{letter}:" for letter in reversed(string.ascii_uppercase)
                             if not os.path.exists(f"{letter}:\\"))
        else:
            monkeypatch.setattr(fileops, "_MOUNTED", re.compile(re.escape(self.name)))
        self.plugged = False

    def _define(self, flags):
        # 8 keeps Windows from announcing the letter to open programs.
        assert ctypes.windll.kernel32.DefineDosDeviceW(flags | 8, self.name, str(self.store))

    def plug(self):
        self._define(0) if os.name == "nt" else os.rename(self.store, self.name)
        self.plugged = True

    def unplug(self):
        if self.plugged:
            self._define(2 | 4) if os.name == "nt" else os.rename(self.name, self.store)
        self.plugged = False

    def path(self, *parts):
        return os.sep.join([self.name, *parts])


def rule(conditions, *actions, name="Rule", **extra):
    rows = [dict(zip(("field", "op", "value", "value2"), row, strict=False)) for row in conditions]
    return {"name": name, "conditions": rows, "actions": list(actions), **extra}


def make_pdf(*pages):
    """Return a small PDF with one line of text for each line of every page."""
    count = len(pages)
    objects = ["<< /Type /Catalog /Pages 2 0 R >>",
               f"<< /Type /Pages /Count {count} /Kids [{' '.join(f'{4 + 2 * n} 0 R' for n in range(count))}] >>",
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for number, text in enumerate(pages):
        rows = " ".join(f"({re.sub('[()]', '-', line)}) Tj T*" for line in text.splitlines())
        stream = f"BT /F1 11 Tf 14 TL 50 750 Td {rows} ET"
        objects += [f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {5 + 2 * number} 0 R "
                    "/Resources << /Font << /F1 3 0 R >> >> >>",
                    f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream"]
    data, places = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        places.append(len(data))
        data += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    table = "".join(f"{place:010} 00000 n \n" for place in places)
    return data + (f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{table}trailer\n"
                   f"<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{len(data)}\n%%EOF\n").encode()


def move(folder, clash="number"):
    return {"type": "move", "folder": folder, "clash": clash}


def rename(name, clash="number"):
    return {"type": "rename", "name": name, "clash": clash}


def extract(folder="{name}"):
    return {"type": "extract", "folder": folder}


def compress(folder="Zipped"):
    return {"type": "compress", "folder": folder}


ANY = [("any", "always")]
ZIPS = [("extension", "is", "zip")]
RECYCLE = {"type": "recycle"}
MARK = "[ZoneTransfer]\nZoneId=3\nHostUrl=https://www.example.com/download\n"


def mark_of(path):
    """Return the note Windows keeps on a downloaded file."""
    try:
        return Path(f"{path}:Zone.Identifier").read_text(encoding="utf-8")
    except OSError:
        return ""
