"""기존 작업 계획표 정리: 열 이름, 상태·의존 칸, 끝난 행과 표 밖 본문을 새 형식으로 옮긴다."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import gx_records as records  # noqa: E402

MARK = records.MARKER + "\n# 작업 기록\n"
LEGACY = """# 작업 계획

경과 메모: 1차 범위는 W01~W03이다.

| ID | 작업 | 시트 No | 담당 | 선행 | 작업 위치 | 상태 |
|---|---|---|---|---|---|---|
| W01 | 로그인 | 3 | 김 | - | feat/login | 완료 (PR #12) |
| W02 | 한도 | 4 | 이 | W01 완료 후 | feat/limit | 진행중 - 리뷰 대기 |
| W03 | 정산 | 5 | 박 | 없음 | - | 미착수 |
| W04 | 옛 화면 | 6 | 김 | W01 | - | 폐기(요구사항 삭제) |
| W05 | 알림 | 7 | 이 | W02, W03 | - | 보류? |

## 의존 근거
- W02 → W01: 로그인 세션을 쓴다

## 회의 메모
- 10월 2주차: 범위 조정
"""
TIDY = """# 작업 계획

| ID | 작업 | 의존 | 작업 위치 | 상태 |
|---|---|---|---|---|
| W02 | 한도 | - | feat/limit | 진행 |
| W03 | 정산 | W02 | - | 대기 |
"""


def plan_module():
    spec = importlib.util.spec_from_file_location("plan_for_tidy", ROOT / ".claude/skills/gx-context/scripts/plan.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TidyCase(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(prefix="gx 계획표 정리 ")
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name).resolve()
        self.write("dev/README.md", MARK)
        self.write("dev/plan.md", LEGACY)

    def write(self, relative, text, newline="\n"):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline=newline)

    def read(self, relative):
        return (self.root / relative).read_bytes().decode("utf-8")

    def rows(self, relative):
        return {row["ID"]: row for row in plan_module().parse_plan(self.read(relative), allow_empty=True)}


class TidyTests(TidyCase):
    def test_listing_changes_nothing(self):
        result = records.tidy_plan(self.root)
        self.assertTrue(result["changed"])
        self.assertFalse(result["applied"])
        self.assertEqual(self.read("dev/plan.md"), LEGACY)
        self.assertFalse((self.root / "dev/plan-archive.md").exists())

    def test_column_names_are_brought_to_the_convention(self):
        result = records.tidy_plan(self.root, apply=True)
        self.assertEqual(result["renamed"], {"선행": "의존"})
        row = self.rows("dev/plan.md")["W02"]
        self.assertEqual([row["시트 No"], row["담당"], row["작업 위치"]], ["4", "이", "feat/limit"])
        self.assertIn("의존", row)

    def test_free_text_states_become_one_of_the_four_and_the_rest_moves_to_notes(self):
        result = records.tidy_plan(self.root, apply=True)
        plan, archive = self.rows("dev/plan.md"), self.rows("dev/plan-archive.md")
        self.assertEqual([plan["W02"]["상태"], plan["W03"]["상태"]], ["진행", "대기"])
        self.assertEqual([archive["W01"]["상태"], archive["W04"]["상태"]], ["완료", "폐기"])
        self.assertIn("리뷰 대기", plan["W02"]["비고"])
        self.assertIn("PR #12", archive["W01"]["비고"])
        self.assertIn("요구사항 삭제", archive["W04"]["비고"])
        self.assertIn({"id": "W03", "from": "미착수", "to": "대기"}, result["states"])

    def test_state_that_cannot_be_told_is_left_for_a_person(self):
        result = records.tidy_plan(self.root, apply=True)
        self.assertEqual(self.rows("dev/plan.md")["W05"]["상태"], "보류?")
        self.assertEqual([(item["id"], item["column"], item["value"]) for item in result["manual"]],
                         [("W05", "상태", "보류?")])

    def test_state_that_mentions_another_state_later_is_not_guessed(self):
        self.write("dev/plan.md", LEGACY.replace("| 미착수 |", "| W02 완료 후 착수 예정 |"))
        result = records.tidy_plan(self.root, apply=True)
        self.assertEqual(self.rows("dev/plan.md")["W03"]["상태"], "W02 완료 후 착수 예정")
        self.assertIn("W03", [item["id"] for item in result["manual"]])

    def test_dependency_cells_keep_only_the_work_ids(self):
        records.tidy_plan(self.root, apply=True)
        plan = self.rows("dev/plan.md")
        self.assertEqual([plan["W02"]["의존"], plan["W03"]["의존"], plan["W05"]["의존"]], ["W01", "-", "W02, W03"])
        self.assertIn("W01 완료 후", plan["W02"]["비고"])

    def test_finished_rows_move_to_the_archive(self):
        result = records.tidy_plan(self.root, apply=True)
        self.assertEqual(result["archived-rows"], ["W01", "W04"])
        self.assertEqual(sorted(self.rows("dev/plan.md")), ["W02", "W03", "W05"])
        self.assertEqual(sorted(self.rows("dev/plan-archive.md")), ["W01", "W04"])

    def test_text_outside_the_table_moves_to_the_archive(self):
        result = records.tidy_plan(self.root, apply=True)
        plan, archive = self.read("dev/plan.md"), self.read("dev/plan-archive.md")
        self.assertTrue(plan.startswith("# 작업 계획\n"))
        self.assertIn("## 의존 근거\n- W02 → W01: 로그인 세션을 쓴다", plan)
        self.assertNotIn("경과 메모", plan)
        self.assertNotIn("회의 메모", plan)
        self.assertIn("경과 메모: 1차 범위는 W01~W03이다.", archive)
        self.assertIn("## 회의 메모\n- 10월 2주차: 범위 조정", archive)
        self.assertGreater(result["moved-lines"], 0)
        self.assertEqual(plan_module().layout_warnings(plan), [])

    def test_only_the_unreadable_state_is_left_as_an_error(self):
        records.tidy_plan(self.root, apply=True)
        errors = plan_module().inspect_project(self.root)["errors"]
        self.assertEqual(len(errors), 1)
        self.assertIn("W05", errors[0])

    def test_running_again_changes_nothing(self):
        records.tidy_plan(self.root, apply=True)
        before = (self.read("dev/plan.md"), self.read("dev/plan-archive.md"))
        result = records.tidy_plan(self.root, apply=True)
        self.assertFalse(result["changed"])
        self.assertEqual((self.read("dev/plan.md"), self.read("dev/plan-archive.md")), before)

    def test_plan_that_is_already_tidy_is_left_alone(self):
        self.write("dev/plan.md", TIDY)
        result = records.tidy_plan(self.root, apply=True)
        self.assertFalse(result["changed"])
        self.assertEqual(self.read("dev/plan.md"), TIDY)
        self.assertFalse((self.root / "dev/plan-archive.md").exists())

    def test_rows_join_an_archive_that_already_exists(self):
        self.write("dev/plan-archive.md", "# 끝난 작업\n\n| ID | 작업 | 의존 | 작업 위치 | 상태 |\n|---|---|---|---|---|\n"
                                          "| W00 | 준비 | - | - | 완료 |\n")
        records.tidy_plan(self.root, apply=True)
        archive = self.rows("dev/plan-archive.md")
        self.assertEqual(sorted(archive), ["W00", "W01", "W04"])
        self.assertEqual(archive["W01"]["담당"], "김")
        self.assertEqual(archive["W00"]["담당"], "")

    def test_missing_dependency_column_is_added(self):
        self.write("dev/plan.md", "| ID | 작업 | 상태 |\n|---|---|---|\n| W01 | 로그인 | 진행 |\n")
        result = records.tidy_plan(self.root, apply=True)
        row = self.rows("dev/plan.md")["W01"]
        self.assertEqual([row["의존"], row["작업 위치"]], ["-", "-"])
        self.assertEqual(result["added-columns"], ["의존", "작업 위치"])

    def test_row_with_a_wrong_number_of_cells_stops_the_tidy(self):
        broken = LEGACY.replace("| W03 | 정산 | 5 | 박 |", "| W03 | 정산 | 5 | 박 | 넘치는 칸 |")
        self.write("dev/plan.md", broken)
        result = records.tidy_plan(self.root, apply=True)
        self.assertIn("W03", result["errors"][0])
        self.assertEqual(self.read("dev/plan.md"), broken)

    def test_line_endings_are_kept(self):
        self.write("dev/plan.md", LEGACY, newline="\r\n")
        records.tidy_plan(self.root, apply=True)
        for name in ("dev/plan.md", "dev/plan-archive.md"):
            text = self.read(name)
            self.assertNotIn("\n", text.replace("\r\n", ""), name)

    def test_legacy_folder_is_tidied_in_place(self):
        (self.root / "dev/README.md").unlink()
        (self.root / "dev/plan.md").unlink()
        (self.root / "dev").rmdir()
        self.write(".dev/plan.md", LEGACY)
        result = records.tidy_plan(self.root, apply=True)
        self.assertEqual(result["plan"], ".dev/plan.md")
        self.assertTrue((self.root / ".dev/plan-archive.md").is_file())

    def test_project_without_a_plan_has_nothing_to_tidy(self):
        (self.root / "dev/plan.md").unlink()
        result = records.tidy_plan(self.root, apply=True)
        self.assertFalse(result["changed"])
        self.assertIn("계획표", result["note"])

    def test_command_line_prints_json(self):
        proc = subprocess.run([sys.executable, str(ROOT / "scripts/gx_records.py"), "tidy-plan", "--project-root",
                               str(self.root), "--apply"], capture_output=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["archived-rows"], ["W01", "W04"])


if __name__ == "__main__":
    unittest.main()
