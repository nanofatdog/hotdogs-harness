"""Web tools: web_search (DuckDuckGo, free/no key) + web_extract."""
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from html import unescape
from html.parser import HTMLParser

from ..tools import Tool

UA = ("Mozilla/5.0 (X11; Linux x86_64; rv:124.0) "
      "Gecko/20100101 Firefox/124.0")


def _fetch(url, timeout=25):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept-Language": "en-US,en;q=0.9,th;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace"), r.headers.get("Content-Type", "")


def _clean_html(html):
    return re.sub(r"(?is)<(script|style|noscript|svg|head)[^>]*>.*?</\1>", " ", html)


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "head", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        if tag in ("p", "div", "br", "li", "tr", "table", "section", "article",
                   "h1", "h2", "h3", "h4", "h5", "h6"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def _html_to_text(html):
    p = _Text()
    try:
        p.feed(_clean_html(html))
    except Exception:
        pass
    text = "".join(p.parts)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def _ddg_search(query, limit):
    """DuckDuckGo HTML endpoint — free, no API key. Best-effort parsing."""
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
    html, _ = _fetch(url)
    results = []
    anchors = re.findall(
        r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html, re.S)
    snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', html, re.S)
    for i, (href, title) in enumerate(anchors[:limit]):
        u = href
        if "uddg=" in u:
            m = re.search(r"uddg=([^&]+)", u)
            if m:
                u = urllib.parse.unquote(m.group(1))
        if u.startswith("//"):
            u = "https:" + u
        t = unescape(re.sub(r"<[^>]+>", "", title)).strip()
        s = ""
        if i < len(snippets):
            s = unescape(re.sub(r"<[^>]+>", "", snippets[i])).strip()
        results.append((t, u, s))
    return results


def _web_search(ctx, query, limit=5):
    query = str(query).strip()
    if not query:
        return "ERROR: empty query"
    limit = max(1, min(int(limit), 10))
    try:
        results = _ddg_search(query, limit)
    except Exception as e:
        return (f"ERROR: web search failed ({type(e).__name__}: {e}). "
                "The machine may not reach DuckDuckGo — tell the user plainly "
                "instead of guessing.")
    if not results:
        return (f"no results parsed for '{query}' (page may be blocked); "
                "try rephrasing, or use web_extract on a known URL")
    out = [f"Search results for: {query}"]
    for i, (t, u, s) in enumerate(results, 1):
        out.append(f"{i}. {t}\n   {u}")
        if s:
            out.append(f"   {s[:300]}")
    return "\n".join(out)


def _web_extract(ctx, url, char_limit=15000):
    url = str(url).strip()
    if not url.startswith(("http://", "https://")):
        return f"ERROR: invalid URL: {url}"
    char_limit = max(500, min(int(char_limit), 60000))
    try:
        body, ctype = _fetch(url, timeout=30)
    except urllib.error.HTTPError as e:
        return f"ERROR: HTTP {e.code} for {url}"
    except Exception as e:
        return f"ERROR: fetch failed ({type(e).__name__}: {e}) for {url}"
    if "json" in ctype:
        try:
            body = json.dumps(json.loads(body), ensure_ascii=False, indent=2)
        except Exception:
            pass
    elif "html" in ctype or body.lstrip().startswith(("<!", "<html")):
        body = _html_to_text(body)
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    if len(body) > char_limit:
        return body[:char_limit] + f"\n...[truncated at {char_limit} chars]"
    return body or "(empty page)"


def setup(ctx):
    ctx.tools.register(Tool(
        name="web_search",
        description="Search the web (DuckDuckGo, free/no key). Returns titles, URLs, snippets.",
        parameters={"type": "object", "properties": {
            "query": {"type": "string"},
            "limit": {"type": "integer", "description": "max results (default 5)"},
        }, "required": ["query"]},
        func=_web_search, readonly=True, plugin="webtools",
    ))
    ctx.tools.register(Tool(
        name="web_extract",
        description="Fetch a URL and return its readable text (HTML stripped, JSON pretty).",
        parameters={"type": "object", "properties": {
            "url": {"type": "string"},
            "char_limit": {"type": "integer", "description": "max chars (default 15000)"},
        }, "required": ["url"]},
        func=_web_extract, readonly=True, plugin="webtools",
    ))