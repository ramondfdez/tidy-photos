import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from photo_sorter import SortError, analyze, sort_files


def create(path: Path, content: bytes, date: datetime | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    if date:
        os.utime(path, (date.timestamp(), date.timestamp()))


class SortTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.source = base / "source"
        self.destination = base / "destination"
        create(self.source / "DCIM" / "IMG_20240315_101500.jpg", b"photo")
        create(self.source / "WhatsApp" / "IMG_20240315_101500.jpg", b"photo")
        create(self.source / "VID_20231201_090000.mp4", b"video")
        create(self.source / "receipt.pdf", b"pdf", datetime(2022, 5, 1, 12))
        create(self.source / "WhatsApp Stickers" / "STK-20240102-WA0001.webp", b"sticker")
        create(self.source / "Chats" / "STK-20240102-WA0002.webp", b"sticker2")

    def tearDown(self):
        self.tmp.cleanup()

    def test_splits_by_type_and_date_without_touching_originals(self):
        result = sort_files(self.source, self.destination, mode="type_date", grouping="monthly")

        self.assertTrue((self.destination / "Photos/2024/2024-03/IMG_20240315_101500.jpg").is_file())
        self.assertTrue((self.destination / "Videos/2023/2023-12/VID_20231201_090000.mp4").is_file())
        self.assertTrue((self.destination / "Others/2022/2022-05/receipt.pdf").is_file())
        self.assertTrue((self.destination / "Stickers/2024/2024-01/STK-20240102-WA0001.webp").is_file())
        self.assertTrue((self.destination / "Stickers/2024/2024-01/STK-20240102-WA0002.webp").is_file())
        self.assertEqual(len(list((self.destination / "_REVIEW/Duplicates").iterdir())), 1)
        self.assertEqual(result["by_type"], {"photo": 1, "video": 1, "sticker": 2, "other": 1})
        self.assertEqual(len([p for p in self.source.rglob("*") if p.is_file()]), 6)

    def test_daily_grouping_and_skipping_duplicates(self):
        result = sort_files(self.source, self.destination, grouping="daily", duplicates="skip")

        self.assertTrue((self.destination / "2024/2024-03/2024-03-15/IMG_20240315_101500.jpg").is_file())
        self.assertFalse((self.destination / "_REVIEW").exists())
        self.assertEqual(result["duplicates_skipped"], 1)

    def test_rejects_destination_inside_source(self):
        with self.assertRaises(SortError) as raised:
            sort_files(self.source, self.source / "sorted")
        self.assertEqual(raised.exception.code, "dest_inside_source")

    def test_analyze_counts_by_type_and_month(self):
        summary = analyze(self.source)

        self.assertEqual(summary["by_type"], {"photo": 2, "video": 1, "sticker": 2, "other": 1})
        self.assertEqual(summary["months"]["photo"], {"2024-03": 2})
        self.assertEqual(summary["undated"], 1)


if __name__ == "__main__":
    unittest.main()
