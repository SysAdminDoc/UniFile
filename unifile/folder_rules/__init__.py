"""UniFile -- folder rules: sort folders with your own rules, by hand or automatically.

Inspired by RoboBasket and FolderFresh. See ATTRIBUTION.md.
"""
from unifile.folder_rules.activity import Activity
from unifile.folder_rules.model import RuleStore, export_sets, import_sets, new_rule, new_set
from unifile.folder_rules.planner import FilePlan, FolderPlan, plan_folder, scan_files
from unifile.folder_rules.runner import RunResult, UndoResult
from unifile.folder_rules.service import FolderRules, FolderWatcher
from unifile.folder_rules.shared import add_import

__all__ = [
    "Activity", "FilePlan", "FolderPlan", "FolderRules", "FolderWatcher", "RuleStore", "RunResult", "UndoResult",
    "add_import", "export_sets", "import_sets", "new_rule", "new_set", "plan_folder", "scan_files",
]
