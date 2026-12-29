"""작업 기록 폴더(dev/, 옛 이름 .dev/)의 위치 판정."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import gx_records as records  # noqa: E402


class RecordsCase(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name).resolve()

    def tearDown(self):
        self._temp.cleanup()

    def write(self, relative, text=""):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class OwnedTests(RecordsCase):
    def test_missing_dev_is_not_owned(self):
        self.assertFalse(records.owned(self.root))

    def test_file_named_dev_is_not_owned(self):
        self.write("dev", "not a directory")
        self.assertFalse(records.owned(self.root))

    def test_readme_marker_owns_the_folder(self):
        self.write("dev/README.md", records.MARKER + "\n# 작업 기록\n")
        self.assertTrue(records.owned(self.root))

    def test_plan_table_owns_the_folder(self):
        self.write("dev/plan.md", "# 작업 계획\n\n| ID | 작업 | 의존 | 작업 위치 | 상태 |\n|---|---|---|---|---|\n")
        self.assertTrue(records.owned(self.root))

    def test_work_state_owns_the_folder(self):
        self.write("dev/feat-x/state.md", "```yaml\npipeline: gx-tdd\nstatus: in_progress\n```\n")
        self.assertTrue(records.owned(self.root))

    def test_done_record_owns_the_folder(self):
        self.write("dev/done/feat-x.md", records.MARKER + "\n# feat-x\n")
        self.assertTrue(records.owned(self.root))

    def test_project_folder_named_dev_is_left_alone(self):
        self.write("dev/README.md", "# 개발 환경 스크립트\n")
        self.write("dev/docker/compose.yml", "services: {}\n")
        self.write("dev/tools/state.md", "이 문서는 도구 상태를 설명한다\n")
        self.write("dev/plan.md", "다음 분기 계획 메모\n")
        self.assertFalse(records.owned(self.root))


class HomeTests(RecordsCase):
    def test_project_without_records_uses_the_default_name(self):
        self.assertEqual(records.home(self.root), records.DEFAULT)

    def test_owned_dev_is_home(self):
        self.write("dev/README.md", records.MARKER + "\n")
        self.write(".dev/old/state.md", "pipeline: gx-tdd\n")
        self.assertEqual(records.home(self.root), "dev")

    def test_project_folder_named_dev_keeps_the_legacy_name(self):
        self.write("dev/docker/compose.yml", "services: {}\n")
        self.assertEqual(records.home(self.root), ".dev")

    def test_names_put_the_new_folder_first_and_always_keep_the_legacy_one(self):
        self.assertEqual(records.names(self.root), (".dev",))
        self.write("dev/README.md", records.MARKER + "\n")
        self.assertEqual(records.names(self.root), ("dev", ".dev"))


class LookupTests(RecordsCase):
    def test_work_dir_finds_an_existing_legacy_record(self):
        self.write("dev/README.md", records.MARKER + "\n")
        self.write(".dev/feat-old/state.md", "pipeline: gx-tdd\n")
        self.assertEqual(records.work_dir(self.root, "feat-old"), self.root / ".dev" / "feat-old")

    def test_work_dir_prefers_the_new_folder_when_both_have_the_work(self):
        self.write("dev/feat-x/state.md", "pipeline: gx-tdd\n")
        self.write(".dev/feat-x/state.md", "pipeline: gx-tdd\n")
        self.assertEqual(records.work_dir(self.root, "feat-x"), self.root / "dev" / "feat-x")

    def test_new_work_goes_to_home(self):
        self.write("dev/README.md", records.MARKER + "\n")
        self.write(".dev/feat-old/state.md", "pipeline: gx-tdd\n")
        self.assertEqual(records.work_dir(self.root, "feat-new"), self.root / "dev" / "feat-new")

    def test_new_work_in_a_legacy_only_project_follows_home(self):
        self.write(".dev/feat-old/state.md", "pipeline: gx-tdd\n")
        self.assertEqual(records.work_dir(self.root, "feat-new"), self.root / records.home(self.root) / "feat-new")

    def test_plan_path_prefers_new_then_legacy_then_home(self):
        self.assertEqual(records.plan_path(self.root), self.root / records.DEFAULT / "plan.md")
        self.write(".dev/plan.md", "| ID | 작업 | 의존 | 작업 위치 | 상태 |\n")
        self.assertEqual(records.plan_path(self.root), self.root / ".dev" / "plan.md")
        self.write("dev/plan.md", "| ID | 작업 | 의존 | 작업 위치 | 상태 |\n")
        self.assertEqual(records.plan_path(self.root), self.root / "dev" / "plan.md")

    def test_work_dirs_lists_both_folders_and_skips_reserved_names(self):
        self.write("dev/README.md", records.MARKER + "\n")
        self.write("dev/feat-a/state.md", "pipeline: gx-tdd\n")
        self.write("dev/done/feat-z.md", records.MARKER + "\n")
        self.write(".dev/feat-b/state.md", "pipeline: gx-tdd\n")
        self.write(".dev/architecture/index.html", "<html></html>")
        self.write(".dev/worktrees/w1/file.txt", "x")
        found = [path.relative_to(self.root).as_posix() for path in records.work_dirs(self.root)]
        self.assertEqual(found, ["dev/feat-a", ".dev/feat-b"])


class PathTests(RecordsCase):
    def test_legacy_paths_are_always_records(self):
        names = records.names(self.root)
        self.assertTrue(records.is_record(".dev", names))
        self.assertTrue(records.is_record(".dev/feat-x/state.md", names))
        self.assertFalse(records.is_record(".development/x", names))
        self.assertFalse(records.is_record("src/.dev/x", names))

    def test_dev_paths_are_records_only_when_the_folder_is_ours(self):
        self.write("dev/docker/compose.yml", "services: {}\n")
        self.assertFalse(records.is_record("dev/docker/compose.yml", records.names(self.root)))
        self.write("dev/README.md", records.MARKER + "\n")
        names = records.names(self.root)
        self.assertTrue(records.is_record("dev", names))
        self.assertTrue(records.is_record("dev/feat-x/state.md", names))
        self.assertFalse(records.is_record("developer/notes.md", names))

    def test_exclude_pathspecs_cover_every_records_folder(self):
        self.assertEqual(records.exclude_pathspecs(self.root), [":(top,exclude).dev"])
        self.write("dev/README.md", records.MARKER + "\n")
        self.assertEqual(records.exclude_pathspecs(self.root), [":(top,exclude)dev", ":(top,exclude).dev"])

    def test_slug_of_a_record_path(self):
        names = ("dev", ".dev")
        self.assertEqual(records.slug_of("dev/feat-x/state.md", names), "feat-x")
        self.assertEqual(records.slug_of(".dev/feat-y/reports/a.md", names), "feat-y")
        self.assertIsNone(records.slug_of("dev/plan.md", names))
        self.assertIsNone(records.slug_of("src/app.py", names))


if __name__ == "__main__":
    unittest.main()
