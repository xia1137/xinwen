#!/usr/bin/env python3
"""A股热点新闻雷达 · stock-hot-news

多源快讯聚合 → 题材打分 → 消息×异动交叉 → Markdown 简报。

数据源（2026-12 curl 实测）:
  新浪财经 7×24 直播   zhibo.sina.com.cn/api/zhibo/feed   (含 ext.stocks 关联个股/概念)
  东财快讯            newsapi.eastmoney.com/kuaixun/v1/...  (var ajaxResult)
  同花顺财经要闻      news.10jqka.com.cn/today_list/         (HTML arc-title)
  同花顺金融市场      news.10jqka.com.cn/jrsc_list/
  头条热榜            toutiao.com/hot-event/hot-board/      (JSON, 情绪面)
  新浪涨幅榜          vip.stock.finance.sina.com.cn/...Market_Center.getHQNodeData

仅用标准库。用法:
  python radar.py                     # 跑一轮，写到 ../../out/
  python radar.py --md report.md --json data.json
  python radar.py --no-cache --top 12 --theme 半导体
"""
from __future__ import annotations

import argparse
import hashlib
import html as htmllib
import json
import math
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, asdict, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.request import Request, urlopen

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
BEIJING = timezone(timedelta(hours=8))
CACHE_TTL = 300
HERE = Path(__file__).resolve().parent
CACHE = HERE.parent / ".cache"


# ─────────────────────────── HTTP ───────────────────────────

def http_get(url: str, timeout: int = 12, retries: int = 2, referer: str = "") -> str | None:
    headers = {"User-Agent": UA, "Accept": "*/*"}
    if referer:
        headers["Referer"] = referer
    for attempt in range(retries + 1):
        try:
            with urlopen(Request(url, headers=headers), timeout=timeout) as r:
                raw = r.read()
            for enc in ("utf-8", "gbk", "gb18030"):
                try:
                    return raw.decode(enc)
                except UnicodeDecodeError:
                    continue
            return raw.decode("utf-8", "replace")
        except Exception:
            if attempt < retries:
                time.sleep(0.6 * (attempt + 1))
    return None


def cache_get(key: str, ttl: int | None = None) -> list | None:
    ttl = CACHE_TTL if ttl is None else ttl
    if ttl <= 0:
        return None
    f = CACHE / f"{key}.json"
    if not f.exists():
        return None
    try:
        blob = json.loads(f.read_text(encoding="utf-8"))
        if time.time() - blob.get("ts", 0) > ttl:
            return None
        return blob.get("items")
    except Exception:
        return None


def cache_set(key: str, items: list) -> None:
    try:
        CACHE.mkdir(parents=True, exist_ok=True)
        (CACHE / f"{key}.json").write_text(
            json.dumps({"ts": time.time(), "items": items}, ensure_ascii=False),
            encoding="utf-8")
    except Exception:
        pass


# ─────────────────────────── 数据结构 ───────────────────────────

@dataclass
class Item:
    source: str
    text: str
    title: str = ""
    time: str = ""
    url: str = ""
    tag: str = ""
    stocks: list = field(default_factory=list)   # ["人工智能", "中际旭创"]
    heat_hint: float = 0.0
    region: str = "cn"                            # cn / global

    def to_dict(self) -> dict:
        return asdict(self)


SOURCE_WEIGHT = {"新浪7×24": 1.0, "东财快讯": 1.0, "同花顺要闻": 0.9,
                 "同花顺市场": 0.9, "头条热榜": 0.7,
                 "Telegram": 0.85, "美股RSS": 0.8, "4chan": 0.5}


def _clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text or "")
    return re.sub(r"\s+", " ", text).strip()


def parse_bj(ts: str) -> datetime | None:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%m月%d日 %H:%M"):
        try:
            dt = datetime.strptime(ts.strip(), fmt)
            if fmt.startswith("%m"):
                dt = dt.replace(year=datetime.now(BEIJING).year)
            return dt.replace(tzinfo=BEIJING)
        except Exception:
            continue
    return None


# ─────────────────────────── 源: 新浪 7×24 ───────────────────────────

def fetch_sina_live(pages: int = 3, size: int = 50) -> list[Item]:
    cached = cache_get("sina_live")
    if cached is not None:
        return [Item(**x) for x in cached]
    out: list[Item] = []
    for page in range(1, pages + 1):
        url = ("https://zhibo.sina.com.cn/api/zhibo/feed"
               f"?page={page}&page_size={size}&zhibo_id=152&tag_id=0&dire=f&dpc=1&type=0")
        txt = http_get(url, referer="https://finance.sina.com.cn")
        if not txt:
            continue
        try:
            data = json.loads(txt)
        except Exception:
            continue
        rows = (((data.get("result") or {}).get("data") or {}).get("feed") or {}).get("list") or []
        for row in rows:
            text = _clean(row.get("rich_text", ""))
            if not text:
                continue
            tags = [t.get("name", "") for t in (row.get("tag") or []) if isinstance(t, dict)]
            stocks: list[str] = []
            hot = 0.0
            try:
                ext = json.loads(row.get("ext") or "{}")
                for s in ext.get("stocks") or []:
                    key = (s.get("key") or "").strip()
                    if key and key not in stocks:
                        stocks.append(key)
                    hot = max(hot, float(s.get("hot") or 0))
            except Exception:
                pass
            out.append(Item(source="新浪7×24", text=text, title=text[:100],
                            time=row.get("create_time", ""), url=row.get("docurl", "") or
                            f"https://finance.sina.com.cn/7x24/",
                            tag="/".join([t for t in tags if t]), stocks=stocks,
                            heat_hint=min(hot / 2000.0, 3.0)))
    cache_set("sina_live", [i.to_dict() for i in out])
    return out


