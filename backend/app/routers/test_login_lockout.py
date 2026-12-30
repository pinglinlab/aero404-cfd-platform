import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routers import auth


def fake_auth(name, password):
    ok = password == "right"
    return SimpleNamespace(ok=ok, name=name, role="user", error="" if ok else "Wrong name or password")


class LoginTests(unittest.TestCase):
    def setUp(self):
        auth._failed.clear()
        self.logged = []
        for p in (patch.object(auth, "authenticate", side_effect=fake_auth),
                  patch.object(auth, "_log", side_effect=lambda n, ip, ok: self.logged.append((n, ip, ok)))):
            p.start(); self.addCleanup(p.stop)
        app = FastAPI(); app.include_router(auth.router)
        self.c = TestClient(app)  # TestClient peer is "testclient", i.e. not a trusted proxy

    def login(self, name, pw, peer=None, real_ip=None):
        headers = {"X-Real-IP": real_ip} if real_ip else {}
        if peer:
            with patch.object(auth, "_PROXIES", {"testclient"}):
                return self.c.post("/api/login", json={"name": name, "password": pw}, headers=headers)
        return self.c.post("/api/login", json={"name": name, "password": pw}, headers=headers)

    def test_lockout_is_per_account(self):
        for _ in range(5):
            self.assertEqual(self.login("alice", "bad").status_code, 401)
        self.assertEqual(self.login("alice", "right").status_code, 429)   # even the right password
        self.assertEqual(self.login("ALICE ", "right").status_code, 429)  # same account, other spelling
        self.assertEqual(self.login("bob", "right").status_code, 200)     # other accounts unaffected

    def test_success_resets_counter(self):
        for _ in range(4):
            self.login("carol", "bad")
        self.assertEqual(self.login("carol", "right").status_code, 200)
        for _ in range(4):
            self.assertEqual(self.login("carol", "bad").status_code, 401)

    def test_lock_expires(self):
        with patch.object(auth.time, "time", return_value=1000.0):
            for _ in range(5):
                self.login("dave", "bad")
            self.assertEqual(self.login("dave", "right").status_code, 429)
        with patch.object(auth.time, "time", return_value=1000.0 + auth._WINDOW + 1):
            self.assertEqual(self.login("dave", "right").status_code, 200)

    def test_real_ip_only_from_local_proxy(self):
        self.login("erin", "right", peer=True, real_ip="203.0.113.7")
        self.assertEqual(self.logged[-1][1], "203.0.113.7")
        self.login("erin", "right", real_ip="203.0.113.7")        # not from nginx: header ignored
        self.assertEqual(self.logged[-1][1], "testclient")
        self.login("erin", "right", peer=True, real_ip="evil, 1.2.3.4")  # malformed header ignored
        self.assertEqual(self.logged[-1][1], "testclient")


if __name__ == "__main__":
    unittest.main()
