import argparse
import html
import json
import os
import re
from pathlib import Path
from urllib.parse import parse_qsl, urljoin, urlsplit

import httpx
import nh3


def slugify(value: str) -> str:
    value = html.unescape(value).lower()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    return value.strip("-") or "untitled"


def escape_frontmatter(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)[1:-1]


def discussion_page(discussion: dict, posts: list[dict], public_url: str | None) -> tuple[str, str]:
    attributes = discussion["attributes"]
    discussion_id = str(discussion["id"])
    title = attributes["title"]
    created_at = attributes["createdAt"][:10]

    frontmatter = (
        "+++\n"
        f'title = "{escape_frontmatter(title)}"\n'
        f'date = {created_at}\n'
        "draft = false\n"
        f'description = "Forum discussion: {escape_frontmatter(title)}"\n'
        'topics = ["Forum"]\n'
    )
    if public_url:
        source_url = urljoin(public_url.rstrip("/") + "/", f"d/{discussion_id}")
        frontmatter += f'source_url = "{escape_frontmatter(source_url)}"\n'
    frontmatter += 'review_outcome = "Unreviewed forum export"\n+++\n'

    content = []
    for post in posts:
        attrs = post["attributes"]
        author = html.escape(post["export_author"])
        created = html.escape(attrs["createdAt"], quote=True)
        number = html.escape(str(attrs["number"]))
        content.append(
            f'<section class="forum-post" id="post-{number}">'
            f'<h2>Post {number}</h2><p>{author} · <time datetime="{created}">{created}</time></p>'
            f'{nh3.clean(attrs["contentHtml"])}</section>'
        )
    return slugify(title) + "-" + discussion_id, frontmatter + "\n" + "\n".join(content) + "\n"


def fetch_pages(client: httpx.Client, url: str, params: dict):
    seen_next_links = set()
    while True:
        response = client.get(url, params=params)
        response.raise_for_status()
        payload = response.json()
        yield payload
        next_link = (payload.get("links") or {}).get("next")
        if not next_link:
            break
        if next_link in seen_next_links:
            raise RuntimeError("Forum returned a repeated pagination link")
        seen_next_links.add(next_link)
        # Flarum's pagination links omit the API prefix; retain the API endpoint.
        params = parse_qsl(urlsplit(next_link).query, keep_blank_values=True)
        if not params:
            raise RuntimeError("Forum returned a pagination link without parameters")


def fetch_discussions(base_url: str, token: str | None) -> list[tuple[dict, list[dict]]]:
    headers = {"Accept": "application/vnd.api+json"}
    if token:
        headers["Authorization"] = f"Token {token}"

    api_url = urljoin(base_url.rstrip("/") + "/", "api/")
    discussions = []

    with httpx.Client(headers=headers, timeout=30, follow_redirects=True) as client:
        for page in fetch_pages(client, urljoin(api_url, "discussions"), {
            "sort": "-createdAt", "page[limit]": 100,
        }):
            for discussion in page["data"]:
                posts = []
                for post_page in fetch_pages(client, urljoin(api_url, "posts"), {
                    "filter[discussion]": str(discussion["id"]),
                    "include": "user", "sort": "number", "page[limit]": 100,
                }):
                    users = {
                        str(item["id"]): item["attributes"]["displayName"]
                        for item in post_page.get("included", []) if item["type"] == "users"
                    }
                    for post in post_page["data"]:
                        if post["attributes"]["contentType"] != "comment":
                            continue
                        user = post.get("relationships", {}).get("user", {}).get("data")
                        post["export_author"] = users[str(user["id"])] if user else "Deleted user"
                        posts.append(post)
                discussions.append((discussion, posts))
    return discussions


def export_pages(base_url: str, token: str | None, output: Path, public_url: str | None = None) -> int:
    pages = fetch_discussions(base_url, token)
    output.mkdir(parents=True, exist_ok=True)
    exported = 0

    for discussion, posts in pages:
        directory_name, content = discussion_page(discussion, posts, public_url)
        directory = output / directory_name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "index.html").write_text(content, encoding="utf-8")
        exported += 1
    return exported


def main() -> int:
    parser = argparse.ArgumentParser(description="Export Flarum discussions into Hugo pages")
    parser.add_argument("--base-url", default=os.getenv("BYOB_FORUM_URL", "http://127.0.0.1:8080"))
    parser.add_argument("--public-url", default=os.getenv("BYOB_FORUM_PUBLIC_URL"))
    parser.add_argument("--token", default=os.getenv("BYOB_FORUM_TOKEN"))
    parser.add_argument("--output", type=Path, default=Path("site/content/posts/forum"))
    args = parser.parse_args()

    if args.public_url:
        parsed_url = urlsplit(args.public_url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            parser.error("--public-url must be an absolute HTTP(S) URL")

    exported = export_pages(args.base_url, args.token, args.output, args.public_url)
    print(f"Exported {exported} forum discussions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