# ─────────────────────────── 源: 东财快讯 ───────────────────────────

def fetch_em_kuaixun(pages: int = 2) -> list[Item]:
    cached = cache_get("em_kuaixun")
    if cached is not None:
        return [Item(**x) for x in cached]
    out: list[Item] = []
    for page in range(1, pages + 1):
        url = f"https://newsapi.eastmoney.com/kuaixun/v1/getlist_102_ajaxResult_50_{page}_.html"
        txt = http_get(url, referer="https://finance.eastmoney.com/")
        if not txt:
            continue
        m = re.search(r"var ajaxResult\s*=\s*(\{.*\})\s*;?\s*$", txt, re.DOTALL)
        if not m:
            continue
        try:
            data = json.loads(m.group(1))
        except Exception:
            continue
        for row in data.get("LivesList") or []:
            title = _clean(row.get("title", ""))
            digest = _clean(row.get("digest", ""))
            if not title and not digest:
                continue
            out.append(Item(source="东财快讯", title=title or digest[:60],
                            text=(title + " " + digest).strip(),
                            time=row.get("showtime", ""),
                            url=row.get("url_mobile") or row.get("url_w") or "",
                            tag=_clean(row.get("newstype", ""))))
    cache_set("em_kuaixun", [i.to_dict() for i in out])
    return out


# ─────────────────────────── 源: 同花顺 ───────────────────────────

_ARC = re.compile(
    r'<span class="arc-title">\s*<a[^>]*title="(?P<title>[^"]*)"[^>]*href="(?P<url>[^"]*)"'
    r'[^>]*>(?P<t2>.*?)</a>\s*<span>(?P<time>[^<]*)</span>', re.DOTALL)


def fetch_ths(path: str, label: str) -> list[Item]:
    key = "ths_" + hashlib.md5(path.encode()).hexdigest()[:8]
    cached = cache_get(key)
    if cached is not None:
        return [Item(**x) for x in cached]
    txt = http_get(f"https://news.10jqka.com.cn/{path}", referer="https://news.10jqka.com.cn/")
    out: list[Item] = []
    if txt:
        for m in _ARC.finditer(txt):
            title = _clean(m.group("title"))
            if not title:
                continue
            out.append(Item(source=label, title=title, text=title,
                            time=m.group("time").strip(), url=m.group("url")))
    cache_set(key, [i.to_dict() for i in out])
    return out


# ─────────────────────────── 源: 头条热榜 ───────────────────────────

def fetch_toutiao_hot() -> list[Item]:
    cached = cache_get("toutiao_hot")
    if cached is not None:
        return [Item(**x) for x in cached]
    txt = http_get("https://www.toutiao.com/hot-event/hot-board/?origin=toutiao_pc",
                   referer="https://www.toutiao.com/")
    out: list[Item] = []
    if txt:
        try:
            data = json.loads(txt)
            for row in data.get("data") or []:
                title = _clean(row.get("Title", ""))
                if not title:
                    continue
                hot = float(row.get("HotValue") or 0)
                out.append(Item(source="头条热榜", title=title, text=title,
                                url=row.get("Url", ""),
                                heat_hint=min(hot / 1e7, 2.0)))
        except Exception:
            pass
    cache_set("toutiao_hot", [i.to_dict() for i in out])
    return out


# ─────────────────────────── 源: 涨幅榜 / 全A名单 ───────────────────────────

def fetch_gainers(pages: int = 2) -> list[dict]:
    cached = cache_get("gainers")
    if cached is not None:
        return cached
    out: list[dict] = []
    for page in range(1, pages + 1):
        url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
               f"Market_Center.getHQNodeData?page={page}&num=100&sort=changepercent"
               "&asc=0&node=hs_a")
        txt = http_get(url, referer="https://finance.sina.com.cn")
        if not txt:
            continue
        try:
            rows = json.loads(txt)
        except Exception:
            continue
        for r in rows:
            try:
                out.append({"code": r.get("code", ""), "name": _clean(r.get("name", "")),
                            "pct": float(r.get("changepercent") or 0),
                            "amount": float(r.get("amount") or 0)}) 
            except Exception:
                continue
    cache_set("gainers", out)
    return out


