# watch-url

watches a url for text changes, meant for cron. sha256 of the page text in a cache file, prints CHANGED and exit 2 when it moves.

    ./watch_url.py https://example.com/pricing

curl + crude tag strip. scripts and styles are skipped, everything else is "text", good enough.
