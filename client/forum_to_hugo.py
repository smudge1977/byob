import argparse
import html
import os
import re
from pathlib import Path
from urllib.parse import parse_qsl, urljoin, urlsplit

import httpx


def slugify(value: str) -> str:
    value = html.unescape(value).lower()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    return value.strip("-") or "untitled"


def escape_frontmatter(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def discussion_page(discussion: dict, base_url: str) -> tuple[str, str]:
    attributes = discussion["attributes"]
    discussion_id = str(discussion["id"])
    title = attributes["title"]
    created_at = attributes["createdAt"][:10]
    source_url = urljoin(base_url.rstrip("/") + "/", f"d/{discussion_id}")

    content_html = discussion["relationships"]["firstPost"]["data"]["attributes"]["contentHtml"]

    frontmatter = (
        "+++\n"
        f'title = "{escape_frontmatter(title)}"\n'
        f'date = {created_at}\n'
        "draft = false\n"
        f'description = "Forum discussion: {escape_frontmatter(title)}"\n'
        'topics = ["Forum"]\n'
        f'source_url = "{escape_frontmatter(source_url)}"\n'
        f'review_outcome = "Exported from discussion #{escape_frontmatter(discussion_id)}"\n'
        "+++\n"
    )
    return slugify(title) + "-" + discussion_id, frontmatter + "\n" + content_html + "\n"


def fetch_discussions(base_url: str, token: str | None) -> list[dict]:
    headers = {"Accept": "application/vnd.api+json"}
    if token:
        headers["Authorization"] = f"Token {token}"

    discussions = []
    url = urljoin(base_url.rstrip("/") + "/", "api/discussions")
    params = {"include": "firstPost", "sort": "-createdAt", "page[limit]": 100}
    seen_next_links = set()

    with httpx.Client(headers=headers, timeout=30, follow_redirects=True) as client:
        while url:
            response = client.get(url, params=params)
            response.raise_for_status()
            payload = response.json()
            included = {
                (resource["type"], str(resource["id"])): resource
                for resource in payload.get("included", [])
            }
            for discussion in payload.get("data", []):
                first_post = discussion.get("relationships", {}).get("firstPost", {}).get("data")
                if isinstance(first_post, dict):
                    resource = included.get((first_post["type"], str(first_post["id"])))
                    if resource:
                        discussion["relationships"]["firstPost"]["data"] = resource
                discussions.append(discussion)
            next_link = payload.get("links", {}).get("next")
            if not next_link:
                break
            if next_link in seen_next_links:
                raise RuntimeError("Forum returned a repeated pagination link")
            seen_next_links.add(next_link)
            # Flarum's pagination links omit the API prefix; retain the API endpoint.
            params = parse_qsl(urlsplit(next_link).query, keep_blank_values=True)
            if not params:
                raise RuntimeError("Forum returned a pagination link without parameters")
    return discussions


def export_pages(base_url: str, token: str | None, output: Path) -> int:
    pages = fetch_discussions(base_url, token)
    output.mkdir(parents=True, exist_ok=True)
    exported = 0

    for discussion in pages:
        directory_name, content = discussion_page(discussion, base_url)
        directory = output / directory_name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "index.html").write_text(content, encoding="utf-8")
        exported += 1
    return exported


def main() -> int:
    parser = argparse.ArgumentParser(description="Export Flarum discussions into Hugo pages")
    parser.add_argument("--base-url", default=os.getenv("BYOB_FORUM_URL", "http://127.0.0.1:8080"))
    parser.add_argument("--token", default=os.getenv("BYOB_FORUM_TOKEN"))
    parser.add_argument("--output", type=Path, default=Path("site/content/posts/forum"))
    args = parser.parse_args()

    exported = export_pages(args.base_url, args.token, args.output)
    print(f"Exported {exported} forum discussions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