def fetch_universe(pages: int = 54, workers: int = 6) -> list[dict]:
    """全 A 股名单（5400 只），24h 缓存 · 用于新闻文本里的个股识别。"""
    cached = cache_get("universe", ttl=86400)
    if cached is not None:
        return cached

    def one(page: int) -> list[dict]:
        url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
               f"Market_Center.getHQNodeData?page={page}&num=100&sort=symbol&asc=1&node=hs_a")
        txt = http_get(url, referer="https://finance.sina.com.cn", timeout=15)
        if not txt:
            return []
        try:
            rows = json.loads(txt)
        except Exception:
            return []
        return [{"code": r.get("code", ""), "name": _clean(r.get("name", "")),
                 "pct": float(r.get("changepercent") or 0)} for r in rows]

    out: list[dict] = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for chunk in ex.map(one, range(1, pages + 1)):
            out.extend(chunk)
    out = [x for x in out if x["name"]]
    if out:
        cache_set("universe", out)
    return out


def extract_stocks(text: str, names: list[str]) -> list[str]:
    """最长匹配优先，避免 '中际旭创' 命中 '旭创' 之类的重叠。names 需按长度降序。"""
    hits: list[str] = []
    used: list[tuple[int, int]] = []
    for name in names:
        start = 0
        while True:
            idx = text.find(name, start)
            if idx < 0:
                break
            end = idx + len(name)
            if not any(not (end <= s or idx >= e) for s, e in used):
                used.append((idx, end))
                hits.append(name)
                break
            start = idx + 1
        if len(hits) >= 6:
            break
    return hits


# ─────────────────────────── 源: 海外社媒 / 快讯 ───────────────────────────

TG_WRAP = re.compile(
    r'<div class="tgme_widget_message_wrap[\s\S]*?(?=<div class="tgme_widget_message_wrap|</body>)')
TG_TEXT = re.compile(r'<div class="tgme_widget_message_text[^"]*"[^>]*>([\s\S]*?)</div>')
TG_TIME = re.compile(r'datetime="([^"]+)"')
TG_POST = re.compile(r'data-post="([^"]+)"')


def _to_bj(iso: str) -> str:
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return dt.astimezone(BEIJING).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return ""


def fetch_telegram(channel: str, limit: int = 40) -> list[Item]:
    """Telegram 公开频道网页预览（t.me/s/<ch>），无需登录。"""
    key = f"tg_{channel}"
    cached = cache_get(key)
    if cached is not None:
        return [Item(**x) for x in cached]
    page = http_get(f"https://t.me/s/{channel}", timeout=15)
    out: list[Item] = []
    if page:
        for block in TG_WRAP.findall(page)[-limit:]:
            m = TG_TEXT.search(block)
            if not m:
                continue
            text = htmllib.unescape(_clean(re.sub(r"<br\s*/?>", " ", m.group(1))))
            text = re.sub(r"\s*\|\s*FJ\s*$", "", text)     # FinancialJuice 尾巴标记
            if len(text) < 20:
                continue
            post = TG_POST.search(block)
            t = TG_TIME.search(block)
            out.append(Item(source="Telegram", text=text, title=text[:110],
                            time=_to_bj(t.group(1)) if t else "",
                            url=f"https://t.me/{post.group(1)}" if post else
                            f"https://t.me/s/{channel}",
                            tag=channel, region="global"))
    cache_set(key, [i.to_dict() for i in out])
    return out


def _rss_field(block: str, tag: str) -> str:
    m = re.search(rf"<{tag}[^>]*>([\s\S]*?)</{tag}>", block)
    if not m:
        return ""
    raw = m.group(1).strip()
    raw = re.sub(r"^<!\[CDATA\[|\]\]>$", "", raw)
    return htmllib.unescape(_clean(raw))


def fetch_rss(url: str, limit: int = 25) -> list[Item]:
    """通用 RSS 2.0 解析（美股财经媒体）。"""
    key = "rss_" + hashlib.md5(url.encode()).hexdigest()[:8]
    cached = cache_get(key)
    if cached is not None:
        return [Item(**x) for x in cached]
    txt = http_get(url, timeout=15)
    out: list[Item] = []
    if txt:
        for block in re.findall(r"<item>([\s\S]*?)</item>", txt)[:limit]:
            title = _rss_field(block, "title")
            if not title:
                continue
            pub = _rss_field(block, "pubDate")
            when = ""
            if pub:
                try:
                    when = parsedate_to_datetime(pub).astimezone(BEIJING).strftime(
                        "%Y-%m-%d %H:%M:%S")
                except Exception:
                    when = ""
            out.append(Item(source="美股RSS", text=title, title=title, time=when,
                            url=_rss_field(block, "link"), region="global"))
    cache_set(key, [i.to_dict() for i in out])
    return out


