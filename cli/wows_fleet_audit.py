#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WoWS 舰队体检 · 未开舰船统计（命令行版，支持亚服 / 欧服 / 美服）

用法:
    python wows_fleet_audit.py --app-id <你的 application_id> [--realm asia|eu|na]

流程:
    1. 在 127.0.0.1:<port> 起本地回调服务，打开浏览器到所选区服的 Wargaming 官方授权页
       （如亚服为 https://api.worldoftanks.asia/wot/auth/login/ ，登录后点 Confirm）
    2. 回调拿到 access_token（只保存在内存/本进程，不落盘）
    3. 调官方 API：account/info(extra=private.port) → ships/stats → encyclopedia/ships
       （图鉴里没有的活动船用 yuyuko 百科补全）
    4. 在 --out 目录生成：HTML 报告 + 两个 CSV

依赖: Python 3.10+，仅标准库。
"""
from __future__ import annotations

import argparse
import csv
import html
import http.server
import io
import json
import os
import sys
import time
import urllib.parse
import urllib.request
import webbrowser
from collections import Counter
from datetime import datetime

# 三个官方区服（同一个 application_id 通用；俄服已迁至 Lesta，不在此列）
REALMS = {
    "asia": {"label": "亚服", "api": "https://api.worldofwarships.asia/wows/", "auth": "https://api.worldoftanks.asia/wot/auth/login/"},
    "eu":   {"label": "欧服", "api": "https://api.worldofwarships.eu/wows/",   "auth": "https://api.worldoftanks.eu/wot/auth/login/"},
    "na":   {"label": "美服", "api": "https://api.worldofwarships.com/wows/",  "auth": "https://api.worldoftanks.com/wot/auth/login/"},
}
YUYUKO_SHIP = "https://v3-api.wows.shinoaki.com/public/wows/encyclopedia/ship/info"
YUYUKO_LIST = "https://v3-api.wows.shinoaki.com/public/wows/encyclopedia/ship/search"
UA = "wows-fleet-audit/1.0 (+https://github.com/)"

TYPE_ZH = {"Battleship": "战列舰", "Cruiser": "巡洋舰", "Destroyer": "驱逐舰", "AirCarrier": "航空母舰", "Submarine": "潜艇"}
TYPE_ORDER = ["Battleship", "Cruiser", "Destroyer", "AirCarrier", "Submarine"]
NATION_ZH = {
    "usa": "美国", "japan": "日本", "ussr": "苏联", "germany": "德国", "uk": "英国", "france": "法国",
    "italy": "意大利", "pan_asia": "泛亚", "commonwealth": "英联邦", "pan_america": "泛美", "europe": "欧洲",
    "netherlands": "荷兰", "spain": "西班牙", "events": "活动", "poland": "波兰",
}
CAT_ZH = {"premium": "金币/加值", "special": "特种", "tech": "科技树", "event": "活动船"}
CAT_ORDER = ["premium", "special", "event", "tech"]


# --------------------------------------------------------------------------- #
# 本地授权回调
# --------------------------------------------------------------------------- #
class _AuthHandler(http.server.BaseHTTPRequestHandler):
    app_id = ""
    redirect_uri = ""
    result: dict | None = None

    def log_message(self, *args):  # 静默
        pass

    def do_GET(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        st = (q.get("status") or [""])[0]
        if st == "ok" and q.get("access_token"):
            _AuthHandler.result = {
                "access_token": q["access_token"][0],
                "expires_at": int(q["expires_at"][0]) if (q.get("expires_at") or [""])[0].isdigit() else 0,
                "account_id": int(q["account_id"][0]) if (q.get("account_id") or [""])[0].isdigit() else 0,
                "nickname": (q.get("nickname") or [""])[0],
            }
            body = "授权成功，可以关闭此页面回到终端了。".encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            msg = (q.get("message") or q.get("code") or st or "unknown")[0] if (q.get("message") or q.get("code") or [st]) else "unknown"
            print(f"授权未完成: status={st} message={msg}", file=sys.stderr)
            body = f"授权未完成: {html.escape(str(msg))}".encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def do_POST(self):
        self.do_GET()


def obtain_token(app_id: str, realm: str, port: int, timeout: int, open_browser: bool) -> dict:
    _AuthHandler.app_id = app_id
    _AuthHandler.redirect_uri = f"http://127.0.0.1:{port}/callback"
    _AuthHandler.result = None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), _AuthHandler)
    srv.timeout = 1
    url = REALMS[realm]["auth"] + "?" + urllib.parse.urlencode(
        {"application_id": app_id, "redirect_uri": _AuthHandler.redirect_uri, "display": "page"}
    )
    print(f"请在浏览器里完成 Wargaming 登录（{REALMS[realm]['label']}）并点 Confirm：")
    print("  " + url)
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    deadline = time.time() + timeout
    while _AuthHandler.result is None and time.time() < deadline:
        srv.handle_request()
    srv.server_close()
    if _AuthHandler.result is None:
        raise SystemExit("授权超时或已取消。")
    return _AuthHandler.result


# --------------------------------------------------------------------------- #
# 接口
# --------------------------------------------------------------------------- #
def http_json(url: str, headers: dict | None = None, timeout: int = 60) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def wows_api(api_base: str, method: str, **params) -> dict:
    url = api_base + method + "/?" + urllib.parse.urlencode(params)
    for attempt in range(5):
        j = http_json(url, timeout=120)
        if j.get("status") == "ok":
            return j
        e = j.get("error") or {}
        # 官方接口限流：等几秒自动重试
        if e.get("message") == "REQUEST_LIMIT_EXCEEDED" and attempt < 4:
            time.sleep(2.5 * (attempt + 1))
            continue
        raise SystemExit(f"Wargaming 接口报错: {e.get('message')} (code {e.get('code')})")
    raise SystemExit("Wargaming 接口请求过于频繁（限流），请稍后重试。")


def fetch_yuyuko_names(realm: str, log=print) -> dict[int, str]:
    """yuyuko 百科的区服舰船中文名（亚服原名，非官方 zh-cn 的国服和谐译名）。一次请求拿全量，失败时返回空 dict。"""
    names: dict[int, str] = {}
    try:
        j = http_json(f"{YUYUKO_LIST}?server={realm}&groupType=null",
                      headers={"Yuyuko-Client-Type": "cli;1.0"}, timeout=60)
        for r in (j.get("data") or []):
            n = str(r.get("nameCn") or "").strip()
            sid = r.get("shipId")
            if sid and n and not n.startswith("IDS_") and n != "未知战舰":
                names[int(sid)] = n
    except Exception:
        pass
    return names


def fetch_records(app_id: str, token: dict, log=print, realm: str = "asia") -> tuple[list[dict], str]:
    acct = token["account_id"]
    api_base = REALMS[realm]["api"]
    log(f"[1/5] 读取港口舰船清单…（{REALMS[realm]['label']}）")
    info = (wows_api(api_base, "account/info", application_id=app_id, account_id=acct, access_token=token["access_token"],
                     extra="private.port", fields="account_id,nickname,private.port").get("data") or {}).get(str(acct))
    if not info:
        raise SystemExit("没有查到该账号的信息（账号不存在或资料被隐藏）。")
    port = [int(x) for x in ((info.get("private") or {}).get("port") or [])]
    if not port:
        raise SystemExit("官方接口没有返回在港舰船清单（private.port 为空）。")

    log(f"[2/5] 读取各舰战斗场次…（在港 {len(port)} 艘）")
    arr = ((wows_api(api_base, "ships/stats", application_id=app_id, account_id=acct, access_token=token["access_token"],
                     in_garage="1", fields="ship_id,battles").get("data") or {}).get(str(acct))) or []
    battles = {int(s["ship_id"]): int(s.get("battles") or 0) for s in arr}

    log("[3/5] 加载舰船图鉴（约 11 页）…")
    enc: dict[str, dict] = {}
    page = 1
    while True:
        d = wows_api(api_base, "encyclopedia/ships", application_id=app_id, language="zh-cn",
                     fields="ship_id,name,tier,type,nation,is_premium,is_special",
                     limit="100", page_no=str(page)).get("data") or {}
        for k, v in d.items():
            if v:
                enc[k] = v
        if len(d) < 100:
            break
        page += 1
        time.sleep(0.6)

    log("[4/5] 加载区服舰船中文名（yuyuko 百科）…")
    yy_names = fetch_yuyuko_names(realm, log=log)

    extra_meta: dict[int, dict] = {}
    unknown = [sid for sid in port if str(sid) not in enc]
    if unknown:
        log(f"[5/5] 补全图鉴外舰船名称…（{len(unknown)} 艘）")
        for sid in unknown:
            try:
                j = http_json(f"{YUYUKO_SHIP}?server={realm}&shipId={sid}", headers={"Yuyuko-Client-Type": "cli;1.0"}, timeout=20)
                d = j.get("data") or {}
                if j.get("code") == 200 and d.get("nameCn"):
                    extra_meta[sid] = {
                        "name": d["nameCn"], "tier": int(d.get("level") or 0), "type": d.get("shipType") or "",
                        "nation": d.get("country") or "",
                        "cat": "event" if d.get("groupType") == "event" else "special",
                    }
            except Exception:
                pass

    recs = []
    for sid in port:
        e = enc.get(str(sid))
        if e:
            cat = "special" if e.get("is_special") else ("premium" if e.get("is_premium") else "tech")
            name = yy_names.get(sid) or e.get("name")
            tier, stype, nation = int(e.get("tier") or 0), e.get("type") or "", e.get("nation") or ""
        elif sid in extra_meta:
            m = extra_meta[sid]
            name, tier, stype, nation, cat = m["name"], m["tier"], m["type"], m["nation"], m["cat"]
        else:
            name, tier, stype, nation, cat = f"未知舰船（{sid}）", 0, "", "", "special"
        b = battles.get(sid, 0)
        recs.append({"ship_id": sid, "name": name, "tier": tier, "type": stype, "nation": nation, "cat": cat,
                     "battles": b, "played": b > 0})
    return recs, info.get("nickname") or token.get("nickname") or ""


# --------------------------------------------------------------------------- #
# 输出
# --------------------------------------------------------------------------- #
def tier_label(t: int) -> str:
    return "★" if t == 11 else (f"T{t}" if t else "?")


def write_csv(path: str, recs: list[dict], with_played: bool) -> None:
    head = ["ship_id", "名称", "等级", "舰种", "国家", "类别", "战斗场次"] + (["是否开过"] if with_played else [])
    with io.open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(head)
        for r in recs:
            row = [r["ship_id"], r["name"], tier_label(r["tier"]), TYPE_ZH.get(r["type"], ""),
                   NATION_ZH.get(r["nation"], r["nation"]), CAT_ZH.get(r["cat"], r["cat"]), r["battles"]]
            if with_played:
                row.append("是" if r["played"] else "否")
            w.writerow(row)


def _bars(rows: list[tuple], label_fn) -> str:
    mx = max([o for _, o, _ in rows] + [1])
    out = []
    for k, own, nev in rows:
        out.append(
            '<div class="brow"><div class="blabel">%s</div><div class="btrack">'
            '<div class="bfill" style="width:%.1f%%"></div><div class="bnever" style="width:%.1f%%"></div></div>'
            '<div class="bval"><b>%d</b> 未开 <span>/ %d 艘</span></div></div>'
            % (html.escape(str(label_fn(k))), own / mx * 100, nev / mx * 100, nev, own)
        )
    return "\n".join(out)


def _agg(recs: list[dict], key_fn, order=None) -> list[tuple]:
    own, nev = Counter(), Counter()
    for r in recs:
        k = key_fn(r)
        own[k] += 1
        if not r["played"]:
            nev[k] += 1
    keys = [k for k in order if k in own] if order else [k for k, _ in sorted(own.items(), key=lambda kv: (-nev[kv[0]], -kv[1]))]
    return [(k, own[k], nev[k]) for k in keys]


def build_html(recs: list[dict], nickname: str, acct: str, realm: str = "asia") -> str:
    realm_label = REALMS[realm]["label"]
    total = len(recs)
    played = [r for r in recs if r["played"]]
    never = sorted([r for r in recs if not r["played"]],
                   key=lambda r: (-r["tier"], TYPE_ORDER.index(r["type"]) if r["type"] in TYPE_ORDER else 9, r["name"]))
    pct = lambda n, d: f"{n / d * 100:.0f}%" if d else "0%"
    by_cat = _agg(recs, lambda r: r["cat"], CAT_ORDER)
    cat_d = {k: n for k, _, n in by_cat}
    n_gold = cat_d.get("premium", 0) + cat_d.get("special", 0) + cat_d.get("event", 0)
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    tier_rows = _agg(recs, lambda r: r["tier"], [2, 3, 4, 5, 6, 7, 8, 9, 10, 11])[::-1]
    type_rows = _agg(recs, lambda r: r["type"], TYPE_ORDER)
    nat_rows = _agg(recs, lambda r: r["nation"])
    nat_rows = [x for x in nat_rows if x[0] != "events"] + [x for x in nat_rows if x[0] == "events"]

    tag_cls = {"premium": "tag-gold", "special": "tag-special", "event": "tag-event", "tech": "tag-tech"}
    rows_html = "\n".join(
        '<tr><td class="num">%d</td><td class="shipname">%s</td><td><span class="tier t%d">%s</span></td>'
        '<td>%s</td><td>%s</td><td><span class="tag %s">%s</span></td><td class="num mono">%d</td></tr>'
        % (i, html.escape(r["name"]), r["tier"], tier_label(r["tier"]), TYPE_ZH.get(r["type"], "—"),
           html.escape(NATION_ZH.get(r["nation"], r["nation"] or "—")), tag_cls.get(r["cat"], "tag-special"),
           CAT_ZH.get(r["cat"], r["cat"]), r["ship_id"])
        for i, r in enumerate(never, 1)
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>战舰世界亚服 · 未开舰船统计 · {html.escape(nickname)}</title>
<style>
:root{{--bg:#f4f6f9;--card:#fff;--ink:#1f2a37;--muted:#6b7787;--line:#e5e9ef;--blue:#2f6fed;--blue-soft:#dbe6ff;--red:#e5484d}}
*{{box-sizing:border-box}} body{{margin:0;background:var(--bg);color:var(--ink);font-family:"Segoe UI","PingFang SC","Microsoft YaHei",system-ui,sans-serif;font-size:14px;line-height:1.6}}
.wrap{{max-width:1080px;margin:0 auto;padding:26px 20px 50px}}
header{{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;flex-wrap:wrap;margin-bottom:16px}}
h1{{margin:0;font-size:24px}} .sub{{color:var(--muted);font-size:13px;margin-top:4px}}
.kp{{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-bottom:14px}}
.kcard{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 18px}}
.kcard .k{{font-size:12px;color:var(--muted)}} .kcard .v{{font-size:28px;font-weight:700;line-height:1.25}}
.kcard .n{{font-size:12px;color:var(--muted)}} .kcard.red .v{{color:var(--red)}} .kcard.blue .v{{color:var(--blue)}}
.grid2{{display:grid;grid-template-columns:1fr 1fr;gap:14px}}
section{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 20px;margin-bottom:14px}}
h2{{font-size:16px;margin:0 0 10px}} h2 small{{font-weight:400;color:var(--muted);font-size:12px;margin-left:8px}}
.brow{{display:flex;align-items:center;gap:10px;margin:5px 0}} .blabel{{width:72px;text-align:right;color:#334155;font-size:13px;flex:none}}
.btrack{{height:16px;background:#eef1f6;border-radius:4px;position:relative;overflow:hidden;flex:1;min-width:0}}
.bfill{{position:absolute;left:0;top:0;height:100%;background:var(--blue-soft)}} .bnever{{position:absolute;left:0;top:0;height:100%;background:var(--red);opacity:.88}}
.bval{{width:104px;font-size:12.5px;color:#475569;flex:none}} .bval b{{color:var(--red);font-size:14px}} .bval span{{color:var(--muted)}}
.legend{{font-size:12px;color:var(--muted);margin-top:8px}} .legend i{{display:inline-block;width:10px;height:10px;border-radius:2px;margin:0 4px 0 10px;vertical-align:-1px}}
table{{width:100%;border-collapse:collapse;font-size:13.5px}}
th{{text-align:left;color:var(--muted);font-weight:600;font-size:12px;padding:8px;border-bottom:1px solid var(--line);background:#fff}}
td{{padding:7px 8px;border-bottom:1px solid #f0f2f6}} td.num{{text-align:right;font-variant-numeric:tabular-nums;color:#64748b}}
td.mono{{font-family:Consolas,monospace;font-size:12px;color:#94a3b8}} td.shipname{{font-weight:600}}
.tier{{display:inline-block;min-width:30px;text-align:center;padding:1px 7px;border-radius:20px;font-size:12px;font-weight:700;background:#eef2f7;color:#334155}}
.tier.t11,.tier.t10{{background:#fee2e2;color:#b91c1c}} .tier.t9{{background:#ffedd5;color:#b45309}} .tier.t8{{background:#fef3c7;color:#92400e}}
.tag{{display:inline-block;padding:1px 8px;border-radius:4px;font-size:12px;white-space:nowrap}}
.tag-gold{{background:#fdf3d7;color:#92700c}} .tag-special{{background:#ede9fe;color:#5b21b6}} .tag-event{{background:#d1fae5;color:#065f46}} .tag-tech{{background:#e8eef7;color:#3b5bdb}}
.note{{font-size:13px;color:#475569}} .note li{{margin:4px 0}}
.foot{{color:#94a3b8;font-size:12px;margin-top:8px;text-align:right}}
@page{{size:A4;margin:11mm 9mm}}
@media print{{html,body{{background:#fff!important}} body{{-webkit-print-color-adjust:exact!important;print-color-adjust:exact!important;font-size:12px}}
 .wrap{{max-width:none;padding:0}} section,.kcard{{break-inside:avoid}} .kp{{grid-template-columns:repeat(4,1fr)!important}}
 tr{{break-inside:avoid}} th{{position:static!important}} h2,h1{{break-after:avoid}} .foot{{display:none}}}}
@media (max-width:860px){{.kp{{grid-template-columns:repeat(2,1fr)}}.grid2{{grid-template-columns:1fr}}}}
</style></head><body><div class="wrap">
<header><div><h1>战舰世界 · 未开舰船统计</h1>
<div class="sub">玩家 <b>{html.escape(nickname)}</b> · {realm_label} · account_id {html.escape(str(acct))} · 生成于 {now}</div></div>
<div class="sub">数据：Wargaming 官方 API（港口私有数据 + 各舰战绩）</div></header>

<div class="kp">
<div class="kcard"><div class="k">港口舰船总数</div><div class="v">{total}</div><div class="n">官方 private.port 清单</div></div>
<div class="kcard blue"><div class="k">至少开过 1 场</div><div class="v">{len(played)}</div><div class="n">占 {pct(len(played), total)}</div></div>
<div class="kcard red"><div class="k">从未开过（0 场）</div><div class="v">{len(never)}</div><div class="n">占 {pct(len(never), total)}</div></div>
<div class="kcard red"><div class="k">未开船里的金币 / 特种 / 活动船</div><div class="v">{n_gold}</div><div class="n">金币 {cat_d.get('premium', 0)} · 特种 {cat_d.get('special', 0)} · 活动 {cat_d.get('event', 0)} · 科技树 {cat_d.get('tech', 0)}</div></div>
</div>

<div class="grid2">
<section><h2>按等级分布 <small>红色 = 未开过，浅蓝 = 已开过</small></h2>
{_bars(tier_rows, tier_label)}
<div class="legend"><i style="background:var(--red)"></i>未开过（叠在左侧）<i style="background:var(--blue-soft)"></i>条长 = 拥有艘数</div></section>
<section><h2>按舰种分布 <small>未开艘数 / 拥有艘数</small></h2>
{_bars(type_rows, lambda k: TYPE_ZH.get(k, k or '未知'))}
<h2 style="margin-top:16px">按获取类型 <small>未开艘数 / 拥有艘数</small></h2>
{_bars(by_cat, lambda k: CAT_ZH.get(k, k))}</section>
</div>

<section><h2>按国家分布 <small>按未开艘数排序</small></h2>
<div style="display:grid;grid-template-columns:1fr 1fr;gap:0 26px">
<div>{_bars(nat_rows[: (len(nat_rows) + 1) // 2], lambda k: NATION_ZH.get(k, k or '未知'))}</div>
<div>{_bars(nat_rows[(len(nat_rows) + 1) // 2 :], lambda k: NATION_ZH.get(k, k or '未知'))}</div>
</div></section>

<section><h2>从未开过的船 · 完整清单（{len(never)} 艘） <small>按等级从高到低</small></h2>
<table><thead><tr><th>#</th><th>舰船</th><th>等级</th><th>舰种</th><th>国家</th><th>类别</th><th style="text-align:right">ship_id</th></tr></thead>
<tbody>
{rows_html}
</tbody></table></section>

<section class="note"><h2>口径与说明</h2><ul>
<li><b>在港舰船 = {total} 艘</b>：来自官方 <span class="mono">wows/account/info?extra=private.port</span>（需 access_token；当前区服：{realm_label}）。</li>
<li><b>是否开过</b>：以官方 <span class="mono">wows/ships/stats</span> 的 <span class="mono">battles</span> 字段（全部模式合计场次）判断；不在该接口返回内的在港船 = 0 场，共 {len(never)} 艘。</li>
<li><b>口径差异</b>：<span class="mono">ships/stats?in_garage=1</span> 可能多返回已不在港口的船（版本回收的试验型战舰、旧活动船 ID 等），不在 <span class="mono">private.port</span> 里，未计入。</li>
<li><b>舰船中文名</b>：官方图鉴的 zh-cn 是国服和谐译名（例如 犮 / 椿 / 鲛），本报告改用 yuyuko 百科（wows.shinoaki.com）的区服译名，即亚服原名（例如 摩耶 / 夕立 / 大和）；图鉴里没有的活动船同样由 yuyuko 百科补全。</li>
<li>数据时间：{now} · 作者：救兵鸽 · 感谢 yuyuko 百科 · 本文件由 wows_fleet_audit.py 生成</li>
</ul></section>
</div></body></html>"""


