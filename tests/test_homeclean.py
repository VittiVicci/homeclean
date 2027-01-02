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

    def test_quick_slice_presets_and_api(self) -> None:
        from PIL import Image
        from homeclean.planner import build_quick_slice_plan

        slice_dir = self.pics / "MixedDump"
        slice_dir.mkdir()
        Image.new("RGB", (1920, 1080), (10, 20, 30)).save(slice_dir / "hero_bg.jpg", format="JPEG")
        Image.new("RGB", (128, 128), (10, 20, 30)).save(slice_dir / "tiny_icon.png", format="PNG")
        Image.new("RGB", (800, 1200), (10, 20, 30)).save(slice_dir / "vertical.jpg", format="JPEG")
        Image.new("RGB", (600, 600), (10, 20, 30)).save(slice_dir / "avatar.png", format="PNG")
        Image.new("RGB", (1280, 720), (10, 20, 30)).save(slice_dir / "Screenshot_2026.png", format="PNG")
        Image.new("RGB", (1280, 720), (10, 20, 30)).save(slice_dir / "PXL_20260101_120000.jpg", format="JPEG")
        (slice_dir / "vector.svg").write_text("<svg></svg>", encoding="utf-8")
        (slice_dir / "notes.pdf").write_bytes(b"%PDF-1.4")

        cfg, _ = load_config(self.cfg_path)
        smart = build_quick_slice_plan(slice_dir, "by_image_smart", cfg["settings"])
        by_name = {m["name"]: m["dest_folder"] for m in smart["moves"]}
        self.assertEqual(by_name["hero_bg.jpg"], "Wallpapers")
        self.assertEqual(by_name["tiny_icon.png"], "Tiny & Icons")
        self.assertEqual(by_name["vertical.jpg"], "Portrait")
        self.assertEqual(by_name["avatar.png"], "Square")
        self.assertEqual(by_name["Screenshot_2026.png"], "Screenshots")
        self.assertEqual(by_name["PXL_20260101_120000.jpg"], "Camera Shots")
        self.assertEqual(by_name["vector.svg"], "Design & Vector")
        self.assertEqual(smart["unmatched_count"], 1)  # notes.pdf

        by_type = build_quick_slice_plan(slice_dir, "by_type", cfg["settings"])
        self.assertEqual(by_type["by_destination"].get("Documents"), 1)
        self.assertEqual(by_type["by_destination"].get("Images"), 7)

        by_ym = build_quick_slice_plan(slice_dir, "by_year_month", cfg["settings"])
        self.assertEqual(by_ym["move_count"], 8)

        # Verify HTTP endpoint + path boundary check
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
            q = urllib.parse.urlencode({"path": str(slice_dir), "preset": "by_image_smart"})
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/quick-slice/plan?{q}") as resp:
                pdata = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(pdata["move_count"], 7)

            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/quick-slice/plan?path=/etc&preset=by_type")
            self.assertEqual(ctx.exception.code, 403)
        finally:
            server.shutdown()
            server.server_close()

    def test_deeper_duplicates_visual_recursive_and_cross_folder(self) -> None:
        from PIL import Image, ImageDraw
        from homeclean.planner import build_folder_audit

        # Build a distinctive image (gradient + shapes) so dHash has strong structure
        img_a = Image.new("RGB", (800, 600), (20, 40, 80))
        draw_a = ImageDraw.Draw(img_a)
        draw_a.rectangle([50, 50, 380, 520], fill=(230, 180, 40))
        draw_a.ellipse([420, 120, 740, 480], fill=(40, 210, 140))

        # Distinct unrelated image (opposite light/dark pattern)
        img_b = Image.new("RGB", (800, 600), (240, 240, 240))
        draw_b = ImageDraw.Draw(img_b)
        draw_b.rectangle([420, 40, 760, 560], fill=(15, 15, 25))
        draw_b.polygon([(40, 550), (350, 50), (380, 550)], fill=(190, 30, 60))

        sub_dir = self.pics / "Camera Shots"
        hi_res = sub_dir / "scene_hires.png"
        lo_res = self.pics / "ToSort" / "scene_compressed.jpg"
        unrelated = self.pics / "ToSort" / "other_scene.png"
        dl_copy = self.dl / "_Sorted" / "Images" / "scene_download.jpg"
        quarantined = self.pics / "_Duplicates" / "ignored_copy.png"
        quarantined.parent.mkdir(exist_ok=True)

        img_a.save(hi_res, format="PNG")
        img_a.resize((400, 300)).save(lo_res, format="JPEG", quality=75)
        img_a.resize((400, 300)).save(dl_copy, format="JPEG", quality=80)
        img_a.save(quarantined, format="PNG")
        img_b.save(unrelated, format="PNG")

        cfg, _ = load_config(self.cfg_path)

        # 1. Recursive scan inside Pictures finds visual near-duplicate across subfolders,
        # skips _Duplicates, and suggests keeping the high-res PNG
        audit = build_folder_audit(
            self.pics,
            cfg["settings"],
            recursive=True,
            near_duplicates=True,
            max_distance=6,
            cache_dir=self.cache_dir,
        )
        near_groups = audit["near_duplicate_groups"]
        self.assertEqual(len(near_groups), 1)
        names_in_group = [f["name"] for f in near_groups[0]["files"]]
        self.assertEqual(names_in_group, ["scene_hires.png", "scene_compressed.jpg"])
        self.assertTrue(near_groups[0]["files"][0]["keep_suggested"])
        self.assertFalse(near_groups[0]["files"][1]["keep_suggested"])
        self.assertNotIn("ignored_copy.png", names_in_group)
        self.assertNotIn("other_scene.png", names_in_group)

        # 2. Cross-folder compare: Downloads/_Sorted/Images vs Pictures (recursive)
        cross = build_folder_audit(
            self.dl / "_Sorted" / "Images",
            cfg["settings"],
            recursive=False,
            near_duplicates=True,
            max_distance=6,
            compare_folder=self.pics,
            compare_recursive=True,
            cache_dir=self.cache_dir,
        )
        self.assertEqual(len(cross["near_duplicate_groups"]), 1)
        cross_files = cross["near_duplicate_groups"][0]["files"]
        dl_entry = [f for f in cross_files if f["name"] == "scene_download.jpg"][0]
        self.assertEqual(dl_entry["side"], "source")
        self.assertFalse(dl_entry["keep_suggested"])

        # 3. Verify HTTP /api/audit with path + compare_path + boundary check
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
            q = urllib.parse.urlencode({
                "path": str(self.dl / "_Sorted" / "Images"),
                "compare_path": str(self.pics),
                "near": "1",
                "threshold": "6",
            })
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/audit?{q}") as resp:
                adata = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(adata["audits"][0]["near_duplicate_groups"]), 1)

            # Scanning a nested subfolder should route _Duplicates to the owning top-level root
            q_nested = urllib.parse.urlencode({"path": str(self.pics / "ToSort"), "near": "0"})
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/audit?{q_nested}") as resp:
                ndata = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(ndata["audits"][0]["duplicates_root"], str(self.pics.resolve()))
                self.assertEqual(ndata["audits"][0]["duplicates_label"], "Pictures/_Duplicates")

            # Quarantining from a subfolder root still places files in top-level Pictures/_Duplicates
            q_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/audit/quarantine-duplicates",
                data=json.dumps({"root": str(self.pics / "ToSort"), "files": [str(lo_res)]}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(q_req) as resp:
                q_receipt = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(q_receipt["move_count"], 1)
            self.assertTrue((self.pics / "_Duplicates" / "scene_compressed.jpg").is_file())
            self.assertFalse((self.pics / "ToSort" / "_Duplicates").exists())

            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/audit?path=/etc")
            self.assertEqual(ctx.exception.code, 403)
        finally:
            server.shutdown()
            server.server_close()

    def test_visual_matcher_separates_mockups_and_transparent_icons(self) -> None:
        from PIL import Image, ImageDraw
        from homeclean.detector import find_visual_near_duplicates

        mock_dir = self.pics / "MockupTest"
        mock_dir.mkdir()

        def make_sweater(center_color: tuple[int, int, int], shape: str) -> Image.Image:
            im = Image.new("RGB", (600, 600), (245, 245, 245))
            d = ImageDraw.Draw(im)
            # Same dark gray sweater silhouette on every mockup
            d.rectangle([120, 100, 480, 540], fill=(45, 48, 55))
            d.rectangle([40, 120, 120, 420], fill=(45, 48, 55))
            d.rectangle([480, 120, 560, 420], fill=(45, 48, 55))
            # Different front graphic in the center
            if shape == "box":
                d.rectangle([210, 210, 390, 390], fill=center_color)
            elif shape == "circle":
                d.ellipse([200, 200, 400, 400], fill=center_color)
            else:
                d.polygon([(300, 190), (410, 400), (190, 400)], fill=center_color)
            return im

        s1 = mock_dir / "sweater_a.png"
        s1_dup = mock_dir / "sweater_a_small.jpg"
        s2 = mock_dir / "sweater_b.png"
        s3 = mock_dir / "sweater_c.png"

        im1 = make_sweater((230, 50, 50), "box")
        im1.save(s1, format="PNG")
        im1.resize((300, 300)).save(s1_dup, format="JPEG", quality=80)
        make_sweater((40, 170, 240), "circle").save(s2, format="PNG")
        make_sweater((240, 210, 40), "tri").save(s3, format="PNG")

        # Distinct transparent RGBA PNG icons (should NOT collapse to matching black hashes)
        ic1 = mock_dir / "icon_red.png"
        ic2 = mock_dir / "icon_blue.png"
        t1 = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        ImageDraw.Draw(t1).rectangle([20, 20, 108, 108], fill=(220, 40, 40, 255))
        t1.save(ic1, format="PNG")

        t2 = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        ImageDraw.Draw(t2).ellipse([20, 20, 108, 108], fill=(30, 140, 240, 255))
        t2.save(ic2, format="PNG")

        groups = find_visual_near_duplicates(
            [s1, s1_dup, s2, s3, ic1, ic2],
            max_distance=6,
            cache_dir=self.cache_dir,
        )
        # Only sweater_a.png and sweater_a_small.jpg should match; sweaters B/C and both icons stay separate
        self.assertEqual(len(groups), 1)
        matched_names = [f["name"] for f in groups[0]["files"]]
        self.assertEqual(matched_names, ["sweater_a.png", "sweater_a_small.jpg"])

    def test_ignore_not_duplicates_persists_and_restores(self) -> None:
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
            q = urllib.parse.urlencode({"path": str(self.pics), "near": "0"})
            # Initially 1 exact duplicate group (IMG_20240101_120000.jpg + (1).jpg)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/audit?{q}") as resp:
                a1 = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(a1["audits"][0]["duplicate_groups"]), 1)
                pair_paths = [f["path"] for f in a1["audits"][0]["duplicate_groups"][0]["files"]]

            # Dismiss as Not Duplicates
            req_ign = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/audit/ignore",
                data=json.dumps({"files": pair_paths}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_ign) as resp:
                ign_res = json.loads(resp.read().decode("utf-8"))
                ign_id = ign_res["ignore"]["id"]

            # Re-scan: group is hidden and ignored_hidden == 1
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/audit?{q}") as resp:
                a2 = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(a2["audits"][0]["duplicate_groups"]), 0)
                self.assertEqual(a2["audits"][0]["ignored_hidden"], 1)

            # Adding a new 3rd identical file MUST still trigger a duplicate group
            third = self.pics / "IMG_20240101_120000(2).jpg"
            third.write_bytes(b"\xff\xd8\xff\xe0same-bytes")
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/audit?{q}") as resp:
                a3 = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(a3["audits"][0]["duplicate_groups"]), 1)
            third.unlink()

            # Un-ignore restores original pair
            req_un = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/audit/unignore",
                data=json.dumps({"id": ign_id}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_un) as resp:
                un_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(un_res["removed"])

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/audit?{q}") as resp:
                a4 = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(a4["audits"][0]["duplicate_groups"]), 1)
        finally:
            server.shutdown()
            server.server_close()

    def test_inline_rename_preserves_extension_and_undo(self) -> None:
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
            src = self.pics / "random_art.jpg"
            # Rename with stem only -> auto-preserves .jpg
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/rename",
                data=json.dumps({"path": str(src), "new_name": "clean_artwork"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req) as resp:
                res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(res["ok"])
                self.assertEqual(res["name"], "clean_artwork.jpg")
                run_id = res["run_id"]

            renamed = self.pics / "clean_artwork.jpg"
            self.assertTrue(renamed.is_file())
            self.assertFalse(src.exists())

            # Collision with an existing file returns 409 (never overwrites)
            req_col = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/rename",
                data=json.dumps({"path": str(renamed), "new_name": "IMG_20240101_120000.jpg"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req_col)
            self.assertEqual(ctx.exception.code, 409)

            # Undo restores original filename cleanly
            req_undo = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/undo",
                data=json.dumps({"run_id": run_id}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_undo) as resp:
                ures = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(ures["restored"], 1)

            self.assertTrue(src.is_file())
            self.assertFalse(renamed.exists())
        finally:
            server.shutdown()
            server.server_close()

    def test_freedesktop_cache_thumbnail_detection_and_safe_trash(self) -> None:
        from PIL import Image, PngImagePlugin
        from homeclean.detector import detect_cache_thumbnail
        from homeclean.planner import build_quick_slice_plan

        t_dir = self.pics / "ThumbTest"
        t_dir.mkdir()

        # Genuine FreeDesktop cache thumbnail: 32-char hex name + <=512px + Thumb::URI tag
        cache_png = t_dir / "a1b2c3d4e5f60718293a4b5c6d7e8f90.png"
        meta = PngImagePlugin.PngInfo()
        meta.add_text("Thumb::URI", "file:///example/original.svg")
        meta.add_text("Software", "GNOME::ThumbnailFactory")
        Image.new("RGB", (256, 200), (50, 90, 140)).save(cache_png, format="PNG", pnginfo=meta)

        # Lookalike 32-char hex PNG WITHOUT Thumb::URI -> MUST NOT be flagged
        real_hex_png = t_dir / "0987654321fedcba0987654321fedcba.png"
        Image.new("RGB", (256, 200), (50, 90, 140)).save(real_hex_png, format="PNG")

        # Normal PNG -> MUST NOT be flagged
        normal_png = t_dir / "my_artwork.png"
        Image.new("RGB", (256, 200), (50, 90, 140)).save(normal_png, format="PNG")

        self.assertIsNotNone(detect_cache_thumbnail(cache_png))
        self.assertIsNone(detect_cache_thumbnail(real_hex_png))
        self.assertIsNone(detect_cache_thumbnail(normal_png))

        # Quick-Slice routes only the verified cache thumbnail to System Cache Thumbnails
        cfg, _ = load_config(self.cfg_path)
        qplan = build_quick_slice_plan(t_dir, "by_image_smart", cfg["settings"])
        by_name = {m["name"]: m["dest_folder"] for m in qplan["moves"]}
        self.assertEqual(by_name[cache_png.name], "System Cache Thumbnails")
        self.assertNotEqual(by_name[real_hex_png.name], "System Cache Thumbnails")

        # HTTP endpoint only moves verified cache thumbnails (ignores non-cache files even if passed)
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
            q = urllib.parse.urlencode({"path": str(t_dir), "near": "1"})
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/audit?{q}") as resp:
                adata = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(adata["audits"][0]["cache_thumbnails"]), 1)
                self.assertEqual(adata["audits"][0]["cache_thumbnails"][0]["name"], cache_png.name)

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/audit/trash-cache-thumbs",
                data=json.dumps({"root": str(t_dir), "files": [str(cache_png), str(real_hex_png), str(normal_png)]}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req) as resp:
                receipt = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(receipt["move_count"], 1)

            self.assertTrue((self.pics / "_TrashReview" / cache_png.name).is_file())
            self.assertTrue(real_hex_png.is_file())
            self.assertTrue(normal_png.is_file())
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