def fetch_4chan(limit: int = 8) -> list[Item]:
    """4chan /biz 版股票帖（回复数当散户情绪代理）。"""
    cached = cache_get("4chan")
    if cached is not None:
        return [Item(**x) for x in cached]
    txt = http_get("https://a.4cdn.org/biz/catalog.json", timeout=20)
    out: list[Item] = []
    if txt:
        try:
            pages = json.loads(txt)
        except Exception:
            pages = []
        threads = [t for p in pages for t in p.get("threads", [])]
        kws = ("stock", "market", "smg", "ticker", "trade", "crypto", "bitcoin",
               "invest", "economy", "earnings")
        picked = [t for t in threads
                  if any(k in ((t.get("sub") or "") + " " + (t.get("com") or "")).lower()
                         for k in kws)]
        picked.sort(key=lambda t: -int(t.get("replies") or 0))
        for t in picked[:limit]:
            sub = htmllib.unescape(_clean(t.get("sub") or ""))
            if not sub:
                continue                       # 无标题帖 ≈ 图片/水帖，无信息量
            replies = int(t.get("replies") or 0)
            out.append(Item(source="4chan", text=sub, title=f"{sub} · {replies}回",
                            time="", url=f"https://boards.4chan.org/biz/thread/{t.get('no')}",
                            heat_hint=min(replies / 200.0, 2.0), region="global"))
    cache_set("4chan", [i.to_dict() for i in out])
    return out


def fetch_overseas(symbols: list[str], with_4chan: bool = False) -> list[Item]:
    """海外一套：Telegram 频道 + 美股 RSS + 可选 4chan。"""
    sym = ",".join(s.strip().upper() for s in symbols if s.strip())
    feeds = [
        ("https://feeds.finance.yahoo.com/rss/2.0/headline?s="
         f"{sym}&region=US&lang=en-US"),
        "https://feeds.content.dowjones.io/public/rss/mw_topstories",
        "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114",
        "https://seekingalpha.com/feed.xml",
        "https://feeds.a.dj.com/rss/RSSMarketsMain.xml",
    ]
    jobs = [lambda: fetch_telegram("financialjuice"),
            lambda: fetch_telegram("businessinsider")]
    jobs += [(lambda u=u: fetch_rss(u)) for u in feeds]
    if with_4chan:
        jobs.append(fetch_4chan)

    out: list[Item] = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for chunk in ex.map(lambda f: f(), jobs):
            out.extend(chunk or [])
    return out


# ─────────────────────────── 题材词典 ───────────────────────────

THEMES: dict[str, list[str]] = {
    "AI算力/光模块": ["算力", "英伟达", "GPU", "光模块", "CPO", "液冷", "数据中心", "AI服务器",
                  "交换机", "铜连接", "算力租赁", "推理芯片", "ASIC",
                  "nvidia", "data center", "hyperscaler", "openai", "anthropic", "ai capex"],
    "半导体/存储": ["芯片", "半导体", "晶圆", "存储", "HBM", "光刻", "封测", "制程", "国产替代",
                "EDA", "功率器件", "先进封装", "DRAM", "NAND",
                "chip", "semiconductor", "wafer", "memory", "foundry", "tsmc"],
    "量子科技/密码": ["量子", "抗量子", "量子通信", "量子计算", "密码", "商用密码", "quantum"],
    "人形机器人": ["机器人", "灵巧手", "减速器", "丝杠", "伺服", "具身智能", "Optimus", "宇树",
               "无框力矩", "电子皮肤", "humanoid"],
    "固态电池": ["固态电池", "硫化物", "半固态", "锂电", "电解液", "隔膜", "钠电", "干法电极",
             "solid-state battery"],
    "智能驾驶/汽车": ["智能驾驶", "自动驾驶", "激光雷达", "车规", "新能源汽车", "整车", "充电桩",
                 "Robotaxi", "FSD", "线控", "tesla", "autonomous", "ev sales"],
    "光伏": ["光伏", "硅料", "硅片", "组件", "逆变器", "BC电池", "钙钛矿", "TOPCon", "solar"],
    "稀土/小金属": ["稀土", "磁材", "镨钕", "钨", "锑", "锗", "镓", "出口管制", "稀有金属",
                "rare earth", "lithium", "antimony"],
    "军工/航天": ["军工", "国防", "导弹", "无人机", "卫星", "商业航天", "大飞机", "军贸",
              "defense", "pentagon", "missile", "drone strike"],
    "创新药/医药": ["创新药", "医药", "医保", "集采", "CXO", "减肥药", "GLP-1", "生物医药",
                "ADC", "授权许可", "BD交易", "fda", "biotech", "obesity drug"],
    "消费": ["白酒", "消费", "免税", "零售", "家电", "食品", "餐饮", "旅游", "以旧换新",
           "retail sales", "consumer confidence"],
    "券商/非银": ["券商", "保险", "两融", "印花税", "平准基金", "牛市", "投行", "公募", "ETF",
              "broker", "investment bank"],
    "银行/利率": ["降准", "降息", "LPR", "MLF", "逆回购", "银行股", "存款利率", "净息差",
              "bank earnings", "net interest"],
    "房地产": ["房地产", "楼市", "保交楼", "收储", "限购", "房贷", "城中村",
           "housing", "mortgage", "real estate"],
    "低空经济": ["低空经济", "eVTOL", "飞行汽车", "通航", "空域"],
    "核聚变/核电": ["核聚变", "可控核聚变", "核电", "铀", "BEST", "高温超导", "fusion"],
    "稳定币/数币": ["稳定币", "数字货币", "区块链", "跨境支付", "RWA", "比特币", "加密",
                "bitcoin", "ethereum", "stablecoin", "crypto"],
    "黄金/有色": ["黄金", "金价", "铜价", "白银", "有色", "铝", "锂矿", "钴",
              "gold", "copper", "silver", "bullion"],
    "煤炭石油": ["煤炭", "原油", "油价", "天然气", "OPEC", "油气",
             "crude", "brent", "wti", "natural gas"],
    "电力/储能": ["电力", "电网", "特高压", "储能", "虚拟电厂", "火电", "绿电", "电价",
              "power grid", "battery storage"],
    "化工/涨价": ["化工", "涨价", "钛白粉", "磷化工", "制冷剂", "有机硅", "纯碱"],
    "农业/猪价": ["粮食", "种业", "生猪", "猪价", "转基因", "饲料", "一号文件",
              "wheat", "grain"],
    "传媒/游戏": ["游戏", "影视", "传媒", "短剧", "谷子", "IP", "票房", "版号",
              "box office", "streaming"],
    "数据要素/信创": ["数据要素", "数据资产", "信创", "国产软件", "操作系统", "鸿蒙", "网络安全"],
    "出海/关税": ["出海", "关税", "出口", "贸易战", "反倾销", "海运费", "港口",
              "tariff", "trade war", "export controls", "sanctions"],
    "宏观/美联储": ["美联储", "非农", "CPI", "国债", "汇率", "人民币", "降息预期", "特朗普",
                "fed", "fomc", "powell", "nonfarm", "treasury yield", "rate cut", "rate hike",
                "inflation"],
    "政策/监管": ["证监会", "国常会", "政治局", "监管", "IPO", "退市", "印花税",
              "中央经济工作会议", "发改委", "工信部", "antitrust", "regulator"],
    "并购重组": ["并购", "重组", "借壳", "定增", "收购", "资产注入",
             "merger", "acquisition", "takeover", "buyout"],
    "业绩/财报": ["业绩预告", "净利润", "预增", "预亏", "财报", "毛利率", "营收",
              "earnings", "guidance", "profit warning", "revenue beat"],
    "风险事件": ["立案", "处罚", "减持", "爆雷", "退市", "违约", "问询函", "闪崩",
             "short seller", "class action", "accounting fraud", "sec probe", "delisting"],
}

