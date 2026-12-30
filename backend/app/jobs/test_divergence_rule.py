import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.test_support import use_temp_data_dir
use_temp_data_dir()   # never touch the real data/ directory

from app.jobs.models import CoreMode, JobStatus
from app.jobs.queue_manager import JobQueueManager
from app.jobs.runner import FakeSleepRunner

SERVER = {"name": "S", "host": "10.0.0.2", "total_cores": 24, "reserved_cores": 2, "enabled": True,
          "nfs_path": "/remote/NFS", "starccm_path": "starccm+"}


class DivergenceTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(); self.addCleanup(self.dir.cleanup)
        self.nfs = Path(self.dir.name) / "nfs"
        for target, value in [("app.jobs.queue_manager.settings.get_servers", [SERVER]),
                              ("app.jobs.queue_manager.settings.get_host_nfs_root", str(self.nfs))]:
            p = patch(target, return_value=value); p.start(); self.addCleanup(p.stop)
        self.store = Path(self.dir.name) / "jobs.json"

    def seed(self, rows):
        """rows: (case, status, cla or None, killed, created_at)"""
        data = []
        for case, status, cla, killed, created in rows:
            folder = self.nfs / "Straight" / case
            folder.mkdir(parents=True, exist_ok=True)
            if cla is not None:
                (folder / "Result.dat").write_text(f"mean_Cla = {cla}\nAero_balance_z = 0.5\n")
            data.append({"case_name": case, "server_name": "S", "mode": "half", "added_by": "u",
                         "status": status, "id": case + created, "cores_allocated": 11, "pid": 1,
                         "command_template": None, "work_dir": f"/remote/NFS/Straight/{case}",
                         "queue_position": 0, "created_at": created, "started_at": None, "finished_at": None,
                         "killed": killed, "error_message": "Exit code: 16" if status == "FAILED" else None,
                         "simulation_type": 1, "note": None})
        self.store.write_text(json.dumps(data))
        return JobQueueManager(FakeSleepRunner(), self.store, Path(self.dir.name))

    def test_history_is_reclassified(self):
        q = self.seed([
            ("BIG", "DONE", "4736436405144135000000000000000000000000000.0", False, "2026-12-01"),
            ("NEG", "FAILED", "-1.9e101", False, "2026-12-01"),
            ("NAN", "DONE", "NaN", False, "2026-12-01"),
            ("OK", "DONE", "2.4", False, "2026-12-01"),
            ("ZERO", "DONE", "0.000000", False, "2026-12-01"),
            ("EDGE", "DONE", "1e5", False, "2026-12-01"),
            ("EDGENEG", "DONE", "-1e5", False, "2026-12-01"),
            ("POS", "DONE", "1.5e5", False, "2026-12-01"),
            ("MID", "DONE", "-2e5", False, "2026-12-01"),
            ("KILLED", "FAILED", "NaN", True, "2026-12-01"),
            ("NOFILE", "DONE", None, False, "2026-12-01"),
        ])
        s = {j.case_name: j for j in q.list_jobs()}
        self.assertEqual(s["BIG"].status, JobStatus.FAILED)
        self.assertTrue(s["BIG"].error_message.startswith("Diverged: mean_Cla = 4.74e+42"))
        self.assertEqual(s["NEG"].error_message, "Diverged: mean_Cla = -1.9e+101 (Exit code: 16)")
        self.assertEqual(s["NAN"].error_message, "Diverged: mean_Cla = NaN")
        self.assertEqual(s["POS"].error_message, "Diverged: mean_Cla = 1.5e+05")
        self.assertEqual(s["MID"].error_message, "Diverged: mean_Cla = -2e+05")
        for case in ("OK", "ZERO", "EDGE", "EDGENEG", "NOFILE"):
            self.assertEqual(s[case].status, JobStatus.DONE, case)
        self.assertEqual(s["KILLED"].error_message, "Exit code: 16")

    def test_only_latest_record_per_case_and_idempotent(self):
        q = self.seed([("RERUN", "DONE", "NaN", False, "2026-12-01"),
                       ("RERUN", "DONE", "NaN", False, "2026-12-02")])
        old, new = sorted(q.list_jobs(), key=lambda j: j.created_at)
        self.assertEqual((old.status, new.status), (JobStatus.DONE, JobStatus.FAILED))
        msg = new.error_message
        q2 = JobQueueManager(FakeSleepRunner(), self.store, Path(self.dir.name))
        self.assertEqual(q2.get_job(new.id).error_message, msg)

    def test_finishing_job_is_marked_failed_even_with_exit_zero(self):
        q = self.seed([("RUN", "DONE", "nan", False, "2026-12-01")])
        job = q.list_jobs()[0]
        job.status, job.error_message = JobStatus.SOLVING, None
        q.runner.is_alive = lambda *a, **k: False
        q.runner.get_return_code = lambda *a, **k: 0
        q.poll()
        self.assertEqual((job.status, job.error_message), (JobStatus.FAILED, "Diverged: mean_Cla = NaN"))


if __name__ == "__main__":
    unittest.main()
