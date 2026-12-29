#!/usr/bin/env python3
"""GX 작업 기록 폴더의 위치와 이름 규칙을 한 곳에서 정한다.

새 기록 폴더는 dev/, 4.x까지의 기록 폴더는 .dev/다. 둘이 함께 있으면 새 폴더를 먼저 본다.
프로젝트가 다른 용도로 쓰는 dev/ 폴더는 기록 폴더로 보지 않는다. 그런 프로젝트는 .dev/를 계속 쓴다.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

NAME = "dev"
LEGACY = ".dev"
# 새 기록을 만들 폴더 이름. 옛 기록(.dev/)만 있는 프로젝트도 새 작업은 여기서 시작한다.
DEFAULT = NAME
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
# 보호 브랜치·trunk에서 물은 질문의 기록은 작업 브랜치를 만들기 전의 것이라 공유하지 않는다.
UNSHARED_WORKS = frozenset({"main", "master", "develop", "trunk"})

README_TEXT = MARKER + """
# 작업 기록

개발 작업의 계획·진행 상태·결정을 팀이 함께 보는 폴더다. 사람이 읽어도 되고, AI 도구는 작업을 시작하기 전에 읽는다.

## 무엇이 어디 있나

| 경로 | 내용 |
|---|---|
| `plan.md` | 할 일 표. 대기·진행 중인 작업과 선행 작업 |
| `plan-archive.md` | 끝난 작업과 폐기한 작업의 행 |
| `{작업}/state.md` | 진행 중인 작업 하나의 목표·계획·단계. `{작업}`은 브랜치 이름의 `/`를 `-`로 바꾼 값이다 |
| `{작업}/decisions.md` | 그 작업에서 확정한 결정과 이유 |
| `{작업}/handoff.md` | 작업을 마칠 때 쓰는 인계 요약. 무엇을 왜 바꿨나, 확인한 것과 못 한 것, 남은 일 |
| `done/{작업}.md` | 끝난 작업의 인계 요약과 결정을 한 파일로 접은 것 |

작업 폴더의 다른 파일(보고, diff, 로그, 캡처)은 그 컴퓨터에만 두고 커밋하지 않는다.

## 읽는 순서

1. `plan.md`에서 진행 중인 작업과 내가 할 작업의 선행 작업을 본다.
2. 다른 사람이 진행 중인 작업은 그 브랜치에 있다. `git fetch` 뒤 `git show origin/<브랜치>:dev/<작업>/state.md`로 읽는다.
3. 과거에 정한 것은 `done/`과 프로젝트의 `context/` 문서에서 찾는다.

## 고칠 때