# 英文关键词按词边界匹配，避免 "IP" 命中 "chip"、"ST" 命中 "earnings"
_ASCII_KW = re.compile(r"^[a-z0-9%\.\- ]+$")


def _kw_pattern(kw: str) -> re.Pattern | None:
    low = kw.lower()
    if _ASCII_KW.fullmatch(low) and re.search(r"[a-z]", low):
        body = re.escape(low).replace(r"\ ", r"[\s\-]+")
        return re.compile(rf"(?<![a-z0-9]){body}(?![a-z0-9])", re.IGNORECASE)
    return None


THEME_PATTERNS: dict[str, list[tuple[str, re.Pattern | None]]] = {
    theme: [(kw, _kw_pattern(kw)) for kw in kws] for theme, kws in THEMES.items()
}

# 宏观/美联储 是全局题材，不做 A 股相关性门槛；其余题材只认 A 股语境
GLOBAL_THEMES = {"宏观/美联储"}
A_SHARE_MARK = ["A股", "沪指", "深成指", "创业板", "科创板", "涨停", "跌停", "连板", "北向",
                "龙虎榜", "概念", "板块", "上市公司", "沪深", "两市", "主力资金", "游资"]
DOMESTIC_SOURCES = {"东财快讯", "同花顺要闻", "同花顺市场"}

GENERIC_NAME_STOP = {"中国", "国际", "科技", "集团", "股份", "银行", "证券", "电子", "电力",
                     "智能", "新材", "股份有限", "控股", "实业", "投资", "发展", "机器人",
                     "人工智能", "新能源", "半导体", "机器人概念"}


def match_themes(text: str) -> dict[str, list[str]]:
    hits: dict[str, list[str]] = {}
    for theme, kws in THEME_PATTERNS.items():
        found = [kw for kw, pat in kws if (pat.search(text) if pat else kw in text)]
        if found:
            hits[theme] = found
    return hits


def match_stocks(text: str, universe: list[str]) -> list[str]:
    return extract_stocks(text, universe)


def build_name_index(universe: list[dict]) -> list[str]:
    """A股名单 → 匹配用名字表（按长度降序，去掉泛化词）。"""
    names = {u["name"] for u in universe
             if u.get("name") and len(u["name"]) >= 3 and u["name"] not in GENERIC_NAME_STOP}
    return sorted(names, key=len, reverse=True)


# ─────────────────────────── 打分 ───────────────────────────

def recency_weight(ts: str, now: datetime) -> float:
    dt = parse_bj(ts)
    if not dt:
        return 0.8
    hours = max(0.0, (now - dt).total_seconds() / 3600)
    if hours <= 2:
        return 1.6
    if hours <= 6:
        return 1.25
    if hours <= 24:
        return 1.0
    return 0.5