def run_pipeline(app_id: str, token: dict, out_dir: str, log=print, realm: str = "asia") -> list[dict]:
    recs, nickname = fetch_records(app_id, token, log=log, realm=realm)
    os.makedirs(out_dir, exist_ok=True)
    total = len(recs)
    played = [r for r in recs if r["played"]]
    never = sorted([r for r in recs if not r["played"]],
                   key=lambda r: (-r["tier"], TYPE_ORDER.index(r["type"]) if r["type"] in TYPE_ORDER else 9, r["name"]))
    played_sorted = sorted(recs, key=lambda r: (-r["tier"], r["type"], r["name"]))
    write_csv(os.path.join(out_dir, f"从未开过的船清单_{len(never)}艘.csv"), never, with_played=False)
    write_csv(os.path.join(out_dir, f"全部港口舰船_{total}艘.csv"), played_sorted, with_played=True)
    html_path = os.path.join(out_dir, "战舰世界亚服_未开舰船统计.html")
    with io.open(html_path, "w", encoding="utf-8") as f:
        f.write(build_html(recs, nickname, str(token["account_id"]), realm=realm))
    log(f"完成：在港 {total} 艘，开过 {len(played)} 艘，从未开过 {len(never)} 艘（{len(never) / total * 100:.1f}%）")
    log("报告：" + html_path)
    return recs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="WoWS 舰队体检 · 未开舰船统计（亚服 / 欧服 / 美服）")
    ap.add_argument("--app-id", required=True, help="Wargaming application_id（32 位十六进制）")
    ap.add_argument("--realm", default="asia", choices=("asia", "eu", "na"), help="区服：asia 亚服 / eu 欧服 / na 美服（默认 asia）")
    ap.add_argument("--port", type=int, default=8765, help="本地授权回调端口（默认 8765）")
    ap.add_argument("--out", default="./wows-report", help="输出目录（默认 ./wows-report）")
    ap.add_argument("--timeout", type=int, default=600, help="等待授权秒数（默认 600）")
    ap.add_argument("--no-browser", action="store_true", help="不自动打开浏览器，只打印授权链接")
    args = ap.parse_args(argv)
    app_id = args.app_id.strip().lower()
    if len(app_id) != 32 or any(c not in "0123456789abcdef" for c in app_id):
        print("application_id 应该是 32 位十六进制字符。", file=sys.stderr)
        return 2
    token = obtain_token(app_id, args.realm, args.port, args.timeout, not args.no_browser)
    print(f"授权成功：{token['nickname']}（account_id {token['account_id']}）")
    run_pipeline(app_id, token, args.out, realm=args.realm)
    return 0


if __name__ == "__main__":
    sys.exit(main())
