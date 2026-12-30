"""커밋 준비가 마무리에서 빠진 기록을 알려 주고, 이번 커밋이 만든 작업 계획표 오류에서 멈추는지."""
import time
import unittest

from test_gx_aux_delivery import INDEX
from test_gx_records_overview import REMOTE, build, commit, point
from test_gx_records_scripts import RecordsFixture

PASSED = ("pipeline: gx-tdd\nstatus: in_progress\nverify-status: passed\nrun-id: run-1\ngoal: 한도 추가\n"
          "stop-at: verify\nbranch: feat/a\nwork-id: W07\n")
HANDOFF = "## 바꾼 것\n한도 검사\n\n## 확인한 것\n경계값 테스트\n\n## 확인하지 못한 것\n없음\n"
HEAD = "# 작업 계획\n\n| ID | 작업 | 의존 | 작업 위치 | 상태 |\n|---|---|---|---|---|\n"
PLAN = HEAD + "| W07 | 한도 추가 | - | feat/a | 진행 |\n| W08 | 등급별 한도 | W07 | - | 대기 |\n"


class ClosingNoticeTests(RecordsFixture):
    def setUp(self):
        super().setUp()
        self.own()
        self.write(self.root, "dev/plan.md", PLAN)
        self.commit()

    def closing(self):
        return {item["id"]: item["state"] for item in self.index("prepare").get("closing", [])}

    def test_prepare_lists_what_is_left_to_close_after_verification(self):
        self.write(self.root, "dev/feat-a/state.md", PASSED)
        # 결정을 context에 옮길지는 판단할 일이라 커밋 준비에서는 묻지 않는다.
        self.write(self.root, "dev/feat-a/decisions.md", "# 의사결정 기록\n\n## 2026-12-30 10:00 · 한도\n**→** 10만원\n")
        self.assertEqual(self.closing(), {"handoff": "missing", "plan-row": "open"})

    def test_prepare_says_nothing_about_closing_before_verification(self):
        self.write(self.root, "dev/feat-a/state.md", PASSED.replace("verify-status: passed", "verify-status: pending"))
        self.assertNotIn("closing", self.index("prepare"))

    def test_prepare_says_nothing_when_the_records_are_in_place(self):
        self.write(self.root, "dev/feat-a/state.md", PASSED)
        self.write(self.root, "dev/feat-a/handoff.md", HANDOFF)
        self.write(self.root, "dev/plan.md", PLAN.replace("| 진행 |", "| 완료 |"))
        self.assertNotIn("closing", self.index("prepare"))

    def test_cancelled_work_is_not_asked_to_close(self):
        self.write(self.root, "dev/feat-a/state.md", PASSED.replace("status: in_progress", "status: cancelled"))
        self.assertNotIn("closing", self.index("prepare"))


class FoldableRowsTests(RecordsFixture):
    def setUp(self):
        super().setUp()
        self.own()
        self.write(self.root, "dev/plan.md", PLAN.replace("| 진행 |", "| 완료 |"))
        self.commit()
        self.git(self.root, "branch", "develop")

    def test_prepare_tells_how_many_finished_rows_can_move_to_the_archive(self):
        self.write(self.root, "app.txt", "changed\n")
        self.assertEqual(self.index("prepare")["foldableRows"], 1)

    def test_rows_are_not_offered_while_the_plan_is_being_changed(self):
        self.write(self.root, "dev/plan.md", PLAN.replace("| 진행 |", "| 완료 |").replace("| 대기 |", "| 진행 |"))
        self.assertNotIn("foldableRows", self.index("prepare"))


class OverlapNoticeTests(RecordsFixture):
    def test_prepare_names_recent_branches_that_change_the_same_files(self):
        now, base = int(time.time()), "refs/heads/feat/a^0"
        build(self.root, "".join([
            point(REMOTE + "develop", base),
            commit(REMOTE + "feat/other", {"app.txt": "other\n", "other.txt": "x\n"}, base=base, author="김", when=now - 3600),
            commit(REMOTE + "feat/apart", {"apart.txt": "x\n"}, base=base, when=now),
            # 오래 멈춘 브랜치까지 알리면 커밋마다 같은 알림이 쌓인다.
            commit(REMOTE + "feat/stale", {"app.txt": "stale\n"}, base=base, when=now - 40 * 86400)]))
        self.write(self.root, "app.txt", "changed\n")
        self.assertEqual([(item["ref"], item["author"], item["overlap"], item["overlap-count"]) for item in self.index("prepare")["overlap"]],
                         [("origin/feat/other", "김", ["app.txt"], 1)])


