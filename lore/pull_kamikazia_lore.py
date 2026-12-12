#!/usr/bin/env python3
"""
pull_kamikaze_lore.py

Bulk-extract the original Dominion Classic site (kamikazegames.com) from
Wayback Machine snapshots. Sibling to pull_lykanthropos_lore.py — but
since this site was static HTML, not MediaWiki, extraction is generic.

High-value targets (per OD lore v3 analysis):
  /dominion/scribes/           original race flavour text
  /dominion/OldScribes/        per-round rule docs, possibly per-round storylines
  /dominion/index.htm          homepage (Round 47 storyline lived here)

Usage
-----
    pip install requests beautifulsoup4
    python pull_kamikaze_lore.py --limit 5
    python pull_kamikaze_lore.py --year 2008
    python pull_kamikaze_lore.py
"""

import argparse
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

try:
    import requests
    from bs4 import BeautifulSoup
except ImportError:
    sys.exit("Install: pip install requests beautifulsoup4")


CDX_API = "https://web.archive.org/cdx/search/cdx"
TARGET = "kamikazegames.com/*"

ARTICLE_EXTENSIONS = re.compile(r"\.html?$", re.IGNORECASE)

SKIP_PATTERNS = [
    re.compile(r"\.(jpg|jpeg|png|gif|bmp|ico|css|js|swf|pdf|zip|mp3)(\?|$)", re.I),
    re.compile(r"/cgi-bin/"),
    re.compile(r"\?action="),
    re.compile(r"/(login|signup|register|account|forum)\b", re.I),
]

# Path-based category routing — first match wins
PATH_RULES = [
    ("oldscribes", re.compile(r"/dominion/OldScribes/", re.I)),
    ("scribes",    re.compile(r"/dominion/scribes/", re.I)),
    ("world",      re.compile(r"/dominion/(index|storyline|lore|home|news)\.html?$", re.I)),
]


def cdx_search(target=TARGET, year=None):
    params = {
        "url": target,
        "output": "json",
        "collapse": "urlkey",
        "fl": "timestamp,original,statuscode,mimetype",
    }
    if year:
        params["from"] = f"{year}0101"
        params["to"] = f"{year}1231"
    print(f"Querying CDX for {target}...")
    r = requests.get(CDX_API, params=params, timeout=60)
    r.raise_for_status()
    rows = r.json()
    if not rows:
        return []
    headers, *data = rows
    return [dict(zip(headers, row)) for row in data]


def filter_pages(rows):
    keep, drop = [], []
    for row in rows:
        url = row["original"]
        skip_match = next((p.pattern for p in SKIP_PATTERNS if p.search(url)), None)
        if skip_match:
            drop.append((row, f"skip: {skip_match}"))
            continue
        path = urlparse(url).path
        is_html = (path == "" or path.endswith("/") or ARTICLE_EXTENSIONS.search(path))
        if not is_html:
            drop.append((row, "not an HTML page"))
            continue
        if row.get("statuscode", "-") not in ("200", "-"):
            drop.append((row, f"status {row.get('statuscode')}"))
            continue
        keep.append(row)
    return keep, drop


def categorize(url):
    for cat, pat in PATH_RULES:
        if pat.search(url):
            return cat
    return "misc"


def extract_text(html):
    """Generic chrome-stripping for static HTML sites. No MediaWiki anchor."""
    soup = BeautifulSoup(html, "html.parser")

    for tag in soup(["script", "style", "noscript", "nav", "header",
                     "footer", "aside", "iframe"]):
        tag.decompose()

    chrome_re = re.compile(r"(nav|menu|header|footer|sidebar|advert|banner|breadcrumb)", re.I)
    for el in soup.find_all(attrs={"class": chrome_re}):
        el.decompose()
    for el in soup.find_all(attrs={"id": chrome_re}):
        el.decompose()

    main = (soup.find("main") or
            soup.find("article") or
            soup.find(attrs={"id": re.compile(r"content|main|body", re.I)}) or
            soup.find(attrs={"class": re.compile(r"content|main|body", re.I)}) or
            soup.find("body"))
    if not main:
        return None

    text = main.get_text(separator="\n", strip=True)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() or None


