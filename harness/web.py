"""上網：讀網頁（web_fetch）和網路搜尋（web_search）。仿 Claude 的做法分兩步：
- web_search 只回傳結果清單（標題、網址、摘要），不把整頁塞進上下文；
- web_fetch 直接連目標網站抓取、轉成文字；頁面很長時用本地模型（輔助槽位）只摘出和「要找什麼」相關的部分。

安全：
- 只能訪問公開網址：localhost、內網、鏈路本地等地址一律拒絕（轉址後也會再檢查），防止被網頁誘導去碰本機服務；
- 每次請求前由 Agent 彈確認卡片（可選「本會話都允許」）；請求只帶一個通用的 User-Agent，不帶任何個人資訊；
- 走系統代理（和瀏覽器一樣）；抓取結果快取 15 分鐘。
"""
import hashlib
import html
import ipaddress
import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from .config import DATA

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) HorizonAgents/1.0"
MAX_BYTES = 8 * 1024 * 1024
CACHE_TTL = 15 * 60
_cache = {}
_PROXIES = urllib.request.getproxies()  # 系統代理（Windows 從登錄檔讀，和瀏覽器一致）


class WebError(Exception):
    pass


# ---------------- 地址檢查 ----------------
def check_url(url):
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https"):
        raise WebError(f"只支援 http / https 網址：{url}")
    host = u.hostname
    if not host:
        raise WebError(f"網址缺少主機名：{url}")
    low = host.lower().rstrip(".")
    if low == "localhost" or "." not in low or low.endswith((".local", ".lan", ".internal", ".home.arpa", ".localhost")):
        raise WebError(f"拒絕訪問本機或內網地址：{host}")
    try:
        literal = ipaddress.ip_address(low.strip("[]"))
    except ValueError:
        literal = None
    if literal is None and _PROXIES.get(u.scheme):
        # 走系統代理時，域名由代理在遠端解析；本機 DNS 的答案可能是假的（被污染或代理的 fake-ip），不拿來判斷
        return u
    try:
        infos = socket.getaddrinfo(host, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise WebError(f"找不到主機 {host}：{e}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            # 用系統代理時，某些代理會把公網域名解析成保留地址（例如 198.18.x.x 的 fake-ip）：這種只檢查域名本身
            if ip in ipaddress.ip_network("198.18.0.0/15") and not re.match(r"^[\d.:]+$", host) and host != "localhost":
                continue
            raise WebError(f"拒絕訪問本機或內網地址：{host}（{ip}）")
    return u


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)  # 轉址到內網也要攔
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_SafeRedirect(), urllib.request.ProxyHandler(_PROXIES))


def http_get(url, headers=None, timeout=40, retries=1):
    """連線失敗 / 超時會重試一次（代理偶爾握手超時）；HTTP 錯誤（403、404……）不重試。"""
    check_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8", **(headers or {})})
    for attempt in range(retries + 1):
        try:
            with _opener.open(req, timeout=timeout) as r:
                data = r.read(MAX_BYTES + 1)
                if len(data) > MAX_BYTES:
                    raise WebError(f"內容超過 {MAX_BYTES // 1024 // 1024} MB，不下載")
                return r.geturl(), r.headers.get_content_type(), r.headers.get_content_charset(), data
        except urllib.error.HTTPError as e:
            raise WebError(f"HTTP {e.code} {e.reason}：{url}")
        except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError) as e:
            if attempt < retries:
                time.sleep(2)
                continue
            reason = getattr(e, "reason", e)
            raise WebError(f"連不上 {url}：{reason}（已重試 {retries} 次）")