def hhmm(ts: str) -> str:
    dt = parse_bj(ts)
    return dt.strftime("%H:%M") if dt else (ts[-5:] if ts else "--:--")


def a_share_relevant(it: Item, universe: list[str]) -> bool:
    if it.source in DOMESTIC_SOURCES:
        return True
    if any(m in it.text for m in A_SHARE_MARK):
        return True
    return bool(match_stocks(it.text, universe))


def build_report(items: list[Item], gainers: list[dict], names: list[str],
                 top_n: int = 10) -> dict:
    now = datetime.now(BEIJING)
    minute_now = now.strftime("%Y-%m-%d %H:%M")
    pct_of = {g["name"]: g["pct"] for g in gainers}

    # 去重
    seen: set[str] = set()
    uniq: list[Item] = []
    for it in items:
        key = re.sub(r"[^\w\u4e00-\u9fff]", "", it.text)[:24]
        if not key or key in seen:
            continue
        seen.add(key)
        uniq.append(it)

    theme_stat: dict[str, dict] = {}
    enriched: list[dict] = []
    mention: dict[str, dict] = {}
    for it in uniq:
        w = recency_weight(it.time, now) * SOURCE_WEIGHT.get(it.source, 0.9) + it.heat_hint * 0.2
        hits = match_themes(it.text)
        rel = match_stocks(it.text, names)
        relevant = bool(rel) or it.source in DOMESTIC_SOURCES or \
            any(m in it.text for m in A_SHARE_MARK)
        enriched.append({"item": it, "weight": w, "themes": hits, "stocks": rel[:6],
                         "relevant": relevant})
        for name in rel:
            m = mention.setdefault(name, {"count": 0, "weight": 0.0, "themes": set()})
            m["count"] += 1
            m["weight"] += w * (1.4 if relevant else 0.6)
            m["themes"].update(hits.keys())
        for theme, kws in hits.items():
            if it.region == "global":
                gate = 1.0
            else:
                gate = 1.35 if relevant else (1.0 if theme in GLOBAL_THEMES else 0.12)
            st = theme_stat.setdefault(theme, {"weight": 0.0, "count": 0, "sources": set(),
                                               "items": [], "keywords": set(), "stocks": set(),
                                               "overseas": 0, "cn": 0})
            st["weight"] += w * gate * (1 + 0.15 * (len(kws) - 1))
            st["count"] += 1
            st["sources"].add(it.source)
            st["items"].append(it)
            st["keywords"].update(kws)
            if it.region == "global":
                st["overseas"] += 1
            else:
                st["cn"] += 1
            if relevant:
                st["stocks"].update(rel)

    ranked = []
    for theme, st in theme_stat.items():
        cross = len(st["sources"])
        heat = min(99.0, 12.0 * math.log2(1 + st["weight"]) + cross * 2)
        cn_items = [x for x in st["items"] if x.region == "cn"]
        gl_items = [x for x in st["items"] if x.region == "global"]
        pick = (sorted(cn_items, key=lambda x: recency_weight(x.time, now), reverse=True)[:2]
                + sorted(gl_items, key=lambda x: recency_weight(x.time, now), reverse=True)[:1])
        pick.sort(key=lambda x: recency_weight(x.time, now), reverse=True)
        ranked.append({
            "theme": theme,
            "heat": round(heat, 1),
            "count": st["count"],
            "cn": st["cn"],
            "overseas": st["overseas"],
            "resonance": bool(st["cn"] and st["overseas"]),
            "sources": sorted(st["sources"]),
            "cross_source": cross,
            "keywords": sorted(st["keywords"])[:6],
            "stocks": sorted(st["stocks"])[:6],
            "reps": [{"time": hhmm(x.time), "source": x.source,
                      "title": x.title or x.text[:80], "url": x.url,
                      "region": x.region} for x in pick[:3]],
        })
    ranked.sort(key=lambda x: (-x["heat"], -x["count"]))

    # 消息 × 异动交叉
    cross_rows = []
    for g in gainers[:80]:
        name = g["name"]
        if len(name) < 3:
            continue
        hits = [e for e in enriched if name in e["item"].text]
        if not hits:
            continue
        cross_rows.append({
            "name": name, "code": g["code"], "pct": g["pct"],
            "news": [{"time": hhmm(h["item"].time), "source": h["item"].source,
                      "title": h["item"].title or h["item"].text[:80]}
                     for h in sorted(hits, key=lambda x: -x["weight"])[:2]],
        })
    cross_rows.sort(key=lambda r: -r["pct"])

    # 情绪面: 热榜里带财经词的条目
    finance_kw = ["股", "A股", "基金", "央行", "降息", "加息", "房价", "楼", "经济", "GDP",
                  "关税", "汇率", "美联储", "债", "黄金", "油价", "比特币", "上市", "IPO"]
    hot_rows = [e for e in enriched if e["item"].source == "头条热榜" and
                any(k in e["item"].text for k in finance_kw)]
    hot_rows.sort(key=lambda e: -e["item"].heat_hint)

    # 消息高频个股（全 A 名单里被新闻点到最多的）
    mentioned = sorted(mention.items(), key=lambda kv: -kv[1]["weight"])[:15]
    mentioned_rows = [{"name": k, "count": v["count"],
                       "pct": pct_of.get(k),
                       "themes": sorted(v["themes"])[:2]} for k, v in mentioned]

    # 海外：Telegram 快讯 / 美股 RSS / 4chan
    gl = [e for e in enriched if e["item"].region == "global"]

    def _ts(e: dict) -> datetime:
        return parse_bj(e["item"].time) or datetime.min.replace(tzinfo=BEIJING)

    tg = sorted([e for e in gl if e["item"].source == "Telegram"], key=_ts, reverse=True)
    rss = sorted([e for e in gl if e["item"].source == "美股RSS"], key=_ts, reverse=True)
    ch4 = sorted([e for e in gl if e["item"].source == "4chan"],
                 key=lambda e: -e["item"].heat_hint)

    return {
        "generated_at": minute_now,
        "raw_items": len(items),
        "unique_items": len(uniq),
        "source_counts": count_sources(items),
        "sources_failed": [],  # 由 main 填
        "themes": ranked[:top_n],
        "mentioned": mentioned_rows,
        "cross": cross_rows[:12],
        "overseas": {
            "telegram": [{"time": hhmm(e["item"].time), "channel": e["item"].tag,
                          "text": e["item"].title, "url": e["item"].url} for e in tg][:18],
            "rss": [{"time": hhmm(e["item"].time), "title": e["item"].title,
                     "url": e["item"].url} for e in rss][:25],
            "chan4": [{"title": e["item"].title, "url": e["item"].url,
                       "heat": round(e["item"].heat_hint, 1)} for e in ch4][:8],
        },
        "hot": [{"title": e["item"].title, "heat": round(e["item"].heat_hint, 2)}
                for e in hot_rows[:8]],
        "top_gainers": [{"name": g["name"], "code": g["code"], "pct": g["pct"]}
                        for g in gainers[:10]],
    }


