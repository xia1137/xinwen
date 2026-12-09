#!/usr/bin/env python3
"""把 radar.py 产出的 JSON 变成静态页面。

用法:
  python scripts/build.py --json radar.json

产物（仓库根目录）:
  YYYY-MM-DD.html     当天看板，数据内嵌，单文件
  data/YYYY-MM-DD.json 当天结构化数据
  index.html          归档首页（自动扫描 data/）
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TEMPLATE = HERE / "template.html"

ARCHIVE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>xinwen · A股热点雷达归档</title>
<style>
  :root{
    --bg:#f6f7fa; --panel:#fff; --line:#e2e7ef; --text:#161a22;
    --muted:#5b6575; --muted-2:#8b95a5; --accent:#b45309;
  }
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);background-image:
    radial-gradient(900px 420px at 10% -12%,rgba(245,158,11,.10),transparent 70%),
    radial-gradient(800px 400px at 95% -5%,rgba(14,116,144,.07),transparent 70%);
    color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
    font-size:14px;line-height:1.6;-webkit-font-smoothing:antialiased}
  .wrap{max-width:860px;margin:0 auto;padding:0 22px}
  header{border-bottom:1px solid var(--line);background:rgba(246,247,250,.86);backdrop-filter:blur(12px)}
  .bar{display:flex;align-items:center;gap:10px;height:58px;font-weight:700}
  .mark{width:26px;height:26px;border-radius:7px;background:linear-gradient(135deg,#f5a524,#b45309);
    display:grid;place-items:center;font-size:13px;color:#fff;font-weight:800}
  .bar small{color:var(--muted);font-weight:500;letter-spacing:.12em;font-size:10.5px;text-transform:uppercase}
  h1{font-size:clamp(26px,4vw,36px);letter-spacing:-.02em;margin:44px 0 6px}
  .sub{color:var(--muted);margin:0 0 26px}
  .list{display:grid;gap:12px;margin-bottom:44px}
  .row{display:grid;grid-template-columns:1fr auto;gap:4px 16px;align-items:center;
    background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:18px 20px;
    text-decoration:none;color:inherit;box-shadow:0 1px 2px rgba(16,24,40,.04);
    transition:border-color .18s ease,transform .18s ease}
  .row:hover{border-color:#cbd3df;transform:translateY(-2px)}
  .d{font-size:19px;font-weight:700;font-variant-numeric:tabular-nums;letter-spacing:-.01em}
  .m{font-size:12.5px;color:var(--muted)}
  .m.ts{font-size:11.5px;color:var(--muted-2)}
  .tags{font-size:12px;color:var(--accent);margin-top:2px}
  .go{grid-column:2;grid-row:1 / span 4;color:var(--muted-2);font-size:13px}
  .row:hover .go{color:var(--accent)}
  footer{border-top:1px solid var(--line);padding:18px 0 34px;color:var(--muted-2);font-size:11.5px;
    display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap}
  @media(max-width:560px){.go{display:none}.row{grid-template-columns:1fr}}
</style>
</head>
<body>
<header><div class="wrap bar"><span class="mark">R</span><span>A股热点雷达</span><small>xinwen</small></div></header>
<main class="wrap">
  <h1>每日归档</h1>
  <p class="sub">每天一份快照 · 点击查看当天完整看板<br>
  最近更新：{{LATEST}}（北京时间）· 页面归档的是前一天的消息面，不是实时行情</p>
  <div class="list">
{{ROWS}}
  </div>
</main>
<footer class="wrap"><span>xinwen · 静态页面，无需服务器</span><span>全站 <b id="busuanzi_value_site_pv" style="color:#b45309">–</b> 次访问</span><span>数据源：新浪 / 东财 / 同花顺 / 头条 / Telegram / 美股RSS</span></footer>
<script async src="https://busuanzi.ibruce.info/busuanzi/2.3/busuanzi.pure.mini.js"></script>
</body>
</html>
"""


def normalize(raw: dict) -> dict:
    themes = []
    for t in raw.get("themes") or []:
        themes.append({
            "name": t.get("theme") or t.get("name"),
            "heat": t.get("heat", 0),
            "count": t.get("count", 0),
            "cn": t.get("cn", 0),
            "overseas": t.get("overseas", 0),
            "resonance": bool(t.get("resonance")),
            "cross": t.get("cross_source", t.get("cross", 0)),
            "keywords": t.get("keywords") or [],
            "stocks": t.get("stocks") or [],
            "reps": [{
                "time": r.get("time", ""),
                "source": r.get("source", ""),
                "region": r.get("region", "cn"),
                "title": r.get("title", ""),
                "url": r.get("url", ""),
            } for r in (t.get("reps") or [])],
        })

    cross = []
    for c in raw.get("cross") or []:
        news = c.get("news") or []
        first = news[0] if news else {}
        cross.append({
            "name": c.get("name", ""),
            "code": c.get("code", ""),
            "pct": c.get("pct"),
            "note": first.get("title", ""),
            "time": first.get("time", ""),
            "source": first.get("source", ""),
        })

    overseas = raw.get("overseas") or {}
    if isinstance(overseas, dict):
        overseas = overseas.get("telegram") or []
    overseas = [{"time": o.get("time", ""), "text": o.get("text", ""), "url": o.get("url", "")}
                for o in overseas]

    return {
        "generated_at": raw.get("generated_at", ""),
        "raw_items": raw.get("raw_items", 0),
        "unique_items": raw.get("unique_items", 0),
        "elapsed_sec": raw.get("elapsed_sec"),
        "source_counts": raw.get("source_counts") or {},
        "themes": themes,
        "mentioned": raw.get("mentioned") or [],
        "cross": cross,
        "gainers": raw.get("top_gainers") or raw.get("gainers") or [],
        "hot": raw.get("hot") or [],
        "overseas": overseas,
    }


