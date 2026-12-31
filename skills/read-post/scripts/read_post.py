#!/usr/bin/env python3
"""read_post.py - Fetch X (Twitter) posts/articles/replies and WeChat Official Account articles as clean Markdown with full images.

Zero external dependencies (Python 3 standard library only).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime
import hashlib
import html
import http.client
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

UA_BROWSER = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
UA_WECHAT = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 "
    "MicroMessenger/8.0.50(0x18003237) NetType/WIFI Language/zh_CN"
)

CONTENT_TYPE_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
    "image/avif": ".avif",
}


def http_get(url: str, headers: dict[str, str] | None = None, timeout: int = 20) -> tuple[bytes, dict[str, str]]:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Expected an HTTP(S) URL")
    req = urllib.request.Request(url, headers=headers or {"User-Agent": UA_BROWSER})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        return data, hdrs


def infer_ext(url: str, content_type: str = "") -> str:
    ct = content_type.split(";")[0].strip().lower()
    if ct in CONTENT_TYPE_EXT:
        return CONTENT_TYPE_EXT[ct]
    parsed = urllib.parse.urlparse(url)
    qs = urllib.parse.parse_qs(parsed.query)
    if qs.get("wx_fmt"):
        fmt = qs["wx_fmt"][0].lower()
        if fmt in ("jpeg", "jpg", "png", "webp", "gif", "svg"):
            return ".jpg" if fmt == "jpeg" else f".{fmt}"
    if qs.get("format"):
        fmt = qs["format"][0].lower()
        if fmt in ("jpeg", "jpg", "png", "webp", "gif"):
            return ".jpg" if fmt == "jpeg" else f".{fmt}"
    path_ext = Path(parsed.path).suffix.lower()
    if path_ext in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".avif"):
        return ".jpg" if path_ext == ".jpeg" else path_ext
    return ".jpg"


def download_images(urls: list[str], img_dir: Path, referer: str | None = None) -> dict[str, str]:
    """Download unique image URLs into img_dir and return {url: filename}."""
    unique_urls = list(dict.fromkeys(u for u in urls if u))
    if not unique_urls:
        return {}
    img_dir.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": UA_WECHAT if referer and "weixin" in referer else UA_BROWSER}
    if referer:
        headers["Referer"] = referer

    results: dict[str, str] = {}

    def _fetch_one(idx: int, u: str) -> tuple[str, str | None]:
        try:
            data, hdrs = http_get(u, headers=headers, timeout=20)
            ext = infer_ext(u, hdrs.get("content-type", ""))
            h = hashlib.sha1(u.encode("utf-8")).hexdigest()[:8]
            fname = f"img-{idx:02d}-{h}{ext}"
            (img_dir / fname).write_bytes(data)
            return u, fname
        except (OSError, ValueError, http.client.HTTPException) as exc:
            print(f"[warn] image download failed ({u}): {exc}", file=sys.stderr)
            return u, None

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(_fetch_one, i + 1, u) for i, u in enumerate(unique_urls)]
        for fut in concurrent.futures.as_completed(futs):
            u, fname = fut.result()
            if fname:
                results[u] = fname
    return results


# ---------------------------------------------------------------------------
# X / Twitter (public FxEmbed API v2)
# ---------------------------------------------------------------------------

X_URL_RE = re.compile(
    r"https?://(?:(?:www|mobile|m)\.)?(?:x|twitter|fixupx|fxtwitter|vxtwitter)\.com/"
    r"([a-z0-9_]+|i/web)/status(?:es)?/([0-9]+)(?:[/?#].*)?",
    re.IGNORECASE | re.ASCII,
)


def parse_x_url(url: str) -> tuple[str, str] | None:
    m = X_URL_RE.fullmatch(url)
    if m:
        return m.group(1), m.group(2)
    return None


class FxUnavailable(RuntimeError):
    """An access restriction or rate limit applies to the entire request."""


def fx_page(kind: str, status_id: str, cursor: str = "") -> dict[str, Any]:
    # Never forward the share URL, tracking parameters, or browser credentials.
    url = f"https://api.fxtwitter.com/2/{kind}/{status_id}"
    if cursor:
        url += "?" + urllib.parse.urlencode({"cursor": cursor})
    try:
        raw, _ = http_get(url, headers={"User-Agent": "read-post/2", "Accept": "application/json"}, timeout=12)
        data = json.loads(raw)
    except urllib.error.HTTPError as exc:
        data = {"code": exc.code}
        exc.close()
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise RuntimeError(f"FxEmbed {kind} failed ({type(exc).__name__})") from exc
    if not isinstance(data, dict) or data.get("code") != 200:
        code = data.get("code") if isinstance(data, dict) else None
        error = FxUnavailable if code in (401, 403, 404, 410, 429) else RuntimeError
        raise error(f"FxEmbed {kind} response code={code if isinstance(code, int) else 'invalid'}")
    post = data.get("status")
    if not isinstance(post, dict) or str(post.get("id")) != status_id:
        raise RuntimeError(f"FxEmbed {kind} missing or mismatched post")
    if not any(post.get(field) for field in ("text", "media", "quote", "article")):
        raise RuntimeError(f"FxEmbed {kind} missing post content")
    return data


def render_x_article(art: dict[str, Any], image_urls: list[str]) -> str:
    lines: list[str] = []
    title = art.get("title") or "Untitled X Article"
    lines.append(f"## {title}")
    lines.append("")

    # Cover image
    cover = art.get("cover_media") or {}
    cover_url = (cover.get("media_info") or {}).get("original_img_url")
    if cover_url:
        image_urls.append(cover_url)
        lines.append(f"![Cover]({cover_url})")
        lines.append("")

    # Build media_id -> url map from media_entities
    media_map: dict[str, str] = {}
    for me in art.get("media_entities") or []:
        mid = str(me.get("media_id") or "")
        murl = (me.get("media_info") or {}).get("original_img_url")
        if mid and murl:
            media_map[mid] = murl

    content = art.get("content") or {}
    em_raw = content.get("entityMap") or {}
    if isinstance(em_raw, list):
        em = {str(item["key"]): item["value"] for item in em_raw if "key" in item and "value" in item}
    else:
        em = {str(k): v for k, v in em_raw.items()}

    ol_counter = 0
    for block in content.get("blocks") or []:
        btype = block.get("type", "unstyled")
        txt = block.get("text", "")

        if btype != "ordered-list-item":
            ol_counter = 0

        if btype == "header-one":
            lines.append(f"## {txt}")
            lines.append("")
        elif btype == "header-two":
            lines.append(f"### {txt}")
            lines.append("")
        elif btype == "header-three":
            lines.append(f"#### {txt}")
            lines.append("")
        elif btype == "unordered-list-item":
            lines.append(f"- {txt}")
        elif btype == "ordered-list-item":
            ol_counter += 1
            lines.append(f"{ol_counter}. {txt}")
        elif btype == "blockquote":
            lines.append(f"> {txt}")
            lines.append("")
        elif btype == "code-block":
            lines.append("```")
            lines.append(txt)
            lines.append("```")
            lines.append("")
        elif btype == "atomic":
            for er in block.get("entityRanges") or []:
                ent = em.get(str(er.get("key")), {})
                etype = ent.get("type", "")
                edata = ent.get("data") or {}
                if etype == "MARKDOWN":
                    md = (edata.get("markdown") or "").strip()
                    if md:
                        lines.append(md)
                        lines.append("")
                elif etype == "MEDIA":
                    caption = (edata.get("caption") or "").strip()
                    for mi in edata.get("mediaItems") or []:
                        mid = str(mi.get("mediaId") or "")
                        murl = media_map.get(mid)
                        if murl:
                            image_urls.append(murl)
                            lines.append(f"![{caption or 'Image'}]({murl})")
                            if caption:
                                lines.append(f"*{caption}*")
                            lines.append("")
                elif etype == "TWEET":
                    tid = edata.get("tweetId")
                    if tid:
                        lines.append(f"> Embedded Tweet: https://x.com/i/status/{tid}")
                        lines.append("")
                elif etype == "DIVIDER":
                    lines.append("---")
                    lines.append("")
        else:
            if txt.strip():
                lines.append(txt)
                lines.append("")

    return "\n".join(lines).strip()


def render_single_tweet(tweet: dict[str, Any], image_urls: list[str], heading: str | None = None) -> str:
    lines: list[str] = []
    author = tweet.get("author") or {}
    name = author.get("name") or ""
    handle = author.get("screen_name") or ""
    if heading:
        lines.append(heading)
        lines.append("")
    else:
        lines.append(f"# {name} (@{handle})")
        lines.append("")

    lines.append(f"- **URL**: {tweet.get('url') or 'https://x.com/i/status/' + str(tweet['id'])}")
    if tweet.get("created_at"):
        lines.append(f"- **Published**: {tweet['created_at']}")
    counts = {
        "likes": tweet.get("likes"),
        "retweets": tweet.get("reposts", tweet.get("retweets")),
        "replies": tweet.get("replies"),
        "bookmarks": tweet.get("bookmarks"),
        "views": tweet.get("views"),
    }
    stats = " · ".join(f"{value} {key}" for key, value in counts.items() if value is not None)
    if stats:
        lines.append(f"- **Stats**: {stats}")
    lines.append("")

    text = (tweet.get("text") or "").strip()
    if text:
        lines.append(text)
        lines.append("")

    # Attached media (photos / videos)
    media = tweet.get("media") or {}
    for idx, photo in enumerate(media.get("photos") or [], 1):
        purl = photo.get("url")
        if purl:
            image_urls.append(purl)
            alt = (photo.get("altText") or photo.get("alt_text") or f"Photo {idx}").replace("\n", " ")
            lines.append(f"![{alt}]({purl})")
            lines.append("")
    for idx, vid in enumerate(media.get("videos") or [], 1):
        thumb = vid.get("thumbnail_url")
        vurl = vid.get("url")
        if thumb:
            image_urls.append(thumb)
            lines.append(f"![Video {idx} thumbnail]({thumb})")
        if vurl:
            lines.append(f"- Video {idx}: {vurl}")
        lines.append("")

    # X Article
    if tweet.get("article"):
        lines.append("---")
        lines.append("")
        lines.append(render_x_article(tweet["article"], image_urls))
        lines.append("")

    # Quoted tweet
    quote = tweet.get("quote")
    if quote:
        qa = quote.get("author") or {}
        lines.append("---")
        lines.append(f"### Quoted Post: {qa.get('name', '')} (@{qa.get('screen_name', '')})")
        lines.append(f"- **URL**: {quote.get('url', '')}")
        lines.append("")
        for qline in (quote.get("text") or "").splitlines():
            lines.append(f"> {qline}")
        lines.append("")
        qmedia = quote.get("media") or {}
        for idx, photo in enumerate(qmedia.get("photos") or [], 1):
            purl = photo.get("url")
            if purl:
                image_urls.append(purl)
                lines.append(f"![Quoted Photo {idx}]({purl})")
                lines.append("")

    return "\n".join(lines).strip()


def x_thread(data: dict[str, Any], notes: list[str]) -> list[dict[str, Any]]:
    # The API may repeat the target in the unrolled thread. Keep its full status.
    target = data["status"]
    target_id = str(target["id"])
    items = data.get("thread")
    if not isinstance(items, list):
        if not notes:
            notes.append("Thread unavailable")
        return [target]

    def parent_id(item: dict[str, Any]) -> str:
        parent = item.get("replying_to")
        return str(parent.get("status") or "") if isinstance(parent, dict) else ""

    posts = {str(item["id"]): item for item in items if isinstance(item, dict) and item.get("id")}
    order = list(posts)
    if target_id not in posts:
        parent = parent_id(target)
        fallback = order.index(parent) + 1 if parent in posts else len(order)
        position = next((i for i, key in enumerate(order) if parent_id(posts[key]) == target_id), fallback)
        order.insert(position, target_id)
    posts[target_id] = target
    if any(parent and parent not in posts for parent in map(parent_id, posts.values())):
        notes.append("Thread is missing a parent post")
    return [posts[key] for key in order]


def x_replies(data: dict[str, Any], limit: int, notes: list[str]) -> list[dict[str, Any]]:
    status_id = str(data["status"]["id"])
    replies: dict[str, dict[str, Any]] = {}
    cursors: set[str] = set()
    while True:
        items = data.get("replies")
        if not isinstance(items, list):
            notes.append("Reply list unavailable")
            break
        for item in items:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            key = str(item["id"])
            if key != status_id:
                replies[key] = item
            if len(replies) >= limit:
                return list(replies.values())
        page_cursor = data.get("cursor") or {}
        if not isinstance(page_cursor, dict):
            notes.append("Invalid reply cursor")
            break
        cursor = page_cursor.get("bottom")
        if not cursor or not items:
            if not replies and (items or data["status"].get("replies") != 0):
                notes.append("No visible replies returned, count unconfirmed")
            break
        if not isinstance(cursor, str) or cursor in cursors or len(cursors) >= 4:
            notes.append("Reply pagination stopped early")
            break
        cursors.add(cursor)
        try:
            data = fx_page("conversation", status_id, cursor)
        except RuntimeError as exc:
            notes.append(f"Partial replies ({exc})")
            break
    return list(replies.values())


def handle_x(url: str, include_thread: bool, include_replies: bool, max_replies: int) -> tuple[str, list[str], str]:
    parsed = parse_x_url(url)
    if not parsed:
        raise ValueError("Unrecognized X/Twitter status URL")
    user, status_id = parsed
    canonical = f"https://x.com/{user}/status/{status_id}"
    notes: list[str] = []
    include_replies = include_replies and max_replies > 0
    kind = "conversation" if include_replies else "thread" if include_thread else "status"
    try:
        data = fx_page(kind, status_id)
    except RuntimeError as exc:
        if kind == "status" or isinstance(exc, FxUnavailable):
            raise
        # Keep the post even if the heavier conversation or thread endpoint fails.
        notes.append(str(exc))
        data = fx_page("status", status_id)

    tweet = data["status"]
    chain = x_thread(data, notes) if include_thread else [tweet]
    image_urls: list[str] = []
    sections: list[str] = []
    for i, item in enumerate(chain, 1):
        heading = None
        if len(chain) > 1:
            author = item.get("author") or {}
            level = "#" if i == 1 else "##"
            heading = f"{level} Thread ({i}/{len(chain)}): {author.get('name', '')} (@{author.get('screen_name', '')})"
        sections.append(render_single_tweet(item, image_urls, heading=heading))
        article = item.get("article")
        if article and not (article.get("content") or {}).get("blocks"):
            notes.append("Article body unavailable")

    if include_replies and "replies" in data:
        replies = x_replies(data, max_replies, notes)
        sections.extend(["---", "## Replies"])
        for reply in replies:
            handle = (reply.get("author") or {}).get("screen_name") or "unknown"
            raw_text = reply.get("text")
            text = raw_text.strip().replace("\n", "\n  ") if isinstance(raw_text, str) else ""
            media = reply.get("media")
            photos = media.get("photos") if isinstance(media, dict) else None
            urls = [
                photo["url"] for photo in (photos if isinstance(photos, list) else [])
                if isinstance(photo, dict) and isinstance(photo.get("url"), str) and photo["url"]
            ]
            if not text:
                link = reply.get("url")
                text = link if isinstance(link, str) and link.strip() else f"https://x.com/i/status/{reply['id']}"
                if not urls or (raw_text is not None and not isinstance(raw_text, str)):
                    notes.append(f"Reply {reply['id']} text unavailable")
            image_urls.extend(urls)
            text += "".join(f"\n  ![Reply photo]({url})" for url in urls)
            likes = f" ({reply['likes']} likes)" if reply.get("likes") is not None else ""
            sections.append(f"- **@{handle}**{likes}: {text}")
        if not replies and not notes:
            sections.append("No public replies reported.")
    elif include_replies and not notes:
        notes.append("Reply list unavailable")

    if notes:
        warning = f"X_BROWSER_REQUIRED {canonical} — " + ", ".join(dict.fromkeys(notes))
        sections.append(f"> {warning}")
        print(f"[warn] {warning}", file=sys.stderr)
    return "\n\n".join(sections).strip() + "\n", image_urls, "https://x.com/"


# ---------------------------------------------------------------------------
# WeChat Official Account (mp.weixin.qq.com)
# ---------------------------------------------------------------------------

class WeChatContentParser(HTMLParser):
    """Convert WeChat #js_content HTML into clean Markdown while preserving images & code blocks."""

    # HTMLParser reports no end event for <br>, but reports one for <br/>.
    VOID_TAGS = {
        "area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "param", "source", "track", "wbr",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_content = False
        self.has_text = False
        self.content_depth = 0
        self.skip_depth = 0
        self.in_pre = False
        self.in_code = False
        self.in_strong = False
        self.in_blockquote = False
        self.in_a_href: str | None = None
        self.a_text_buf: list[str] = []
        self.list_stack: list[tuple[str, int]] = []
        self.table_rows: list[list[str]] = []
        self.cur_row: list[str] | None = None
        self.cur_cell: list[str] | None = None
        self.out: list[str] = []
        self.images: list[str] = []

    def _emit(self, text: str) -> None:
        if self.cur_cell is not None:
            self.cur_cell.append(text)
        elif self.in_a_href is not None:
            self.a_text_buf.append(text)
        else:
            self.out.append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        if not self.in_content:
            if attr.get("id") == "js_content":
                self.in_content = True
                self.content_depth = 1
            return

        if tag not in self.VOID_TAGS:
            self.content_depth += 1
        if self.skip_depth > 0:
            return

        cls = attr.get("class") or ""
        if (
            tag in ("script", "style", "svg", "iframe", "mp-common-profile", "mpprofile")
            or "code-snippet__line-index" in cls
        ):
            if tag not in self.VOID_TAGS:
                self.skip_depth = self.content_depth
            return

        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            level = int(tag[1])
            self._emit(f"\n\n{'#' * level} ")
        elif tag in ("p", "section", "div"):
            if not self.in_pre:
                self._emit("\n")
        elif tag == "br":
            self._emit("\n")
        elif tag == "hr":
            self._emit("\n\n---\n\n")
        elif tag == "blockquote":
            self.in_blockquote = True
            self._emit("\n\n> ")
        elif tag == "pre":
            self.in_pre = True
            self._emit("\n\n```\n")
        elif tag == "code":
            if not self.in_pre:
                self.in_code = True
                self._emit("`")
            else:
                # WeChat code-snippet puts each line in its own <code> inside <pre>
                self._emit("\n")
        elif tag in ("strong", "b"):
            if not self.in_pre:
                self.in_strong = True
                self._emit("**")
        elif tag == "ul":
            self.list_stack.append(("ul", 0))
            self._emit("\n")
        elif tag == "ol":
            self.list_stack.append(("ol", 0))
            self._emit("\n")
        elif tag == "li":
            if self.list_stack:
                ltype, cnt = self.list_stack[-1]
                cnt += 1
                self.list_stack[-1] = (ltype, cnt)
                indent = "  " * (len(self.list_stack) - 1)
                prefix = f"{cnt}. " if ltype == "ol" else "- "
                self._emit(f"\n{indent}{prefix}")
            else:
                self._emit("\n- ")
        elif tag == "a":
            href = (attr.get("href") or "").strip()
            if href and not href.startswith("javascript:"):
                self.in_a_href = href
                self.a_text_buf = []
        elif tag == "img":
            src = (attr.get("data-src") or attr.get("src") or "").strip()
            if src.startswith("//"):
                src = "https:" + src
            if src and src.startswith("http") and "res.wx.qq.com" not in src:
                self.images.append(src)
                alt = (attr.get("alt") or f"Image {len(self.images)}").strip().replace("\n", " ")
                self._emit(f"\n\n![{alt}]({src})\n\n")
        elif tag == "table":
            self.table_rows = []
        elif tag == "tr":
            self.cur_row = []
        elif tag in ("td", "th"):
            self.cur_cell = []

    def handle_endtag(self, tag: str) -> None:
        if not self.in_content or tag in self.VOID_TAGS:
            return
        self.content_depth -= 1
        if self.content_depth <= 0:
            self.in_content = False
            return

        if self.skip_depth > 0:
            if self.content_depth < self.skip_depth:
                self.skip_depth = 0
            return

        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._emit("\n\n")
        elif tag == "p":
            if not self.in_pre:
                self._emit("\n\n")
        elif tag == "blockquote":
            self.in_blockquote = False
            self._emit("\n\n")
        elif tag == "pre":
            if self.in_pre:
                self.in_pre = False
                self._emit("\n```\n\n")
        elif tag == "code":
            if self.in_code:
                self.in_code = False
                self._emit("`")
        elif tag in ("strong", "b"):
            if self.in_strong:
                self.in_strong = False
                self._emit("**")
        elif tag in ("ul", "ol"):
            if self.list_stack:
                self.list_stack.pop()
            self._emit("\n")
        elif tag == "a":
            if self.in_a_href is not None:
                label = "".join(self.a_text_buf).strip()
                href = self.in_a_href
                self.in_a_href = None
                self.a_text_buf = []
                if label:
                    self._emit(f"[{label}]({href})")
        elif tag in ("td", "th"):
            if self.cur_cell is not None and self.cur_row is not None:
                cell_txt = " ".join("".join(self.cur_cell).split()).replace("|", "\\|")
                self.cur_row.append(cell_txt)
                self.cur_cell = None
        elif tag == "tr":
            if self.cur_row is not None:
                if any(self.cur_row):
                    self.table_rows.append(self.cur_row)
                self.cur_row = None
        elif tag == "table" and self.table_rows:
            cols = max(len(r) for r in self.table_rows)
            md_tbl = ["\n"]
            for idx, row in enumerate(self.table_rows):
                padded = row + [""] * (cols - len(row))
                md_tbl.append("| " + " | ".join(padded) + " |")
                if idx == 0:
                    md_tbl.append("| " + " | ".join(["---"] * cols) + " |")
            md_tbl.append("\n")
            self.out.append("\n".join(md_tbl))
            self.table_rows = []

    def handle_data(self, data: str) -> None:
        if not self.in_content or self.skip_depth > 0:
            return
        if not self.has_text and re.search(r"[^\s\u200b\ufeff]", data):
            self.has_text = True
        if self.in_pre:
            self._emit(data)
        else:
            cleaned = re.sub(r"[ \t\r\n]+", " ", data)
            if cleaned == " ":
                return
            self._emit(cleaned)

    def markdown(self) -> str:
        raw = "".join(self.out)
        # Clean empty bolds & excessive blank lines
        raw = re.sub(r"\*\*\s*\*\*", "", raw)
        raw = re.sub(r"[ \t]+\n", "\n", raw)
        raw = re.sub(r"\n{3,}", "\n\n", raw)
        return raw.strip()


def extract_wechat_meta(page_html: str) -> dict[str, str]:
    def _first(patterns: list[str]) -> str:
        for pat in patterns:
            m = re.search(pat, page_html, re.DOTALL)
            if m:
                val = html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()
                if val:
                    return val
        return ""

    title = _first([
        r'var\s+msg_title\s*=\s*[\'"]([^\'"]+)[\'"]',
        r'property="og:title"\s+content="([^"]+)"',
        r'id="activity-name"[^>]*>(.*?)</h1',
    ])
    account = _first([
        r'var\s+nickname\s*=\s*htmlDecode\("([^"]+)"\)',
        r'var\s+nickname\s*=\s*[\'"]([^\'"]+)[\'"]',
        r'id="js_name"[^>]*>(.*?)</a',
    ])
    author = _first([
        r'name="author"\s+content="([^"]+)"',
        r'var\s+author\s*=\s*[\'"]([^\'"]+)[\'"]',
    ])
    desc = _first([
        r'var\s+msg_desc\s*=\s*htmlDecode\("([^"]+)"\)',
        r'property="og:description"\s+content="([^"]+)"',
    ])
    cover = _first([
        r'var\s+msg_cdn_url\s*=\s*[\'"]([^\'"]+)[\'"]',
        r'property="og:image"\s+content="([^"]+)"',
    ])
    ct_m = re.search(r'var\s+ct\s*=\s*[\'"]?(\d{10})[\'"]?', page_html)
    published = ""
    if ct_m:
        dt = datetime.datetime.fromtimestamp(int(ct_m.group(1)), tz=datetime.timezone(datetime.timedelta(hours=8)))
        published = dt.strftime("%Y-%m-%d %H:%M:%S +08:00")
    return {
        "title": title,
        "account": account,
        "author": author,
        "desc": desc,
        "cover": cover,
        "published": published,
    }


def handle_wechat(url: str) -> tuple[str, list[str], str]:
    headers = {
        "User-Agent": UA_WECHAT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    raw, _ = http_get(url, headers=headers, timeout=20)
    page_html = raw.decode("utf-8", errors="replace")

    parser = WeChatContentParser()
    parser.feed(page_html)
    parser.close()
    body = parser.markdown()
    if not body or not (parser.has_text or parser.images):
        if "环境异常" in page_html or "wappoc_appmsgcaptcha" in page_html:
            raise RuntimeError(
                "WECHAT_CAPTCHA: WeChat triggered anti-bot verification. "
                "Stop direct fetching and check the original link in the authorized browser."
            )
        raise RuntimeError(
            "WECHAT_NO_CONTENT: No readable #js_content (article may be deleted, expired, or login-gated)."
        )

    meta = extract_wechat_meta(page_html)
    image_urls = list(parser.images)

    lines = [f"# {meta['title'] or 'Untitled WeChat Article'}", ""]
    lines.append(f"- **URL**: {url}")
    if meta["account"]:
        lines.append(f"- **Account**: {meta['account']}")
    if meta["author"]:
        lines.append(f"- **Author**: {meta['author']}")
    if meta["published"]:
        lines.append(f"- **Published**: {meta['published']}")
    if meta["desc"]:
        lines.append(f"- **Summary**: {meta['desc']}")
    lines.append("")
    if meta["cover"]:
        image_urls.insert(0, meta["cover"])
        lines.append(f"![Cover]({meta['cover']})")
        lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(body)
    return "\n".join(lines).strip() + "\n", image_urls, "https://mp.weixin.qq.com/"


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(
        description="Fetch X (Twitter) posts/articles/replies or WeChat Official Account articles as Markdown with full images."
    )
    ap.add_argument("url", help="Target x.com / twitter.com status URL or mp.weixin.qq.com/s/... URL")
    ap.add_argument("--out", help="Write Markdown output to this file path (default: print to stdout)")
    ap.add_argument(
        "--download-images",
        action="store_true",
        help="Download all images locally (handling WeChat hotlink referer) and rewrite Markdown image links to local paths",
    )
    ap.add_argument(
        "--images-dir",
        help="Directory to save downloaded images (default: <out_stem>_images/ next to --out, or ./post_images/)",
    )
    ap.add_argument(
        "--thread",
        action="store_true",
        help="Include the unrolled public X thread via FxEmbed",
    )
    ap.add_argument(
        "--replies",
        action="store_true",
        help="Include public X replies via FxEmbed (up to five pages)",
    )
    ap.add_argument(
        "--max-replies",
        type=int,
        default=20,
        help="Maximum number of X replies to include with --replies (default: 20)",
    )
    args = ap.parse_args()

    url = args.url.strip()
    parsed = parse_x_url(url)
    try:
        if urllib.parse.urlsplit(url).hostname == "mp.weixin.qq.com":
            md, image_urls, referer = handle_wechat(url)
        elif parsed:
            md, image_urls, referer = handle_x(
                url,
                include_thread=args.thread,
                include_replies=args.replies,
                max_replies=args.max_replies,
            )
        else:
            print("[error] Expected an X/Twitter status or mp.weixin.qq.com article URL", file=sys.stderr)
            return 2
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError, http.client.HTTPException) as exc:
        if parsed:
            print(f"[error] X_BROWSER_REQUIRED https://x.com/{parsed[0]}/status/{parsed[1]} — {exc}", file=sys.stderr)
        else:
            print(f"[error] {exc}", file=sys.stderr)
        return 1

    if args.download_images and image_urls:
        if args.images_dir:
            img_dir = Path(args.images_dir)
        elif args.out:
            out_p = Path(args.out)
            img_dir = out_p.parent / f"{out_p.stem}_images"
        else:
            img_dir = Path("./post_images")

        mapping = download_images(image_urls, img_dir, referer=referer)
        base_dir = Path(args.out).parent if args.out else Path.cwd()
        for orig_url, fname in mapping.items():
            try:
                rel = os.path.relpath(img_dir / fname, base_dir)
            except ValueError:
                rel = str((img_dir / fname).resolve())
            md = md.replace(f"]({orig_url})", f"]({rel})")
        print(f"[info] Downloaded {len(mapping)}/{len(set(image_urls))} images to {img_dir}", file=sys.stderr)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(md, encoding="utf-8")
        print(f"[info] Saved Markdown ({len(md)} chars, {len(set(image_urls))} images) to {out_path}", file=sys.stderr)
    else:
        sys.stdout.write(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
