#!/usr/bin/env python3
"""
Unified Blog Migration Script for haribabuthilakar.com
Supports:
  1. WordPress WXR XML export (--wp path/to/wordpress.xml)
  2. Blogger Takeout ZIP or .atom / .xml file (--blogger path/to/blogger-takeout.zip)
  3. Quora Data Export ZIP or extracted folder (--quora path/to/quora-export.zip)

Install dependencies first:
  pip install beautifulsoup4 lxml markdownify requests python-dateutil
"""

import argparse
import hashlib
import mimetypes
import os
import re
import shutil
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlparse

import requests
from bs4 import BeautifulSoup
from dateutil import parser as date_parser
from markdownify import markdownify as md

POSTS_DIR = Path("src/content/posts")
IMAGES_DIR = Path("public/images")
EXCLUDED_SLUGS = {"home", "sample-page"}


def slugify(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[\s_-]+", "-", text)
    return text.strip("-") or "untitled"


def detect_image_extension(data: bytes, fallback: str = ".jpg") -> str:
    """Detects true image format from magic bytes (crucial for extensionless Quora image files)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if b"<svg" in data[:300].lower():
        return ".svg"
    return fallback


def copy_local_image(src_path: Path, prefix: str) -> str | None:
    """Copies a local image (even without a file extension), infers its real extension, and returns /images/..."""
    if not src_path.exists() or not src_path.is_file():
        return None

    data = src_path.read_bytes()
    orig_ext = src_path.suffix.lower()
    if orig_ext not in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg"}:
        orig_ext = ""
    ext = detect_image_extension(data, fallback=orig_ext or ".jpg")

    digest = hashlib.sha256(data).hexdigest()[:12]
    filename = f"{prefix}-{digest}{ext}"
    dest = IMAGES_DIR / filename

    if not dest.exists():
        dest.write_bytes(data)
        print(f"  [IMG-LOCAL] Copied {src_path.name} -> {filename}")

    return f"/images/{filename}"


def download_image(url: str, prefix: str, base_dir: Path | None = None) -> str:
    """Resolves local relative images (like Quora's extensionless images/ files) or downloads remote URLs."""
    if not url or url.startswith("data:"):
        return url

    # Handle relative local paths inside an extracted export (e.g., images/abc123def)
    parsed = urlparse(url)
    if not parsed.scheme and not url.startswith("//") and base_dir is not None:
        rel_clean = unquote(parsed.path).lstrip("./").lstrip("/")
        candidate = (base_dir / rel_clean).resolve()
        if candidate.exists() and candidate.is_file():
            local_url = copy_local_image(candidate, prefix)
            if local_url:
                return local_url

        # Fallback: search by basename inside base_dir/images/ if nested differently
        basename = Path(rel_clean).name
        if basename:
            for match in base_dir.rglob(basename):
                if match.is_file():
                    local_url = copy_local_image(match, prefix)
                    if local_url:
                        return local_url

    if url.startswith("//"):
        url = "https:" + url

    if not url.startswith(("http://", "https://")):
        return url

    orig_ext = os.path.splitext(parsed.path)[1].lower()
    if orig_ext not in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg"}:
        orig_ext = ""

    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]

    # Check if already downloaded with any known extension
    for existing_ext in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg"):
        existing = IMAGES_DIR / f"{prefix}-{digest}{existing_ext}"
        if existing.exists():
            return f"/images/{existing.name}"

    try:
        resp = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()
        data = resp.content
        content_type = resp.headers.get("Content-Type", "").split(";")[0].strip()
        guessed_ext = mimetypes.guess_extension(content_type) or ""
        if guessed_ext == ".jpe":
            guessed_ext = ".jpg"
        ext = detect_image_extension(data, fallback=orig_ext or guessed_ext or ".jpg")
        filename = f"{prefix}-{digest}{ext}"
        dest = IMAGES_DIR / filename
        dest.write_bytes(data)
        print(f"  [IMG-DL] Downloaded {filename}")
        return f"/images/{filename}"
    except Exception as exc:
        print(f"  [WARN] Failed to fetch {url}: {exc}")
        return url


def process_html_images(
    html: str, prefix: str, base_dir: Path | None = None
) -> tuple[str, str | None]:
    """Rewrites all <img> src attributes to /images/... and returns (updated_html, first_image)."""
    soup = BeautifulSoup(html or "", "lxml")
    first_img = None

    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src") or img.get("data-original")
        if not src:
            continue
        local_path = download_image(src, prefix, base_dir=base_dir)
        img["src"] = local_path
        for attr in ("srcset", "sizes", "data-src", "data-original", "loading"):
            if img.has_attr(attr):
                del img[attr]
        if first_img is None and local_path.startswith("/images/"):
            first_img = local_path

    return str(soup), first_img


def make_excerpt(markdown_text: str, max_len: int = 180) -> str:
    plain = re.sub(r"!\[.*?\]\(.*?\)", "", markdown_text)
    plain = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", plain)
    plain = re.sub(r"[#>*_`~\-]+", " ", plain)
    plain = re.sub(r"\s+", " ", plain).strip()
    if len(plain) <= max_len:
        return plain
    return plain[:max_len].rsplit(" ", 1)[0] + "..."


def yaml_escape(val: str) -> str:
    return val.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").strip()


def write_post(
    slug: str,
    title: str,
    pub_date: str,
    category: str,
    source: str,
    body_md: str,
    hero_image: str | None = None,
):
    if slug in EXCLUDED_SLUGS:
        return

    POSTS_DIR.mkdir(parents=True, exist_ok=True)
    excerpt = make_excerpt(body_md)
    hero_line = f'heroImage: "{hero_image}"\n' if hero_image else ""

    frontmatter = (
        "---\n"
        f'title: "{yaml_escape(title)}"\n'
        f'description: "{yaml_escape(excerpt)}"\n'
        f'pubDate: "{pub_date}"\n'
        f'category: "{yaml_escape(category)}"\n'
        f"{hero_line}"
        f'source: "{source}"\n'
        "draft: false\n"
        "---\n\n"
    )

    out_file = POSTS_DIR / f"{slug}.md"
    if out_file.exists():
        # Avoid silent overwrite if two sources share a slug
        out_file = POSTS_DIR / f"{slug}-{source}.md"

    out_file.write_text(frontmatter + body_md.strip() + "\n", encoding="utf-8")
    print(f"[OK] ({source}) {out_file}")


def extract_if_zip(input_path: Path, temp_root: Path) -> Path:
    """Extracts a .zip archive into a temporary directory and returns the extracted root."""
    if input_path.is_file() and input_path.suffix.lower() == ".zip":
        dest = temp_root / input_path.stem
        dest.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(input_path, "r") as zf:
            zf.extractall(dest)
        return dest
    return input_path


def migrate_wordpress(xml_path: Path):
    print(f"\n--- Migrating WordPress XML: {xml_path} ---")
    tree = ET.parse(xml_path)
    root = tree.getroot()
    ns = {
        "wp": "http://wordpress.org/export/1.2/",
        "content": "http://purl.org/rss/1.0/modules/content/",
    }

    attachments: dict[str, str] = {}
    for item in root.findall("./channel/item"):
        post_type = item.findtext("wp:post_type", default="", namespaces=ns)
        if post_type == "attachment":
            att_id = item.findtext("wp:post_id", default="", namespaces=ns)
            att_url = item.findtext("wp:attachment_url", default="", namespaces=ns)
            if att_id and att_url:
                attachments[att_id] = att_url

    for item in root.findall("./channel/item"):
        post_type = item.findtext("wp:post_type", default="", namespaces=ns)
        status = item.findtext("wp:status", default="", namespaces=ns)
        if post_type != "post" or status != "publish":
            continue

        title = item.findtext("title", default="Untitled").strip()
        slug = item.findtext("wp:post_name", default="", namespaces=ns).strip() or slugify(title)
        raw_date = item.findtext("wp:post_date", default="", namespaces=ns) or item.findtext("pubDate", default="")
        pub_date = date_parser.parse(raw_date).strftime("%Y-%m-%d")

        category = "Life"
        for cat in item.findall("category"):
            if cat.attrib.get("domain") == "category" and cat.text:
                if cat.text.lower() != "uncategorized":
                    category = cat.text.strip().title()
                    break

        hero_url = None
        for meta in item.findall("wp:postmeta", namespaces=ns):
            if meta.findtext("wp:meta_key", default="", namespaces=ns) == "_thumbnail_id":
                thumb_id = meta.findtext("wp:meta_value", default="", namespaces=ns)
                hero_url = attachments.get(thumb_id)
                break

        raw_html = item.findtext("content:encoded", default="", namespaces=ns)
        clean_html, first_inline_img = process_html_images(raw_html, f"wp-{slug[:20]}")
        hero_local = download_image(hero_url, f"wp-hero-{slug[:20]}") if hero_url else first_inline_img

        body_md = md(clean_html, heading_style="ATX")
        write_post(slug, title, pub_date, category, "wordpress", body_md, hero_local)


def migrate_blogger(blogger_input: Path, temp_root: Path):
    print(f"\n--- Migrating Blogger Export: {blogger_input} ---")
    resolved = extract_if_zip(blogger_input, temp_root)

    if resolved.is_dir():
        feed_files = list(resolved.rglob("*.atom")) + list(resolved.rglob("*.xml"))
        if not feed_files:
            print(f"  [ERR] No .atom or .xml feed found inside {blogger_input}")
            return
        # Prefer feed.atom if multiple XML/Atom files exist in Google Takeout
        feed_files.sort(key=lambda p: (p.name != "feed.atom", len(str(p))))
        feed_path = feed_files[0]
        base_dir = feed_path.parent
    else:
        feed_path = resolved
        base_dir = feed_path.parent

    print(f"  Using Blogger feed: {feed_path}")
    tree = ET.parse(feed_path)
    root = tree.getroot()
    ns = {"atom": "http://www.w3.org/2005/Atom"}

    for entry in root.findall("atom:entry", ns):
        is_post = False
        category = "Life"

        # Standard Blogger XML uses <category scheme="...#kind" term="...#post">
        # Google Takeout .atom uses <blogger:type>POST</blogger:type> and <blogger:status>LIVE</blogger:status>
        blogger_type = entry.findtext("{http://schemas.google.com/blogger/2018}type", default="").upper()
        blogger_status = entry.findtext("{http://schemas.google.com/blogger/2018}status", default="").upper()

        if blogger_type:
            if blogger_type != "POST" or (blogger_status and blogger_status != "LIVE"):
                continue
            is_post = True

        for cat in entry.findall("atom:category", ns):
            scheme = cat.attrib.get("scheme", "")
            term = cat.attrib.get("term", "")
            if scheme == "http://schemas.google.com/g/2005#kind" and term.endswith("#post"):
                is_post = True
            elif (scheme == "http://www.blogger.com/atom/ns#" or not scheme) and term:
                if not term.startswith("http"):
                    category = term.strip().title()

        if not is_post:
            continue

        control = entry.find("{http://purl.org/atom/app#}control")
        if control is not None:
            draft = control.find("{http://purl.org/atom/app#}draft")
            if draft is not None and draft.text == "yes":
                continue

        title = entry.findtext("atom:title", default="Untitled", namespaces=ns).strip()
        published = entry.findtext("atom:published", default="", namespaces=ns)
        pub_date = date_parser.parse(published).strftime("%Y-%m-%d")

        slug = slugify(title)
        # Check Google Takeout <blogger:filename> first, then <link rel="alternate">
        blogger_filename = entry.findtext("{http://schemas.google.com/blogger/2018}filename", default="").strip()
        if blogger_filename:
            candidate = os.path.splitext(os.path.basename(blogger_filename))[0]
            if candidate:
                slug = slugify(candidate)
        else:
            for link in entry.findall("atom:link", ns):
                if link.attrib.get("rel") == "alternate" and link.attrib.get("href"):
                    href_path = urlparse(link.attrib["href"]).path
                    candidate = os.path.splitext(os.path.basename(href_path))[0]
                    if candidate:
                        slug = slugify(candidate)
                    break

        raw_html = entry.findtext("atom:content", default="", namespaces=ns)
        clean_html, first_img = process_html_images(
            raw_html, f"blogger-{slug[:20]}", base_dir=base_dir
        )
        body_md = md(clean_html, heading_style="ATX")
        write_post(slug, title, pub_date, category, "blogger", body_md, first_img)


def migrate_quora(quora_input: Path, temp_root: Path):
    print(f"\n--- Migrating Quora Export: {quora_input} ---")
    resolved = extract_if_zip(quora_input, temp_root)

    if resolved.is_dir():
        index_candidates = list(resolved.rglob("index.html"))
        if index_candidates:
            index_candidates.sort(key=lambda p: len(str(p)))
            html_files = [index_candidates[0]]
        else:
            html_files = list(resolved.rglob("*.html"))
    else:
        html_files = [resolved]

    if not html_files:
        print(f"  [ERR] No index.html found inside {quora_input}")
        return

    for html_file in html_files:
        base_dir = html_file.parent
        print(f"  Parsing Quora HTML: {html_file} (assets root: {base_dir})")
        soup = BeautifulSoup(html_file.read_text(encoding="utf-8", errors="ignore"), "lxml")

        # Quora GDPR exports list answers inside container divs/articles or <li> blocks in index.html
        answer_blocks = soup.select(
            ".answer_item, .pagedlist_item, .quora-answer, article, li"
        )
        # Filter to blocks that actually look like full answers (have a heading/link + substantial text)
        filtered_blocks = [
            b for b in answer_blocks
            if b.find(["h1", "h2", "h3", "h4", "strong", "a"]) and len(b.get_text(strip=True)) > 80
        ]
        if not filtered_blocks:
            filtered_blocks = [soup]

        seen_titles: set[str] = set()
        for idx, block in enumerate(filtered_blocks):
            title_el = block.find(["h1", "h2", "h3", "h4"]) or block.find("a")
            if not title_el:
                continue
            title = title_el.get_text(" ", strip=True)
            if len(title) < 8 or title in seen_titles:
                continue
            seen_titles.add(title)

            text_blob = block.get_text(" ", strip=True)
            date_match = re.search(
                r"(?:Answered|Updated|Written|Created)\s+([A-Z][a-z]{2,8}\s+\d{1,2},\s+\d{4})",
                text_blob,
            )
            if not date_match:
                # Also match standalone dates like "Oct 14, 2021" or "14 Oct 2021" or "2021-10-14"
                date_match = re.search(
                    r"(\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},\s+\d{4}\b|\b\d{4}-\d{2}-\d{2}\b)",
                    text_blob,
                )

            if date_match:
                pub_date = date_parser.parse(date_match.group(1)).strftime("%Y-%m-%d")
            else:
                time_el = block.find("time")
                if time_el and time_el.get("datetime"):
                    pub_date = date_parser.parse(time_el["datetime"]).strftime("%Y-%m-%d")
                else:
                    pub_date = "2020-01-01"

            slug = slugify(title)[:70]
            clean_html, first_img = process_html_images(
                str(block), f"quora-{slug[:16]}-{idx}", base_dir=base_dir
            )
            body_md = md(clean_html, heading_style="ATX")

            # Strip repeated title line and metadata line from top of converted markdown
            body_md = re.sub(r"^#+\s*" + re.escape(title) + r"\s*", "", body_md).strip()
            body_md = re.sub(
                r"^(?:Answered|Updated|Written)\s+[A-Z][a-z]{2,8}\s+\d{1,2},\s+\d{4}\s*",
                "",
                body_md,
            ).strip()

            if len(body_md) < 20:
                continue

            write_post(slug, title, pub_date, "Quora", "quora", body_md, first_img)


def main():
    parser = argparse.ArgumentParser(description="Migrate WP, Blogger, and Quora to Astro Markdown")
    parser.add_argument("--wp", type=Path, help="Path to WordPress WXR XML export")
    parser.add_argument("--blogger", type=Path, help="Path to Blogger Takeout ZIP or .atom/.xml file")
    parser.add_argument("--quora", type=Path, help="Path to Quora export ZIP or extracted directory")
    args = parser.parse_args()

    IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    POSTS_DIR.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        temp_root = Path(tmp)
        if args.wp:
            migrate_wordpress(args.wp)
        if args.blogger:
            migrate_blogger(args.blogger, temp_root)
        if args.quora:
            migrate_quora(args.quora, temp_root)

    print("\nMigration complete! Run `npm run dev` to preview locally.")


if __name__ == "__main__":
    main()
