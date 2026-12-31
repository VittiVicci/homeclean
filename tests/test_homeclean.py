"""Isolated unit and API tests for homeclean (runs strictly in temp directories)."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from homeclean.config import get_allowed_roots, load_config
from homeclean.detector import detect_magic_type, find_exact_duplicates
from homeclean.executor import execute_moves, list_history, undo_run
from homeclean.planner import build_profile_audit, build_profile_plan
from homeclean.server import HomecleanServer

PNG_HEADER = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"


class HomecleanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.dl = self.root / "Downloads"
        self.pics = self.root / "Pictures"
        self.data_dir = self.root / "data"
        self.cache_dir = self.root / "cache"

        (self.dl / "_Sorted" / "Images").mkdir(parents=True)
        (self.dl / "_Sorted" / "Documents").mkdir(parents=True)
        (self.dl / "ExistingProject").mkdir(parents=True)
        (self.pics / "Camera Shots").mkdir(parents=True)
        (self.pics / "ToSort").mkdir(parents=True)

        # Loose files in Downloads
        (self.dl / "photo.png").write_bytes(PNG_HEADER)
        (self.dl / "report.pdf").write_bytes(b"%PDF-1.7 sample")
        (self.dl / ".hidden.png").write_bytes(PNG_HEADER)
        # File inside an existing subfolder (MUST NOT BE TOUCHED)
        (self.dl / "ExistingProject" / "nested.png").write_bytes(PNG_HEADER)

        # Loose files in Pictures (including exact duplicate & extensionless PNG)
        (self.pics / "IMG_20240101_120000.jpg").write_bytes(b"\xff\xd8\xff\xe0same-bytes")
        (self.pics / "IMG_20240101_120000(1).jpg").write_bytes(b"\xff\xd8\xff\xe0same-bytes")
        (self.pics / "mystery_logo").write_bytes(PNG_HEADER)
        (self.pics / "random_art.jpg").write_bytes(b"\xff\xd8\xff\xe0unique-art")

        self.cfg_path = self.root / "config.json"
        self.cfg_path.write_text(
            json.dumps({
                "version": 1,
                "settings": {"collision_mode": "rename", "duplicates_folder": "_Duplicates"},
                "profiles": [
                    {
                        "id": "downloads",
                        "name": "Downloads",
                        "path": str(self.dl),
                        "enabled": True,
                        "rules": [
                            {"id": "dl_img", "name": "Images", "destination": "_Sorted/Images", "extensions": [".png", ".jpg"], "enabled": True},
                            {"id": "dl_doc", "name": "Documents", "destination": "_Sorted/Documents", "extensions": [".pdf"], "enabled": True},
                        ],
                    },
                    {
                        "id": "pictures",
                        "name": "Pictures",
                        "path": str(self.pics),
                        "enabled": True,
                        "rules": [
                            {"id": "pic_cam", "name": "Camera", "destination": "Camera Shots", "filename_regex": "^IMG_\\d", "extensions": [".jpg"], "enabled": True},
                            {"id": "pic_stage", "name": "Stage", "destination": "ToSort", "extensions": [".jpg", ".png"], "enabled": True},
                        ],
                    },
                ],
                "visual_sources": [
                    {
                        "id": "pics",
                        "name": "Pictures",
                        "source_path": str(self.pics),
                        "destination_root": str(self.pics),
                        "pinned_folders": ["Camera Shots", "ToSort"],
                    }
                ],
            }),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_planner_ignores_subfolders_and_hidden_files(self) -> None:
        cfg, _ = load_config(self.cfg_path)
        plan = build_profile_plan(cfg["profiles"][0], cfg["settings"])
        names = {m["name"] for m in plan["moves"]}
        self.assertEqual(names, {"photo.png", "report.pdf"})
        self.assertTrue((self.dl / "ExistingProject" / "nested.png").is_file())
        self.assertTrue((self.dl / ".hidden.png").is_file())

    def test_apply_and_undo_roundtrip(self) -> None:
        cfg, _ = load_config(self.cfg_path)
        allowed = get_allowed_roots(cfg)
        plan = build_profile_plan(cfg["profiles"][0], cfg["settings"])

        receipt = execute_moves(
            [{"source": m["source"], "destination": m["destination"]} for m in plan["moves"]],
            label="Test Downloads",
            kind="auto_sort",
            allowed_roots=allowed,
            data_dir=self.data_dir,
        )
        self.assertEqual(receipt["move_count"], 2)
        self.assertTrue((self.dl / "_Sorted" / "Images" / "photo.png").is_file())
        self.assertTrue((self.dl / "_Sorted" / "Documents" / "report.pdf").is_file())
        self.assertFalse((self.dl / "photo.png").exists())

        # Undo restores both files cleanly
        undo_res = undo_run(receipt["run_id"], allowed_roots=allowed, data_dir=self.data_dir)
        self.assertEqual(undo_res["restored"], 2)
        self.assertTrue((self.dl / "photo.png").is_file())
        self.assertTrue((self.dl / "report.pdf").is_file())
        self.assertFalse((self.dl / "_Sorted" / "Images" / "photo.png").exists())

        history = list_history(data_dir=self.data_dir)
        self.assertTrue(history[0]["undone"])

    def test_collision_never_overwrites(self) -> None:
        (self.dl / "_Sorted" / "Images" / "photo.png").write_bytes(b"\x89PNG\r\n\x1a\ndifferent")
        cfg, _ = load_config(self.cfg_path)
        allowed = get_allowed_roots(cfg)
        plan = build_profile_plan(cfg["profiles"][0], cfg["settings"])
        photo_move = [m for m in plan["moves"] if m["name"] == "photo.png"][0]
        self.assertEqual(photo_move["status"], "renamed_collision")
        self.assertEqual(photo_move["dest_name"], "photo (2).png")

        execute_moves(
            [{"source": photo_move["source"], "destination": photo_move["destination"]}],
            label="Collision Test",
            kind="auto_sort",
            allowed_roots=allowed,
            data_dir=self.data_dir,
        )
        # Original file at destination must remain intact
        self.assertEqual((self.dl / "_Sorted" / "Images" / "photo.png").read_bytes(), b"\x89PNG\r\n\x1a\ndifferent")
        self.assertEqual((self.dl / "_Sorted" / "Images" / "photo (2).png").read_bytes(), PNG_HEADER)

    def test_magic_detection_and_duplicates(self) -> None:
        det = detect_magic_type(self.pics / "mystery_logo")
        self.assertEqual(det["suggested_ext"], ".png")

        cfg, _ = load_config(self.cfg_path)
        audit = build_profile_audit(cfg["profiles"][1], cfg["settings"])
        self.assertEqual(len(audit["duplicate_groups"]), 1)
        self.assertEqual(len(audit["oddballs"]), 1)
        self.assertEqual(audit["oddballs"][0]["name"], "mystery_logo")
        self.assertEqual(audit["oddballs"][0]["suggested_ext"], ".png")

    def test_http_server_api_and_path_traversal_blocked(self) -> None:
        server = HomecleanServer(
            ("127.0.0.1", 0),
            config_path=self.cfg_path,
            data_dir=self.data_dir,
            cache_dir=self.cache_dir,
        )
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            # Overview endpoint
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/overview") as resp:
                data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(data["profiles"]), 2)

            # Visual list endpoint
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/visual/list?source_id=pics") as resp:
                vdata = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(vdata["items"]), 4)

            # Path traversal outside allowed roots MUST return 403
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/media?path=/etc/passwd")
            self.assertEqual(ctx.exception.code, 403)
        finally:
            server.shutdown()
            server.server_close()

    def test_folder_browser_pagination_and_flexible_dest_root(self) -> None:
        # Put extra files inside nested folders to test drill-in & pagination
        img_dir = self.dl / "_Sorted" / "Images"
        for i in range(5):
            (img_dir / f"sample_{i}.png").write_bytes(PNG_HEADER + b"x" * (i * 100))

        server = HomecleanServer(
            ("127.0.0.1", 0),
            config_path=self.cfg_path,
            data_dir=self.data_dir,
            cache_dir=self.cache_dir,
        )
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            # Browse Downloads -> verify subfolder counts and breadcrumbs
            q_dl = urllib.parse.urlencode({"path": str(self.dl), "sub_sort": "count"})
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/browse?{q_dl}") as resp:
                bdata = json.loads(resp.read().decode("utf-8"))
                self.assertIsNone(bdata["parent_path"])
                self.assertEqual(len(bdata["breadcrumbs"]), 1)
                self.assertGreaterEqual(len(bdata["subfolders"]), 2)

            # Drill into Downloads/_Sorted/Images with destination root = Pictures and pagination limit=2
            q_vis = urllib.parse.urlencode({
                "path": str(img_dir),
                "dest_root": str(self.pics),
                "sort": "largest",
                "offset": "0",
                "limit": "2",
            })
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/visual/list?{q_vis}") as resp:
                vdata = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(vdata["total_count"], 5)
                self.assertEqual(len(vdata["items"]), 2)
                self.assertTrue(vdata["has_more"])
                self.assertEqual(vdata["items"][0]["name"], "sample_4.png")
                self.assertEqual(vdata["source"]["destination_root"], str(self.pics.resolve()))
                self.assertEqual(len(vdata["source"]["breadcrumbs"]), 3)
                dest_names = {d["name"] for d in vdata["destinations"]}
                self.assertIn("Camera Shots", dest_names)

            # Server-side search across files
            q_search = urllib.parse.urlencode({"path": str(img_dir), "search": "sample_3"})
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/visual/list?{q_search}") as resp:
                sdata = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(sdata["total_count"], 1)
                self.assertEqual(sdata["items"][0]["name"], "sample_3.png")

            # Boundary protection on browse and dest_root
            for bad_url in [
                f"http://127.0.0.1:{port}/api/browse?path=/etc",
                f"http://127.0.0.1:{port}/api/visual/list?path=/etc",
                f"http://127.0.0.1:{port}/api/visual/list?" + urllib.parse.urlencode({"path": str(img_dir), "dest_root": "/etc"}),
            ]:
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(bad_url)
                self.assertEqual(ctx.exception.code, 403)
        finally:
            server.shutdown()
            server.server_close()

    def test_trash_review_and_fast_jpeg_thumbnails(self) -> None:
        from PIL import Image
        from homeclean.detector import get_image_dimensions
        from homeclean.thumbs import get_or_create_thumbnail

        # Create a real 1200x800 JPEG to exercise header-only dimensions + draft-mode thumbnailing
        jpg_path = self.pics / "big_photo.jpg"
        Image.new("RGB", (1200, 800), (40, 120, 200)).save(jpg_path, format="JPEG", quality=85)

        self.assertEqual(get_image_dimensions(jpg_path), (1200, 800))
        thumb_path, mime = get_or_create_thumbnail(jpg_path, size=260, cache_dir=self.cache_dir)
        self.assertEqual(mime, "image/jpeg")
        self.assertIsNotNone(thumb_path)
        assert thumb_path is not None
        with Image.open(thumb_path) as t_img:
            self.assertLessEqual(max(t_img.size), 260)

        # Verify visual list returns trash metadata & moving to _TrashReview works non-destructively
        server = HomecleanServer(
            ("127.0.0.1", 0),
            config_path=self.cfg_path,
            data_dir=self.data_dir,
            cache_dir=self.cache_dir,
        )
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            q = urllib.parse.urlencode({"path": str(self.pics)})
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/visual/list?{q}") as resp:
                vdata = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(vdata["trash"]["name"], "_TrashReview")
                self.assertEqual(vdata["trash"]["count"], 0)
                trash_path = vdata["trash"]["path"]

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/visual/move",
                data=json.dumps({"files": [str(jpg_path)], "destination_dir": trash_path}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req) as resp:
                receipt = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(receipt["move_count"], 1)

            self.assertTrue((Path(trash_path) / "big_photo.jpg").is_file())
            self.assertFalse(jpg_path.exists())

            # Re-fetch visual list -> trash count should now be 1
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/visual/list?{q}") as resp:
                vdata2 = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(vdata2["trash"]["count"], 1)
                self.assertTrue(vdata2["trash"]["exists"])
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
