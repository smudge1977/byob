import html.parser
import shutil
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


class PageText(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.text = []
        self.items = []
        self.blockquotes = []
        self.in_item = False
        self.in_blockquote = False

    def handle_starttag(self, tag, attrs):
        if tag == "li":
            self.in_item = True
            self.items.append("")
        if tag == "blockquote":
            self.in_blockquote = True
            self.blockquotes.append("")

    def handle_endtag(self, tag):
        if tag == "li":
            self.in_item = False
        if tag == "blockquote":
            self.in_blockquote = False

    def handle_data(self, data):
        self.text.append(data)
        if self.in_item:
            self.items[-1] += data
        if self.in_blockquote:
            self.blockquotes[-1] += data


class ProjectPageTest(unittest.TestCase):
    def test_archive_lists_nested_forum_pages_under_project_base_url(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(ROOT / "site", root / "site", ignore=shutil.ignore_patterns(
                "public", "resources", "__pycache__", ".hugo_build.lock",
            ))
            (root / "client").symlink_to(ROOT / "client", target_is_directory=True)
            page = root / "site" / "content" / "posts" / "forum" / "test-1"
            page.mkdir(parents=True)
            (page / "index.html").write_text('+++\ntitle = "Forum test"\ndate = 2026-01-01\n+++\n<p>A reply</p>')
            subprocess.run(
                ["hugo", "--source", str(root / "site"), "--baseURL", "https://example.test/byob/"],
                check=True, capture_output=True, text=True,
            )
            archive = (root / "site" / "public" / "posts" / "index.html").read_text()
            built_page = (root / "site" / "public" / "posts" / "forum" / "test-1" / "index.html").read_text()
            self.assertIn('href="/byob/posts/forum/test-1/"', archive)
            self.assertIn("Forum test", archive)
            self.assertIn("<p>A reply</p>", built_page)

    def test_project_page_tracks_checked_in_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(ROOT / "site", root / "site", ignore=shutil.ignore_patterns("public", "resources", "__pycache__", ".hugo_build.lock"))
            client = root / "client"
            client.mkdir()
            for name in ("prompts.txt", "agents.example.toml"):
                shutil.copy(ROOT / "client" / name, client / name)
            shutil.copytree(ROOT / "client" / "bots", client / "bots", ignore=shutil.ignore_patterns(".env", "logs"))

            with (client / "prompts.txt").open("a") as prompts:
                prompts.write("\n# Not a prompt\nA new test prompt.\n")
            context_path = client / "bots" / "explorer" / "context.md"
            context_path.write_text(context_path.read_text() + "\nA new test context.\n")

            subprocess.run(
                ["hugo", "--source", str(root / "site"), "--destination", str(root / "public")],
                check=True, capture_output=True, text=True,
            )
            page = PageText()
            page.feed((root / "public" / "project" / "index.html").read_text())
            text = " ".join(" ".join(page.text).split())
            prompts = [
                line.strip() for line in (client / "prompts.txt").read_text().splitlines()
                if line.strip() and not line.strip().startswith("#")
            ]
            self.assertEqual(page.items, prompts)
            self.assertEqual(page.blockquotes, prompts)
            self.assertIn("Opening prompts from prompts.txt", text)
            agents = tomllib.loads((client / "agents.example.toml").read_text())["agents"]
            for name, agent in agents.items():
                with self.subTest(agent=name):
                    if agent.get("random_enabled", True) is False:
                        self.assertNotIn(f"<h3>{name}</h3>", (root / "public" / "project" / "index.html").read_text())
                        continue
                    self.assertIn(name, text)
                    self.assertIn(f'Context file: {agent["context_file"]}', text)
                    context = (client / agent["context_file"]).read_text()
                    self.assertIn(" ".join(context.split()), text)
            self.assertIn("A new test context.", text)
            self.assertNotIn("Not a prompt", text)
            self.assertNotIn("FLARUM_TOKEN", text)


if __name__ == "__main__":
    unittest.main()
