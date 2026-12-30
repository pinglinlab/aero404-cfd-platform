"""Run from backend/: python -m unittest app.jobs.test_restart_ownership"""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.test_support import use_temp_data_dir
use_temp_data_dir()   # never touch the real data/ directory

from app.jobs.models import CoreMode, JobStatus
from app.jobs.queue_manager import JobQueueManager
from app.jobs.real_runner import RealRunner
from app.jobs.runner import FakeSleepRunner
from app.routers import jobs as jobs_router
from app.session import sessions

REMOTE = {"name": "Remote", "host": "10.0.0.9", "ssh_user": "u", "ssh_port": 22,
          "total_cores": 24, "reserved_cores": 2}


def reply(code, out=""):
    return SimpleNamespace(returncode=code, stdout=out, stderr="")


class RemoteStatusTests(unittest.TestCase):
    def runner(self, *replies):
        runner = RealRunner()
        it = iter(replies)
        patchers = [patch("app.jobs.real_runner.settings.get_servers", return_value=[REMOTE]),
                    patch("app.jobs.real_runner.time.sleep"),
                    patch.object(RealRunner, "_ssh", side_effect=lambda *a, **k: next(it))]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        return runner

    def test_unreachable_host_is_not_a_dead_process(self):
        self.assertTrue(self.runner(reply(255), reply(255), reply(255)).is_alive(5, "Remote"))

    def test_timeout_is_not_a_dead_process(self):
        import subprocess
        err = subprocess.TimeoutExpired("ssh", 1)

        def boom(*a, **k):
            raise err
        runner = self.runner()
        with patch.object(RealRunner, "_ssh", side_effect=boom):
            self.assertTrue(runner.is_alive(5, "Remote"))

    def test_transient_failure_then_answer(self):
        self.assertTrue(self.runner(reply(255), reply(0)).is_alive(5, "Remote"))

    def test_answered_no_such_process_is_dead(self):
        self.assertFalse(self.runner(reply(1)).is_alive(5, "Remote"))

    def test_exit_code_unknown_when_unreachable(self):
        runner = self.runner(reply(255), reply(255), reply(255))
        self.assertIsNone(runner.get_return_code(5, "Remote", Path("/w")))

    def test_exit_code_missing_file_is_failure(self):
        self.assertEqual(self.runner(reply(0, "__MISSING__\n")).get_return_code(5, "Remote", Path("/w")), 1)

    def test_exit_code_read(self):
        self.assertEqual(self.runner(reply(0, "0")).get_return_code(5, "Remote", Path("/w")), 0)


class QueueAdoptionTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.store = Path(self.dir.name) / "jobs.json"

    def seed(self, runner):
        mgr = JobQueueManager(FakeSleepRunner(duration_sec=1), self.store, Path(self.dir.name))
        job = mgr.add_job("CASE_A", "ServerA", CoreMode.HALF, "alice", work_dir=str(Path(self.dir.name) / "A"),
                          simulation_type=1, note="keep me")
        data = json.loads(self.store.read_text())
        data[0].update(server_name="Remote", pid=4242, cores_allocated=11)
        self.store.write_text(json.dumps(data))
        return job.id

    def runner(self, alive, code):
        runner = RealRunner()
        runner.is_alive = lambda *a, **k: alive
        runner.get_return_code = lambda *a, **k: code
        runner.find_in_log = lambda *a, **k: None
        return runner

    def test_restart_keeps_remote_job_with_all_fields(self):
        job_id = self.seed(None)
        with patch.object(JobQueueManager, "_server_config", return_value=REMOTE):
            mgr = JobQueueManager(self.runner(False, None), self.store, Path(self.dir.name))
            job = mgr.get_job(job_id)
            self.assertEqual((job.status, job.pid, job.cores_allocated, job.note, job.added_by),
                             (JobStatus.SOLVING, 4242, 11, "keep me", "alice"))
            mgr.poll()  # unreachable: still unknown
            self.assertEqual(mgr.get_job(job_id).status, JobStatus.SOLVING)
            self.assertIsNone(mgr.get_job(job_id).finished_at)

    def test_job_finished_while_service_was_down_becomes_done(self):
        job_id = self.seed(None)
        with patch.object(JobQueueManager, "_server_config", return_value=REMOTE):
            mgr = JobQueueManager(self.runner(False, 0), self.store, Path(self.dir.name))
            mgr.poll()
            job = mgr.get_job(job_id)
            self.assertEqual(job.status, JobStatus.DONE)
            self.assertTrue(job.finished_at)

    def test_still_running_job_stays_solving(self):
        job_id = self.seed(None)
        with patch.object(JobQueueManager, "_server_config", return_value=REMOTE):
            mgr = JobQueueManager(self.runner(True, None), self.store, Path(self.dir.name))
            mgr.poll()
            self.assertEqual(mgr.get_job(job_id).status, JobStatus.SOLVING)


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        for p in (patch.object(jobs_router.settings, "DATA_DIR", Path(self.dir.name)),):
            p.start()
            self.addCleanup(p.stop)
        self.queue = JobQueueManager(FakeSleepRunner(duration_sec=1), Path(self.dir.name) / "jobs.json",
                                     Path(self.dir.name))
        for i, (name, owner) in enumerate([("A_CASE", "alice"), ("B_CASE", "bob")]):
            job = self.queue.add_job(name, "ServerA", CoreMode.HALF, owner, work_dir=str(Path(self.dir.name) / name))
            job.status, job.pid = JobStatus.DONE, None
        self.forced = []

        class Stub:
            def prepare_case(stub, case, sim, server, tmp, upload, params, force_overwrite=False):
                self.forced.append((case, force_overwrite))
                exists = case in ("A_CASE", "B_CASE")
                if exists and not force_overwrite:
                    return SimpleNamespace(ok=False, error=f"FOLDER_EXISTS:{case}")
                return SimpleNamespace(ok=True, error="", command_template="true", case_folder=self.dir.name)
        patch.object(jobs_router, "workflow", Stub()).start()
        self.addCleanup(patch.stopall)
        app = FastAPI()
        app.include_router(jobs_router.router)
        app.state.queue_manager = self.queue
        self.client = TestClient(app)
        self.cookie = {n: {"Cookie": "cfd_session=" + sessions.create(n, r)}
                       for n, r in [("alice", "user"), ("bob", "user"), ("root", "admin"), ("vis", "visitor")]}

    def create(self, who, case, force):
        return self.client.post("/api/jobs", headers=self.cookie[who], data={
            "case_name": case, "simulation_type": 1, "server_name": "ServerA", "mode": "half",
            "parameters": "{}", "force": "true" if force else "false"})

    def job_id(self, case):
        return next(j.id for j in self.queue.list_jobs() if j.case_name == case)

    def test_user_overwrites_own_case_only(self):
        self.assertEqual(self.create("alice", "A_CASE", True).status_code, 200)
        self.assertEqual(self.create("alice", "B_CASE", True).status_code, 403)
        self.assertEqual(self.create("alice", "B_CASE", False).status_code, 409)
        self.assertEqual(self.create("alice", "NEW_CASE", True).status_code, 200)  # nothing to overwrite
        self.assertIn(("B_CASE", False), self.forced)  # alice was never granted force on bob's case

    def test_admin_overwrites_anything_and_becomes_owner(self):
        self.assertEqual(self.create("root", "B_CASE", True).status_code, 200)
        self.assertEqual(jobs_router.case_owner(self.queue, "B_CASE"), "root")

    def test_visitor_cannot_create_or_delete(self):
        self.assertEqual(self.create("vis", "A_CASE", True).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/jobs/{self.job_id('A_CASE')}/record",
                                            headers=self.cookie["vis"]).status_code, 403)

    def test_delete_own_record_only(self):
        mine, theirs = self.job_id("A_CASE"), self.job_id("B_CASE")
        self.assertEqual(self.client.delete(f"/api/jobs/{theirs}/record", headers=self.cookie["alice"]).status_code, 403)
        self.assertIsNotNone(self.queue.get_job(theirs))
        self.assertEqual(self.client.delete(f"/api/jobs/{mine}/record", headers=self.cookie["alice"]).status_code, 200)
        self.assertIsNone(self.queue.get_job(mine))
        self.assertEqual(self.client.delete(f"/api/jobs/{theirs}/record", headers=self.cookie["root"]).status_code, 200)

    def test_owner_survives_record_deletion(self):
        self.client.delete(f"/api/jobs/{self.job_id('A_CASE')}/record", headers=self.cookie["alice"])
        self.assertEqual(self.create("alice", "A_CASE", True).status_code, 200)
        self.assertEqual(self.create("bob", "A_CASE", True).status_code, 409)  # busy now (alice's new job)

    def test_running_job_record_cannot_be_deleted_even_by_owner(self):
        job = self.queue.get_job(self.job_id("A_CASE"))
        job.status = JobStatus.SOLVING
        self.assertEqual(self.client.delete(f"/api/jobs/{job.id}/record", headers=self.cookie["alice"]).status_code, 409)

    def test_user_kills_own_running_job_only(self):
        mine, theirs = (self.queue.get_job(self.job_id(c)) for c in ("A_CASE", "B_CASE"))
        for job in (mine, theirs):
            job.status, job.pid = JobStatus.SOLVING, 999999
        killed = []
        self.queue.runner.kill = lambda pid, **kw: killed.append(pid)
        self.assertEqual(self.client.delete(f"/api/jobs/{theirs.id}", headers=self.cookie["alice"]).status_code, 403)
        self.assertFalse(theirs.killed)
        self.assertEqual(self.client.delete(f"/api/jobs/{mine.id}", headers=self.cookie["alice"]).status_code, 200)
        self.assertTrue(mine.killed)
        self.assertEqual(self.client.delete(f"/api/jobs/{theirs.id}", headers=self.cookie["vis"]).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/jobs/{theirs.id}", headers=self.cookie["root"]).status_code, 200)
        self.assertEqual(killed, [999999, 999999])

    def test_kill_finished_job_is_rejected(self):
        self.assertEqual(self.client.delete(f"/api/jobs/{self.job_id('A_CASE')}", headers=self.cookie["alice"]).status_code, 409)

    def test_clear_failed_remains_admin_only(self):
        self.assertEqual(self.client.delete("/api/jobs/failed", headers=self.cookie["alice"]).status_code, 403)


class MoveServerTests(unittest.TestCase):
    SERVERS = [
        {"name": "A", "host": "127.0.0.1", "total_cores": 64, "reserved_cores": 2, "enabled": True,
         "nfs_path": "/home/usera/NFS", "starccm_path": "/home/usera/star/bin/starccm+"},
        {"name": "B", "host": "10.0.0.2", "total_cores": 40, "reserved_cores": 2, "enabled": True,
         "nfs_path": "/home/userb/NFS", "starccm_path": "/home/userb/star/bin/starccm+"},
        {"name": "C", "host": "10.0.0.3", "total_cores": 24, "reserved_cores": 2, "enabled": False,
         "nfs_path": "/x", "starccm_path": "/x/starccm+"},
    ]

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        for target in ("app.jobs.queue_manager.settings.get_servers",):
            p = patch(target, return_value=self.SERVERS); p.start(); self.addCleanup(p.stop)
        p = patch("app.jobs.queue_manager.settings.get_enabled_servers",
                  return_value=[s for s in self.SERVERS if s["enabled"]]); p.start(); self.addCleanup(p.stop)
        self.queue = JobQueueManager(FakeSleepRunner(duration_sec=1), Path(self.dir.name) / "jobs.json", Path(self.dir.name))
        self.scheduled = []
        self.queue._try_schedule = lambda name: self.scheduled.append(name)
        self.job = self.queue.add_job("CASE_M", "A", CoreMode.HALF, "alice",
                                      command_template="/home/usera/star/bin/starccm+ -np {{cores}} -batch run.java CASE_M.sim",
                                      work_dir="/home/usera/NFS/Straight/CASE_M")
        self.job.status = JobStatus.WAITING
        app = FastAPI(); app.include_router(jobs_router.router); app.state.queue_manager = self.queue
        self.client = TestClient(app)
        self.cookie = {n: {"Cookie": "cfd_session=" + sessions.create(n, r)}
                       for n, r in [("alice", "user"), ("root", "admin")]}

    def move(self, who, server):
        return self.client.put(f"/api/jobs/{self.job.id}/server", headers=self.cookie[who], json={"server_name": server})

    def test_admin_moves_and_paths_are_rebuilt(self):
        self.assertEqual(self.move("root", "B").status_code, 200)
        self.assertEqual(self.job.server_name, "B")
        self.assertEqual(self.job.command_template, "/home/userb/star/bin/starccm+ -np {{cores}} -batch run.java CASE_M.sim")
        self.assertEqual(self.job.work_dir, "/home/userb/NFS/Straight/CASE_M")
        self.assertEqual(self.job.status, JobStatus.WAITING)
        self.assertIn("B", self.scheduled)
        saved = json.loads((Path(self.dir.name) / "jobs.json").read_text())
        self.assertEqual(saved[0]["server_name"], "B")

    def test_user_cannot_move_even_own_job(self):
        self.assertEqual(self.move("alice", "B").status_code, 403)
        self.assertEqual(self.job.server_name, "A")

    def test_started_job_cannot_move(self):
        self.job.status = JobStatus.SOLVING
        self.assertEqual(self.move("root", "B").status_code, 409)
        self.assertEqual((self.job.server_name, self.job.work_dir), ("A", "/home/usera/NFS/Straight/CASE_M"))

    def test_disabled_or_unknown_server_rejected(self):
        self.assertEqual(self.move("root", "C").status_code, 409)
        self.assertEqual(self.move("root", "NOPE").status_code, 409)
        self.assertEqual(self.job.server_name, "A")


if __name__ == "__main__":
    unittest.main()