# ---------------- HTML → 文字 ----------------
class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "form", "iframe", "template", "head"}
    BLOCK = {"p", "div", "section", "article", "br", "tr", "table", "ul", "ol", "blockquote", "header", "main", "figure"}

    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base, self.out, self.skip, self.title, self._in_title = base, [], 0, "", False
        self._href, self._pre = None, 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in self.SKIP:
            self.skip += 1
            if tag == "head":
                self.skip -= 1  # head 裏只取 title
        if tag == "title":
            self._in_title = True
        if self.skip:
            return
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.out.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self.out.append("\n- ")
        elif tag == "pre":
            self._pre += 1
            self.out.append("\n```\n")
        elif tag == "code" and not self._pre:
            self.out.append("`")
        elif tag in self.BLOCK:
            self.out.append("\n")
        elif tag in ("td", "th"):
            self.out.append(" | ")
        elif tag == "a" and a.get("href") and not a["href"].startswith(("javascript:", "#")):
            self._href = urllib.parse.urljoin(self.base, a["href"])
            self.out.append("[")
        elif tag == "img" and a.get("alt"):
            self.out.append(f"[圖片：{a['alt']}]")

    def handle_endtag(self, tag):
        if tag in self.SKIP and tag != "head":
            self.skip = max(0, self.skip - 1)
        if tag == "title":
            self._in_title = False
        if self.skip:
            return
        if tag == "pre":
            self._pre = max(0, self._pre - 1)
            self.out.append("\n```\n")
        elif tag == "code" and not self._pre:
            self.out.append("`")
        elif tag == "a" and self._href:
            self.out.append(f"]({self._href})")
            self._href = None
        elif tag in self.BLOCK or tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.out.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self.skip:
            return
        self.out.append(data if self._pre else re.sub(r"\s+", " ", data))


def _main_part(raw_html):
    """頁面有 <main> / <article> / role=main 正文區時只取正文，去掉導航、側欄。"""
    for tag in ("main", "article"):
        m = re.search(rf"<{tag}\b[^>]*>(.*)</{tag}>", raw_html, re.S | re.I)
        if m and len(m.group(1)) > 2000:
            return m.group(1)
    m = re.search(r"<(div|section)\b[^>]*role=[\"']main[\"'][^>]*>", raw_html, re.I)
    if m:
        return raw_html[m.start():]
    return None


def html_to_text(raw_html, base):
    title = re.search(r"<title[^>]*>(.*?)</title>", raw_html, re.S | re.I)
    main = _main_part(raw_html)
    p = _Text(base)
    if main is not None:
        raw_html = main
        p.title = html.unescape(title.group(1)) if title else ""
    try:
        p.feed(raw_html)
    except Exception:  # noqa: BLE001  壞掉的 HTML 也盡量取出文字
        pass
    text = "".join(p.out)
    text = re.sub(r"\[\s*\]\([^)]*\)", "", text)          # 空連結
    text = re.sub(r"\[¶\]\([^)]*\)|¶", "", text)          # 標題錨點
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return html.unescape(p.title.strip()), text


def fetch(url):
    """返回 {url, title, type, text}。有 15 分鐘快取。PDF 用 docreader 轉文字。"""
    key = url.strip()
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    final, ctype, charset, data = http_get(url)
    if ctype == "application/pdf" or final.lower().endswith(".pdf"):
        from .docreader import extract_pdf
        tmp = DATA / "doc-cache" / f"web-{hashlib.sha1(final.encode()).hexdigest()[:12]}.pdf"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(data)
        d = extract_pdf(tmp)
        res = {"url": final, "title": final.rsplit("/", 1)[-1], "type": "PDF",
               "text": "\n\n".join(f"## {u['label']}\n{u['text']}" for u in d["units"])}
    else:
        text = None
        for enc in [charset, "utf-8", "gb18030", "big5"]:
            if not enc:
                continue
            try:
                text = data.decode(enc)
                break
            except (UnicodeDecodeError, LookupError):
                continue
        text = text if text is not None else data.decode("utf-8", errors="replace")
        if ctype in ("text/html", "application/xhtml+xml") or "<html" in text[:2000].lower():
            title, body = html_to_text(text, final)
            res = {"url": final, "title": title, "type": "HTML", "text": body}
        elif ctype == "application/json":
            try:
                body = json.dumps(json.loads(text), ensure_ascii=False, indent=1)
            except ValueError:
                body = text
            res = {"url": final, "title": "", "type": "JSON", "text": body}
        else:
            res = {"url": final, "title": "", "type": ctype, "text": text}
    _cache[key] = (time.time(), res)
    return res


# ---------------- 搜尋：Brave Search API ----------------
def brave_search(query, n, key):
    url = "https://api.search.brave.com/res/v1/web/search?" + urllib.parse.urlencode({"q": query, "count": min(n, 20)})
    _, _, _, data = http_get(url, headers={"Accept": "application/json", "X-Subscription-Token": key})
    res = json.loads(data.decode("utf-8"))
    return [{"title": r.get("title", ""), "url": r.get("url", ""),
             "snippet": re.sub(r"<[^>]+>", "", html.unescape(r.get("description", "")))}
            for r in (res.get("web") or {}).get("results", [])[:n]]


# ---------------- 搜尋：百度（千帆平台的官方「百度搜索」API，需要 API Key） ----------------
BAIDU_URL = "https://qianfan.baidubce.com/v2/ai_search/web_search"


