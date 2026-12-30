import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.routers import gallery
from app.session import sessions


def png():
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (10, 120, 200)).save(buf, format="PNG")
    return buf.getvalue()


class GalleryPermissionTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        p = patch.object(gallery.settings, "DATA_DIR", Path(self.dir.name))
        p.start(); self.addCleanup(p.stop)
        app = FastAPI(); app.include_router(gallery.router)
        self.c = TestClient(app)
        self.h = {n: {"Cookie": "cfd_session=" + sessions.create(n, r)}
                  for n, r in [("u", "user"), ("a", "admin"), ("v", "visitor")]}

    def upload(self, who):
        return self.c.post("/api/gallery/photos", headers=self.h[who], files={"file": ("x.png", png(), "image/png")})

    def test_user_uploads_and_selects_visitor_cannot(self):
        self.assertEqual(self.upload("v").status_code, 403)
        r = self.upload("u"); self.assertEqual(r.status_code, 201)
        pid = r.json()["photos"][-1]["id"]
        self.assertEqual(self.c.put("/api/gallery/selection", headers=self.h["v"], json={"id": "alpine"}).status_code, 403)
        self.assertEqual(self.c.put("/api/gallery/selection", headers=self.h["u"], json={"id": "alpine"}).json()["selected"], "alpine")
        self.assertEqual(self.c.put("/api/gallery/selection", headers=self.h["u"], json={"id": pid}).json()["selected"], pid)

    def test_only_admin_deletes_and_selection_falls_back(self):
        pid = self.upload("u").json()["photos"][-1]["id"]
        file = Path(self.dir.name) / "wallpapers" / f"{pid}.jpg"
        self.assertTrue(file.exists())
        self.assertEqual(self.c.delete(f"/api/gallery/photos/{pid}", headers=self.h["u"]).status_code, 403)
        self.assertEqual(self.c.delete(f"/api/gallery/photos/{pid}", headers=self.h["v"]).status_code, 403)
        r = self.c.delete(f"/api/gallery/photos/{pid}", headers=self.h["a"])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["selected"], "alpine")
        self.assertNotIn(pid, [p["id"] for p in r.json()["photos"]])
        self.assertFalse(file.exists())
        self.assertEqual(self.c.delete(f"/api/gallery/photos/{pid}", headers=self.h["a"]).status_code, 404)

    def test_builtin_and_bad_ids_cannot_be_deleted(self):
        self.assertEqual(self.c.delete("/api/gallery/photos/alpine", headers=self.h["a"]).status_code, 404)
        self.assertEqual(self.c.delete("/api/gallery/photos/..%2Fusers", headers=self.h["a"]).status_code, 404)


if __name__ == "__main__":
    unittest.main()
