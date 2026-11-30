#!/usr/bin/env python3
"""
Debrief - news briefing builder.

Runs on a schedule (GitHub Actions). For every topic in config/topics.json it:
  1. collects articles from Google News RSS (searches + top-story sections) and optional outlet RSS feeds
  2. drops blocked outlets (e.g. Fox News) and groups articles about the same story into clusters
  3. ranks clusters (how many outlets report it, top-story placement, trusted outlets, recency)
  4. asks a free AI model (GitHub Models or Gemini free tier) to judge importance/relevance and write
     a 2-3 sentence summary; falls back to a no-AI heuristic if the AI is unavailable
  5. writes docs/data/briefing.json (read by the web app) and docs/data/widget.json (read by the widget)

Standard library only - no pip install required.
"""
from __future__ import annotations

import base64
import concurrent.futures as cf
import email.utils
import hashlib
import html
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(ROOT, "config", "topics.json")
CACHE_PATH = os.path.join(ROOT, "state", "cache.json")
OUT_DIR = os.path.join(ROOT, "docs", "data")

UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
REGIONS = {
    "NZ": ("en-NZ", "NZ", "NZ:en"),
    "US": ("en-US", "US", "US:en"),
    "GB": ("en-GB", "GB", "GB:en"),
    "AU": ("en-AU", "AU", "AU:en"),
}
WINDOW_DAYS = 7
NOW = datetime.now(timezone.utc)
RUN_DEADLINE = time.time() + 20 * 60  # hard stop for network-heavy steps

STOPWORDS = set("""
a an and are as at be been but by for from has have he her his how i if in into is it its
just more most new news no not of on or our out over says said she so than that the their them
then there these they this to up us was we were what when where which who why will with would you
after again against all also amid any before being both can could did do does down during each
few further had here him himself just may might much must my now off once only other own same
should some such through too under until very while yet live latest update updates video watch
report reports reported first one two three year years day days week weeks get gets got make
""".split())


JUNK = re.compile(r"(?<!\w)(how to watch|where to watch|live stream|streaming|tv channel|what time|kick-?off time|highlights?|"
                  r"preview|prediction|predictions|odds|betting|best bets?|picks|tickets|free games|deals?|discount|"
                  r"review:|quiz|horoscope|player ratings|ratings:|live updates?|live:|live blog|as it happened|"
                  r"podcast|newsletter|sponsored|photos:|in pictures|watch:|video:|can[’']t-miss play|patch notes|"
                  r"performance analysis|here[’']s what[’']s new|everything we know)(?!\w)", re.I)
