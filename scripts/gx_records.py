#!/usr/bin/env python3
"""GX 작업 기록 폴더의 위치와 이름 규칙을 한 곳에서 정한다.

새 기록 폴더는 dev/, 4.x까지의 기록 폴더는 .dev/다. 둘이 함께 있으면 새 폴더를 먼저 본다.
프로젝트가 다른 용도로 쓰는 dev/ 폴더는 기록 폴더로 보지 않는다. 그런 프로젝트는 .dev/를 계속 쓴다.
"""
from pathlib import Path
import re

NAME = "dev"
LEGACY = ".dev"
# 기록 폴더가 아직 없는 프로젝트에서 새로 만들 이름.
DEFAULT = LEGACY
# dev/README.md와 dev/done/*.md의 첫머리에 두는 표식. 이 표식이 있으면 그 폴더는 GX 기록 폴더다.
MARKER = "<!-- gx-records -->"
PLAN = "plan.md"
ARCHIVE = "plan-archive.md"
DONE = "done"
README = "README.md"
ACTIVE = ".active"
# 작업 폴더에서 팀과 공유하는 파일. 나머지는 그 컴퓨터에만 둔다.
SHARED = ("state.md", "decisions.md", "handoff.md")
# 기록 폴더 바로 아래에 있지만 작업 폴더가 아닌 이름.
RESERVED = frozenset({DONE, "architecture", "worktrees"})

_PIPELINE = re.compile(r"^\s*pipeline:\s*gx-", re.M)
_PLAN_HEADER = re.compile(r"^\s*\|\s*ID\s*\|[^\n]*작업[^\n]*\|[^\n]*상태", re.M)


def _head(path, limit=4096):
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as stream:
            return stream.read(limit)
    except OSError:
        return ""


def owned(root):
    """dev/가 GX 기록 폴더인지. 표식 있는 README, 작업 계획표, 작업 기록, 접힌 기록 중 하나가 있으면 그렇다."""
    base = Path(root) / NAME
    if not base.is_dir():
        return False
    if MARKER in _head(base / README) or _PLAN_HEADER.search(_head(base / PLAN)):
        return True
    try:
        children = sorted(child for child in base.iterdir() if child.is_dir())
    except OSError:
        return False
    for child in children:
        if child.name == DONE:
            try:
                done = sorted(child.glob("*.md"))
            except OSError:
                done = []
            if any(MARKER in _head(path, 256) for path in done):
                return True
        elif _PIPELINE.search(_head(child / "state.md")):
            return True
    return False


def names(root):
    """기록 폴더로 다루는 최상위 이름. 새 폴더가 GX 것이면 먼저 오고, 옛 이름은 항상 들어간다."""
    return (NAME, LEGACY) if owned(root) else (LEGACY,)


def home(root):
    """새 기록을 둘 폴더 이름."""
    root = Path(root)
    if owned(root):
        return NAME
    # 프로젝트가 다른 용도로 쓰는 dev/가 있으면 옛 이름을 쓴다.
    return LEGACY if (root / NAME).exists() else DEFAULT


def work_dir(root, slug):
    """그 작업의 기록 폴더. 이미 있는 기록(새 폴더 먼저)을 찾고, 없으면 새 기록을 둘 자리다."""
    root = Path(root)
    for name in names(root):
        if (root / name / slug).is_dir():
            return root / name / slug
    return root / home(root) / slug


def plan_path(root):
    """작업 계획표. 있는 파일(새 폴더 먼저)을 찾고, 없으면 새로 만들 자리다."""
    root = Path(root)
    for name in names(root):
        if (root / name / PLAN).is_file():
            return root / name / PLAN
    return root / home(root) / PLAN


def work_dirs(root):
    """모든 기록 폴더의 작업 폴더. 새 폴더가 먼저고, 각 폴더 안에서는 이름순이다."""
    root = Path(root)
    found = []
    for name in names(root):
        base = root / name
        if not base.is_dir():
            continue
        try:
            children = sorted(child for child in base.iterdir() if child.is_dir())
        except OSError:
            continue
        found.extend(child for child in children if child.name not in RESERVED)
    return found


def is_record(path, record_names):
    """저장소 상대경로(/ 구분)가 기록 폴더이거나 그 아래인지. record_names는 names(root)의 결과다."""
    return any(path == name or path.startswith(name + "/") for name in record_names)


def slug_of(path, record_names):
    """기록 폴더 아래 작업 폴더의 경로면 그 작업 이름, 아니면 None."""
    parts = path.split("/")
    if len(parts) < 3 or parts[0] not in record_names or parts[1] in RESERVED:
        return None
    return parts[1]


def exclude_pathspecs(root):
    """기록 폴더 전체를 빼는 git pathspec. 지문·diff 계산에서 기록 변경이 코드 변경으로 잡히지 않게 한다."""
    return [":(top,exclude)" + name for name in names(root)]