def render_page(data: dict, date: str) -> str:
    tpl = TEMPLATE.read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")

    tpl = tpl.replace('<script src="data.js"></script>',
                      f'<script>window.RADAR_DATA = {payload};</script>')
    tpl = tpl.replace("<body>", f'<body data-date="{date}">', 1)
    tpl = tpl.replace("<title>A股热点雷达 · 看板</title>", f"<title>A股热点雷达 · {date} 复盘</title>")
    tpl = re.sub(
        r'<div class="logo">\s*<span class="mark">R</span>\s*<span>A股热点雷达</span>\s*<small>Radar</small>\s*</div>',
        '<a class="logo" href="./index.html"><span class="mark">R</span><span>A股热点雷达</span>'
        '<small>Radar</small></a>',
        tpl, count=1, flags=re.S)
    tpl = tpl.replace("<span>静态页面 · 数据内嵌于 data.js · 无需服务器</span>",
                      '<a href="./index.html">← 返回归档</a>')
    return tpl


def render_archive(root: Path) -> str:
    rows = []
    latest = ""
    files = sorted((root / "data").glob("*.json"), reverse=True)
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        themes = d.get("themes") or []
        res = sum(1 for t in themes if t.get("resonance"))
        stamp = d.get("generated_at") or "—"
        if not latest:
            latest = stamp
        top = " · ".join(t.get("name", "") for t in
                         sorted(themes, key=lambda x: -(x.get("heat") or 0))[:3])
        rows.append(
            f'    <a class="row" href="./{f.stem}.html">\n'
            f'      <div class="d">{f.stem}</div>\n'
            f'      <div class="m">{len(themes)} 个题材 · {res} 个共振 · {d.get("unique_items", 0)} 条消息</div>\n'
            f'      <div class="m ts">数据截至 {stamp}</div>\n'
            f'      <div class="tags">{top}</div>\n'
            f'      <div class="go">查看 →</div>\n'
            f'    </a>'
        )
    return ARCHIVE.replace("{{ROWS}}", "\n".join(rows)).replace("{{LATEST}}", latest or "—")


def write_site(root: Path, data: dict, date: str) -> None:
    (root / "data").mkdir(parents=True, exist_ok=True)
    (root / f"{date}.html").write_text(render_page(data, date), encoding="utf-8")
    (root / "data" / f"{date}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", help="radar.py 产出的 JSON（与 --all 二选一）")
    ap.add_argument("--root", default=str(ROOT), help="仓库根目录")
    ap.add_argument("--date", help="强制页面日期 YYYY-MM-DD，默认取 generated_at")
    ap.add_argument("--all", action="store_true", help="按 data/ 里每个日期重建页面")
    args = ap.parse_args()

    root = Path(args.root).resolve()

    if args.all:
        files = sorted((root / "data").glob("*.json"))
        if not files:
            raise SystemExit("data/ 里没有可重建的日期")
        for f in files:
            write_site(root, json.loads(f.read_text(encoding="utf-8")), f.stem)
        print(f"rebuilt {len(files)} page(s)")
    else:
        if not args.json:
            raise SystemExit("需要 --json <path> 或 --all")
        raw = json.loads(Path(args.json).read_text(encoding="utf-8-sig"))
        data = normalize(raw)

        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone(timedelta(hours=8)))

        if args.date:
            date = args.date
        elif now.hour < 12:
            # 凌晨/早上落地：给「刚过去的一天」收尾，归档到昨天。
            # GitHub 的 cron 实测延迟 7–9 小时，排程在傍晚、实际在凌晨跑，
            # 这个分支保证页面仍然落到正确的日期。
            date = (now - timedelta(days=1)).strftime("%Y-%m-%d")
        else:
            # 下午/晚上跑（延迟很小的兜底情况）：归档当天
            date = now.strftime("%Y-%m-%d")

        write_site(root, data, date)
        print(f"built: {date}.html ({len(data['themes'])} themes, {data['unique_items']} items)")

    (root / "index.html").write_text(render_archive(root), encoding="utf-8")
    (root / ".nojekyll").write_text("", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
