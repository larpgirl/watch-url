# watch-url

watch a url for content changes, diff you when it moves. meant to run from cron every few minutes.

    ./watch_url.py https://example.com/pricing
    ./watch_url.py https://example.com/blog --sel .post-title

state is a sha256 of the (whitespace-normalized) page text, kept in redis if there's a redis handy, plain files in ~/.cache/url-watch if not. exits 2 when something changed so cron can hook it.

scraping: it tries a local [firecrawl](https://github.com/firecrawl/firecrawl) instance first (SCRAPE_URL env if yours lives somewhere else), falls back to plain curl + a crude tag stripper. the crude stripper is fine, i just needed text. `--sel` takes tag / #id / .class / tag.class, not full css, don't ask it for descendant selectors

the diff output is wrapped and trimmed so cron mail doesn't get 400 lines of layout noise.

MIT
