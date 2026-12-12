#!/usr/bin/env python3
"""
pull_lykanthropos_lore.py

Bulk-extract the Dominion Encyclopedia (dominion.lykanthropos.com) from
Wayback Machine snapshots. The live wiki is dead but the Wayback CDX API
has captures.

Workflow
--------
1. Query Wayback CDX API for unique URLs under dominion.lykanthropos.com/wiki/*
   (collapse=urlkey gives one row per unique URL, killing 431 -> ~80-120)
2. Filter: drop image assets, skin files, edit/history/talk/file pages
3. For each remaining article, fetch the snapshot and extract the article
   body from the MediaWiki HTML
4. Auto-categorize: races / people / world / misc
5. Write as markdown with provenance headers, plus an index file

Usage
-----
    pip install requests beautifulsoup4

    python pull_lykanthropos_lore.py
    python pull_lykanthropos_lore.py --out lore_dump --year 2011
    python pull_lykanthropos_lore.py --limit 5  # smoke test

Output
------
    lore_dump/
    |-- _index.md            # master list, browse this first
    |-- _categorize_log.md   # what was kept vs dropped, with reasons
    |-- races/<Race>.md
    |-- people/<Person>.md
    |-- world/<Topic>.md
    +-- misc/<Topic>.md
"""

import argparse
import re
import sys
import time
from pathlib import Path
from urllib.parse import unquote

try:
    import requests
    from bs4 import BeautifulSoup
except ImportError:
    sys.exit("Install dependencies first: pip install requests beautifulsoup4")


CDX_API = "https://web.archive.org/cdx/search/cdx"
TARGET = "dominion.lykanthropos.com/wiki/*"

ARTICLE_PATTERN = re.compile(r"/wiki/index\.php/([^?#]+)$")

SKIP_PATTERNS = [
    re.compile(r"/wiki/images/"),
    re.compile(r"/wiki/skins/"),
    re.compile(r"/wiki/extensions/"),
    re.compile(r"action=edit"),
    re.compile(r"action=history"),
    re.compile(r"action=raw"),
    re.compile(r"action=info"),
    re.compile(r"/wiki/index\.php/Talk:"),
    re.compile(r"/wiki/index\.php/User:"),
    re.compile(r"/wiki/index\.php/User_talk:"),
    re.compile(r"/wiki/index\.php/File:"),
    re.compile(r"/wiki/index\.php/MediaWiki:"),
    re.compile(r"/wiki/index\.php/Help:"),
]

KEEP_OVERRIDE = [
    re.compile(r"/wiki/index\.php/Special:AllPages"),
]

CATEGORY_RULES = [
    ("races", [
        "Human", "Dwarf", "Wood_Elf", "Halfling", "Gnome", "Merfolk", "Sylvan",
        "Firewalker", "Spirit", "Kobold", "Goblin", "Troll", "Dark_Elf",
        "Undead", "Lycanthrope", "Lizardfolk", "Icekin", "Orc", "Nomad",
        "Nox", "Vampire", "Race", "Elf",
    ]),
    ("people", [
        "Ross", "Wigdor", "Kamikaze", "Player", "Celtillus", "Mickles",
        "Sparticus", "Lala", "Dreki", "Fingal", "Ladeda", "Rio", "Talium",
    ]),
    ("world", [
        "Storyline", "Lore", "History", "World", "Planewalker", "Lich_King",
        "Lich-King", "Titan", "Dragon", "Tome", "Plane", "Geography", "Realm",
        "Round", "Universe",
    ]),
]


def cdx_search(target=TARGET, year=None):
    """Query the Wayback CDX API; return one row per unique URL."""
    params = {
        "url": target,
        "output": "json",
        "collapse": "urlkey",
        "fl": "timestamp,original,statuscode,mimetype",
    }
    if year:
        params["from"] = f"{year}0101"
        params["to"] = f"{year}1231"
    print(f"Querying CDX API for {target}...")
    r = requests.get(CDX_API, params=params, timeout=60)
    r.raise_for_status()
    rows = r.json()
    if not rows:
        return []
    headers, *data = rows
    return [dict(zip(headers, row)) for row in data]


def filter_articles(rows):
    """Partition CDX rows into keep / drop with reasons."""
    keep = []
    drop = []
    for row in rows:
        url = row["original"]
        if any(p.search(url) for p in KEEP_OVERRIDE):
            keep.append(row)
            continue
        skip_match = next((p.pattern for p in SKIP_PATTERNS if p.search(url)), None)
        if skip_match:
            drop.append((row, f"skip: {skip_match}"))
            continue
        if not ARTICLE_PATTERN.search(url):
            drop.append((row, "not an article URL"))
            continue
        status = row.get("statuscode", "-")
        if status not in ("200", "-"):
            drop.append((row, f"status {status}"))
            continue
        keep.append(row)
    return keep, drop


def categorize(article_title):
    """Pick a folder for an article based on title keywords."""
    for cat, keywords in CATEGORY_RULES:
        for kw in keywords:
            if kw.lower() in article_title.lower():
                return cat
    return "misc"


