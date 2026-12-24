"""Gallery validation, cache and project isolation without GitHub or Colab."""
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import gallery


class GalleryTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(gallery, "CACHE", self.root / "cache"))
        self.fetch = self.enterContext(patch.object(gallery, "fetch", side_effect=self.download))
        self.enterContext(patch.dict(gallery.INDEXES))
        self.files = {}
        gallery.catalog.cache_clear()
        self.addCleanup(gallery.catalog.cache_clear)
        self.index("pose", [
            {"id": "A", "体系": "全身单人・标准系", "姿势名称": "站立", "分类": "站姿", "角度": "左侧", "检索": "站立"},
            {"id": "B", "体系": "全身单人・标准系", "姿势名称": "站立", "分类": "站姿", "角度": "正面", "检索": "站立"},
            {"id": "C", "敏感": True},
            {"id": "D", "体系": "其他"},
        ])
        self.index("costume", [
            {"id": "hat", "分类": "帽子", "服装名称": "蓝色帽子", "检索": "蓝色帽子"},
            {"id": "hidden", "分类": "内衣・睡衣"},
        ])
        for name, color in [("img/depth/A.webp", "gray"), ("img/B.png", "red"),
                            ("img/costume/hat.webp", "blue"), ("thumbs/B.jpg", "green")]:
            raw = io.BytesIO()
            Image.new("RGB", (120, 180), color).save(raw, format="JPEG" if name.endswith("jpg")
                                                       else name.split(".")[-1].upper())
            self.files[name] = raw.getvalue()

    def index(self, kind, rows):
        data = json.dumps(rows, ensure_ascii=False).encode()
        gallery.INDEXES[kind] = hashlib.sha256(data).hexdigest()
        self.files[f"data/{kind}-zh.json"] = data

    def download(self, path, limit):
        self.assertIn(path, self.files)
        self.assertLess(len(self.files[path]), limit)
        return self.files[path]

    def test_filter_and_cached_index(self):
        self.assertEqual(list(gallery.catalog("pose")), ["B", "A"])
        self.assertEqual(list(gallery.catalog("costume")), ["hat"])
        gallery.catalog.cache_clear()
        self.assertEqual(gallery.catalog("pose")["B"]["angle"], "正面")
        self.assertEqual(self.fetch.call_count, 2)

    def test_bad_index_never_cached(self):
        self.files["data/pose-zh.json"] = b"[]"
        with self.assertRaisesRegex(ValueError, "校验失败"):
            gallery.catalog("pose")
        self.assertFalse((gallery.CACHE / "pose.json").exists())

    def test_reject_invalid_references(self):
        for kind, key, view in [("pose", "../B", "normal"), ("costume", "hat", "depth"),
                                ("pose", "C", "normal"), ("pose", "D", "normal"),
                                ("pose", "B", "other"), ("invalid", "B", "normal")]:
            with self.subTest(key=key, view=view), self.assertRaises(ValueError):
                gallery.asset(kind, key, view, thumb=False)
        self.assertTrue(all(call.args[0].startswith("data/") for call in self.fetch.call_args_list))

    def test_reject_invalid_payload(self):
        ref = dict(kind="pose", id="B", view="normal")
        for items in [[], [ref] * 4, [ref, ref], [dict(ref, url="https://example.org/")],
                      [{"kind": "pose"}], [None], [dict(ref, id=[])]]:
            with self.subTest(items=items), self.assertRaises(ValueError):
                gallery.import_images({"items": items}, self.root)
        self.fetch.assert_not_called()

    def test_bad_picture_can_be_retried(self):
        good = self.files["thumbs/B.jpg"]
        self.files["thumbs/B.jpg"] = b"not an image"
        with self.assertRaisesRegex(ValueError, "无法读取"):
            gallery.asset("pose", "B", "normal", thumb=True)
        self.files["thumbs/B.jpg"] = good
        self.assertEqual(gallery.asset("pose", "B", "normal", thumb=True).read_bytes(), good)

    def test_import_preserves_order_aspect_and_project_boundaries(self):
        payload = {"items": [dict(kind="pose", id="A", view="depth"),
                             dict(kind="costume", id="hat", view="normal"),
                             dict(kind="pose", id="B", view="normal")]}
        first, second = self.root / "one", self.root / "two"
        first.mkdir()
        second.mkdir()
        refs = gallery.import_images(payload, first)["refs"]
        self.assertEqual(len(set(refs)), 3)
        self.assertFalse(list(second.iterdir()))
        for key, color in zip(refs, [(128, 128, 128), (0, 0, 255), (255, 0, 0)]):
            path = first / (key + ".png")
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), key)
            with Image.open(path) as image:
                self.assertEqual(image.size, (120, 180))
                self.assertLess(max(abs(a-b) for a, b in zip(image.getpixel((50, 50)), color)), 5)
        self.fetch.reset_mock()
        self.assertEqual(gallery.import_images(payload, second)["refs"], refs)
        self.fetch.assert_not_called()
