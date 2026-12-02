#!/usr/bin/env python3
"""watch-url URL [--sel css] : Firecrawl scrape (curl fallback), sha256 state in Redis (file fallback)."""
import argparse
import difflib
import hashlib
import html.parser
import json
import os
import re
import subprocess
import sys
import textwrap
import urllib.request
from datetime import datetime, timezone

FC_SCRAPE = os.environ.get("SCRAPE_URL", "http://127.0.0.1:3002/v2/scrape")
REDIS = ["sudo", "docker", "exec", "firecrawl-redis-1", "redis-cli"]
CACHE = os.path.expanduser("~/.cache/url-watch")


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def warn(msg):
    print(f"WARN  {msg}", file=sys.stderr, flush=True)


def http(url, timeout=25, method="GET", data=None, headers=None):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read(4_000_000)


def firecrawl(url, fmt):
    body = json.dumps({"url": url, "formats": [{"type": fmt}], "onlyMainContent": False}).encode()
    code, raw = http(FC_SCRAPE, 45, "POST", body, {"Content-Type": "application/json"})
    if code != 200:
        raise RuntimeError(f"HTTP {code}")
    obj = json.loads(raw)
    if not obj.get("success") or not isinstance(obj.get("data"), dict):
        raise RuntimeError(str(obj.get("error", "bad response"))[:120])
    data = obj["data"]
    if fmt == "markdown":
        return data.get("markdown") or data.get("text") or ""
    return data.get("rawHtml") or ""


class Extractor(html.parser.HTMLParser):
    """Collect visible text; with a selector, collect text only inside matching tags."""
    SKIP = {"script", "style", "noscript", "svg", "head", "template"}

    def __init__(self, selector=None):
        super().__init__(convert_charrefs=True)
        self.selector = selector
        self.depth_skip = 0
        self.depth_match = 0
        self.buf = []
        self.tags = []
        if selector:
            m = re.match(r"^([a-zA-Z0-9]+)?(?:#([\w-]+))?(?:\.([\w-]+))?$", selector.strip())
            if not m:
                raise ValueError(f"unsupported selector: {selector} (use tag, #id, .class, tag.class)")
            self.sel_tag, self.sel_id, self.sel_class = m.groups()
            self.sel_tag = self.sel_tag.lower() if self.sel_tag else None

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.depth_skip += 1
            return
        a = dict(attrs)
        if self.selector and not self.depth_match:
            tag_ok = not self.sel_tag or self.sel_tag == tag
            id_ok = not self.sel_id or a.get("id") == self.sel_id
            class_ok = not self.sel_class or self.sel_class in (a.get("class") or "").split()
            if tag_ok and id_ok and class_ok:
                self.depth_match = 1
            else:
                return
        elif self.selector and self.depth_match:
            self.depth_match += 1

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.depth_skip = max(0, self.depth_skip - 1)
        elif self.selector and self.depth_match:
            self.depth_match -= 1

    def handle_data(self, data):
        if not self.depth_skip and (not self.selector or self.depth_match):
            self.buf.append(data)

    def text(self):
        return "\n".join(self.buf)


def strip_html(raw, selector=None):
    p = Extractor(selector)
    p.feed(raw)
    return p.text()


def curl_html(url):
    out = subprocess.run(["curl", "-LsS", "--max-time", "40", "-A", "Mozilla/5.0", url],
                         capture_output=True, timeout=45)
    if out.returncode != 0:
        raise RuntimeError(f"curl rc={out.returncode}: {out.stderr.decode('utf-8', 'replace').strip()[:120]}")
    return out.stdout.decode("utf-8", "replace")


def fetch(url, selector):
    if selector:
        try:
            return strip_html(firecrawl(url, "rawHtml"), selector), "firecrawl rawHtml"
        except Exception as exc:
            warn(f"firecrawl rawHtml failed ({type(exc).__name__}: {exc}); curl fallback")
            return strip_html(curl_html(url), selector), "curl"
    try:
        text = firecrawl(url, "markdown")
        if text.strip():
            return text, "firecrawl markdown"
        raise RuntimeError("empty markdown")
    except Exception as exc:
        warn(f"firecrawl failed ({type(exc).__name__}: {exc}); curl fallback")
        return strip_html(curl_html(url)), "curl"


def normalize(text):
    text = text.replace("\u00a0", " ")
    return re.sub(r"\s+", " ", text).strip()


def redis_cmd(*args):
    out = subprocess.run(REDIS + list(args), capture_output=True, text=True, timeout=12)
    if out.returncode != 0 or out.stderr.strip():
        raise RuntimeError((out.stderr or "redis-cli failed").strip()[:120])
    return out.stdout.strip()


def load_state(key):
    try:
        raw = redis_cmd("GET", key)
        if raw:
            return json.loads(raw)
        txt = redis_cmd("GET", key + ":text")
        return {"state": "redis", "text": txt}
    except Exception as exc:
        warn(f"redis unavailable ({exc}); using file cache")
        path = os.path.join(CACHE, key.split(":", 1)[1] + ".json")
        try:
            with open(path) as fh:
                return json.load(fh)
        except FileNotFoundError:
            return {"state": "file"}
        except Exception as e2:
            warn(f"cache read failed: {e2}")
            return {"state": "file"}


def save_state(key, state, text):
    val = json.dumps(state, separators=(",", ":"))
    try:
        redis_cmd("SET", key, val)
        redis_cmd("SET", key + ":text", text)
        return "redis"
    except Exception as exc:
        warn(f"redis write failed ({exc}); file cache")
        os.makedirs(CACHE, exist_ok=True)
        path = os.path.join(CACHE, key.split(":", 1)[1] + ".json")
        merged = dict(state)
        merged["text"] = text
        with open(path, "w") as fh:
            json.dump(merged, fh)
        return "file"


def show_diff(old, new):
    a, b = textwrap.wrap(old, 100) or [""], textwrap.wrap(new, 100) or [""]
    lines = list(difflib.unified_diff(a, b, fromfile="previous", tofile="current", lineterm=""))
    if len(lines) > 40:
        shown = lines[:20] + [f"... {len(lines) - 40} diff lines omitted ..."] + lines[-20:]
    else:
        shown = lines
    print("\n".join(shown))


def main():
    ap = argparse.ArgumentParser(description="watch a URL for content changes")
    ap.add_argument("url")
    ap.add_argument("--sel", help="CSS selector: tag, #id, .class or tag.class")
    args = ap.parse_args()
    url = args.url

    try:
        text, source = fetch(url, args.sel)
    except Exception as exc:
        print(f"RED   fetch: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 3
    text = normalize(text)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    key = "urlwatch:" + hashlib.sha256(url.encode("utf-8")).hexdigest()
    prev = load_state(key)
    old_hash, old_ts, old_text = prev.get("hash"), prev.get("last_change_iso"), prev.get("text", "")

    if not old_hash:
        state = {"hash": digest, "last_change_iso": now()}
        where = save_state(key, state, text)
        print(f"NEW       {url} | sha256={digest[:12]} | via {source} | state {where}")
        return 0
    if old_hash == digest:
        print(f"UNCHANGED since {old_ts} | {url} | sha256={digest[:12]}")
        return 0

    state = {"hash": digest, "last_change_iso": now()}
    where = save_state(key, state, text)
    print(f"CHANGED   {url} | {old_ts} -> {state['last_change_iso']} | {source} | state {where}")
    show_diff(old_text, text)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("RED   watch-url interrupted", file=sys.stderr)
        sys.exit(3)
