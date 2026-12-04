#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Mirror every published post from WordPress (dickens.cc.cd) into this static site.

Why: the GitHub repo is the backup of the blog. WordPress is the source of truth,
this repo must hold every published post, the index (data/posts.json) and the
prev/next navigation without manual copying.

Usage (from the repo root):
    python tools/sync-from-wordpress.py            # write missing pages + refresh index/nav
    python tools/sync-from-wordpress.py --dry-run  # report what would change
    python tools/sync-from-wordpress.py --check    # exit 1 if out of sync (no writes)
    python tools/sync-from-wordpress.py --refresh <slug> [--refresh <slug> ...]
                                                   # regenerate a hand-made page from WordPress
    python tools/sync-from-wordpress.py --all      # regenerate every page from WordPress

Policy:
  * Published WordPress posts only. Drafts are ignored.
  * Pages listed in data/sync-lock.json "handmade" are NEVER regenerated (they carry
    hand-written styling: art-step, art-note, art-series). Their prev/next nav and
    canonical link are still refreshed, and a content drift is reported by --check.
  * WordPress slug may differ from the file name: use "slug_overrides" in the lock file.
  * Requires: requests (pip install requests). No credentials needed: only the public
    rendered content of published posts is read.
"""
import argparse
import html as htmlmod
import io
import json
import os
import re
import sys

try:
    import requests
except ImportError:
    sys.exit("missing dependency: pip install requests")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POSTS_DIR = os.path.join(ROOT, "posts")
DATA_DIR = os.path.join(ROOT, "data")
LOCK_FILE = os.path.join(DATA_DIR, "sync-lock.json")
INDEX_FILE = os.path.join(DATA_DIR, "posts.json")

SITE = "Dickens 的生活雜記"
SITE_URL = "https://dickens.cc.cd"
API = SITE_URL + "/wp-json/wp/v2"

STYLE_BLOCK = """<style>
  .art-highlight { background: linear-gradient(135deg, color-mix(in srgb, var(--accent) 10%, transparent), color-mix(in srgb, var(--accent-pink) 10%, transparent)); border: 2px solid var(--accent-light); border-radius: var(--radius); padding: 16px 20px; margin: 20px 0; font-weight: 500; color: var(--text); line-height: 1.6; }

  .art-table { width: 100%; border-collapse: collapse; margin: 16px 0; border-radius: var(--radius-sm); overflow: hidden; }
  .art-table th, .art-table td { border: 1px solid var(--border); padding: 10px 14px; text-align: left; font-size: 14px; vertical-align: top; }
  .art-table th { background: var(--accent); color: #fff; font-weight: 600; white-space: nowrap; }
  .art-table tr:nth-child(even) { background: var(--bg-secondary); }

  .art-note { background: color-mix(in srgb, #f59e0b 8%, transparent); border-left: 4px solid #f59e0b; padding: 14px 18px; margin: 16px 0; border-radius: 0 var(--radius-sm) var(--radius-sm) 0; font-size: 15px; color: var(--text-secondary); }
  .art-note.warn { background: color-mix(in srgb, #ef4444 8%, transparent); border-left-color: #ef4444; }
  .art-note.info { background: color-mix(in srgb, var(--accent) 8%, transparent); border-left-color: var(--accent); }
  .art-note.ok { background: color-mix(in srgb, #10b981 8%, transparent); border-left-color: #10b981; }

  .art-console { background: #0d1117; color: #e6edf3; border-radius: var(--radius); padding: 18px 20px; margin: 16px 0; font-family: "SF Mono", "Fira Code", "Consolas", monospace; font-size: 14px; line-height: 1.7; overflow-x: auto; border: 1px solid #30363d; }
  .post-detail-content pre.art-console { background: #0d1117; color: #e6edf3; border: 1px solid #30363d; border-radius: var(--radius); padding: 18px 20px; margin: 16px 0; overflow-x: auto; font-size: 14px; line-height: 1.7; }
  .post-detail-content pre.art-console code { background: transparent; color: inherit; padding: 0; font-size: inherit; }

  .art-series { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 0 0 10px; padding: 10px 14px; background: var(--bg-secondary); border: 1px solid var(--border); border-radius: var(--radius-sm); font-size: 13px; }
  .art-series .lbl { color: var(--text-tertiary); font-weight: 700; margin-right: 4px; }
  .art-series a { color: var(--text-secondary); text-decoration: none; padding: 3px 10px; border-radius: 999px; border: 1px solid transparent; }
  .art-series a:hover { border-color: var(--accent); color: var(--accent); }
  .art-series a.current { background: var(--accent); color: #fff; font-weight: 700; }

  @media (max-width: 640px) {
    .art-table { font-size: 13px; }
    .art-table th, .art-table td { padding: 8px 10px; }
  }
</style>"""

PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-TW">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title} - {site}</title>
<meta name="description" content="{description}">
<link rel="canonical" href="{canonical}">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{description}">
<meta property="og:url" content="{canonical}">
<meta property="og:type" content="article">
<meta property="article:published_time" content="{iso_date}">
<link rel="stylesheet" href="../css/style.css">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Noto+Sans+TC:wght@400;500;700;900&display=swap" rel="stylesheet">
{style}
</head>
<body>

<div class="top-bar">
  <div class="container">
    <div class="top-bar-left">
      <span>📅 <span id="currentDate"></span></span>
    </div>
    <div class="top-bar-right">
      <a href="https://github.com/pkjoe88" target="_blank" class="social-icon" title="GitHub">GH</a>
    </div>
  </div>
</div>

<header class="site-header">
  <div class="container">
    <div class="header-main">
      <nav class="nav">
        <a href="../index.html" class="site-logo">
          <div class="logo-icon">D</div>
          <span class="site-title">Dickens</span>
        </a>
        <ul class="nav-links">
          <li><a href="../index.html">首頁</a></li>
          <li><a href="../posts.html">文章</a></li>
          <li><a href="../about.html">關於</a></li>
          <li><a href="../cloud-computers.html">雲電腦</a></li>
        </ul>
        <div class="nav-actions">
          <button class="search-btn" onclick="window.location='../posts.html'" title="搜尋">🔍</button>
          <button class="theme-toggle" id="themeToggle" onclick="toggleTheme()" aria-label="切換主題">🌙</button>
        </div>
      </nav>
    </div>
  </div>
</header>

<div class="container" style="padding-top:32px;">
  <div class="post-detail-header">
    <span class="category-badge">{category}</span>
    <h1>{title}</h1>
    <div class="post-meta">
      <div class="author">
        <div class="author-avatar">D</div>
        <span>Dickens</span>
      </div>
      <span>📅 {date}</span>
      <span>📖 {read_time} 分鐘閱讀</span>
    </div>
  </div>

  <div class="post-detail-content">
{content}
  </div>

  <div class="post-detail-tags">
{tag_links}
  </div>

{nav}

</div>

<footer class="site-footer">
  <div class="container">
    <div class="footer-grid">
      <div class="footer-col">
        <h4>Dickens 的生活雜記</h4>
        <p>記錄生活中的點點滴滴</p>
      </div>
      <div class="footer-col">
        <h4>快速連結</h4>
        <ul>
          <li><a href="../index.html">首頁</a></li>
          <li><a href="../posts.html">所有文章</a></li>
          <li><a href="../about.html">關於</a></li>
          <li><a href="../cloud-computers.html">雲電腦</a></li>
        </ul>
      </div>
      <div class="footer-col">
        <h4>主題分類</h4>
        <ul>
          <li><a href="../posts.html?tag=技術">技術</a></li>
          <li><a href="../posts.html?tag=生活">生活</a></li>
          <li><a href="../posts.html?tag=網路">網路</a></li>
        </ul>
      </div>
    </div>
    <div class="footer-bottom">
      <p>&copy; {year} Dickens &middot; 用 GitHub Pages 建立</p>
    </div>
  </div>
</footer>

<button class="back-to-top" id="backToTop" aria-label="回到頂部">↑</button>

<script src="../js/main.js"></script>
<script>
document.getElementById('currentDate').textContent = new Date().toLocaleDateString('zh-TW', {{year:'numeric', month:'long', day:'numeric'}});
</script>
</body>
</html>
"""


def load_lock():
    try:
        with io.open(LOCK_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {}
    data.setdefault("handmade", [])
    data.setdefault("slug_overrides", {})
    return data


def fetch_all(kind, extra=None):
    out, page = [], 1
    while True:
        params = {"per_page": 100, "page": page}
        if extra:
            params.update(extra)
        resp = requests.get(API + "/" + kind, params=params, timeout=60)
        if resp.status_code == 400:
            break
        if resp.status_code != 200:
            sys.exit("wordpress %s failed: HTTP %s\n%s"
                     % (kind, resp.status_code, resp.text[:300]))
        batch = resp.json()
        if not batch:
            break
        out.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return out


def text_of(rendered):
    """Strip tags and decode entities to get plain text."""
    text = re.sub(r"<[^>]+>", "", rendered or "")
    return htmlmod.unescape(text).strip()


def clean_excerpt(post, fallback=""):
    raw = (post.get("excerpt") or {}).get("rendered", "")
    text = text_of(raw)
    text = text.replace("[…]", "").replace("[&hellip;]", "").strip()
    if not text:
        body = text_of((post.get("content") or {}).get("rendered", ""))
        text = body[:120]
    return text or fallback


def ensure_class(html, tag, cls):
    """Add cls to every <tag> without duplicating or clobbering existing classes."""
    def repl(m):
        attrs = m.group(1) or ""
        cm = re.search(r'class="([^"]*)"', attrs)
        if cm:
            if cls in cm.group(1).split():
                return m.group(0)
            attrs = attrs.replace(cm.group(0), 'class="%s %s"' % (cls, cm.group(1)))
            return "<%s%s>" % (tag, attrs)
        return '<%s class="%s"%s>' % (tag, cls, attrs)
    return re.sub(r"<%s(\s[^>]*)?>" % tag, repl, html)


def style_content(html):
    """Give WordPress output the classes this theme styles."""
    if not html:
        return "<p></p>"
    html = ensure_class(html, "table", "art-table")
    html = ensure_class(html, "pre", "art-console")
    html = ensure_class(html, "blockquote", "art-note")
    html = re.sub(r'<blockquote class="art-note', '<blockquote class="art-note info', html)
    # indent body HTML by four spaces for readability of the generated file
    lines = []
    for line in html.strip().splitlines():
        lines.append("    " + line.strip() if line.strip() else "")
    return "\n".join(lines)


def read_minutes(html):
    chars = len(text_of(html))
    return max(1, int(round(chars / 500.0)))


def nav_block(prev, next_):
    parts = ['  <div class="post-nav">']
    if prev:
        parts.append('    <a href="%s.html">' % prev["file_slug"])
        parts.append('      <div class="nav-label">← 上一篇</div>')
        parts.append('      <div class="nav-title">%s</div>' % htmlmod.escape(prev["title"]))
        parts.append('    </a>')
    if next_:
        parts.append('    <a href="%s.html" class="next">' % next_["file_slug"])
        parts.append('      <div class="nav-label">下一篇 →</div>')
        parts.append('      <div class="nav-title">%s</div>' % htmlmod.escape(next_["title"]))
        parts.append('    </a>')
    parts.append('  </div>')
    return "\n".join(parts)


def render_page(item, prev, next_):
    tag_links = "\n".join(
        '    <a href="../posts.html?tag=%s" class="post-detail-tag">%s</a>'
        % (htmlmod.escape(t), htmlmod.escape(t)) for t in item["tags"]) or \
        '    <a href="../posts.html" class="post-detail-tag">%s</a>' % htmlmod.escape(item["category"])
    return PAGE_TEMPLATE.format(
        title=htmlmod.escape(item["title"]),
        site=SITE,
        description=htmlmod.escape(item["excerpt"]),
        canonical=item["link"],
        iso_date=item["iso_date"],
        style=STYLE_BLOCK,
        category=htmlmod.escape(item["category"]),
        date=item["date"],
        read_time=item["read_time"],
        content=style_content(item["content_html"]),
        tag_links=tag_links,
        nav=nav_block(prev, next_),
        year=item["date"][:4],
    )


NAV_RE = re.compile(r'  <div class="post-nav">.*?\n  </div>', re.S)
CANON_RE = re.compile(r'<link rel="canonical" href="[^"]*">')


def render_index(index):
    """Match the hand-written posts.json layout so diffs stay small and readable."""
    def j(value):
        return json.dumps(value, ensure_ascii=False)

    blocks = []
    for entry in index:
        tags = ", ".join(j(t) for t in entry["tags"])
        blocks.append(
            "  {\n"
            '    "id": %s,\n'
            '    "title": %s,\n'
            '    "date": %s,\n'
            '    "tags": [%s],\n'
            '    "excerpt": %s,\n'
            '    "file": %s\n'
            "  }" % (j(entry["id"]), j(entry["title"]), j(entry["date"]), tags,
                     j(entry["excerpt"]), j(entry["file"]))
        )
    return "[\n" + ",\n".join(blocks) + "\n]\n"


def apply_nav(text, prev, next_):
    block = nav_block(prev, next_)
    if NAV_RE.search(text):
        return NAV_RE.sub(lambda _m: block, text, count=1)
    return text


def apply_canonical(text, link):
    if CANON_RE.search(text):
        return CANON_RE.sub('<link rel="canonical" href="%s">' % link, text, count=1)
    # insert right after the <meta name="description"> line if present, else after <title>
    m = re.search(r'<meta name="description" content="[^"]*">\n', text)
    if m:
        return text[:m.end()] + '<link rel="canonical" href="%s">\n' % link + text[m.end():]
    m = re.search(r'</title>\n', text)
    if m:
        return text[:m.end()] + '<link rel="canonical" href="%s">\n' % link + text[m.end():]
    return text


def read_text(path):
    with io.open(path, encoding="utf-8", newline="") as fh:
        return fh.read()


def write_text(path, text):
    if os.path.exists(path) and read_text(path) == text:
        return False
    with io.open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    return True


def main():
    ap = argparse.ArgumentParser(description="Mirror WordPress posts into the static site")
    ap.add_argument("--dry-run", action="store_true", help="report only, write nothing")
    ap.add_argument("--check", action="store_true", help="exit 1 when out of sync")
    ap.add_argument("--refresh", action="append", default=[], metavar="SLUG",
                    help="force-regenerate this page even if handmade (repeatable)")
    ap.add_argument("--all", action="store_true", help="force-regenerate every page")
    ap.add_argument("--prune", action="store_true",
                    help="delete posts/*.html that no longer exist in WordPress (handmade kept)")
    args = ap.parse_args()

    lock = load_lock()
    handmade = set(lock["handmade"])
    overrides = lock["slug_overrides"]

    posts = fetch_all("posts", {"status": "publish",
                                "_fields": "id,date,slug,link,title,excerpt,content,tags,categories"})
    tags = dict((t["id"], t["name"]) for t in fetch_all("tags", {"_fields": "id,name"}))
    cats = dict((c["id"], c["name"]) for c in fetch_all("categories", {"_fields": "id,name"}))

    posts.sort(key=lambda p: (p["date"], p["id"]))
    items = []
    for p in posts:
        file_slug = overrides.get(p["slug"], p["slug"])
        items.append({
            "id": file_slug,
            "wp_id": p["id"],
            "slug": p["slug"],
            "file_slug": file_slug,
            "title": text_of(p["title"]["rendered"]),
            "date": p["date"][:10],
            "iso_date": p["date"],
            "link": p["link"],
            "tags": [tags.get(t, str(t)) for t in p.get("tags", [])],
            "categories": [cats.get(c, str(c)) for c in p.get("categories", [])],
            "excerpt": clean_excerpt(p),
            "content_html": (p.get("content") or {}).get("rendered", ""),
        })
        items[-1]["category"] = items[-1]["tags"][0] if items[-1]["tags"] else "未分類"
        items[-1]["read_time"] = read_minutes(items[-1]["content_html"])

    old_index = {}
    if os.path.exists(INDEX_FILE):
        try:
            with io.open(INDEX_FILE, encoding="utf-8") as fh:
                for entry in json.load(fh):
                    old_index[entry.get("id")] = entry
        except (OSError, ValueError):
            pass

    changes, drift = [], []
    for i, item in enumerate(items):
        prev = items[i - 1] if i > 0 else None
        next_ = items[i + 1] if i + 1 < len(items) else None
        path = os.path.join(POSTS_DIR, item["file_slug"] + ".html")
        force = args.all or item["file_slug"] in args.refresh or item["slug"] in args.refresh
        exists = os.path.exists(path)

        if not exists or force:
            item["excerpt"] = old_index.get(item["id"], {}).get("excerpt") or item["excerpt"]
            text = render_page(item, prev, next_)
            if not args.dry_run and not args.check:
                write_text(path, text)
            changes.append(("created" if not exists else "regenerated", item["file_slug"]))

        if exists and not force:
            text = read_text(path)
            new = apply_canonical(apply_nav(text, prev, next_), item["link"])
            if new != text:
                if not args.dry_run and not args.check:
                    write_text(path, new)
                changes.append(("nav/canonical", item["file_slug"]))

        if item["file_slug"] in handmade:
            # report drift for hand-made pages only; they are expected to differ in markup
            wp_text = re.sub(r"\s+", "", text_of(item["content_html"]))
            page_text = re.sub(r"\s+", "", text_of(read_text(path))) if exists else ""
            probe = wp_text[len(wp_text) // 3:len(wp_text) // 3 + 60] if len(wp_text) > 200 else wp_text
            if probe and probe not in page_text:
                drift.append(item["file_slug"])

    # index
    index = []
    for item in items:
        old = old_index.get(item["id"], {})
        old_tags = old.get("tags") or []
        # keep the hand-curated tag order, append tags that appeared later in WordPress
        merged = [t for t in old_tags if t in item["tags"]]
        merged += [t for t in item["tags"] if t not in merged]
        index.append({
            "id": item["id"],
            "title": item["title"],
            "date": item["date"],
            "tags": merged,
            "excerpt": old.get("excerpt") or item["excerpt"],
            "file": "posts/%s.html" % item["file_slug"],
        })
    index_text = render_index(index)
    old_text = read_text(INDEX_FILE) if os.path.exists(INDEX_FILE) else ""
    if index_text.strip() != old_text.strip():
        if not args.dry_run and not args.check:
            write_text(INDEX_FILE, index_text)
        changes.append(("index", "data/posts.json"))

    missing = [it["file_slug"] for it in items
               if not os.path.exists(os.path.join(POSTS_DIR, it["file_slug"] + ".html"))]

    stale = []
    if args.prune:
        keep = set(it["file_slug"] + ".html" for it in items) | set(handmade)
        for name in sorted(os.listdir(POSTS_DIR)):
            if not name.endswith(".html") or name in keep:
                continue
            stale.append(name)
            if not args.dry_run and not args.check:
                os.remove(os.path.join(POSTS_DIR, name))

    print("wordpress published posts: %d" % len(items))
    for kind, name in changes:
        print("  %-12s %s" % (kind, name))
    for name in stale:
        print("  %-12s posts/%s" % ("pruned", name))
    if drift:
        print("  note         handmade pages whose text differs from WordPress: %s"
              % ", ".join(drift))
    if missing:
        print("  MISSING      %s" % ", ".join(missing))
    if not changes and not missing and not stale:
        print("  nothing to do: repo already mirrors WordPress")

    if args.check and (missing or changes):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
