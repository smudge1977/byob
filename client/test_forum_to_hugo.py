import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import forum_to_hugo


class ForumToHugoTests(unittest.TestCase):
    def test_slug_and_frontmatter(self):
        discussion = {
            "id": "42",
            "attributes": {
                "title": "Hello, World!",
                "createdAt": "2026-12-31T09:00:00+00:00",
            },
            "relationships": {
                "firstPost": {
                    "data": {
                        "attributes": {"contentHtml": "<p>Useful answer</p>"}
                    }
                }
            },
        }

        name, content = forum_to_hugo.discussion_page(discussion, "http://forum.test")

        self.assertEqual(name, "hello-world-42")
        self.assertIn('title = "Hello, World!"', content)
        self.assertIn("date = 2026-12-31", content)
        self.assertIn('source_url = "http://forum.test/d/42"', content)
        self.assertIn("<p>Useful answer</p>", content)

    def test_export_creates_page_tree(self):
        discussion = {
            "id": "7",
            "attributes": {
                "title": "A test",
                "createdAt": "2026-12-31T09:00:00+00:00",
            },
            "relationships": {},
        }

        with TemporaryDirectory() as tmp:
            output = Path(tmp)
            original = forum_to_hugo.fetch_discussions
            forum_to_hugo.fetch_discussions = lambda base_url, token: [discussion]
            try:
                count = forum_to_hugo.export_pages("http://forum.test", None, output)
            finally:
                forum_to_hugo.fetch_discussions = original

            self.assertEqual(count, 1)
            self.assertTrue((output / "a-test-7" / "index.md").is_file())


if __name__ == "__main__":
    unittest.main()