def extract_article_body(html):
    """Strip MediaWiki chrome and return readable article text."""
    soup = BeautifulSoup(html, "html.parser")

    body = (
        soup.find(id="mw-content-text")
        or soup.find(id="bodyContent")
        or soup.find("div", class_="mw-parser-output")
    )
    if not body:
        return None

    drop_selectors = [
        "#siteSub", ".printfooter", "#catlinks", "#jump-to-nav",
        ".mw-editsection", ".toc", "#contentSub", "#mw-navigation",
        "#mw-page-base", "#mw-head-base", ".navbox", ".mw-jump-link",
        "script", "style",
    ]
    for sel in drop_selectors:
        for el in body.select(sel):
            el.decompose()

    text = body.get_text(separator="\n", strip=True)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def fetch_snapshot(timestamp, original_url, session):
    """Fetch a Wayback snapshot. The 'id_' modifier returns the original
    page without Wayback's wrapper UI, which makes extraction much cleaner."""
    url = f"https://web.archive.org/web/{timestamp}id_/{original_url}"
    r = session.get(url, timeout=60)
    r.raise_for_status()
    return r.text


def slugify(name):
    return re.sub(r"[^A-Za-z0-9._-]", "_", name)


def main():
    parser = argparse.ArgumentParser(
        description="Pull Dominion Encyclopedia lore from Wayback Machine"
    )
    parser.add_argument("--out", default="lore_dump", help="Output directory")
    parser.add_argument("--year", default=None,
                        help="Restrict CDX query to this year (e.g. 2011)")
    parser.add_argument("--limit", type=int, default=None,
                        help="Stop after N articles (smoke test)")
    parser.add_argument("--sleep", type=float, default=0.5,
                        help="Seconds between fetches")
    args = parser.parse_args()

    out = Path(args.out)
    out.mkdir(exist_ok=True)
    for sub in ("races", "people", "world", "misc"):
        (out / sub).mkdir(exist_ok=True)

    rows = cdx_search(year=args.year)
    print(f"CDX returned {len(rows)} unique URLs.")
    if not rows:
        sys.exit("No results. Try without --year, or check connectivity.")

    keep, drop = filter_articles(rows)
    print(f"Kept {len(keep)} articles, dropped {len(drop)}.")

    log = out / "_categorize_log.md"
    log_lines = ["# Categorize log\n", f"Source: {TARGET}\n",
                 f"Year filter: {args.year or 'all'}\n", "## Kept\n"]
    log_lines += [f"- `{r['original']}` (snapshot {r['timestamp']})" for r in keep]
    log_lines.append("\n## Dropped\n")
    log_lines += [f"- `{r['original']}` (snapshot {r['timestamp']}) - {reason}"
                  for r, reason in drop]
    log.write_text("\n".join(log_lines))
    print(f"Wrote {log}")

    session = requests.Session()
    session.headers["User-Agent"] = "lore-recovery (opendominion community)"

    index = []
    for i, row in enumerate(keep):
        if args.limit and i >= args.limit:
            print(f"\nReached --limit {args.limit}, stopping.")
            break

        url = row["original"]
        match = ARTICLE_PATTERN.search(url)
        if not match:
            continue
        raw_title = match.group(1)
        title = unquote(raw_title).replace("_", " ")
        cat = categorize(raw_title)
        slug = slugify(raw_title)
        out_file = out / cat / f"{slug}.md"

        if out_file.exists():
            print(f"  [{i+1}/{len(keep)}] [skip - already have] {cat}/{title}")
            index.append((cat, title, f"{cat}/{slug}.md", row["timestamp"]))
            continue

        print(f"  [{i+1}/{len(keep)}] {cat}/{title}")
        try:
            html = fetch_snapshot(row["timestamp"], url, session)
            body = extract_article_body(html)
            if not body:
                print(f"      no article body extracted")
                continue
            wayback_url = f"https://web.archive.org/web/{row['timestamp']}/{url}"
            out_file.write_text(
                f"# {title}\n\n"
                f"> **Original:** {url}\n"
                f"> **Snapshot:** {row['timestamp']}\n"
                f"> **Wayback:** {wayback_url}\n\n"
                f"---\n\n"
                f"{body}\n"
            )
            index.append((cat, title, f"{cat}/{slug}.md", row["timestamp"]))
        except Exception as e:
            print(f"      error: {e}")
        time.sleep(args.sleep)

    idx = out / "_index.md"
    idx_lines = [
        "# Lykanthropos Lore Dump - Index\n",
        f"Pulled from Wayback Machine snapshots of {TARGET}",
        f"Year filter: {args.year or 'all years'}",
        f"Total articles: {len(index)}\n",
    ]
    for cat in ("races", "people", "world", "misc"):
        items = sorted([x for x in index if x[0] == cat], key=lambda x: x[1])
        if not items:
            continue
        idx_lines.append(f"\n## {cat.title()} ({len(items)})\n")
        for _, title, path, ts in items:
            idx_lines.append(f"- [{title}](./{path}) - snapshot `{ts}`")
    idx.write_text("\n".join(idx_lines))

    print(f"\nDone. {len(index)} articles in {out}/")
    print(f"Start with {out}/_index.md")


if __name__ == "__main__":
    main()