def fetch(timestamp, url, session):
    wb = f"https://web.archive.org/web/{timestamp}id_/{url}"
    r = session.get(wb, timeout=60)
    r.raise_for_status()
    return r.text


def slugify(name):
    s = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    s = re.sub(r"_+", "_", s).strip("_")
    return s or "page"


def filename_from_url(url):
    """OldScribes/Round55/Scribes.htm -> Round55_Scribes
       scribes/orc.htm                -> orc
       /dominion/index.htm            -> index"""
    path = urlparse(url).path
    parts = [p for p in path.split("/") if p]
    if not parts:
        return "root"
    if "OldScribes" in parts:
        idx = parts.index("OldScribes")
        tail = parts[idx + 1:]
        return slugify("_".join(p.rsplit(".", 1)[0] for p in tail) or "OldScribes_root")
    leaf = parts[-1]
    return slugify(leaf.rsplit(".", 1)[0])


def main():
    parser = argparse.ArgumentParser(description="Pull Dominion Classic site from Wayback")
    parser.add_argument("--out", default="kamikaze_dump")
    parser.add_argument("--year", default=None)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--sleep", type=float, default=0.5)
    args = parser.parse_args()

    out = Path(args.out)
    out.mkdir(exist_ok=True)
    for sub in ("scribes", "oldscribes", "world", "misc"):
        (out / sub).mkdir(exist_ok=True)

    rows = cdx_search(year=args.year)
    print(f"CDX returned {len(rows)} unique URLs.")
    if not rows:
        sys.exit("No results.")

    keep, drop = filter_pages(rows)
    print(f"Kept {len(keep)} pages, dropped {len(drop)}.")

    log = out / "_categorize_log.md"
    log_lines = ["# Categorize log\n", f"Source: {TARGET}\n",
                 f"Year filter: {args.year or 'all'}\n", "## Kept\n"]
    log_lines += [f"- `{r['original']}` (snapshot {r['timestamp']})" for r in keep]
    log_lines.append("\n## Dropped\n")
    log_lines += [f"- `{r['original']}` - {reason}" for r, reason in drop]
    log.write_text("\n".join(log_lines))

    session = requests.Session()
    session.headers["User-Agent"] = "lore-recovery (opendominion community)"

    index = []
    for i, row in enumerate(keep):
        if args.limit and i >= args.limit:
            print(f"\nReached --limit {args.limit}, stopping.")
            break
        url = row["original"]
        cat = categorize(url)
        slug = filename_from_url(url)
        out_file = out / cat / f"{slug}.md"

        n = 1
        while out_file.exists():
            n += 1
            out_file = out / cat / f"{slug}_{n}.md"

        print(f"  [{i+1}/{len(keep)}] {cat}/{out_file.name}")
        try:
            html = fetch(row["timestamp"], url, session)
            body = extract_text(html)
            if not body:
                print(f"      no text extracted")
                continue
            wb_url = f"https://web.archive.org/web/{row['timestamp']}/{url}"
            out_file.write_text(
                f"# {url}\n\n"
                f"> **Original:** {url}\n"
                f"> **Snapshot:** {row['timestamp']}\n"
                f"> **Wayback:** {wb_url}\n\n"
                f"---\n\n"
                f"{body}\n"
            )
            index.append((cat, url, str(out_file.relative_to(out)), row["timestamp"]))
        except Exception as e:
            print(f"      error: {e}")
        time.sleep(args.sleep)

    idx = out / "_index.md"
    idx_lines = [
        "# Kamikaze Games (Dominion Classic) Lore Dump - Index\n",
        f"Pulled from {TARGET}, year filter: {args.year or 'all'}",
        f"Total pages: {len(index)}\n",
    ]
    for cat in ("oldscribes", "scribes", "world", "misc"):
        items = sorted([x for x in index if x[0] == cat], key=lambda x: x[1])
        if not items:
            continue
        idx_lines.append(f"\n## {cat.title()} ({len(items)})\n")
        for _, url, path, ts in items:
            idx_lines.append(f"- [{url}](./{path}) - `{ts}`")
    idx.write_text("\n".join(idx_lines))

    print(f"\nDone. {len(index)} pages in {out}/")
    print(f"Start with {out}/_index.md")


if __name__ == "__main__":
    main()