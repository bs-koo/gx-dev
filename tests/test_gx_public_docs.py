import json
import unittest
from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CLAUDE_MANIFEST = ROOT / ".claude-plugin" / "plugin.json"
CODEX_MANIFEST = ROOT / ".codex-plugin" / "plugin.json"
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
            item for item in marketplace["plugins"] if item["name"] == "oh-my-gx"
        )
        self.assertEqual(plugin["version"], version)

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
