# xinwen

A股热点雷达 · 每日快照归档

**站点**：<https://xia1137.github.io/xinwen/>

## 全自动，不在本地跑

GitHub Actions 每天 **北京时间 00:00** 跑一次（UTC `0 16 * * *`）：

1. `scripts/radar.py` 抓 7 个源（新浪7×24、东财快讯、同花顺×2、头条热榜、Telegram、美股RSS），做题材聚类与打分 → `radar.json`
2. `scripts/build.py` 生成 `YYYY-MM-DD.html`（数据内嵌的单文件）、`data/YYYY-MM-DD.json`、归档首页 `index.html`
3. 机器人提交回 `main`，GitHub Pages 自动重建

0 点这一轮是给「刚过去的一天」收尾，所以页面会归档到**前一天**（`build.py` 里判断：北京时间 4 点前跑，日期取昨天）。

本地不需要 Python、不需要 token、不需要开机。

## 点击量

页面底部显示「本页 N 次 · 全站 M 次」，用[不蒜子](https://busuanzi.ibruce.info/)统计，无需注册、按 URL 计数，所以每个日期页是独立的访问量。第三方脚本被墙或加载失败时显示「–」。

## 手动触发

仓库 → **Actions** → `daily-radar` → **Run workflow**

## 目录

```
├── index.html              归档首页（自动生成，按日期倒序）
├── YYYY-MM-DD.html         当天看板（单文件，可单独转发/存档）
├── data/YYYY-MM-DD.json    当天结构化数据
├── scripts/
│   ├── radar.py            抓取 + 聚类（纯标准库）
│   ├── build.py            JSON → 静态页面
│   └── template.html       看板模板
└── .github/workflows/daily.yml
```

## 本地调试

```bash
python scripts/radar.py --json radar.json --md radar.md
python scripts/build.py --json radar.json
```

无第三方依赖，Python 3.12 即可。

## 说明

- 热度是**相对分**，跨日不可比（每天新闻总量不同）
- 题材是关键词聚类，不是语义理解，同义表述可能漏
- 所有内容为线索，未做事实核实
