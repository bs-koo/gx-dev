import json
import unittest
from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CLAUDE_MANIFEST = ROOT / ".claude-plugin" / "plugin.json"
CODEX_MANIFEST = ROOT / ".codex-plugin" / "plugin.json"
CODEX_MARKETPLACE = ROOT / ".agents" / "plugins" / "marketplace.json"
MARKETPLACE = ROOT / ".claude-plugin" / "marketplace.json"
README = ROOT / "README.md"
INDEX = ROOT / "index.html"
SKILLS = ROOT / ".claude" / "skills"
SKILL_COUNT = 11


class BalancedHtmlParser(HTMLParser):
    VOID_ELEMENTS = {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }

    def __init__(self):
        super().__init__()
        self.stack = []
        self.errors = []
        self.image_labels = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if attributes.get("role") == "img":
            self.image_labels.append(attributes.get("aria-label", ""))
        if tag not in self.VOID_ELEMENTS:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack:
            self.errors.append(f"unexpected closing tag: {tag}")
            return
        expected = self.stack.pop()
        if expected != tag:
            self.errors.append(f"expected closing tag {expected}, got {tag}")


class PublicDocsTests(unittest.TestCase):
    def read(self, path: Path) -> str:
        self.assertTrue(path.is_file(), f"required public file is missing: {path}")
        return path.read_text(encoding="utf-8")

    def load_json(self, path: Path) -> dict:
        return json.loads(self.read(path))

    def test_public_manifests_publish_matching_release_versions(self):
        version = self.load_json(CLAUDE_MANIFEST)["version"]
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        self.assertEqual(self.load_json(CODEX_MANIFEST)["version"], version)

        marketplace = self.load_json(MARKETPLACE)
        plugin = next(
            item for item in marketplace["plugins"] if item["name"] == "gx-dev"
        )
        self.assertEqual(plugin["version"], version)

    def test_every_manifest_publishes_the_same_name(self):
        for path in (CLAUDE_MANIFEST, CODEX_MANIFEST, MARKETPLACE, CODEX_MARKETPLACE):
            manifest = self.load_json(path)
            names = {manifest["name"], *(item["name"] for item in manifest.get("plugins", []))}
            with self.subTest(path=path.relative_to(ROOT).as_posix()):
                self.assertEqual(names, {"gx-dev"})

    def test_installs_under_the_old_name_are_moved_to_the_new_one(self):
        marketplace = self.load_json(MARKETPLACE)
        self.assertEqual(marketplace["renames"], {"oh-my-gx": "gx-dev"})

    def test_old_prefix_is_never_offered_as_a_command(self):
        """옛 접두사로 부르면 스킬을 찾지 못한다. 새 이름과 나란히 적은 이전 안내에서만 쓴다."""
        paths = [README, INDEX, ROOT / "CLAUDE.md", ROOT / "AGENTS.md", *(ROOT / "docs").glob("*.md"), *(ROOT / "agents").glob("*.md"),
                 *(path for folder in (SKILLS, ROOT / ".claude/rules", ROOT / ".claude/hooks", ROOT / "context")
                   for path in folder.rglob("*") if path.suffix in {".md", ".json", ".sh", ".py"})]
        # 발표 자료는 그때의 이름을 남긴 기록이다.
        stale = [f"{path.relative_to(ROOT).as_posix()}:{number}" for path in paths if not path.name.startswith("tdd-presentation")
                 for number, line in enumerate(self.read(path).splitlines(), 1) if "oh-my-gx:" in line and "gx-dev:" not in line]
        self.assertEqual(stale, [])

    def test_readme_publishes_the_current_skills(self):
        readme = self.read(README)
        names = sorted(path.parent.name for path in SKILLS.glob("gx-*/SKILL.md"))
        self.assertEqual(len(names), SKILL_COUNT)
        self.assertIn(f"GX 스킬 {SKILL_COUNT}개", readme)
        for name in names:
            with self.subTest(skill=name):
                self.assertIn(f"**{name}**", readme)
        # 5.0.0에서 뺀 스킬과 그 안내서를 가리키지 않는다.
        self.assertNotIn("gx-visualize", readme)
        self.assertFalse((ROOT / "docs/gx-visualize-guide.md").exists())

    def test_github_pages_lists_the_current_skills_with_accessible_examples(self):
        page = self.read(INDEX)
        self.assertIn('id="skills"', page)
        self.assertIn(f"{SKILL_COUNT}개 전문 스킬", page)
        self.assertNotIn("gx-visualize", page)

        parser = BalancedHtmlParser()
        parser.feed(page)
        self.assertTrue(parser.image_labels, "terminal examples are expected on the page")
        self.assertTrue(all(parser.image_labels), "terminal examples need accessible labels")

    def test_github_pages_html_is_balanced_without_script_runtime(self):
        page = self.read(INDEX)
        parser = BalancedHtmlParser()
        parser.feed(page)
        parser.close()

        self.assertEqual(parser.errors, [])
        self.assertEqual(parser.stack, [])
        self.assertNotRegex(page, r"(?i)<script\b")
        self.assertNotRegex(page, r"(?i)(?:cdn\.jsdelivr\.net|unpkg\.com)/.*mermaid")


if __name__ == "__main__":
    unittest.main()