- 자기 작업의 폴더와 `plan.md`의 자기 행만 고친다.
- `plan.md`의 상태는 `대기`·`진행`·`완료`·`폐기` 중 하나만 쓴다.
- 다음 작업에도 적용할 규칙은 `context/`에 옮긴다. 이 폴더의 작업 기록은 작업이 끝나면 접힌다.
"""

# .gitignore와 .gitattributes에 넣는 블록의 시작·끝 표식. 다시 실행하면 표식 사이만 맞춘다.
BLOCK_BEGIN = "# >>> gx-records"
BLOCK_END = "# <<< gx-records"
IGNORE_BLOCK = (
    BLOCK_BEGIN + " (GX 작업 기록: 작업 폴더에서는 state.md·decisions.md·handoff.md만 공유한다)",
    # 앞쪽에 dev/를 통째로 무시하는 규칙이 있어도 기록 폴더와 그 바로 아래는 다시 보이게 한다.
    # 무시된 폴더 안의 파일은 예외 규칙으로 되살릴 수 없으므로 폴더부터 되살린다.
    "!/dev/",
    "!/dev/*",
    "/dev/*/*",
    "!/dev/*/state.md",
    "!/dev/*/decisions.md",
    "!/dev/*/handoff.md",
    "!/dev/done/*.md",
    "/dev/main/",
    "/dev/master/",
    "/dev/develop/",
    BLOCK_END,
)
ATTRIBUTES_BLOCK = (
    BLOCK_BEGIN + " (GX 작업 기록: 여러 사람이 끝에 덧붙이는 파일은 양쪽 줄을 모두 살린다)",
    "/dev/**/decisions.md merge=union",
    "/dev/plan-archive.md merge=union",
    BLOCK_END,
)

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


def is_shared(path, record_names):
    """기록 폴더 아래 경로가 팀과 공유하는 기록인지. 기록 폴더 밖의 경로는 판정하지 않고 None이다.

    공유하는 것은 README.md, plan.md, plan-archive.md, {작업}/state.md·decisions.md·handoff.md, done/{작업}.md뿐이다.
    """
    parts = path.split("/")
    if len(parts) < 2 or parts[0] not in record_names:
        return None
    inner = parts[1:]
    if len(inner) == 1:
        return inner[0] in (README, PLAN, ARCHIVE)
    if len(inner) != 2:
        return False
    if inner[0] == DONE:
        return inner[1].endswith(".md")
    return inner[0] not in RESERVED and inner[0] not in UNSHARED_WORKS and inner[1] in SHARED


def ensure_home(root):
    """새 기록을 둘 폴더. dev/를 쓰는 프로젝트면 표식 있는 README를 만들어 그 폴더가 GX 기록 폴더임을 남긴다."""
    root = Path(root)
    base = root / home(root)
    readme = base / README
    if base.name == NAME and not readme.exists():
        base.mkdir(parents=True, exist_ok=True)
        with open(readme, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(README_TEXT)
    return base


def _replace_block(path, block):
    """표식 사이의 블록을 block으로 맞춘다. 파일에 있던 다른 줄과 줄바꿈 방식은 그대로 둔다. 바꿨으면 True."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raw = b""
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    text = raw[len(bom):].decode("utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.replace("\r\n", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    begin = next((index for index, line in enumerate(lines) if line.startswith(BLOCK_BEGIN)), None)
    end = next((index for index, line in enumerate(lines) if line.strip() == BLOCK_END), None)
    if begin is not None and end is not None and begin < end:
        updated = lines[:begin] + list(block) + lines[end + 1:]
    else:
        updated = lines + list(block)
    if updated == lines:
        return False
    path.write_bytes(bom + (newline.join(updated) + newline).encode("utf-8"))
    return True


def ignored_by(root):
    """dev/의 공유 기록이 git에서 무시되면 그 규칙('출처:줄:패턴'), 아니면 None. dev/를 기록 폴더로 쓰지 않아도 None이다.

    setup이 넣는 블록 뒤에 다른 규칙이 추가됐거나 dev/ 안에 따로 둔 .gitignore가 있으면 무시될 수 있다.
    """
    root = Path(root)
    if not owned(root):
        return None
    for probe in (f"{NAME}/gx-ignore-probe/state.md", f"{NAME}/{PLAN}"):
        # -v는 예외 규칙이 맞아 무시되지 않을 때도 0을 돌려주므로 판정은 -q로 한다.
        if _git(root, "check-ignore", "-q", "--no-index", "--", probe)[0] == 0:
            detail = _git(root, "check-ignore", "-v", "--no-index", "--", probe)[1]
            return detail.split("\t", 1)[0].strip() or "규칙 위치를 확인하지 못함"
    return None


def setup(root):
    """dev/를 기록 폴더로 쓰는 프로젝트에 README와 공유 규칙을 갖춘다. 바꾼 경로(저장소 상대)를 돌려준다.

    기록이 아직 없거나 dev/가 다른 용도의 폴더면 아무것도 하지 않는다. 다시 실행해도 결과가 같다.
    - dev/README.md: 폴더 안내. 없을 때만 만든다.
    - 옛 작업 계획표(.dev/plan.md)를 dev/plan.md로 옮긴다. 새 계획표가 이미 있으면 그대로 둔다.
    - Git 저장소면 .gitignore와 .gitattributes에 기록 폴더 블록을 넣는다.
    """
    root = Path(root)
    if not owned(root):
        return []
    changed = []
    readme = root / NAME / README
    if not readme.exists():
        ensure_home(root)
        changed.append(f"{NAME}/{README}")
    legacy_plan, plan = root / LEGACY / PLAN, root / NAME / PLAN
    if legacy_plan.is_file() and not legacy_plan.is_symlink() and not plan.exists():
        os.replace(legacy_plan, plan)
        changed += [f"{LEGACY}/{PLAN}", f"{NAME}/{PLAN}"]
    if (root / ".git").exists():
        if _replace_block(root / ".gitignore", IGNORE_BLOCK):
            changed.append(".gitignore")
        if _replace_block(root / ".gitattributes", ATTRIBUTES_BLOCK):
            changed.append(".gitattributes")
    return sorted(changed)


# ---------------------------------------------------------------------------
# 끝난 작업 접기: 기준 브랜치에 들어간 작업 폴더를 done/{작업}.md 한 파일로 남기고 폴더를 지운다.

_STATE_KEYS = (("브랜치", "branch"), ("작업 ID", "work-id"), ("목표", "goal"), ("상태", "status"), ("검증", "verify-status"))
_STATE_FIELD = re.compile(r"^\s*([a-z][a-z-]*):\s*(.*?)\s*$")
# 인계 요약 없이 끝난 옛 작업은 state.md 본문을 대신 싣는다. 너무 길면 여기서 자른다.
_STATE_BODY_LIMIT = 20000


def _git(root, *args):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        env.pop(key, None)
    try:
        result = subprocess.run(["git", "-c", f"safe.directory={Path(root).as_posix()}", *args], cwd=root, env=env,
                                capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return 128, ""
    return result.returncode, result.stdout.decode("utf-8", errors="replace")


def state_header(text):
    """state.md의 머리 값 중 접힌 기록에 싣는 것만 읽는다. 같은 키가 여러 번 나오면 첫 값을 쓴다."""
    wanted = {key for _, key in _STATE_KEYS}
    fields = {}
    for line in text.splitlines():
        match = _STATE_FIELD.match(line)
        if not match or match.group(1) not in wanted or match.group(1) in fields:
            continue
        value = match.group(2)
        quoted = re.match(r"^([\"'])(.*?)\1", value)
        fields[match.group(1)] = quoted.group(2) if quoted else re.sub(r"\s+#.*$", "", value)
    return fields


def done_text(slug, state_text, handoff_text, decisions_text):
    """접힌 기록의 본문. 입력이 같으면 결과도 같다. 두 사람이 같은 작업을 각자 접어도 충돌하지 않게 하기 위해서다."""
    fields = state_header(state_text or "")
    lines = [MARKER, f"# {slug}", "", "| 항목 | 값 |", "|---|---|"]
    lines += [f"| {label} | {fields[key].replace('|', '&#124;')} |" for label, key in _STATE_KEYS if fields.get(key)]
    lines += ["", "## 인계 요약", ""]
    if handoff_text and handoff_text.strip():
        lines.append(handoff_text.strip())
    else:
        lines.append("인계 요약 없이 끝난 작업이다. 아래는 접기 전 작업 기록(state.md)이다.")
        body = (state_text or "").strip()
        if len(body) > _STATE_BODY_LIMIT:
            body = body[:_STATE_BODY_LIMIT].rstrip() + "\n\n(이하 생략. 전체는 git 이력에서 본다.)"
        if body:
            lines += ["", body]
    lines += ["", "## 결정", ""]
    lines.append(decisions_text.strip() if decisions_text and decisions_text.strip() else "기록된 결정 없음.")
    return "\n".join(lines) + "\n"


def configured_base(root):
    """프로젝트 설정(.claude/config.json)의 conventions.baseBranch. 없거나 읽지 못하면 None."""
    try:
        with open(Path(root) / ".claude/config.json", encoding="utf-8-sig") as stream:
            value = json.load(stream).get("conventions", {}).get("baseBranch")
    except (OSError, ValueError, AttributeError):
        return None
    return value if isinstance(value, str) and value and not value.startswith("-") else None


def base_ref(root, base=None):
    """접기의 기준 브랜치. 원격 추적 참조를 먼저 쓰고(네트워크 조회 없음) 없으면 로컬 브랜치다. (이름, 커밋) 또는 (None, None).

    base를 주지 않으면 프로젝트 설정의 기준 브랜치, 원격 기본 브랜치, develop, main, master 순으로 찾는다.
    """
    names = [base] if base else []
    if not names:
        configured = configured_base(root)
        if configured:
            names.append(configured)
        status, head = _git(root, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
        if not status and "/" in head.strip():
            names.append(head.strip().split("/", 1)[1])
        names += ["develop", "main", "master"]
    for name in names:
        for ref in ("refs/remotes/origin/" + name, "refs/heads/" + name):
            status, oid = _git(root, "rev-parse", "--verify", "--quiet", ref + "^{commit}")
            if not status and oid.strip():
                return name, oid.strip()
    return None, None


def _branch_refs(root):
    """작업 이름(브랜치 이름의 /를 -로 바꾼 값) → 그 이름의 로컬·원격 추적 브랜치 참조."""
    status, listing = _git(root, "for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes")
    refs = {}
    for ref in listing.splitlines() if not status else ():
        if ref.startswith("refs/heads/"):
            branch = ref[len("refs/heads/"):]
        else:
            parts = ref.split("/", 3)
            if len(parts) < 4 or parts[3] == "HEAD":
                continue
            branch = parts[3]
        refs.setdefault(branch.replace("/", "-"), []).append(ref)
    return refs


def fold(root, base=None, apply=False, measure=True):
    """끝난 작업 폴더를 찾고, apply면 done/{작업}.md로 접은 뒤 폴더를 지운다.

    접는 대상은 기준 브랜치에 이미 들어간 작업 폴더다. 지금 브랜치의 작업, 같은 이름의 브랜치에 머지되지 않은 커밋이 남은 작업,
    커밋하지 않은 기록 변경이 있는 작업, 이 브랜치의 기록이 기준 브랜치와 다른 작업은 건너뛰고 이유를 알린다.
    접을 때 그 폴더에 있던 로컬 파일(보고·diff·캡처)도 함께 지운다. 커밋은 하지 않는다.
    measure가 False면 로컬 파일 수와 크기를 세지 않는다(커밋할 때 대상 수만 알릴 때 쓴다).
    """
    root = Path(root).resolve()
    name, oid = base_ref(root, base)
    result = {"base": name, "candidates": [], "skipped": [], "folded": []}
    if oid is None:
        return result
    folders = work_dirs(root)
    if not folders:
        return result
    status, head = _git(root, "symbolic-ref", "--quiet", "HEAD")
    current = head.strip()[len("refs/heads/"):].replace("/", "-") if not status and head.startswith("refs/heads/") else None
    record_names = names(root)

    # 작업 폴더마다 git을 부르지 않고, 기록 폴더 전체를 한 번씩 조회해 폴더별로 나눈다.
    def by_work(listing):
        grouped = {}
        for path in listing.split("\0"):
            slug = slug_of(path, record_names) if path else None
            if slug:
                grouped.setdefault(path.split("/", 1)[0] + "/" + slug, set()).add(path)
        return grouped

    status, listing = _git(root, "ls-tree", "-r", "--name-only", "-z", oid, "--", *record_names)
    tracked = by_work(listing) if not status else {}
    if not tracked:
        return result
    status, listing = _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=no", "--no-renames", "--", *record_names)
    dirty = by_work("\0".join(entry[3:] for entry in listing.split("\0") if len(entry) > 3)) if not status else None
    status, listing = _git(root, "diff", "--name-only", "--no-renames", "-z", "HEAD", oid, "--", *record_names)
    differing = by_work(listing) if not status else None
    refs = _branch_refs(root)
    done_dir = root / home(root) / DONE
    for folder in folders:
        slug, relative = folder.name, folder.relative_to(root).as_posix()
        if slug == current or slug in UNSHARED_WORKS or relative not in tracked:
            continue

        def skip(reason):
            result["skipped"].append({"work": slug, "folder": relative, "reason": reason})

        if folder.is_symlink() or (folder / ".git").exists():
            skip("git 워크트리나 링크가 들어 있어 지우지 않습니다")
            continue
        if any(_git(root, "merge-base", "--is-ancestor", ref, oid)[0] == 1 for ref in refs.get(slug, [])):
            skip("같은 이름의 브랜치에 아직 머지되지 않은 커밋이 있습니다")
            continue
        if dirty is None or relative in dirty:
            skip("커밋하지 않은 기록 변경이 있습니다")
            continue
        if differing is None or relative in differing:
            skip("이 브랜치의 기록이 기준 브랜치와 다릅니다. 기준 브랜치를 먼저 합치세요")
            continue
        done = done_dir / (slug + ".md")
        if done.exists():
            skip("이미 접힌 기록(done/)이 있습니다")
            continue
        candidate = {"work": slug, "folder": relative, "done": done.relative_to(root).as_posix(),
                     "tracked": len(tracked[relative])}
        if measure:
            local = [path for path in folder.rglob("*")
                     if path.is_file() and path.relative_to(root).as_posix() not in tracked[relative]]
            candidate.update({"local-files": len(local), "local-bytes": sum(path.stat().st_size for path in local)})
        result["candidates"].append(candidate)
    if not apply:
        return result
    for candidate in result["candidates"]:
        folder = root / candidate["folder"]

        def read(name):
            path = folder / name
            return path.read_text(encoding="utf-8-sig", errors="replace") if path.is_file() else ""

        text = done_text(candidate["work"], read("state.md"), read("handoff.md"), read("decisions.md"))
        done = root / candidate["done"]
        if done.parent.parent.name == NAME:
            ensure_home(root)
        done.parent.mkdir(parents=True, exist_ok=True)
        with open(done, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        shutil.rmtree(folder)
        if folder.parent.name == LEGACY and not any(folder.parent.iterdir()):
            folder.parent.rmdir()
        result["folded"].append(candidate["done"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (("fold", "끝난 작업 폴더를 done/{작업}.md로 접는다. --apply가 없으면 대상만 보여 준다"),
                       ("setup", "dev/ 기록 폴더의 README와 공유 규칙을 갖춘다")):
        command = commands.add_parser(name, help=text)
        command.add_argument("--project-root", required=True, type=Path)
    commands.choices["fold"].add_argument("--base", help="끝난 작업이 들어간 기준 브랜치 (기본: 원격 기본 브랜치, develop, main, master 순)")
    commands.choices["fold"].add_argument("--apply", action="store_true", help="실제로 접고 폴더를 지운다")
    args = parser.parse_args()
    try:
        root = args.project_root.resolve(strict=True)
        result = fold(root, args.base, args.apply) if args.command == "fold" else {"changed": setup(root)}
    except (OSError, ValueError) as error:
        result = {"error": str(error)}
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False) + "\n").encode("utf-8"))
    return 2 if "error" in result else 0


if __name__ == "__main__":
    raise SystemExit(main())
