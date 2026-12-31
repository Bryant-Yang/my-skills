"""Offline CLI checks for the shared reader. No cookies, network or browser."""

import http.client
import io
import json
import sys
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import read_post as reader

URL = "https://x.com/demo/status/42"
API = "https://api.fxtwitter.com/2/"


def post(id_, **extra):
    return {
        "id": str(id_),
        "text": f"post-{id_}",
        "author": {"screen_name": "demo"},
        **extra,
    }


def page(**extra):
    return {"code": 200, "status": post(42), **extra}


class ReadPostTest(unittest.TestCase):
    def test_only_web_urls_are_fetched(self):
        with patch.object(reader.urllib.request, "urlopen") as open_url:
            for link in ["relative/photo.jpg", "data:,placeholder", "https:///missing-host"]:
                with self.assertRaises(ValueError):
                    reader.http_get(link)
            open_url.assert_not_called()

    def run_cli(self, responses, *args):
        results = [
            (json.dumps(r).encode(), {}) if isinstance(r, dict) else r
            for r in responses
        ]
        out, err = io.StringIO(), io.StringIO()
        with (
            patch.object(reader, "http_get", side_effect=results) as get,
            patch.object(sys, "argv", ["read_post.py", *args]),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            rc = reader.main()
        for call in get.call_args_list:
            headers = {k.lower() for k in call.kwargs.get("headers", {})}
            self.assertFalse(headers & {"authorization", "cookie"})
        return (
            rc,
            out.getvalue(),
            err.getvalue(),
            [call.args[0] for call in get.call_args_list],
        )

    def test_status_and_legacy_links(self):
        target = post(
            42,
            reposts=13,
            quote=post(30),
            media={"photos": [{"url": "https://pbs.twimg.com/a.jpg"}]},
        )
        for url in [
            URL,
            "https://twitter.com/i/web/status/42",
            "https://fixupx.com/demo/status/42/video/1",
        ]:
            rc, md, err, calls = self.run_cli(
                [page(status=target)], url + "?s=20&t=test#x"
            )
            self.assertEqual((rc, calls, err), (0, [API + "status/42"], ""))
            for value in ["13 retweets", "post-30", "pbs.twimg.com/a.jpg"]:
                self.assertIn(value, md)

    def test_article_and_truncated_preview(self):
        article = {"title": "Long", "content": {"blocks": [{"text": "Article body"}]}}
        rc, md, err, _ = self.run_cli([page(status=post(42, article=article))], URL)
        self.assertEqual((rc, err), (0, ""))
        self.assertIn("Article body", md)
        del article["content"]
        self.assertIn(
            "X_BROWSER_REQUIRED",
            self.run_cli([page(status=post(42, article=article))], URL)[2],
        )

    def test_thread_is_ordered_and_deduplicated(self):
        target = post(42, replying_to={"status": "40"})
        data = page(status=target, thread=[post(40), target, target])
        rc, md, err, calls = self.run_cli([data], URL, "--thread")
        self.assertEqual((rc, calls, err), (0, [API + "thread/42"], ""))
        self.assertLess(md.index("post-40"), md.index("post-42"))
        self.assertEqual(md.count("post-42"), 1)
        data["thread"] = [target]
        self.assertIn("X_BROWSER_REQUIRED", self.run_cli([data], URL, "--thread")[2])

    def test_thread_inserts_absent_target_by_direct_relations(self):
        child = post(43, replying_to={"status": 42})
        for target, items, expected in [
            (post(42), [child, child], ["42", "43"]),
            (post(42, replying_to={"status": "40"}), [post(40), child], ["40", "42", "43"]),
            (post(42, replying_to={"status": "40"}), [post(40), post(39)], ["40", "42", "39"]),
            (post(42), [post(45), post(39)], ["45", "39", "42"]),
        ]:
            notes = []
            thread = reader.x_thread(page(status=target, thread=items), notes)
            self.assertEqual([item["id"] for item in thread], expected)
            self.assertEqual(notes, [])

    def test_photo_reply_is_downloaded_and_linked(self):
        url = "https://pbs.twimg.com/reply.jpg"
        reply = post(43, text="", media={"photos": [{"url": url}]})
        with patch.object(reader, "download_images", return_value={url: "photo.jpg"}) as download:
            rc, md, err, _ = self.run_cli([page(replies=[reply])], URL, "--replies", "--download-images")
        self.assertEqual(rc, 0)
        download.assert_called_once()
        self.assertEqual(download.call_args.args[0], [url])
        self.assertIn("](post_images/photo.jpg)", md.replace("\\", "/"))
        self.assertNotIn("X_BROWSER_REQUIRED", err)

    def test_invalid_reply_keeps_status_and_other_replies(self):
        replies = [post(43, text=["bad"], url="https://x.com/demo/status/43"), post(44, text=" "), post(45)]
        rc, md, err, _ = self.run_cli([page(replies=replies)], URL, "--replies")
        self.assertEqual(rc, 0)
        for value in ("post-42", "https://x.com/demo/status/43", "https://x.com/i/status/44", "post-45"):
            self.assertIn(value, md)
        self.assertIn("X_BROWSER_REQUIRED", err)
        self.assertIn("Reply 43", md)
        self.assertIn("Reply 44", md)

    def test_conversation_paginates_only_to_limit(self):
        first = page(
            thread=[post(42)], replies=[post(42), post(43)], cursor={"bottom": "a+/="}
        )
        second = page(replies=[post(43), post(44), post(45)], cursor={"bottom": "more"})
        rc, md, err, calls = self.run_cli(
            [first, second], URL, "--thread", "--replies", "--max-replies", "2"
        )
        self.assertEqual((rc, err), (0, ""))
        self.assertEqual(
            calls, [API + "conversation/42", API + "conversation/42?cursor=a%2B%2F%3D"]
        )
        for text in ("post-42", "post-43", "post-44"):
            self.assertEqual(md.count(text), 1)
        self.assertNotIn("post-45", md)

    def test_partial_replies_preserved(self):
        first = page(replies=[post(43)], cursor={"bottom": "same"})
        for second in (first, TimeoutError(), http.client.IncompleteRead(b"partial")):
            rc, md, err, calls = self.run_cli([first, second], URL, "--replies")
            self.assertEqual((rc, len(calls)), (0, 2))
            self.assertIn("post-43", md)
            self.assertIn("X_BROWSER_REQUIRED", err)
            self.assertIn("X_BROWSER_REQUIRED", md)

    def test_zero_replies_distinct_from_incomplete(self):
        for count in (0, 5):
            data = page(status=post(42, replies=count), replies=[])
            rc, md, err, _ = self.run_cli([data], URL, "--replies")
            self.assertEqual(rc, 0)
            self.assertEqual("No public replies reported" in md, count == 0)
            self.assertEqual("X_BROWSER_REQUIRED" in err, count != 0)

    def test_body_survives_conversation_failure(self):
        rc, md, err, calls = self.run_cli([TimeoutError(), page()], URL, "--replies")
        self.assertEqual((rc, calls), (0, [API + "conversation/42", API + "status/42"]))
        self.assertIn("post-42", md)
        self.assertIn("X_BROWSER_REQUIRED", err)

    def test_failure_does_not_report_success_or_forward_tracking(self):
        for result in [
            TimeoutError(),
            (b"<html>", {}),
            {"code": 429},
            page(status=post(99)),
            page(status={"id": "42"}),
        ]:
            rc, md, err, calls = self.run_cli([result], URL + "?t=test")
            self.assertEqual((rc, md, calls), (1, "", [API + "status/42"]))
            self.assertIn("X_BROWSER_REQUIRED " + URL, err)
            self.assertNotIn("?t=test", err)

    def test_restricted_or_rate_limited_request_stops(self):
        for result in [
            urllib.error.HTTPError(API, 429, "limited", {}, None),
            {"code": 403},
        ]:
            rc, _, err, calls = self.run_cli([result], URL, "--replies")
            self.assertEqual((rc, calls), (1, [API + "conversation/42"]))
            self.assertIn("X_BROWSER_REQUIRED", err)

    def test_invalid_links_do_not_leak_query_parameters(self):
        for invalid in [
            "https://x.com/demo/status/invalid",
            "https://example.org/?redirect=" + URL,
        ]:
            rc, _, err, calls = self.run_cli([], invalid + "?sharing_token=test")
            self.assertEqual((rc, calls), (2, []))
            self.assertNotIn("sharing_token", err)

    def test_wechat_bypasses_fxembed(self):
        url = "https://mp.weixin.qq.com/s/test"
        body = (
            b'<h1 id="activity-name">Example</h1><div id="js_content"><p>WeChat text</p>'
            b"<table><tr><td>First</td><td>Second</td></tr></table></div>"
        )
        rc, md, err, calls = self.run_cli([(body, {})], url)
        self.assertEqual((rc, calls, err), (0, [url], ""))
        self.assertIn("WeChat text", md)
        self.assertIn("| First | Second |", md)

    def test_wechat_void_tags_keep_only_article_content(self):
        url = "https://mp.weixin.qq.com/s/test"
        for closing in (">", "/>"):
            with self.subTest(closing=closing):
                body = (
                    f'<div id="js_content">before<br{closing}middle<hr{closing}'
                    f'<img data-src="https://example.org/inside.jpg"{closing}after</div>'
                    '<p>footer<img src="https://example.org/outside.jpg"></p>'
                )
                rc, md, err, _ = self.run_cli([(body.encode(), {})], url)
                self.assertEqual((rc, err), (0, ""))
                for expected in ("before", "middle", "inside.jpg", "after"):
                    self.assertIn(expected, md)
                self.assertNotIn("footer", md)
                self.assertNotIn("outside.jpg", md)

    def test_wechat_accepts_visible_text_or_image_only(self):
        url = "https://mp.weixin.qq.com/s/test"
        for content, expected in [
            ("<p>正文</p>", "正文"),
            ('<img data-src="//example.org/photo.jpg">', "https://example.org/photo.jpg"),
        ]:
            with self.subTest(content=content):
                body = f"<div id='js_content'>{content}</div>"
                rc, md, err, _ = self.run_cli([(body.encode(), {})], url)
                self.assertEqual((rc, err), (0, ""))
                self.assertIn(expected, md)

    def test_wechat_empty_article_requires_fallback(self):
        url = "https://mp.weixin.qq.com/s/test"
        for content, footer, error in [
            ("", "", "WECHAT_NO_CONTENT"),
            ("<h2>&nbsp;&#8203;</h2><hr><script>hidden</script>", "", "WECHAT_NO_CONTENT"),
            ("<br><style>.hidden{}</style>", "环境异常", "WECHAT_CAPTCHA"),
        ]:
            with self.subTest(content=content):
                body = f'<div id="js_content">{content}</div>{footer}'
                rc, md, err, _ = self.run_cli([(body.encode(), {})], url)
                self.assertEqual((rc, md), (1, ""))
                self.assertIn(error, err)

    def test_wechat_code_snippet_fences_end_before_following_paragraph(self):
        body = (
            b'<div id="js_content"><section class="code-snippet__fix">'
            b'<ul class="code-snippet__line-index"><li>line number</li></ul>'
            b'<span class="code-snippet__line-index">line number</span>'
            b'<pre><code>first</code><code>  second</code></pre></section>'
            b'<p>after code</p></div>'
        )
        rc, md, err, _ = self.run_cli([(body, {})], "https://mp.weixin.qq.com/s/test")
        self.assertEqual((rc, err), (0, ""))
        self.assertNotIn("line number", md)
        self.assertEqual(md.count("```"), 2)
        self.assertIn("first\n  second\n```\n\nafter code", md)


if __name__ == "__main__":
    unittest.main()