OUTLET_NAMES = {"rnz.co.nz": "RNZ", "1news.co.nz": "1News", "stuff.co.nz": "Stuff", "nzherald.co.nz": "NZ Herald",
                "theguardian.com": "The Guardian", "bbc.co.uk": "BBC", "bbc.com": "BBC", "apnews.com": "AP News",
                "newsroom.co.nz": "Newsroom", "thespinoff.co.nz": "The Spinoff", "abc.net.au": "ABC News (AU)"}


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# --------------------------------------------------------------------------- http
def http_get(url: str, timeout: int = 20, max_bytes: int = 3_000_000, headers: dict | None = None) -> bytes:
    h = {"User-Agent": UA, "Accept-Language": "en-NZ,en;q=0.9"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(max_bytes)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_POST_OPENER = urllib.request.build_opener(_NoRedirect)


def http_post(url: str, data: bytes, headers: dict, timeout: int = 60) -> bytes:
    """POST that re-sends the body on redirects (urllib would silently turn it into a GET)."""
    h = {"User-Agent": "debrief-news-bot/1.0 (+github actions)"}
    h.update(headers)
    for _ in range(4):
        req = urllib.request.Request(url, data=data, headers=h, method="POST")
        try:
            with _POST_OPENER.open(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
                url = urllib.parse.urljoin(url, e.headers["Location"])
                log(f"   redirected to {url[:100]}")
                continue
            raise
    raise RuntimeError("too many redirects")


# Indirection so tests can replace network calls.
FETCH = http_get
POST = http_post


# --------------------------------------------------------------------------- helpers
def domain_of(url: str) -> str:
    try:
        d = urllib.parse.urlparse(url).netloc.lower()
    except Exception:
        return ""
    d = d.split(":")[0]
    return d[4:] if d.startswith("www.") else d


def matches_source(domain: str, outlet: str, patterns: list[str]) -> bool:
    outlet_l = (outlet or "").lower().strip()
    for p in patterns:
        p = p.lower().strip()
        if not p:
            continue
        if "." in p and " " not in p:
            if domain == p or domain.endswith("." + p):
                return True
        elif outlet_l == p:
            return True
    return False


def parse_date(s: str | None) -> datetime | None:
    if not s:
        return None
    s = s.strip()
    try:
        d = email.utils.parsedate_to_datetime(s)
    except Exception:
        d = None
    if d is None:
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc)


def iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def strip_tags(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def tokens(title: str) -> set[str]:
    t = title.lower()
    t = re.sub(r"[’']s\b", "", t)
    words = re.findall(r"[a-z0-9]+", t)
    out = set()
    for w in words:
        if w in STOPWORDS or len(w) < 3 and not w.isdigit():
            continue
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.add(w)
    return out


def similarity(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter < 2:
        return 0.0
    jacc = inter / len(a | b)
    if inter == 2:
        return jacc
    overlap = inter / min(len(a), len(b))
    # overlap coefficient catches "short headline vs long headline" variants of one story
    return max(jacc, overlap * 0.85 if inter >= 3 else overlap * 0.6)


def sid(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:12]


# --------------------------------------------------------------------------- feeds
def gnews_search_url(q: str, region: str, days: int = WINDOW_DAYS) -> str:
    hl, gl, ceid = REGIONS.get(region, REGIONS["NZ"])
    query = f"{q} when:{days}d"
    return ("https://news.google.com/rss/search?" +
            urllib.parse.urlencode({"q": query, "hl": hl, "gl": gl, "ceid": ceid}))


def gnews_section_url(section: str, region: str) -> str:
    hl, gl, ceid = REGIONS.get(region, REGIONS["NZ"])
    return (f"https://news.google.com/rss/headlines/section/topic/{urllib.parse.quote(section)}?" +
            urllib.parse.urlencode({"hl": hl, "gl": gl, "ceid": ceid}))


def _text(el, tag):
    c = el.find(tag)
    return c.text if c is not None and c.text else ""


def parse_feed(xml_bytes: bytes, kind: str) -> list[dict]:
    """Parse RSS or Atom. kind: 'gnews-search' | 'gnews-top' | 'direct'."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        # Some feeds contain stray control characters
        cleaned = re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b"", xml_bytes)
        root = ET.fromstring(cleaned)
    items = root.findall(".//item")
    atom = False
    if not items:
        items = root.findall(".//{http://www.w3.org/2005/Atom}entry")
        atom = True
    feed_title = strip_tags(_text(root.find("channel"), "title")) if root.find("channel") is not None else ""
    out = []
    for rank, it in enumerate(items, start=1):
        if atom:
            ns = "{http://www.w3.org/2005/Atom}"
            title = strip_tags(_text(it, ns + "title"))
            link_el = it.find(ns + "link")
            link = link_el.get("href") if link_el is not None else ""
            pub = parse_date(_text(it, ns + "updated") or _text(it, ns + "published"))
            desc = _text(it, ns + "summary") or _text(it, ns + "content")
        else:
            title = strip_tags(_text(it, "title"))
            link = (_text(it, "link") or "").strip()
            pub = parse_date(_text(it, "pubDate") or _text(it, "{http://purl.org/dc/elements/1.1/}date"))
            desc = _text(it, "description")
        if not title or not link:
            continue
        outlet, outlet_dom = "", ""
        src = it.find("source")
        if src is not None:
            outlet = strip_tags(src.text or "")
            outlet_dom = domain_of(src.get("url", ""))
        related = []
        if kind.startswith("gnews"):
            # Google appends " - Outlet" to titles
            if outlet and title.endswith(" - " + outlet):
                title = title[: -len(" - " + outlet)].strip()
            elif " - " in title and not outlet:
                title, outlet = title.rsplit(" - ", 1)
            # Top-story descriptions list related coverage from other outlets
            for m in re.finditer(r'<a [^>]*>(.*?)</a>(?:&nbsp;|\s)*<font[^>]*>(.*?)</font>', desc or "", re.S):
                rt, ro = strip_tags(m.group(1)), strip_tags(m.group(2))
                if rt and ro:
                    related.append((rt, ro))
            snippet = ""
        else:
            outlet_dom = outlet_dom or domain_of(link)
            outlet = (OUTLET_NAMES.get(outlet_dom) or outlet or
                      feed_title.split(" | ")[0].split(" - ")[0].strip() or outlet_dom)
            snippet = strip_tags(desc)[:600]
        outlet = OUTLET_NAMES.get(outlet_dom) or re.split(r"\s+[–|-]\s+", outlet or "")[0].strip()
        out.append({
            "title": title, "url": link, "outlet": outlet or outlet_dom, "domain": outlet_dom or domain_of(link),
            "published": pub, "snippet": snippet, "rank": rank, "kind": kind, "related": related,
        })
    return out


def collect_topic(topic: dict, cfg: dict) -> list[dict]:
    jobs = []
    for q in topic.get("queries", []):
        jobs.append(("gnews-search", gnews_search_url(q["q"], q.get("region", "NZ"))))
    for tf in topic.get("top_feeds", []):
        jobs.append(("gnews-top", gnews_section_url(tf["section"], tf.get("region", "NZ"))))
    for f in topic.get("feeds", []):
        jobs.append(("direct", f))

    arts: list[dict] = []

    def run(job):
        kind, url = job
        try:
            data = FETCH(url, timeout=25)
            got = parse_feed(data, kind)
            log(f"   {len(got):3d} items  {kind:12s} {url[:110]}")
            return got
        except Exception as e:  # noqa: BLE001
            log(f"   FAILED {kind} {url[:110]}: {e}")
            return []

    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        for got in ex.map(run, jobs):
            arts.extend(got)

    cutoff = NOW - timedelta(days=WINDOW_DAYS, hours=6)
    blocked = cfg.get("blocked_sources", [])
    clean = []
    for a in arts:
        if a["published"] is None:
            a["published"] = NOW if a["kind"] == "gnews-top" else None
        if a["published"] is None or a["published"] < cutoff or a["published"] > NOW + timedelta(hours=2):
            continue
        if matches_source(a["domain"], a["outlet"], blocked):
            continue
        a["related"] = [(t, o) for t, o in a["related"] if not matches_source("", o, blocked)]
        clean.append(a)
    return clean


# --------------------------------------------------------------------------- clustering
def cluster_articles(arts: list[dict]) -> list[dict]:
    arts = sorted(arts, key=lambda a: a["published"], reverse=True)
    # Words that appear in a large share of this topic's headlines (e.g. "arsenal") say nothing about
    # which story an article is about, so ignore them when grouping.
    df: dict[str, int] = {}
    for a in arts:
        for w in tokens(a["title"]):
            df[w] = df.get(w, 0) + 1
    common = {w for w, n in df.items() if len(arts) >= 10 and n / len(arts) > 0.2}
    clusters: list[dict] = []
    for a in arts:
        tk = tokens(a["title"]) - common
        if len(tk) < 2:
            continue
        best, best_sim = None, 0.0
        for c in clusters:
            s = max(similarity(tk, c["tokens"]), similarity(tk, c["core"]))
            if s > best_sim:
                best, best_sim = c, s
        if best is not None and best_sim >= 0.5:
            best["articles"].append(a)
            best["tokens"] |= tk
        else:
            clusters.append({"articles": [a], "tokens": set(tk), "core": set(tk)})
    for c in clusters:
        arts_c = c["articles"]
        outlets = {}
        for a in arts_c:
            outlets.setdefault(a["outlet"].strip() or a["domain"], a["domain"])
            for _, ro in a["related"]:
                outlets.setdefault(ro.strip(), "")
        c["outlets"] = outlets
        c["first_seen"] = min(a["published"] for a in arts_c)
        c["last_seen"] = max(a["published"] for a in arts_c)
        c["best_top_rank"] = min([a["rank"] for a in arts_c if a["kind"] == "gnews-top"] or [999])
        c["variants"] = list({(a["title"], a["outlet"]) for a in arts_c} |
                             {r for a in arts_c for r in a["related"]})
    return clusters


def pick_representative(c: dict, topic: dict, cfg: dict) -> dict:
    preferred = topic.get("preferred_sources", []) + cfg.get("preferred_sources", [])
    paywalled = cfg.get("paywalled_sources", [])

    def score(a):
        s = 0.0
        if not matches_source(a["domain"], a["outlet"], paywalled):
            s += 10
        if matches_source(a["domain"], a["outlet"], preferred):
            s += 4
        if a["kind"] == "direct":
            s += 1.5  # direct URL + real snippet
        if topic.get("nz_boost") and a["domain"].endswith(".nz"):
            s += 2
        s -= min(len(a["title"]), 160) / 400  # mild preference for concise headlines
        # earliest credible report gets a small bonus
        s += 0.5 if a["published"] == c["first_seen"] else 0
        return s

    rep = max(c["articles"], key=score)
    rep["paywalled"] = matches_source(rep["domain"], rep["outlet"], paywalled)
    return rep


def heuristic_score(c: dict, topic: dict, cfg: dict) -> float:
    n = len(c["outlets"])
    preferred = topic.get("preferred_sources", []) + cfg.get("preferred_sources", [])
    s = 2.5 + 1.5 * math.log2(max(n, 1))
    if c["best_top_rank"] <= 10:
        s += 1.2
    elif c["best_top_rank"] <= 25:
        s += 0.6
    if any(matches_source(d, o, preferred) for o, d in c["outlets"].items()):
        s += 0.5
    if topic.get("nz_boost") and any((d or "").endswith(".nz") for d in c["outlets"].values()):
        s += 1.5
    age_h = (NOW - c["last_seen"]).total_seconds() / 3600
    s -= min(age_h / 72, 1.0) * 0.5
    if JUNK.search(c["rep"]["title"]) or sum(bool(JUNK.search(t)) for t, _ in c["variants"]) > len(c["variants"]) / 2:
        s -= 3
    return round(min(s, 8.5), 2)


# --------------------------------------------------------------------------- article text
def decode_gnews(url: str) -> str | None:
    """Resolve a news.google.com/rss/articles/... link to the publisher URL (best effort)."""
    m = re.search(r"/articles/([^?/#]+)", url)
    if not m:
        return None
    art_id = m.group(1)
    # Old-style IDs embed the URL directly in base64.
    try:
        raw = base64.urlsafe_b64decode(art_id + "=" * (-len(art_id) % 4))
        mm = re.search(rb"https?://[\x21-\x7e]+", raw)
        if mm and b"AU_yqL" not in raw[:8]:
            cand = mm.group(0).decode("ascii", "ignore")
            if "news.google" not in cand:
                return cand.rstrip("\x00\x01\xd2")
    except Exception:
        pass
    # New-style IDs: fetch signature + timestamp, then call batchexecute.
    page = None
    for base in ("https://news.google.com/articles/", "https://news.google.com/rss/articles/"):
        try:
            page = FETCH(base + art_id, timeout=15).decode("utf-8", "ignore")
            if "data-n-a-sg" in page:
                break
        except Exception:
            page = None
    if not page:
        return None
    sg = re.search(r'data-n-a-sg="([^"]+)"', page)
    ts = re.search(r'data-n-a-ts="([^"]+)"', page)
    if not sg or not ts:
        return None
    inner = ('["garturlreq",[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,null,null,null,0,1],'
             f'"X","X",1,[1,1,1],1,1,null,0,0,null,0],"{art_id}",{ts.group(1)},"{sg.group(1)}"]')
    freq = json.dumps([[["Fbv4je", inner, None, "generic"]]])
    body = urllib.parse.urlencode({"f.req": freq}).encode()
    resp = POST("https://news.google.com/_/DotsSplashUi/data/batchexecute", body,
                {"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"}, timeout=15).decode("utf-8", "ignore")
    parts = resp.split("\n\n")
    if len(parts) < 2:
        return None
    data = json.loads(parts[1])
    for row in data:
        if isinstance(row, list) and len(row) > 2 and isinstance(row[2], str) and "garturlres" in row[2]:
            return json.loads(row[2])[1]
    return None


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta = {}
        self.paras: list[str] = []
        self._in_p = 0
        self._skip = 0
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key in ("og:description", "description", "twitter:description") and a.get("content"):
                self.meta.setdefault(key, a["content"])
        elif tag in ("script", "style", "noscript", "figcaption", "aside", "nav", "footer"):
            self._skip += 1
        elif tag == "p":
            self._in_p += 1
            self._buf = []

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "figcaption", "aside", "nav", "footer"):
            self._skip = max(0, self._skip - 1)
        elif tag == "p" and self._in_p:
            self._in_p -= 1
            t = re.sub(r"\s+", " ", "".join(self._buf)).strip()
            if len(t) >= 60 and not re.search(r"(cookie|subscribe|sign up|newsletter|all rights reserved)", t, re.I):
                self.paras.append(t)

    def handle_data(self, data):
        if self._in_p and not self._skip:
            self._buf.append(data)


def fetch_article_text(url: str, limit: int = 1400) -> tuple[str, str]:
    raw = FETCH(url, timeout=15, max_bytes=1_500_000)
    text = raw.decode("utf-8", "ignore")
    p = _TextExtractor()
    try:
        p.feed(text)
    except Exception:
        pass
    desc = p.meta.get("og:description") or p.meta.get("description") or p.meta.get("twitter:description") or ""
    body = ""
    for para in p.paras[:8]:
        if len(body) + len(para) > limit:
            break
        body += para + " "
    return html.unescape(desc).strip(), body.strip()


# --------------------------------------------------------------------------- AI
IMPORTANCE_GUIDE = """Importance scale (be strict - the reader only wants genuinely important news, never filler):
 9-10  major story with national/international significance, or a defining moment for this topic
 7-8   significant development that someone following this topic closely would definitely want to know
 5-6   notable but fairly routine (ordinary match result, minor signing, incremental update)
 0-4   minor, routine, opinion/analysis, previews, listicles, rumours, betting tips, or clickbait
Weigh how many independent outlets are reporting it (more outlets = more important) and how recent it is."""


def build_prompt(topic: dict, cands: list[dict]) -> str:
    lines = [
        f"Topic: {topic['name']}",
        f"Topic scope: {topic.get('description', '')}",
        f"Current time (UTC): {iso(NOW)}",
        "",
        IMPORTANCE_GUIDE,
        "",
        "For EVERY candidate story below decide:",
        " - relevant: true only if it is genuinely about this topic's scope (exclude same-name teams/people, off-topic items).",
        " - duplicate_of: the id of another candidate that is the SAME story, else null.",
        " - importance: integer 0-10 using the scale above.",
        " - summary: 2-3 plain sentences (longer only if essential) stating what happened and why it matters. Use ONLY the "
        "information given; never invent facts, scores, quotes or numbers. No preamble like 'This article'.",
        "",
        'Reply with JSON only: {"stories":[{"id":1,"relevant":true,"duplicate_of":null,"importance":7,"summary":"..."}]}',
        "",
        "Candidates:",
    ]
    for i, c in enumerate(cands, start=1):
        age_last = (NOW - c["last_seen"]).total_seconds() / 3600
        age_first = (NOW - c["first_seen"]).total_seconds() / 3600
        lines.append(f"[{i}] outlets reporting: {len(c['outlets'])} ({', '.join(list(c['outlets'])[:8])}); "
                     f"first reported {age_first:.0f}h ago, latest {age_last:.0f}h ago"
                     + (f"; Google top-stories rank {c['best_top_rank']}" if c["best_top_rank"] < 999 else ""))
        for t, o in c["variants"][:5]:
            lines.append(f'    headline: "{t}" ({o})')
        txt = (c.get("desc", "") + " " + c.get("body", "")).strip() or c["rep"].get("snippet", "")
        if txt:
            lines.append(f"    text: {txt[:900]}")
    return "\n".join(lines)


SYSTEM = ("You are a meticulous news editor producing a concise, noise-free daily briefing for one busy reader "
          "in New Zealand. You output strictly valid JSON.")


class AIUnavailable(Exception):
    pass


def ai_call(prompt: str, cfg: dict) -> dict:
    s = cfg["settings"]
    provider = os.environ.get("AI_PROVIDER", s.get("ai_provider", "github")).lower()
    if provider == "none":
        raise AIUnavailable("AI disabled")
    if provider == "gemini" or (provider == "auto" and os.environ.get("GEMINI_API_KEY")):
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise AIUnavailable("GEMINI_API_KEY not set - add it under Settings > Secrets and variables > Actions")
        models = [s.get("gemini_model", "gemini-flash-latest"), "gemini-flash-latest", "gemini-flash-lite-latest",
                  "gemini-2.5-flash", "gemini-2.5-flash-lite"]
        last = None
        for model in dict.fromkeys(models):
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            body = {"systemInstruction": {"parts": [{"text": SYSTEM}]},
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"}}
            try:
                raw = _post_json_retry(url, body, {"x-goog-api-key": key})
                text = raw["candidates"][0]["content"]["parts"][0]["text"]
                return _parse_json(text)
            except AIUnavailable:
                raise
            except Exception as e:  # noqa: BLE001
                last = e
                log(f"   gemini {model} failed: {str(e)[:200]}")
        raise RuntimeError(f"all Gemini models failed: {last}")
    if provider == "auto" and not os.environ.get("GITHUB_TOKEN"):
        raise AIUnavailable("no AI key configured")
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_MODELS_TOKEN")
    if not token:
        raise AIUnavailable("GITHUB_TOKEN not set")
    last = None
    new_ep = "https://models.github.ai/inference/chat/completions"
    old_ep = "https://models.inference.ai.azure.com/chat/completions"  # earlier GitHub Models address
    m1 = s.get("ai_model", "openai/gpt-4.1-mini")
    m2 = s.get("ai_fallback_model", "openai/gpt-4o-mini")
    attempts = [(new_ep, m1, True), (new_ep, m1, False), (new_ep, m2, False),
                (old_ep, m1.split("/")[-1], False), (old_ep, m2.split("/")[-1], False)]
    for endpoint, model, json_mode in attempts:
        body = {"model": model, "temperature": 0.2, "max_tokens": 2500,
                "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        try:
            raw = _post_json_retry(endpoint, body,
                                   {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                    "X-GitHub-Api-Version": "2022-11-28"})
            content = ((raw.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            if raw.get("_not_json"):
                raise AIUnavailable("GitHub Models returned no AI answer (service not available)")
            if not content.strip():
                raise RuntimeError(f"empty reply: {json.dumps(raw)[:200]}")
            if attempts[0] != (endpoint, model, json_mode):
                log(f"   AI OK via {endpoint.split('/')[2]} {model}")
            return _parse_json(content)
        except AIUnavailable:
            raise
        except Exception as e:  # noqa: BLE001
            last = e
            log(f"   model {model} @ {endpoint.split('/')[2]} failed: {str(e)[:200]}")
    raise RuntimeError(f"all models failed: {last}")


def _post_json_retry(url, body, headers, tries=3):
    h = {"Content-Type": "application/json"}
    h.update(headers)
    for attempt in range(tries):
        try:
            raw = POST(url, json.dumps(body).encode(), h, timeout=90)
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                if raw.strip() == b"OK":
                    return {"_not_json": True}
                raise RuntimeError(f"non-JSON response ({len(raw)} bytes): {raw[:200]!r}")
        except urllib.error.HTTPError as e:
            detail = e.read()[:300].decode("utf-8", "ignore")
            if e.code in (400, 401, 403) and "API key" in detail or e.code in (401, 403):
                raise AIUnavailable(f"HTTP {e.code}: {detail}")
            if e.code == 429:
                wait = int(e.headers.get("Retry-After", "0") or 0)
                if wait > 90 or attempt == tries - 1:
                    raise AIUnavailable(f"rate limited ({wait}s): {detail}")
                time.sleep(max(wait, 20))
                continue
            if attempt == tries - 1:
                raise RuntimeError(f"HTTP {e.code}: {detail}")
            time.sleep(5)
    raise RuntimeError("unreachable")


def _parse_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise
        return json.loads(m.group(0))


# --------------------------------------------------------------------------- cache
def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def cache_lookup(cache: dict, topic_id: str, c: dict) -> dict | None:
    best, best_sim = None, 0.0
    for e in cache.get("stories", {}).values():
        if e.get("topic") != topic_id:
            continue
        s = similarity(c["core"], set(e["tokens"]))
        if s > best_sim:
            best, best_sim = e, s
    if not best or best_sim < 0.7:
        return None
    age_h = (NOW - parse_date(best["at"])).total_seconds() / 3600
    grew = len(c["outlets"]) >= max(3, 2 * best.get("n_outlets", 1))
    if age_h > 30 or grew:
        return None
    return best


# --------------------------------------------------------------------------- main
def build():
    cfg = load_json(CONFIG_PATH, None)
    if not cfg:
        sys.exit("config/topics.json missing or invalid")
    s = cfg["settings"]
    cache = load_json(CACHE_PATH, {"stories": {}, "resolved": {}})
    cache.setdefault("stories", {})
    cache.setdefault("resolved", {})
    n_cand = int(s.get("candidates_per_topic", 8))
    ai_ok = True
    ai_used = 0
    ai_errors = []
    topics_out, all_stories = [], []

    for topic in cfg["topics"]:
        if not topic.get("enabled", True):
            continue
        log(f"\n== {topic['name']}")
        arts = collect_topic(topic, cfg)
        clusters = cluster_articles(arts)
        for c in clusters:
            c["rep"] = pick_representative(c, topic, cfg)
            c["h"] = heuristic_score(c, topic, cfg)
        clusters.sort(key=lambda c: c["h"], reverse=True)
        cands = clusters[:n_cand]
        log(f"   {len(arts)} articles -> {len(clusters)} stories -> {len(cands)} candidates")

        # Resolve publisher URLs + fetch article text for candidates not already cached
        need = []
        for c in cands:
            c["cached"] = cache_lookup(cache, topic["id"], c)
            if c["cached"] is None:
                need.append(c)
            rep = c["rep"]
            c["real_url"] = rep["url"] if rep["kind"] == "direct" else cache["resolved"].get(rep["url"])

        def enrich(c):
            rep = c["rep"]
            try:
                if not c["real_url"] and "news.google.com" in rep["url"] and time.time() < RUN_DEADLINE:
                    c["real_url"] = decode_gnews(rep["url"])
                    time.sleep(0.3)
                if c["real_url"] and c["cached"] is None and time.time() < RUN_DEADLINE:
                    c["desc"], c["body"] = fetch_article_text(c["real_url"])
            except Exception as e:  # noqa: BLE001
                log(f"   enrich failed ({rep['outlet']}): {str(e)[:120]}")

        with cf.ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(enrich, cands))
        for c in cands:
            if c.get("real_url"):
                cache["resolved"][c["rep"]["url"]] = c["real_url"]

        # AI judgement for uncached candidates
        verdicts: dict[int, dict] = {}
        need_idx = [i for i, c in enumerate(cands, start=1) if c["cached"] is None]
        if need and ai_ok:
            sub = [cands[i - 1] for i in need_idx]
            try:
                res = ai_call(build_prompt(topic, sub), cfg)
                ai_used += 1
                for v in res.get("stories", []):
                    try:
                        k = int(v.get("id"))
                    except Exception:
                        continue
                    if 1 <= k <= len(sub):
                        dup = v.get("duplicate_of")
                        if isinstance(dup, (int, float)) and 1 <= int(dup) <= len(sub) and int(dup) != k:
                            v["duplicate_of"] = need_idx[int(dup) - 1]
                        else:
                            v["duplicate_of"] = None
                        verdicts[need_idx[k - 1]] = v
                time.sleep(7)  # stay under free-tier requests/minute
            except AIUnavailable as e:
                ai_ok = False
                ai_errors.append(str(e)[:200])
                log(f"   AI unavailable, using heuristic for the rest of the run: {e}")
            except Exception as e:  # noqa: BLE001
                ai_errors.append(str(e)[:200])
                log(f"   AI failed for topic, heuristic used: {e}")

        # Merge AI duplicates
        for i, v in list(verdicts.items()):
            d = v.get("duplicate_of")
            if d and d in verdicts and d != i and not verdicts[d].get("duplicate_of"):
                tgt, src = cands[d - 1], cands[i - 1]
                tgt["outlets"].update(src["outlets"])
                tgt["last_seen"] = max(tgt["last_seen"], src["last_seen"])
                tgt["first_seen"] = min(tgt["first_seen"], src["first_seen"])
                v["_drop"] = True

        stories = []
        floor = topic.get("min_importance", s.get("min_importance", 6)) - 2
        for i, c in enumerate(cands, start=1):
            rep = c["rep"]
            v = verdicts.get(i)
            cached = c["cached"]
            if v is not None:
                if v.get("_drop") or not v.get("relevant", True):
                    imp, summary, ai = -1, "", True
                else:
                    imp = float(v.get("importance", 0))
                    summary = str(v.get("summary", "")).strip()
                    ai = True
                cache["stories"][sid(topic["id"], rep["title"])] = {
                    "topic": topic["id"], "tokens": sorted(c["core"]), "importance": imp, "summary": summary,
                    "n_outlets": len(c["outlets"]), "at": iso(NOW), "ai": True}
            elif cached is not None:
                imp, summary, ai = cached["importance"], cached["summary"], cached.get("ai", False)
            else:
                imp = c["h"]
                summary = (c.get("desc") or rep.get("snippet") or "").strip()
                if not summary:
                    alt = [f"“{t}” ({o})" for t, o in c["variants"] if t != rep["title"]][:2]
                    summary = ("Also reported as " + " and ".join(alt) + ".") if alt else ""
                if len(summary) > 420:
                    summary = summary[:420].rsplit(" ", 1)[0] + "…"
                ai = False
            if imp < floor or (not summary and imp < 0):
                continue
            stories.append({
                "id": sid(topic["id"], rep["title"]),
                "topic": topic["id"],
                "headline": rep["title"],
                "outlet": rep["outlet"],
                "url": c.get("real_url") or rep["url"],
                "paywalled": rep.get("paywalled", False),
                "summary": summary,
                "importance": round(float(imp), 1),
                "outlets": list(c["outlets"])[:12],
                "n_outlets": len(c["outlets"]),
                "first_seen": iso(c["first_seen"]),
                "last_seen": iso(c["last_seen"]),
                "ai": ai,
                "_tokens": c["core"],
            })
        stories.sort(key=lambda x: x["importance"], reverse=True)
        all_stories.extend(stories)
        topics_out.append({
            "id": topic["id"], "name": topic["name"], "group": topic.get("group", topic["name"]),
            "order": topic.get("order", 99),
            "min_importance": topic.get("min_importance", s.get("min_importance", 6)),
        })

    # Cross-topic de-duplication: keep a story only in its best-fitting topic
    order_index = {t["id"]: i for i, t in enumerate(topics_out)}
    all_stories.sort(key=lambda x: (-x["importance"], order_index[x["topic"]]))
    kept = []
    for st in all_stories:
        if any(k["topic"] != st["topic"] and similarity(k["_tokens"], st["_tokens"]) >= 0.6 for k in kept):
            continue
        kept.append(st)
    for st in kept:
        st.pop("_tokens", None)

    # Prune cache
    cutoff = NOW - timedelta(days=9)
    cache["stories"] = {k: v for k, v in cache["stories"].items() if parse_date(v["at"]) and parse_date(v["at"]) > cutoff}
    if len(cache["resolved"]) > 4000:
        cache["resolved"] = dict(list(cache["resolved"].items())[-3000:])

    briefing = {
        "generated_at": iso(NOW),
        "ai": {"provider": os.environ.get("AI_PROVIDER", s.get("ai_provider")), "calls": ai_used,
               "available": ai_ok, "errors": ai_errors[:5]},
        "default_min_importance": s.get("min_importance", 6),
        "max_per_topic": s.get("max_per_topic", 5),
        "topics": topics_out,
        "stories": kept,
    }
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(os.path.join(OUT_DIR, "briefing.json"), "w") as f:
        json.dump(briefing, f, ensure_ascii=False, indent=1)
    with open(os.path.join(OUT_DIR, "widget.json"), "w") as f:
        json.dump(build_widget(briefing), f, ensure_ascii=False, indent=1)
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    with open(CACHE_PATH, "w") as f:
        json.dump(cache, f, ensure_ascii=False)
    log(f"\nDone: {len(kept)} stories across {len(topics_out)} topics; AI calls: {ai_used}; AI ok: {ai_ok}")


def build_widget(b: dict) -> dict:
    """One headline per topic group, most important first; past 24h, falling back to 48h."""
    tmeta = {t["id"]: t for t in b["topics"]}
    items = []
    for hours in (24, 48):
        since = NOW - timedelta(hours=hours)
        best = {}
        for st in b["stories"]:
            t = tmeta[st["topic"]]
            if st["importance"] < t["min_importance"] or parse_date(st["last_seen"]) < since:
                continue
            g = t["group"]
            if g not in best or st["importance"] > best[g]["importance"]:
                best[g] = st
        if best:
            items = sorted(best.values(), key=lambda x: -x["importance"])
            break
    return {
        "generated_at": b["generated_at"],
        "items": [{"group": tmeta[s["topic"]]["group"], "topic": tmeta[s["topic"]]["name"],
                   "headline": s["headline"], "outlet": s["outlet"], "url": s["url"],
                   "importance": s["importance"]} for s in items],
    }


if __name__ == "__main__":
    build()
