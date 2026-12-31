import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

import forum_to_hugo


def discussion(identifier="42", title="Hello, World!"):
    return {
        "id": identifier,
        "attributes": {"title": title, "createdAt": "2026-12-31T09:00:00+00:00"},
    }


def post(number, content, user_id=None):
    return {
        "attributes": {
            "number": number,
            "contentType": "comment",
            "contentHtml": content,
            "createdAt": "2026-12-31T09:00:00+00:00",
        },
        "relationships": {"user": {"data": {"type": "users", "id": user_id} if user_id else None}},
    }


class ForumToHugoTests(unittest.TestCase):
    def test_discussion_page_includes_all_posts_and_escapes_author(self):
        posts = [
            post(1, '<p>First post<script>alert(1)</script><img src="https://forum.test/a.png" onerror="alert(1)"></p>'),
            post(2, '<p>A reply <a href="javascript:alert(1)">unsafe link</a></p>'),
        ]
        posts[0]["export_author"] = "<author>"
        posts[1]["export_author"] = "Second"
        name, content = forum_to_hugo.discussion_page(discussion(), posts, "https://forum.test")

        self.assertEqual(name, "hello-world-42")
        self.assertIn('source_url = "https://forum.test/d/42"', content)
        self.assertIn('review_outcome = "Unreviewed forum export"', content)
        self.assertIn("&lt;author&gt;", content)
        self.assertIn("<p>First post", content)
        self.assertIn("A reply", content)
        self.assertIn('src="https://forum.test/a.png"', content)
        self.assertNotIn("<script", content)
        self.assertNotIn("onerror", content)
        self.assertNotIn("javascript:", content)

    def test_export_creates_renderable_html_without_internal_source_url(self):
        item = post(1, "<p>Hello</p>")
        item["export_author"] = "Author"
        with TemporaryDirectory() as tmp:
            output = Path(tmp)
            with patch("forum_to_hugo.fetch_discussions", return_value=[(discussion("7", "A test"), [item])]):
                count = forum_to_hugo.export_pages("http://127.0.0.1:8080", None, output)

            page = output / "a-test-7" / "index.html"
            self.assertEqual(count, 1)
            self.assertNotIn("source_url", page.read_text())
            (output / "hugo.toml").write_text('baseURL = "/"\n')
            layout = output / "layouts" / "_default"
            layout.mkdir(parents=True)
            (layout / "single.html").write_text("{{ .Content }}")
            content = output / "content" / "posts"
            content.mkdir(parents=True)
            page.parent.rename(content / "a-test-7")
            subprocess.run(["hugo", "--source", str(output)], check=True, capture_output=True)
            rendered = (output / "public" / "posts" / "a-test-7" / "index.html").read_text()
            self.assertIn("<p>Hello</p>", rendered)

    def test_paginates_discussions_and_replies_on_api_endpoints(self):
        requests = []

        def respond(request):
            requests.append(request)
            offset = request.url.params.get("page[offset]")
            if request.url.path == "/api/discussions":
                data = [discussion("1")] if offset is None else [discussion("2")]
                links = {"next": "http://forum.test/discussions?page%5Boffset%5D=50"} if offset is None else {}
                return httpx.Response(200, json={"data": data, "links": links})
            self.assertEqual(request.url.path, "/api/posts")
            identifier = request.url.params["filter[discussion]"]
            if identifier == "1" and offset is None:
                return httpx.Response(200, json={
                    "data": [post(1, "<p>First</p>", "10")],
                    "included": [{"type": "users", "id": "10", "attributes": {"displayName": "Alice"}}],
                    "links": {"next": "http://forum.test/posts?filter%5Bdiscussion%5D=1&page%5Boffset%5D=50"},
                })
            data = [post(2, "<p>Reply</p>")] if identifier == "1" else [post(1, "<p>Other</p>")]
            return httpx.Response(200, json={"data": data, "links": []})

        with patch("forum_to_hugo.httpx.Client",
                   return_value=httpx.Client(transport=httpx.MockTransport(respond))):
            results = forum_to_hugo.fetch_discussions("http://forum.test", None)

        self.assertEqual([item["id"] for item, _ in results], ["1", "2"])
        self.assertEqual([item["attributes"]["number"] for item in results[0][1]], [1, 2])
        self.assertEqual([item["export_author"] for item in results[0][1]], ["Alice", "Deleted user"])
        self.assertTrue(all(request.url.path.startswith("/api/") for request in requests))
        self.assertTrue(all("authorization" not in request.headers for request in requests))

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
