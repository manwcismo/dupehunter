import io
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dupehunter.cli import main, parse_size
from dupehunter.core import choose_keeper, find_duplicates, move_to_trash


class DupeHunterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "scan"
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, data: bytes, mtime=None):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        if mtime is not None:
            os.utime(p, (mtime, mtime))
        return p

    def run_cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main([str(a) for a in args])
        return code, buf.getvalue()

    def run_cli_both(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    # 1. duplicate group detection (recursive)
    def test_finds_duplicate_group_recursively(self):
        a = self.write("a.txt", b"hello world" * 100)
        b = self.write("sub/b.txt", b"hello world" * 100)
        self.write("unique.txt", b"different!")
        groups = find_duplicates([self.root])
        self.assertEqual(len(groups), 1)
        self.assertEqual({str(f.path) for f in groups[0].files}, {str(a), str(b)})
        self.assertEqual(groups[0].reclaimable, groups[0].size)

    # 2. same size, different content -> NOT duplicates
    def test_same_size_different_content_not_duplicate(self):
        self.write("a.bin", b"A" * 1000)
        self.write("b.bin", b"B" * 1000)
        self.assertEqual(find_duplicates([self.root]), [])

    # 3. same head/tail, different middle -> sample hash collides, full hash separates
    def test_same_head_tail_different_middle(self):
        head = b"H" * (64 * 1024)
        tail = b"T" * (64 * 1024)
        self.write("a.bin", head + b"1" * 5000 + tail)
        self.write("b.bin", head + b"2" * 5000 + tail)
        self.assertEqual(find_duplicates([self.root]), [])

    # 4. empty files are duplicates of each other
    def test_empty_files_are_duplicates(self):
        self.write("e1", b"")
        self.write("sub/e2", b"")
        groups = find_duplicates([self.root])
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].size, 0)
        self.assertEqual(groups[0].reclaimable, 0)

    # 5. keep policies
    def test_keep_policies(self):
        now = time.time()
        old = self.write("a/old.txt", b"data" * 50, mtime=now - 1000)
        new = self.write("very/long/path/new.txt", b"data" * 50, mtime=now)
        (group,) = find_duplicates([self.root])
        self.assertEqual(choose_keeper(group.files, "oldest").path, old)
        self.assertEqual(choose_keeper(group.files, "newest").path, new)
        self.assertEqual(choose_keeper(group.files, "shortest-path").path, old)

    # 6. trash moves extras, preserves relative path, never overwrites
    def test_trash_moves_and_never_overwrites(self):
        now = time.time()
        keep = self.write("keep.txt", b"X" * 500, mtime=now - 1000)
        extra = self.write("sub/extra.txt", b"X" * 500, mtime=now)
        trash = Path(self.tmp.name) / "trash"
        # pre-existing file at the would-be destination must not be overwritten
        clash = trash / "sub" / "extra.txt"
        clash.parent.mkdir(parents=True)
        clash.write_bytes(b"pre-existing")
        code, out = self.run_cli(self.root, "--trash", trash)
        self.assertEqual(code, 0)
        self.assertTrue(keep.exists())
        self.assertFalse(extra.exists())
        self.assertEqual(clash.read_bytes(), b"pre-existing")  # untouched
        moved = trash / "sub" / "extra (1).txt"
        self.assertTrue(moved.exists())
        self.assertEqual(moved.read_bytes(), b"X" * 500)

    # 7. JSON output is machine-readable with correct totals
    def test_json_output(self):
        self.write("a.txt", b"J" * 300)
        self.write("b.txt", b"J" * 300)
        self.write("c.txt", b"J" * 300)
        code, out = self.run_cli(self.root, "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["total_groups"], 1)
        self.assertEqual(data["total_duplicate_files"], 3)
        self.assertEqual(data["total_reclaimable"], 600)
        self.assertEqual(len(data["groups"][0]["files"]), 3)
        self.assertEqual(len(data["groups"][0]["sha256"]), 64)

    # 8. --min-size filters small files
    def test_min_size_filter(self):
        self.write("small1.txt", b"s" * 10)
        self.write("small2.txt", b"s" * 10)
        self.write("big1.bin", b"B" * 5000)
        self.write("big2.bin", b"B" * 5000)
        groups = find_duplicates([self.root], min_size=1024)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].size, 5000)
        self.assertEqual(parse_size("10K"), 10 * 1024)
        self.assertEqual(parse_size("5M"), 5 * 1024 * 1024)

    # 9. --exclude by directory name and glob
    def test_exclude_dir_and_glob(self):
        self.write("keep/a.txt", b"E" * 400)
        self.write("node_modules/b.txt", b"E" * 400)
        self.write("c.tmp", b"E" * 400)
        groups = find_duplicates([self.root], exclude=["node_modules", "*.tmp"])
        self.assertEqual(groups, [])  # only one copy remains visible
        groups_all = find_duplicates([self.root])
        self.assertEqual(len(groups_all), 1)
        self.assertEqual(len(groups_all[0].files), 3)

    # 10. default is report-only; --dry-run changes nothing; --delete really deletes extras
    def test_report_only_dry_run_and_delete(self):
        now = time.time()
        keep = self.write("keep.txt", b"D" * 200, mtime=now - 1000)
        extra = self.write("extra.txt", b"D" * 200, mtime=now)
        code, _ = self.run_cli(self.root)
        self.assertEqual(code, 0)
        self.assertTrue(extra.exists())  # report only
        code, out = self.run_cli(self.root, "--delete", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("dry-run", out)
        self.assertTrue(extra.exists())  # dry-run changed nothing
        code, _ = self.run_cli(self.root, "--delete")
        self.assertEqual(code, 0)
        self.assertTrue(keep.exists())
        self.assertFalse(extra.exists())

    # 11. symlinks skipped by default
    def test_symlinks_skipped_by_default(self):
        real = self.write("real.txt", b"S" * 300)
        link = self.root / "link.txt"
        try:
            link.symlink_to(real)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not supported here")
        self.assertEqual(find_duplicates([self.root]), [])

    # 12. multiple roots scanned together
    def test_multiple_roots(self):
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        self.write("a.txt", b"M" * 123)
        (other / "b.txt").write_bytes(b"M" * 123)
        groups = find_duplicates([self.root, other])
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0].files), 2)


    # 13. explicit file roots: trash destination is inside the trash dir
    def test_trash_explicit_file_roots(self):
        now = time.time()
        keep = self.write("a.txt", b"F" * 100, mtime=now - 1000)
        extra1 = self.write("b.txt", b"F" * 100, mtime=now)
        extra2 = self.write("c.txt", b"F" * 100, mtime=now)
        trash = Path(self.tmp.name) / "trash"
        trash.mkdir()
        code, _ = self.run_cli(keep, extra1, extra2, "--trash", trash)
        self.assertEqual(code, 0)
        self.assertTrue(keep.exists())
        self.assertFalse(extra1.exists())
        self.assertFalse(extra2.exists())
        # Moved INTO the trash dir, not to siblings like "trash (1)".
        self.assertTrue((trash / "b.txt").exists())
        self.assertTrue((trash / "c.txt").exists())
        self.assertFalse((Path(self.tmp.name) / "trash (1)").exists())

    # 14. --follow-symlinks terminates on symlink cycles
    def test_follow_symlinks_cycle_terminates(self):
        self.write("a.txt", b"C" * 100)
        self.write("b.txt", b"C" * 100)
        try:
            (self.root / "loop1").symlink_to(self.root)
            (self.root / "loop2").symlink_to(self.root)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not supported here")
        groups = find_duplicates([self.root], follow_symlinks=True)
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0].files), 2)

    # 15. parse_size units and rejection
    def test_parse_size_units(self):
        self.assertEqual(parse_size("10KB"), 10 * 1024)
        self.assertEqual(parse_size("10MB"), 10 * 1024**2)
        self.assertEqual(parse_size("1T"), 1024**4)
        self.assertEqual(parse_size("2TB"), 2 * 1024**4)
        for bad in ("-5K", "inf", "nan", "", "abc", "10XB"):
            with self.assertRaises(ValueError, msg=bad):
                parse_size(bad)

    # 16. --trash pointing at a file is a clean error, nothing moved
    def test_trash_path_is_file_rejected(self):
        keep = self.write("a.txt", b"T" * 100)
        extra = self.write("b.txt", b"T" * 100)
        not_a_dir = self.write("trashfile", b"x")
        code, _out, err = self.run_cli_both(
            self.root, "--trash", not_a_dir)
        self.assertEqual(code, 2)
        self.assertIn("not a directory", err)
        self.assertTrue(keep.exists() and extra.exists())

    # 17. JSON delete prints the plan to stderr before acting
    def test_json_delete_plan_on_stderr(self):
        now = time.time()
        keep = self.write("a.txt", b"J" * 100, mtime=now - 1000)
        extra = self.write("b.txt", b"J" * 100, mtime=now)
        code, out, err = self.run_cli_both(self.root, "--json", "--delete")
        self.assertEqual(code, 0)
        self.assertTrue(keep.exists())
        self.assertFalse(extra.exists())
        self.assertIn(str(extra), err)          # plan listed pre-action
        data = json.loads(out)                  # stdout stays valid JSON
        self.assertEqual(data["actions"][0]["action"], "delete")

    # 18. --dry-run alone warns; unreadable roots are reported
    def test_dry_run_alone_warns_and_on_error(self):
        self.write("a.txt", b"W" * 100)
        self.write("b.txt", b"W" * 100)
        code, _out, err = self.run_cli_both(self.root, "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("--dry-run has no effect", err)
        errors = []
        missing = Path(self.tmp.name) / "does-not-exist"
        groups = find_duplicates(
            [missing], on_error=lambda p, e: errors.append(str(p)))
        self.assertEqual(groups, [])
        self.assertTrue(errors)


if __name__ == "__main__":
    unittest.main()