def count_sources(items: list[Item]) -> dict[str, int]:
    out: dict[str, int] = {}
    for it in items:
        out[it.source] = out.get(it.source, 0) + 1
    return out


def render_markdown(rep: dict) -> str:
    L: list[str] = []
    L.append(f"# A股热点雷达 · {rep['generated_at']} (北京时间)")
    src = " · ".join(f"{k} {v}条" for k, v in rep["source_counts"].items())
    L.append("")
    L.append(f"> 抓取 {rep['raw_items']} 条，去重后 {rep['unique_items']} 条 | {src}")
    if rep["sources_failed"]:
        L.append(f"> 失败源: {', '.join(rep['sources_failed'])}")
    L.append("")

    L.append("## 一、题材热度榜")
    L.append("")
    L.append("| # | 题材 | 热度 | 消息 | 国内/海外 | 共振 | 关键词 | 代表个股 |")
    L.append("|---|------|------|------|-----------|------|--------|----------|")
    for i, t in enumerate(rep["themes"], 1):
        mix = f"{t.get('cn', 0)}/{t.get('overseas', 0)}"
        res = "🌍" if t.get("resonance") else ""
        L.append(f"| {i} | **{t['theme']}** | {t['heat']:.0f} | {t['count']} | {mix} | {res} | "
                 f"{'/'.join(t['keywords'][:4])} | {'、'.join(t['stocks'][:4]) or '—'} |")
    L.append("")
    L.append("> 共振 = 国内快讯与海外快讯同时在说同一个题材，通常意味着全球定价、次日开盘更可能有反应。")
    L.append("")

    L.append("## 二、核心热点明细")
    for t in rep["themes"][:6]:
        L.append("")
        L.append(f"### {t['theme']} · 热度 {t['heat']:.0f} · {t['count']} 条 / {t['cross_source']} 源")
        for r in t["reps"]:
            link = f"[{r['title']}]({r['url']})" if r["url"] else r["title"]
            L.append(f"- `{r['time']}` {r['source']} · {link}")
    L.append("")

    L.append("## 三、消息高频个股")
    L.append("")
    if rep["mentioned"]:
        L.append("| 个股 | 提及 | 今日涨幅 | 相关题材 |")
        L.append("|------|------|----------|----------|")
        for m in rep["mentioned"]:
            pct = f"{m['pct']:+.1f}%" if m["pct"] is not None else "—"
            L.append(f"| {m['name']} | {m['count']} | {pct} | {'/'.join(m['themes']) or '—'} |")
    else:
        L.append("_本轮新闻文本未识别出个股名_")
    L.append("")

    L.append("## 四、消息 × 异动交叉")
    L.append("")
    if rep["cross"]:
        L.append("| 个股 | 涨幅 | 相关消息 |")
        L.append("|------|------|----------|")
        for r in rep["cross"]:
            news = "；".join(f"{n['title'][:46]}" for n in r["news"])
            L.append(f"| {r['name']} | +{r['pct']:.1f}% | {news} |")
    else:
        L.append("_本轮涨幅榜前排没有命中新闻文本的个股（消息面与盘面脱节，或热点在低位未启动）_")
    L.append("")

    L.append("## 五、情绪面（热榜财经条目）")
    L.append("")
    if rep["hot"]:
        for h in rep["hot"]:
            L.append(f"- {h['title']}")
    else:
        L.append("_热榜无财经类条目_")
    L.append("")

    L.append("## 六、海外快讯（Telegram / 美股 RSS）")
    L.append("")
    ov = rep.get("overseas") or {}
    if ov.get("telegram"):
        L.append("**Telegram 快讯**")
        L.append("")
        for t in ov["telegram"][:12]:
            link = f"[{t['text'][:120]}]({t['url']})" if t["url"] else t["text"][:120]
            L.append(f"- `{t['time']}` {t['channel']} · {link}")
        L.append("")
    if ov.get("rss"):
        L.append("**美股媒体 RSS**")
        L.append("")
        for r in ov["rss"][:15]:
            link = f"[{r['title']}]({r['url']})" if r["url"] else r["title"]
            L.append(f"- `{r['time']}` {link}")
        L.append("")
    if not ov.get("telegram") and not ov.get("rss"):
        L.append("_海外源全部失败或已关闭（--no-overseas）_")
        L.append("")

    L.append("## 七、4chan /biz 散户情绪（可选，`--4chan` 开启）")
    L.append("")
    if ov.get("chan4"):
        for c in ov["chan4"]:
            L.append(f"- {c['title']}")
    else:
        L.append("_未开启_")
    L.append("")

    L.append("## 八、涨幅榜前十")
    L.append("")
    L.append(" | ".join(f"{g['name']} +{g['pct']:.1f}%" for g in rep["top_gainers"]))
    L.append("")
    L.append("---")
    L.append("热点由新闻文本关键词聚类得出，未做人工核实；交易决策需自行验证。")
    return "\n".join(L)