class PlanFormatTests(RecordsFixture):
    def setUp(self):
        super().setUp()
        self.own()

    def staged(self):
        return self.git(self.root, "diff", "--cached", "--name-only").stdout.split()

    def refused(self):
        return self.helper(INDEX, {"action": "prepare", "cwd": str(self.root)}, success=False)

    def test_prepare_stops_when_this_commit_breaks_the_plan(self):
        self.write(self.root, "dev/plan.md", PLAN)
        self.commit()
        self.write(self.root, "dev/plan.md", PLAN + "| W08 | 같은 번호를 또 씀 | - | - | 대기 |\n")
        proc = self.refused()
        self.assertIn("ID 중복: W08", proc.stderr + proc.stdout)
        self.assertIn("작업 계획표", proc.stderr + proc.stdout)
        self.assertEqual(self.staged(), [])

    def test_new_plan_with_an_error_is_stopped(self):
        self.commit()
        self.write(self.root, "dev/plan.md", HEAD + "| W07 | 한도 추가 | W99 | - | 대기 |\n")
        proc = self.refused()
        self.assertIn("W99", proc.stderr + proc.stdout)

    def test_errors_that_were_already_there_are_only_told(self):
        broken = PLAN.replace("| 진행 |", "| 진행중 |")
        self.write(self.root, "dev/plan.md", broken)
        self.commit()
        self.write(self.root, "dev/plan.md", broken.replace("등급별 한도", "등급별 한도 적용"))
        result = self.index("prepare")
        self.assertIn("dev/plan.md", [row["path"] for row in result["files"]])
        self.assertEqual(len(result["planWarnings"]), 1)
        self.assertIn("W07", result["planWarnings"][0])

    def test_a_new_error_stops_even_when_old_errors_remain(self):
        broken = PLAN.replace("| 진행 |", "| 진행중 |")
        self.write(self.root, "dev/plan.md", broken)
        self.commit()
        self.write(self.root, "dev/plan.md", broken + "| W09 | 없는 작업에 의존 | W77 | - | 대기 |\n")
        proc = self.refused()
        self.assertIn("W77", proc.stderr + proc.stdout)
        self.assertNotIn("진행중", proc.stderr + proc.stdout)

    def test_plan_that_could_not_be_read_before_is_not_blamed_on_this_commit(self):
        old = PLAN.replace("| 의존 |", "| 선행 |")
        self.write(self.root, "dev/plan.md", old)
        self.commit()
        # 열 이름만 고쳤다. 남은 오류(상태 칸)는 이 커밋이 만든 것이 아니다.
        self.write(self.root, "dev/plan.md", PLAN.replace("| 진행 |", "| 진행중 |"))
        result = self.index("prepare")
        self.assertEqual(len(result["planWarnings"]), 1)

    def test_commit_that_leaves_the_plan_alone_does_not_read_it(self):
        self.write(self.root, "dev/plan.md", PLAN.replace("| 진행 |", "| 진행중 |"))
        self.commit()
        self.write(self.root, "app.txt", "changed\n")
        self.assertNotIn("planWarnings", self.index("prepare"))

    def test_clean_plan_change_passes_quietly(self):
        self.write(self.root, "dev/plan.md", PLAN)
        self.commit()
        self.write(self.root, "dev/plan.md", PLAN.replace("| 대기 |", "| 진행 |"))
        result = self.index("prepare")
        self.assertNotIn("planWarnings", result)
        self.assertNotIn("overlap", result)
        self.assertIn("dev/plan.md", [row["path"] for row in result["files"]])

    def test_rows_in_the_archive_count_as_known_works(self):
        self.write(self.root, "dev/plan.md", HEAD + "| W08 | 등급별 한도 | W07 | - | 대기 |\n")
        self.write(self.root, "dev/plan-archive.md", "# 끝난 작업\n\n" + HEAD.split("\n\n", 1)[1]
                   + "| W07 | 한도 추가 | - | feat/a | 완료 |\n")
        self.commit()
        self.write(self.root, "dev/plan.md", HEAD + "| W08 | 등급별 한도 | W07 | feat/b | 진행 |\n")
        self.assertNotIn("planWarnings", self.index("prepare"))

    def test_legacy_plan_is_checked_the_same_way(self):
        (self.root / "dev/README.md").unlink()
        self.write(self.root, ".dev/plan.md", PLAN)
        self.commit()
        self.write(self.root, ".dev/plan.md", PLAN + "| W08 | 같은 번호를 또 씀 | - | - | 대기 |\n")
        proc = self.refused()
        self.assertIn("ID 중복: W08", proc.stderr + proc.stdout)


if __name__ == "__main__":
    unittest.main()
