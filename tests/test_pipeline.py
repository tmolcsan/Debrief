"""Offline end-to-end test of the pipeline with synthetic feeds and a fake AI.

Run:  python3 tests/test_pipeline.py
Writes output to a temp folder, never to docs/data.
"""
import json
import os
import sys
import tempfile
import urllib.parse
from datetime import timedelta
from email.utils import format_datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pipeline"))
import build  # noqa: E402

NOW = build.NOW

# (title, outlet, domain, hours_ago)
SAMPLE = {
    "All Blacks": [
        ("All Blacks name new captain for 2027 season", "RNZ", "rnz.co.nz", 5),
        ("New All Blacks captain named for 2027 season", "Stuff", "stuff.co.nz", 6),
        ("All Blacks confirm new captain ahead of 2027", "1News", "1news.co.nz", 7),
        ("All Blacks captain named for 2027 season", "Fox News", "foxnews.com", 7),
        ("Five things we learned from the All Blacks' tour", "Some Blog", "blog.example.com", 30),
    ],
    "Denver Broncos": [
        ("Denver Broncos trade for star receiver", "ESPN", "espn.com", 10),
        ("Broncos land star receiver in blockbuster trade", "AP News", "apnews.com", 11),
        ("Brisbane Broncos re-sign halfback", "NRL.com", "nrl.com", 12),
    ],
    "Supreme Court": [
        ("Supreme Court strikes down state voting law", "AP News", "apnews.com", 3),
        ("Supreme Court rules against state voting law in 6-3 decision", "The Guardian", "theguardian.com", 4),
        ("Justices strike down voting law", "New York Times", "nytimes.com", 4),
    ],
}


def rss(items, top=False):
    out = ['<?xml version="1.0"?><rss version="2.0"><channel><title>Google News</title>']
    for t, o, d, h in items:
        pub = format_datetime(NOW - timedelta(hours=h))
        art = "CBMiTest" + str(abs(hash(t)))[:10]
        out.append(f"<item><title>{t} - {o}</title><link>https://news.google.com/rss/articles/{art}?oc=5</link>"
                   f"<pubDate>{pub}</pubDate><description>&lt;a href=\"x\"&gt;{t}&lt;/a&gt;</description>"
                   f"<source url=\"https://www.{d}\">{o}</source></item>")
    out.append("</channel></rss>")
    return "".join(out).encode()


def fake_fetch(url, timeout=20, max_bytes=0, headers=None):
    if "news.google.com/rss/search" in url:
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["q"][0]
        for key, items in SAMPLE.items():
            if key.split()[-1].lower() in q.lower():
                return rss(items)
        return rss([])
    if "news.google.com/rss/headlines" in url:
        return rss([])
    if "news.google.com" in url:
        raise OSError("no decode in test")
    if url.endswith(".xml") or url.endswith("/rss"):
        return b'<?xml version="1.0"?><rss><channel><title>RNZ</title></channel></rss>'
    raise OSError("offline")


def fake_post(url, data, headers, timeout=60):
    body = json.loads(data)
    prompt = body["messages"][1]["content"]
    n = prompt.count("\n[")
    stories = []
    for i in range(1, n + 1):
        block = prompt.split(f"\n[{i}]")[1].split("\n[")[0]
        relevant = "Brisbane" not in block
        imp = 8 if "outlets reporting: 1 " not in block else 4
        stories.append({"id": i, "relevant": relevant, "duplicate_of": None, "importance": imp,
                        "summary": f"Summary for story {i}."})
    return json.dumps({"choices": [{"message": {"content": json.dumps({"stories": stories})}}]}).encode()


def main():
    tmp = tempfile.mkdtemp()
    build.OUT_DIR = os.path.join(tmp, "data")
    build.CACHE_PATH = os.path.join(tmp, "cache.json")
    build.FETCH = fake_fetch
    build.POST = fake_post
    build.time.sleep = lambda s: None
    os.environ["GITHUB_TOKEN"] = "test"
    build.build()
    b = json.load(open(os.path.join(build.OUT_DIR, "briefing.json")))
    w = json.load(open(os.path.join(build.OUT_DIR, "widget.json")))
    heads = [s["headline"] for s in b["stories"]]
    print(json.dumps(b["stories"], indent=1)[:2500])
    assert not any(s["outlet"] == "Fox News" for s in b["stories"]), "Fox News must be excluded"
    assert not any("Fox News" in s["outlets"] for s in b["stories"]), "Fox News must not count"
    assert not any("Brisbane" in h for h in heads), "irrelevant same-name team must be dropped"
    ab = [s for s in b["stories"] if s["topic"] == "all-blacks" and s["importance"] >= 6]
    assert len(ab) == 1 and ab[0]["n_outlets"] == 3, f"All Blacks story should cluster 3 outlets: {ab}"
    assert ab[0]["outlet"] in ("RNZ", "Stuff", "1News")
    scotus = [s for s in b["stories"] if "voting law" in s["headline"]]
    assert len(scotus) == 1, "same story must appear in one topic only"
    assert scotus[0]["outlet"] != "New York Times", "paywalled outlet should not be the link"
    assert w["items"], "widget should have items"
    # Second run uses cache (no AI needed for unchanged stories)
    calls = {"n": 0}

    def counting_post(*a, **k):
        calls["n"] += 1
        return fake_post(*a, **k)
    build.POST = counting_post
    build.build()
    assert calls["n"] == 0, f"cached stories should not call AI again (calls={calls['n']})"
    # AI unavailable -> heuristic fallback still produces output
    os.environ["AI_PROVIDER"] = "none"
    os.remove(build.CACHE_PATH)
    build.build()
    b2 = json.load(open(os.path.join(build.OUT_DIR, "briefing.json")))
    assert any(s["topic"] == "all-blacks" for s in b2["stories"]), "heuristic mode should still rank big stories"
    print("\nALL TESTS PASSED")


if __name__ == "__main__":
    main()