# ─────────────────────────── main ───────────────────────────

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="A股热点新闻雷达")
    ap.add_argument("--md", help="Markdown 输出路径")
    ap.add_argument("--json", help="JSON 输出路径")
    ap.add_argument("--out-dir", default=None, help="默认输出目录（默认当前目录）")
    ap.add_argument("--top", type=int, default=10, help="题材榜条数")
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--theme", help="只看某个题材（过滤输出）")
    ap.add_argument("--no-overseas", action="store_true",
                    help="不抓海外（Telegram/美股RSS），默认开启")
    ap.add_argument("--4chan", dest="chan4", action="store_true",
                    help="附加 4chan /biz 散户情绪（噪音大）")
    ap.add_argument("--us-symbols", default="NVDA,AMD,TSLA,AAPL,MSFT,META",
                    help="美股 RSS 跟踪代码，逗号分隔")
    args = ap.parse_args(argv)

    global CACHE_TTL
    if args.no_cache:
        CACHE_TTL = 0

    t0 = time.time()
    jobs = {
        "sina": lambda: fetch_sina_live(),
        "em": lambda: fetch_em_kuaixun(),
        "ths_today": lambda: fetch_ths("today_list/", "同花顺要闻"),
        "ths_jrsc": lambda: fetch_ths("jrsc_list/", "同花顺市场"),
        "toutiao": fetch_toutiao_hot,
        "gainers": fetch_gainers,
        "universe": fetch_universe,
    }
    if not args.no_overseas:
        syms = [s for s in args.us_symbols.split(",") if s.strip()]
        jobs["overseas"] = lambda: fetch_overseas(syms, with_4chan=args.__dict__["chan4"])
    results: dict[str, list] = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {k: ex.submit(fn) for k, fn in jobs.items()}
        for k, f in futs.items():
            try:
                results[k] = f.result(timeout=120)
            except Exception:
                results[k] = []

    items: list[Item] = []
    for k in ("sina", "em", "ths_today", "ths_jrsc", "toutiao", "overseas"):
        items.extend(results.get(k) or [])
    gainers = results.get("gainers") or []
    names = build_name_index(results.get("universe") or [])
    if not names:                      # 全 A 名单拿不到就退回涨幅榜名单
        names = build_name_index([{"name": g["name"]} for g in gainers])
    failed = [k for k in ("sina", "em", "ths_today", "ths_jrsc", "toutiao", "gainers",
                          "overseas") if k in jobs and not results.get(k)]

    rep = build_report(items, gainers, names, top_n=max(args.top, 1))
    rep["sources_failed"] = failed
    rep["elapsed_sec"] = round(time.time() - t0, 1)

    if args.theme:
        rep["themes"] = [t for t in rep["themes"] if args.theme in t["theme"] or
                         any(args.theme in k for k in t["keywords"])]

    md = render_markdown(rep)
    out_dir = Path(args.out_dir) if args.out_dir else Path.cwd()
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(BEIJING).strftime("%Y%m%d-%H%M")
    md_path = Path(args.md) if args.md else out_dir / f"hot-news-{stamp}.md"
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(md, encoding="utf-8")
    if args.json:
        Path(args.json).write_text(json.dumps(rep, ensure_ascii=False, indent=2),
                                   encoding="utf-8")

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print(md)
    print(f"\n[saved] {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
