#!/usr/bin/env python3
"""
pull_homepage_versions.py

Sibling to pull_kamikazia_lore.py and pull_lokanthropos_lore.py — but
instead of crawling many URLs at one snapshot, this pulls many snapshots
of *one* URL. Goal: track the evolution of Ross's homepage storyline.

The Classic homepage `kamikazegames.com/dominion/index.html` carried the
canonical storyline text for most of Classic's lifetime. The text changed
across years (Caedair Hold era 2000 -> Julius Nox era 2001 -> Lich King
Nox era 2008+). This script captures every unique-content snapshot so we
can diff them and find the transition points.

Workflow
--------
1. CDX query for the URL with collapse=digest (one row per unique
   content fingerprint, killing near-duplicate captures)
2. Fetch each snapshot via the Wayback `id_` modifier (raw, no toolbar)
3. Strip HTML chrome and write each as a markdown file with the same
   provenance header used by the sibling scripts
4. Build an _index.md sorted chronologically

Usage
-----
    pip install requests beautifulsoup4

    python pull_homepage_versions.py
    python pull_homepage_versions.py --url "kamikazegames.com/dominion/index.html"
    python pull_homepage_versions.py --out homepage_versions --limit 5

Output
------
    homepage_versions/
    |-- _index.md
    |-- _categorize_log.md
    |-- index_20001110010200.md
    |-- index_20011117024800.md
    +-- ...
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

# Default target. Use a wildcard to catch the .html and .htm variants and
# both `www` / bare-host forms — Wayback indexes them as separate URLs.
DEFAULT_TARGET = "kamikazegames.com/dominion/index*"

SKIP_PATTERNS = [
    re.compile(r"\.(jpg|jpeg|png|gif|bmp|ico|css|js|swf|pdf|zip|mp3)(\?|$)", re.I),
]


def cdx_search(target=DEFAULT_TARGET, year=None):
    """Query CDX for the URL; collapse=digest yields unique content only."""
    params = {
        "url": target,
        "output": "json",
        "collapse": "digest",
        "fl": "timestamp,original,statuscode,mimetype,digest",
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
    """Drop assets and non-200 captures; everything else is fair game."""
    keep, drop = [], []
    for row in rows:
        url = row["original"]
        skip_match = next((p.pattern for p in SKIP_PATTERNS if p.search(url)), None)
        if skip_match:
            drop.append((row, f"skip: {skip_match}"))
            continue
        path = urlparse(url).path
        # only keep URLs that actually point at the index page itself
        if not re.search(r"/dominion/?(index\.html?)?$", path, re.I):
            drop.append((row, f"path mismatch: {path}"))
            continue
        if row.get("statuscode", "-") not in ("200", "-"):
            drop.append((row, f"status {row.get('statuscode')}"))
            continue
        keep.append(row)
    return keep, drop


def extract_text(html):
    """Generic chrome stripping. Same approach as pull_kamikazia_lore."""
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


def main():
    parser = argparse.ArgumentParser(description="Pull every unique-content snapshot of a URL")
    parser.add_argument("--url", default=DEFAULT_TARGET,
                        help=f"Target URL pattern (default: {DEFAULT_TARGET})")
    parser.add_argument("--out", default="homepage_versions")
    parser.add_argument("--year", default=None)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--sleep", type=float, default=0.5)
    args = parser.parse_args()

    out = Path(args.out)
    out.mkdir(exist_ok=True)

    rows = cdx_search(target=args.url, year=args.year)
    print(f"CDX returned {len(rows)} unique-content snapshots.")
    if not rows:
        sys.exit("No results.")

    keep, drop = filter_pages(rows)
    print(f"Kept {len(keep)} pages, dropped {len(drop)}.")

    log = out / "_categorize_log.md"
    log_lines = ["# Categorize log\n", f"Source: {args.url}\n",
                 f"Year filter: {args.year or 'all'}\n", "## Kept\n"]
    log_lines += [f"- `{r['original']}` (snapshot {r['timestamp']}, digest {r.get('digest', '?')})"
                  for r in keep]
    log_lines.append("\n## Dropped\n")
    log_lines += [f"- `{r['original']}` - {reason}" for r, reason in drop]
    log.write_text("\n".join(log_lines))

    session = requests.Session()
    session.headers["User-Agent"] = "lore-recovery (opendominion community)"

    index = []
    # sort chronologically — easier to read the evolution
    keep.sort(key=lambda r: r["timestamp"])

    for i, row in enumerate(keep):
        if args.limit and i >= args.limit:
            print(f"\nReached --limit {args.limit}, stopping.")
            break
        url = row["original"]
        ts = row["timestamp"]
        out_file = out / f"index_{ts}.md"

        if out_file.exists():
            print(f"  [{i+1}/{len(keep)}] [skip - already have] {out_file.name}")
            index.append((url, out_file.name, ts))
            continue

        print(f"  [{i+1}/{len(keep)}] {out_file.name}")
        try:
            html = fetch(ts, url, session)
            body = extract_text(html)
            if not body:
                print(f"      no text extracted")
                continue
            wb_url = f"https://web.archive.org/web/{ts}/{url}"
            out_file.write_text(
                f"# {url}\n\n"
                f"> **Original:** {url}\n"
                f"> **Snapshot:** {ts}\n"
                f"> **Wayback:** {wb_url}\n\n"
                f"---\n\n"
                f"{body}\n"
            )
            index.append((url, out_file.name, ts))
        except Exception as e:
            print(f"      error: {e}")
        time.sleep(args.sleep)

    idx = out / "_index.md"
    idx_lines = [
        "# Homepage Versions - Index\n",
        f"Pulled from {args.url}",
        f"Year filter: {args.year or 'all'}",
        f"Unique-content snapshots: {len(index)}\n",
        "## Snapshots (chronological)\n",
    ]
    for url, fname, ts in sorted(index, key=lambda x: x[2]):
        idx_lines.append(f"- `{ts}` - [{url}](./{fname})")
    idx.write_text("\n".join(idx_lines))

    print(f"\nDone. {len(index)} unique versions in {out}/")
    print(f"Start with {out}/_index.md")


if __name__ == "__main__":
    main()