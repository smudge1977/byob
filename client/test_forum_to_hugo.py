import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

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
            "relationships": {
                "firstPost": {"data": {"attributes": {"contentHtml": "<p>Hello</p>"}}}
            },
        }

        with TemporaryDirectory() as tmp:
            output = Path(tmp)
            with patch("forum_to_hugo.fetch_discussions", return_value=[discussion]):
                count = forum_to_hugo.export_pages("http://forum.test", None, output)

            self.assertEqual(count, 1)
            self.assertIn("<p>Hello</p>", (output / "a-test-7" / "index.html").read_text())

            (output / "hugo.toml").write_text('baseURL = "/"\n')
            layout = output / "layouts" / "_default"
            layout.mkdir(parents=True)
            (layout / "single.html").write_text("{{ .Content }}")
            content = output / "content" / "posts"
            content.mkdir(parents=True)
            (output / "a-test-7").rename(content / "a-test-7")
            subprocess.run(["hugo", "--source", str(output)], check=True, capture_output=True)
            rendered = (output / "public" / "posts" / "a-test-7" / "index.html").read_text()
            self.assertIn("<p>Hello</p>", rendered)

    def test_pagination_keeps_api_endpoint_and_uses_included_post(self):
        requests = []

        def respond(request):
            requests.append(request)
            offset = request.url.params.get("page[offset]")
            if offset is None:
                return httpx.Response(200, json={
                    "data": [{"id": "1", "relationships": {"firstPost": {
                        "data": {"type": "posts", "id": "10"}
                    }}}],
                    "included": [{"type": "posts", "id": "10",
                                  "attributes": {"contentHtml": "<p>First</p>"}}],
                    "links": {"next": "http://forum.test/discussions?page%5Boffset%5D=50"},
                })
            return httpx.Response(200, json={"data": [{"id": "2"}], "links": {}})

        with patch("forum_to_hugo.httpx.Client",
                   return_value=httpx.Client(transport=httpx.MockTransport(respond))):
            discussions = forum_to_hugo.fetch_discussions("http://forum.test", None)

        self.assertEqual([item["id"] for item in discussions], ["1", "2"])
        self.assertEqual([request.url.path for request in requests], ["/api/discussions"] * 2)
        self.assertEqual(requests[1].url.params["page[offset]"], "50")
        self.assertEqual(
            discussions[0]["relationships"]["firstPost"]["data"]["attributes"]["contentHtml"],
            "<p>First</p>",
        )

    def test_repeated_pagination_link_fails(self):
        def respond(request):
            return httpx.Response(200, json={
                "data": [], "links": {"next": "http://forum.test/discussions?page%5Boffset%5D=1"}
            })

        with patch("forum_to_hugo.httpx.Client",
                   return_value=httpx.Client(transport=httpx.MockTransport(respond))):
            with self.assertRaisesRegex(RuntimeError, "repeated pagination link"):
                forum_to_hugo.fetch_discussions("http://forum.test", None)


if __name__ == "__main__":
    unittest.main()