def http_post_json(url, body, headers=None, timeout=40):
    check_url(url)
    req = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"), method="POST",
                                 headers={"User-Agent": UA, "Content-Type": "application/json", **(headers or {})})
    try:
        with _opener.open(req, timeout=timeout) as r:
            return json.loads(r.read(MAX_BYTES).decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read(2000).decode("utf-8", errors="replace")
        raise WebError(f"HTTP {e.code}：{detail[:300]}")
    except urllib.error.URLError as e:
        raise WebError(f"連不上 {url}：{e.reason}")
    except (TimeoutError, socket.timeout):
        raise WebError(f"連線超時：{url}")


def baidu_search(query, n, key, recency=None):
    """文件：https://cloud.baidu.com/doc/qianfan-api/s/Wmbq4z7e5 。v2 版每次最多 20 筆。"""
    body = {"messages": [{"role": "user", "content": query}], "search_source": "baidu_search_v2",
            "resource_type_filter": [{"type": "web", "top_k": max(1, min(n, 20))}]}
    if recency in ("week", "month", "semiyear", "year"):
        body["search_recency_filter"] = recency
    # 兩種金鑰的鑒權標頭不同（千帆 API Key 用 Authorization，AppBuilder 用 X-Appbuilder-Authorization），一起帶上
    res = http_post_json(BAIDU_URL, body, headers={"Authorization": f"Bearer {key}", "X-Appbuilder-Authorization": f"Bearer {key}"})
    if res.get("code") and not res.get("references"):
        raise WebError(f"百度搜尋出錯：{res.get('code')} {res.get('message', '')}")
    out = []
    for r in res.get("references") or []:
        if r.get("type", "web") != "web" or not r.get("url"):
            continue
        snippet = r.get("content") or r.get("snippet") or r.get("abstract") or ""
        out.append({"title": r.get("title", ""), "url": r["url"],
                    "snippet": re.sub(r"\s+", " ", snippet)[:400], "date": r.get("date", "")})
    return out[:n]


# ---------------- 搜尋：DeepSeek（官方搜尋 API，和 DeepSeek 模型用同一把 API Key） ----------------
DEEPSEEK_URL = "https://api.deepseek.com/v1/tools/search"


def deepseek_search(query, n, key, recency=None):
    """文件：https://api-docs.deepseek.com/zh-cn/api/search 。query 最多 128 字、count 最多 50；
    按成功且有結果的請求計費。summary 是給模型讀的長摘要（600–800 字），比 snippet 有用。"""
    if recency in ("week", "month", "semiyear", "year"):
        days = {"week": 7, "month": 31, "semiyear": 183, "year": 366}[recency]
        query = f"{query} after:{time.strftime('%Y-%m-%d', time.localtime(time.time() - days * 86400))}"
    if len(query) > 128:
        query = query[:128]
    try:
        res = http_post_json(DEEPSEEK_URL, {"query": query, "count": max(1, min(n, 50)), "need_content": False},
                             headers={"Authorization": f"Bearer {key}"})
    except WebError as e:
        msg = str(e)
        hint = {"401": "金鑰無效", "402": "帳戶餘額不足", "429": "超過每秒請求上限，稍後再試"}
        code = re.search(r"HTTP (\d+)", msg)
        raise WebError(f"{hint.get(code.group(1), '請求出錯') if code else '請求出錯'}（{msg[:200]}）")
    out = []
    for r in res.get("results") or []:
        if not r.get("url"):
            continue
        out.append({"title": r.get("title", ""), "url": r["url"],
                    "snippet": re.sub(r"\s+", " ", r.get("summary") or r.get("snippet") or "")[:600],
                    "date": (r.get("date") or "")[:10], "site": r.get("site_name") or ""})
    return out[:n]


def parse_results(text, n):
    """從 Codex 的回答裏取出 JSON 陣列；取不到就從 Markdown 連結裏撈。"""
    m = re.search(r"\[\s*\{.*\}\s*\]", text, re.S)
    if m:
        try:
            items = json.loads(m.group(0))
            return [{"title": str(i.get("title", "")), "url": str(i.get("url", "")), "snippet": str(i.get("snippet", ""))}
                    for i in items if isinstance(i, dict) and i.get("url")][:n]
        except ValueError:
            pass
    links = re.findall(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", text)
    return [{"title": t, "url": u, "snippet": ""} for t, u in links[:n]]
