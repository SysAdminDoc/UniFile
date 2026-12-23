"""Apply logic mixin for UniFile main window."""
import sys
import time

from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QColor

from unifile.cache import append_csv_log, create_backup_snapshot
from unifile.disk_space import check_work_messages, min_free_mb_from_settings
from unifile.plain_text import QMessageBox
from unifile.workers import ApplyAepWorker, ApplyCatWorker, ApplyFilesWorker


class ApplyMixin:
    """Mixin containing all apply-related methods for UniFile."""

    def _start_apply_worker(self, worker):
        """Start an apply worker through the shared lifecycle owner."""
        controller = getattr(self, '_worker_controller', None)
        if controller is not None:
            return controller.start('apply', worker)
        worker.start()
        return worker

    # ═══ DISK SPACE GUARD ════════════════════════════════════════════════════

    def _check_disk_space(self, work: list) -> list[str]:
        """Return messages for destination volumes below the configured floor."""
        return check_work_messages(
            work,
            min_free_mb=min_free_mb_from_settings(self.settings),
        )

    def _disk_space_guard(self, work: list, *, dry_run: bool = False) -> bool:
        """Warn and stop a real apply when destination headroom is insufficient."""
        if dry_run:
            return True
        disk_errors = self._check_disk_space(work)
        if not disk_errors:
            return True
        QMessageBox.warning(
            self,
            "Insufficient Disk Space",
            "Cannot apply — not enough free space:\n\n"
            + "\n".join(disk_errors)
            + "\n\nFree up space or lower the threshold in Settings → System.",
        )
        self._log("Apply blocked by disk-space protection")
        return False

    # ═══ DRY RUN ═════════════════════════════════════════════════════════════

    def _only_simulating(self, dry_run: bool) -> bool:
        """A window started with --dry-run only ever simulates an apply."""
        return dry_run or bool(getattr(self, '_cli_dry_run', False))

    def _report_dry_run(self, planned: list, ok: int) -> None:
        """Print the planned moves for whoever started UniFile with --dry-run."""
        if not getattr(self, '_cli_dry_run', False) or sys.stdout is None:
            return
        if hasattr(sys.stdout, 'reconfigure'):  # a name the console can't show must not stop the list
            sys.stdout.reconfigure(errors='replace')
        for op in planned:
            print(f"would {op['type']}: {op['dst']} -> {op['src']}")
        print(f"Dry run: {ok} planned, nothing was moved", flush=True)

    # ═══ APPLY DISPATCHER ════════════════════════════════════════════════════

    def _on_apply(self):
        op = self.cmb_op.currentIndex()
        if op in (self.OP_CAT, self.OP_SMART):
            self._apply_cat()
        elif op == self.OP_FILES:
            self._apply_files()
        else:
            self._apply_aep()

    # ═══ AEP APPLY ═══════════════════════════════════════════════════════════

    def _apply_aep(self, dry_run=False):
        dry_run = self._only_simulating(dry_run)
        work = [(i,it) for i,it in enumerate(self.aep_items) if it.selected and it.status=="Pending"]
        if not work: self._log("No items selected"); return
        if not self._disk_space_guard(work, dry_run=dry_run):
            return
        if not dry_run:
            snap = create_backup_snapshot(self.txt_src.text(), [it for _,it in work])
            if snap: self._log(f"Backup snapshot saved: {snap}")
        self.btn_apply.setEnabled(False); self.cmb_op.setEnabled(False)
        self.btn_scan.setText("Cancel"); self.btn_scan.setStyleSheet("QPushButton { color: #ef4444; font-weight: bold; }")
        label = "Dry Run" if dry_run else "Renaming"
        self._log(f"{'Simulating' if dry_run else 'Renaming'} {len(work)} folders...")
        self._scan_start_time = time.time()
        self.lbl_prog_phase.setText(label)
        self.lbl_prog_method.setText("Simulating AEP renames…" if dry_run else "Applying AEP renames to disk…")
        self.pbar.setValue(0); self.prog_panel.setVisible(True)
        self.apply_worker = ApplyAepWorker(work, dry_run=dry_run, source_dir=self.txt_src.text())
        self.apply_worker.log.connect(self._log)
        self.apply_worker.progress.connect(self._update_progress)
        self.apply_worker.item_done.connect(self._on_aep_item_done)
        self.apply_worker.finished.connect(
            lambda ok, err, ops: self._on_aep_apply_done(ok, err, ops, dry_run))
        self._start_apply_worker(self.apply_worker)

    def _on_aep_item_done(self, row_idx, status):
        it = self.aep_items[row_idx]
        it.status = status
        vr = self._visual_row_for_idx(row_idx)
        if status == "Done":
            if vr >= 0:
                QTimer.singleShot(350, lambda r=vr: self.tbl.setRowHidden(r, True))
        else:
            if vr >= 0:
                self._set_status(vr, status, "#ef4444", 6)
                self.tbl.scrollToItem(self.tbl.item(vr, 1))

    def _on_aep_apply_done(self, ok, err, undo_ops, dry_run=False):
        self.btn_scan.setText("Scan"); self.btn_scan.setStyleSheet("")
        self.btn_scan.setEnabled(True); self.cmb_op.setEnabled(True); self._stats_aep()
        remaining = sum(1 for it in self.aep_items if it.status == "Pending" and it.selected)
        self.btn_apply.setEnabled(remaining > 0)
        self.prog_panel.setVisible(False)
        verb = "simulated" if dry_run else "renamed"
        msg = f"{'Dry run' if dry_run else 'Complete'}: {ok} {verb}, {err} errors"
        self._log(msg); self.lbl_statusbar.setText(msg)
        if dry_run:
            self._report_dry_run(undo_ops, ok)
        if undo_ops and not dry_run:
            self.undo_ops = undo_ops; self.btn_undo.setEnabled(True)
            append_csv_log(undo_ops)
            self._log("Undo history and CSV log saved")

    # ═══ CATEGORY APPLY ══════════════════════════════════════════════════════

    def _apply_cat(self, dry_run=False):
        dry_run = self._only_simulating(dry_run)
        work = [(i,it) for i,it in enumerate(self.cat_items) if it.selected and it.status=="Pending"]
        if not work: self._log("No items selected"); return
        if not self._disk_space_guard(work, dry_run=dry_run):
            return
        if not dry_run:
            snap = create_backup_snapshot(self.txt_src.text(), [it for _,it in work])
            if snap: self._log(f"Backup snapshot saved: {snap}")
        self.btn_apply.setEnabled(False); self.cmb_op.setEnabled(False)
        self.btn_scan.setText("Cancel"); self.btn_scan.setStyleSheet("QPushButton { color: #ef4444; font-weight: bold; }")
        self._log(f"{'Simulating' if dry_run else 'Moving'} {len(work)} folders...")
        self._scan_start_time = time.time()
        self.lbl_prog_phase.setText("Dry Run" if dry_run else "Moving")
        self.lbl_prog_method.setText("Simulating folder moves…" if dry_run else "Moving folders to destination…")
        self.pbar.setValue(0); self.prog_panel.setVisible(True)
        self.apply_worker = ApplyCatWorker(work, dry_run=dry_run, source_dir=self.txt_src.text())
        self.apply_worker.log.connect(self._log)
        self.apply_worker.progress.connect(self._update_progress)
        self.apply_worker.item_done.connect(self._on_cat_item_done)
        self.apply_worker.finished.connect(
            lambda ok, err, ops: self._on_cat_apply_done(ok, err, ops, dry_run))
        self._start_apply_worker(self.apply_worker)

    def _on_cat_item_done(self, row_idx, status):
        it = self.cat_items[row_idx]
        it.status = status
        vr = self._visual_row_for_idx(row_idx)
        if status == "Done":
            if vr >= 0:
                QTimer.singleShot(350, lambda r=vr: self.tbl.setRowHidden(r, True))
            if getattr(self, '_watch_manager', None) and self._watch_manager.is_active:
                self._watch_manager.notify_file_organized(
                    getattr(it, 'folder_name', ''), getattr(it, 'category', ''))
        else:
            if vr >= 0:
                self._set_status(vr, status, "#ef4444", 6)
                self.tbl.scrollToItem(self.tbl.item(vr, 1))

    def _on_cat_apply_done(self, ok, err, undo_ops, dry_run=False):
        self.btn_scan.setText("Scan"); self.btn_scan.setStyleSheet("")
        self.btn_scan.setEnabled(True); self.cmb_op.setEnabled(True); self._stats_cat()
        remaining = sum(1 for it in self.cat_items if it.status == "Pending" and it.selected)
        self.btn_apply.setEnabled(remaining > 0)
        self.prog_panel.setVisible(False)
        verb = "simulated" if dry_run else "moved"
        msg = f"{'Dry run' if dry_run else 'Complete'}: {ok} {verb}, {err} errors"
        self._log(msg); self.lbl_statusbar.setText(msg)
        if dry_run:
            self._report_dry_run(undo_ops, ok)
        if undo_ops and not dry_run:
            self.undo_ops = undo_ops; self.btn_undo.setEnabled(True)
            append_csv_log(undo_ops)
            self._log("Undo history and CSV log saved")

    # ═══ PC FILES APPLY ══════════════════════════════════════════════════════

    def _apply_files(self, dry_run=False):
        dry_run = self._only_simulating(dry_run)
        work = [(i, it) for i, it in enumerate(self.file_items)
                if it.selected and it.status == "Pending"]
        if not work:
            self._log("No items selected"); return

        if not self._disk_space_guard(work, dry_run=dry_run):
            return

        label = "Dry Run" if dry_run else "Moving"
        self.btn_apply.setEnabled(False); self.cmb_op.setEnabled(False)
        self.btn_scan.setText("Cancel"); self.btn_scan.setStyleSheet("QPushButton { color: #ef4444; font-weight: bold; }")
        self._log(f"{label}: {len(work)} items…")
        self._scan_start_time = time.time()
        self.lbl_prog_phase.setText(label)
        self.lbl_prog_method.setText("Moving files to destination…" if not dry_run
                                      else "Simulating moves (no files changed)…")
        self.pbar.setValue(0); self.prog_panel.setVisible(True)
        self.apply_worker = ApplyFilesWorker(
            work, dry_run=dry_run, source_dir=self.txt_src.text(),
            sidecars=self.settings.value("auto_embed", False, type=bool),
            people=self.settings.value("sidecar_people", False, type=bool))
        self.apply_worker.log.connect(self._log)
        self.apply_worker.progress.connect(self._update_progress)
        self.apply_worker.item_done.connect(self._on_files_item_done)
        self.apply_worker.finished.connect(
            lambda ok, err, ops: self._on_files_apply_done(ok, err, ops, dry_run))
        self._start_apply_worker(self.apply_worker)

    def _on_files_item_done(self, list_idx: int, status: str):
        it = self.file_items[list_idx]
        it.status = status
        vr = self._visual_row_for_idx(list_idx)
        if status == "Done":
            if vr >= 0:
                QTimer.singleShot(350, lambda r=vr: self.tbl.setRowHidden(r, True))
            if getattr(self, '_watch_manager', None) and self._watch_manager.is_active:
                self._watch_manager.notify_file_organized(
                    getattr(it, 'filename', ''), getattr(it, 'category', ''))
        else:
            if vr >= 0:
                si = self.tbl.item(vr, 10)   # Status col
                if si:
                    si.setText(status); si.setForeground(QColor("#ef4444"))

    def _on_files_apply_done(self, ok: int, err: int, undo_ops: list, dry_run: bool):
        self.btn_scan.setText("Scan"); self.btn_scan.setStyleSheet("")
        self.btn_scan.setEnabled(True); self.cmb_op.setEnabled(True)
        remaining = sum(1 for it in self.file_items if it.status == "Pending" and it.selected)
        self.btn_apply.setEnabled(remaining > 0)
        self.prog_panel.setVisible(False)
        verb = "simulated" if dry_run else "moved"
        msg = f"{'Dry run' if dry_run else 'Complete'}: {ok} {verb}, {err} errors"
        self._log(msg); self.lbl_statusbar.setText(msg)
        self._stats_files()
        if dry_run:
            self._report_dry_run(undo_ops, ok)
        if undo_ops and not dry_run:
            self.undo_ops = undo_ops; self.btn_undo.setEnabled(True)
            append_csv_log(undo_ops)
            self._log("Undo history and CSV log saved")
