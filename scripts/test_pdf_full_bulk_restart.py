"""Offline regression tests: never start the real OCR controller or change its DB."""
from __future__ import annotations
import json
import tempfile
import unittest
import sqlite3
import hashlib
from contextlib import closing
from pathlib import Path
from unittest.mock import patch, MagicMock

import run_pdf_full_bulk_resumable as runner
import control_pdf_full_bulk as control
import pdf_bulk_recovery_guard as guard


class RestartSafetyTests(unittest.TestCase):
    def test_continue_from_existing_checkpoint_not_512_only(self):
        good = dict(done_pages=1900, seen_pages=1900, machine_rows=2350, source_documents=1349,
                    integrity="ok", foreign_key_errors=0, non_machine_drafts=0)
        runner.validate_checkpoint(good)
        for change in (dict(non_machine_drafts=1),
                       dict(seen_pages=14266),
                       dict(done_pages=500),
                       dict(integrity="corrupt"),
                       dict(source_documents=1348)):
            broken = {**good, **change}
            with self.assertRaises(RuntimeError):
                runner.validate_checkpoint(broken)

    def test_next_batch_avoids_occupied_and_partial_logs(self):
        with tempfile.TemporaryDirectory() as d:
            logs = Path(d)
            for name in ("batch-0001.log", "batch-0014.log",
                         "batch-0009.log", "unrelated.log"):
                (logs / name).write_text("old data", encoding="utf8")
            with patch.object(runner, "LOGS", logs):
                self.assertEqual(runner.next_batch_number(), 15)
                self.assertEqual(runner.CHUNK, 20)

    def test_stale_lock_recovery_requires_pid_check(self):
        with tempfile.TemporaryDirectory() as d:
            lock = Path(d) / "bulk-runner.pid"
            lock.write_text("51804 2026-10-17T00:00Z", encoding="utf8")
            with patch.object(runner, "LOCK", lock), patch.object(
                runner, "controller_pid_state", return_value=True):
                with self.assertRaisesRegex(RuntimeError, "already|running"):
                    runner.recover_stale_pid_file()
                self.assertTrue(lock.exists())
            with patch.object(runner, "LOCK", lock), patch.object(
                runner, "controller_pid_state", return_value=None):
                with self.assertRaisesRegex(RuntimeError, "Could not verify"):
                    runner.recover_stale_pid_file()
                self.assertTrue(lock.exists())
            with patch.object(runner, "LOCK", lock), patch.object(
                runner, "controller_pid_state", return_value=False):
                runner.recover_stale_pid_file()
                self.assertFalse(lock.exists())

    def test_frozen_parser_sha_blocks_changes(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            root = p / "root"
            root.mkdir()
            paths = {f"file-{i}.py": "0" * 64 for i in range(8)}
            hashes = p / "frozen.json"
            hashes.write_text(json.dumps({"source_code_sha256": paths}), encoding="utf8")
            with patch.object(runner, "ROOT", root), patch.object(
                runner, "PARSER_HASHES", hashes):
                with self.assertRaisesRegex(RuntimeError, "Frozen parser hash mismatch"):
                    runner.load_frozen_parser_hashes()

    def test_stop_only_creates_marker_during_live_controller(self):
        with tempfile.TemporaryDirectory() as d:
            stop = Path(d) / "STOP"
            with patch.object(control, "STOP", stop), patch.object(
                control, "active_controller", return_value=False):
                control.stop()
                self.assertFalse(stop.exists())
            with patch.object(control, "STOP", stop), patch.object(
                control, "active_controller", return_value=True):
                control.stop()
                self.assertTrue(stop.exists())

    def test_logon_ensure_is_idempotent_while_already_running(self):
        with patch.object(control,"active_controller",return_value=True),patch.object(
            control,"start") as launch:
            control.ensure()
            launch.assert_not_called()

    def test_start_cannot_launch_second_writer(self):
        with patch.object(control, "active_controller", return_value=True), patch(
            "control_pdf_full_bulk.subprocess.Popen") as popen:
            with self.assertRaisesRegex(RuntimeError, "already running"):
                control.start()
            popen.assert_not_called()

    def test_access_violation_history_requires_same_page_twice(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"events.json"
            page={"page_key":"abc:1"}
            _,count=guard.append_crash_event(p,page,guard.ACCESS_VIOLATION,14,1887)
            self.assertEqual(count,1)
            _,count=guard.append_crash_event(p,{"page_key":"abc:2"},guard.ACCESS_VIOLATION,15,1888)
            self.assertEqual(count,1)
            _,count=guard.append_crash_event(p,page,guard.ACCESS_VIOLATION,16,1887)
            self.assertEqual(count,2)

    def test_sqlite_verified_backup_and_error_quarantine(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            db=p/"machine.sqlite3"
            sha="a"*64
            with closing(sqlite3.connect(db)) as c, c:
                c.execute("create table source_documents(sha text primary key,primary_source_id text,source_path text,page_count integer)")
                c.execute("create table machine_page_checkpoint(page_key text primary key,source_sha256 text,source_id text,page_number integer,status text,method text,draft_count integer,review_reason text,error text,attempts integer,elapsed_ms integer,updated_at text)")
                c.execute("insert into source_documents values (?,?,?,?)",(sha,"F001","a.pdf",3))
            page=dict(page_key=f"{sha}:1",source_sha256=sha,source_id="F001",page_number=1,source_path="a.pdf")
            with self.assertRaises(ValueError):
                guard.quarantine_repeated_crash(db,page,attempts=1,returncode=guard.ACCESS_VIOLATION)
            guard.quarantine_repeated_crash(db,page,attempts=2,returncode=guard.ACCESS_VIOLATION)
            with closing(sqlite3.connect(db)) as c:
                self.assertEqual(c.execute("select status from machine_page_checkpoint").fetchone()[0],"ERROR")
            result=guard.safe_sqlite_snapshot(db,p/"backup",keep=2)
            self.assertEqual(result["integrity"],"ok")
            snapshot=Path(result["path"])
            with snapshot.open("rb") as f:
                self.assertEqual(hashlib.file_digest(f,"sha256").hexdigest(),result["file_sha256"])
            with self.assertRaises(RuntimeError):
                guard.quarantine_repeated_crash(db,page,attempts=3,returncode=guard.ACCESS_VIOLATION)

    def test_start_clears_stop_only_after_old_controller_exited(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            stop = p / "STOP"
            stop.write_text("stop", encoding="utf8")
            db = p / "draft.sqlite3"
            db.touch()
            fingerprints = p / "hashes.json"
            fingerprints.write_text("{}", encoding="utf8")
            log = p / "bulk-controller.log"
            launch = p / "launch.json"
            fake = MagicMock()
            fake.pid = 1112
            with patch.object(control, "STOP", stop), patch.object(
                control, "DB", db), patch.object(control, "PARSER_HASHES", fingerprints), patch.object(
                control, "LOGS", p), patch.object(control, "CONTROLLER_LOG", log), patch.object(
                control, "LAUNCH", launch), patch.object(
                control, "active_controller", return_value=False), patch.object(
                control, "load_frozen_parser_hashes", return_value={}), patch.object(
                control, "sys") as fake_sys, patch.object(
                control.subprocess, "Popen", return_value=fake):
                fake_sys.platform = "win32"
                fake_sys.executable = "python.exe"
                control.start()
            self.assertFalse(stop.exists())
            self.assertEqual(json.loads(launch.read_text(encoding="utf8"))["pid"], 1112)


if __name__ == "__main__":
    unittest.main(verbosity=2)
