import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.jobs.models import JobStatus
from app.jobs.queue_manager import JobQueueManager
from app.jobs.runner import FakeSleepRunner
from app.routers import jobs as jobs_router
from app.session import sessions


class AeromapTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(); self.addCleanup(self.dir.cleanup)
        self.nfs = Path(self.dir.name) / "nfs"; (self.nfs / "Aeromap").mkdir(parents=True)
        for p in (patch.object(jobs_router.settings, "DATA_DIR", Path(self.dir.name)),
                  patch.object(jobs_router.settings, "get_host_nfs_root", return_value=str(self.nfs))):
            p.start(); self.addCleanup(p.stop)
        self.queue = JobQueueManager(FakeSleepRunner(duration_sec=1), Path(self.dir.name) / "jobs.json", Path(self.dir.name))
        self.queue._try_schedule = lambda name: None
        self.calls, self.fail_on = [], None
        test = self

        class Stub:
            def prepare_case(stub, case, sim, server, tmp, upload, params, force_overwrite=False, case_folder_name=None):
                test.calls.append((case, sim, case_folder_name, force_overwrite, dict(params)))
                if case == test.fail_on:
                    return SimpleNamespace(ok=False, error="disk full", command_template="", case_folder="")
                (test.nfs / case_folder_name / case).mkdir(exist_ok=True)
                return SimpleNamespace(ok=True, error="", command_template="star -np {{cores}} x.sim",
                                       case_folder=f"/remote/{case_folder_name}/{case}")
            def validate_uploaded_filename(stub, name): return True
        p = patch.object(jobs_router, "workflow", Stub()); p.start(); self.addCleanup(p.stop)
        app = FastAPI(); app.include_router(jobs_router.router); app.state.queue_manager = self.queue
        self.c = TestClient(app)
        self.h = {n: {"Cookie": "cfd_session=" + sessions.create(n, r)} for n, r in [("u", "user"), ("w", "user"), ("v", "visitor")]}

    def post(self, pts, sim, who="u", force=False, path="/api/jobs/aeromap"):
        return self.c.post(path, headers=self.h[who], data={
            "prefix": "CASE_700", "simulation_type": sim, "server_name": "ServerA", "mode": "half",
            "base_parameters": json.dumps({"corner_radius": "10", "steering_angle": "0", "stopping_iteration": "3000"}),
            "points": json.dumps(pts), "force": "true" if force else "false"})

    P0 = {"pitch": 0, "roll": 0, "yaw": 0, "rh_mm": 35, "v": 17}

    def test_family_names_units_and_folder(self):
        pts = [{"pitch": 1.5, "roll": 1, "yaw": 5, "rh_mm": 40, "v": 12.5}, {"pitch": -2, "roll": 0, "yaw": 0, "rh_mm": 37.333, "v": 17}]
        r = self.post(pts, 3); self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([x["case_name"] for x in r.json()["created"]],
                         ["CASE_700c_pitch1.5_roll1_yaw5_RH40_v12.5", "CASE_700c_pitch-2_roll0_yaw0_RH37.33_v17"])
        params = self.calls[1][4]
        self.assertEqual((params["ride_height"], params["pitch_angle"], params["simulation_type"]), ("0.03733", "-2", "3"))
        self.assertEqual({j.folder for j in self.queue.list_jobs()}, {"Aeromap"})
        r = self.post([self.P0], 1); self.assertEqual(r.json()["created"][0]["case_name"], "CASE_700s_pitch0_roll0_yaw0_RH35_v17")

    def test_straight_then_yaw_skips_overlap_and_cornering_does_not_overlap(self):
        self.assertEqual(len(self.post([self.P0], 1).json()["created"]), 1)                 # straight pitch map
        yaw = [self.P0, {**self.P0, "yaw": 2}]
        prev = self.post(yaw, 2, path="/api/jobs/aeromap/preview").json()["plan"]
        self.assertEqual([r["action"] for r in prev], ["skip", "create"])
        r = self.post(yaw, 2).json()
        self.assertEqual([x["case_name"] for x in r["created"]], ["CASE_700s_pitch0_roll0_yaw2_RH35_v17"])
        self.assertEqual(r["skipped"][0]["case_name"], "CASE_700s_pitch0_roll0_yaw0_RH35_v17")
        corner = self.post(yaw, 3).json()                                                 # cornering: separate family
        self.assertEqual(len(corner["created"]), 2)

    def test_overwrite_any_owner_but_never_running(self):
        self.post([self.P0, {**self.P0, "rh_mm": 40}], 1, who="u")
        jobs = {j.case_name: j for j in self.queue.list_jobs()}
        jobs["CASE_700s_pitch0_roll0_yaw0_RH35_v17"].status = JobStatus.DONE      # finished, owned by u
        r = self.post([self.P0, {**self.P0, "rh_mm": 40}], 1, who="w", force=True).json()   # other user, overwrite
        self.assertEqual([(x["case_name"], x["action"]) for x in r["created"]], [("CASE_700s_pitch0_roll0_yaw0_RH35_v17", "overwrite")])
        self.assertEqual(r["skipped"][0]["reason"], "Already queued or running")   # RH40 still WAITING
        self.assertTrue(self.calls[-1][3])

    def test_failure_creates_nothing_and_rolls_back(self):
        self.fail_on = "CASE_700s_pitch0_roll0_yaw0_RH40_v17"
        r = self.post([self.P0, {**self.P0, "rh_mm": 40}], 1)
        self.assertEqual(r.status_code, 422)
        self.assertEqual(self.queue.list_jobs(), [])
        self.assertFalse((self.nfs / "Aeromap" / "CASE_700s_pitch0_roll0_yaw0_RH35_v17").exists())

    def test_type_rule_and_permissions(self):
        self.assertEqual(self.post([self.P0], 3).status_code, 422)
        self.assertEqual(self.post([{**self.P0, "yaw": 2}], 1).status_code, 422)
        self.assertEqual(self.post([self.P0], 1, who="v").status_code, 403)
        self.assertEqual(self.post([], 1).status_code, 422)


if __name__ == "__main__":
    unittest.main()
