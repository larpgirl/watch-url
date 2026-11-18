#!/usr/bin/env python3
# watch a url, tell me when the text changes
import hashlib
import json
import re
import subprocess
import sys
import os

CACHE = os.path.expanduser("~/.cache/url-watch")
url = sys.argv[1]
out = subprocess.run(["curl", "-LsS", "--max-time", "40", "-A", "Mozilla/5.0", url],
                     capture_output=True, timeout=45)
if out.returncode != 0:
    print("fetch failed", out.stderr.decode()[:200], file=sys.stderr)
    sys.exit(3)
text = out.stdout.decode("utf-8", "replace")
text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.S | re.I)
text = re.sub(r"<[^>]+>", " ", text)
text = re.sub(r"\s+", " ", text).strip()
h = hashlib.sha256(text.encode()).hexdigest()
os.makedirs(CACHE, exist_ok=True)
key = hashlib.sha256(url.encode()).hexdigest()[:16]
path = os.path.join(CACHE, key + ".txt")
try:
    old = open(path).read()
except FileNotFoundError:
    open(path, "w").write(h + "\n" + text)
    print(f"NEW {url} {h[:12]}")
    sys.exit(0)
if old.split("\n", 1)[0] == h:
    print(f"same as before {url}")
    sys.exit(0)
open(path, "w").write(h + "\n" + text)
print(f"CHANGED {url}")
