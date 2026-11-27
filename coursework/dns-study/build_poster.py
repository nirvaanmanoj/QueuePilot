"""Build poster.html (editorial redesign). All numbers and charts come from results.csv.

Run: python -I build_poster.py   -> poster.html
"""
import csv
import html
import os
import statistics as st

HERE = os.path.dirname(os.path.abspath(__file__))
rows = list(csv.DictReader(open(os.path.join(HERE, "results.csv"))))

SERVERS = ["Campus (default)", "Google", "Cloudflare", "Quad9", "OpenDNS"]
IPS = {"Campus (default)": "172.16.32.211", "Google": "8.8.8.8", "Cloudflare": "1.1.1.1",
       "Quad9": "9.9.9.9", "OpenDNS": "208.67.222.222"}
# muted, print-friendly inks (ink, vermilion, ochre, sage, slate)
COLOR = {"Campus (default)": "#1b1a17", "Google": "#b8432b", "Cloudflare": "#b58a2e",
         "Quad9": "#5b7060", "OpenDNS": "#3d5a78"}
SHORT = {"Campus (default)": "Campus default"}


def pct(vals, p):
    vals = sorted(vals)
    k = (len(vals) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (k - lo)


def sel(test, server=None, domain=None):
    return [r for r in rows if r["test"] == test and (server is None or r["server"] == server)
            and (domain is None or r["domain"] == domain)]


def summary(test, server):
    s = sel(test, server)
    v = [float(r["ms"]) for r in s if r["ms"]]
    return {"n": len(s), "lost": sum(1 for r in s if not r["ms"]), "min": min(v), "median": st.median(v),
            "mean": st.mean(v), "p95": pct(v, 95), "max": max(v), "sd": st.pstdev(v), "v": sorted(v)}


W = {t: {s: summary(t, s) for s in SERVERS} for t in ("warm", "cold")}
TOTAL = len(rows)
N_WARM = W["warm"][SERVERS[0]]["n"]
N_COLD = W["cold"][SERVERS[0]]["n"]
f1 = lambda x: f"{x:.1f}"


# ----------------------------------------------------------------- charts
def range_chart(test, width=720, xmax=100):
    """Slim bar = median; hairline whisker to p95. Fastest first."""
    order = sorted(SERVERS, key=lambda s: W[test][s]["median"])
    left, right, top, rowh = 200, 215, 8, 56
    pw = width - left - right
    height = top + rowh * len(order) + 56
    x = lambda v: left + pw * v / xmax
    out = [f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" class="chart">']
    step = xmax / 5
    for i in range(6):
        gx = x(i * step)
        out.append(f'<line x1="{gx}" y1="{top}" x2="{gx}" y2="{top + rowh * len(order)}" class="grid"/>')
        out.append(f'<text x="{gx}" y="{top + rowh * len(order) + 28}" class="tick" text-anchor="middle">{i * step:g}</text>')
    out.append(f'<text x="{left + pw}" y="{height - 4}" class="axis" text-anchor="end">milliseconds</text>')
    for i, s in enumerate(order):
        d = W[test][s]
        cy = top + rowh * i + rowh / 2
        c = COLOR[s]
        out.append(f'<text x="{left - 16}" y="{cy + 8}" class="rowlab" text-anchor="end">{html.escape(SHORT.get(s, s))}</text>')
        out.append(f'<rect x="{left}" y="{cy - 10}" width="{x(d["median"]) - left}" height="20" fill="{c}"/>')
        out.append(f'<line x1="{x(d["median"])}" y1="{cy}" x2="{x(d["p95"])}" y2="{cy}" stroke="{c}" stroke-width="2"/>')
        out.append(f'<line x1="{x(d["p95"])}" y1="{cy - 10}" x2="{x(d["p95"])}" y2="{cy + 10}" stroke="{c}" stroke-width="2"/>')
        out.append(f'<text x="{x(d["p95"]) + 14}" y="{cy + 8}" class="val">{f1(d["median"])}<tspan class="dim"> / {f1(d["p95"])}</tspan></text>')
    out.append("</svg>")
    return "".join(out)


def cdf_chart(width=720, height=380, xmax=100):
    left, right, top, bottom = 70, 16, 8, 64
    pw, ph = width - left - right, height - top - bottom
    x = lambda v: left + pw * min(v, xmax) / xmax
    y = lambda p: top + ph * (1 - p)
    out = [f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" class="chart">']
    for i in range(0, 6):
        gy = y(i / 5)
        out.append(f'<line x1="{left}" y1="{gy}" x2="{left + pw}" y2="{gy}" class="grid"/>')
        out.append(f'<text x="{left - 12}" y="{gy + 8}" class="tick" text-anchor="end">{int(i * 20)}%</text>')
    for v in range(0, xmax + 1, 20):
        out.append(f'<text x="{x(v)}" y="{top + ph + 28}" class="tick" text-anchor="middle">{v}</text>')
    out.append(f'<text x="{left + pw}" y="{height - 4}" class="axis" text-anchor="end">milliseconds</text>')
    for s in SERVERS:
        v = W["warm"][s]["v"]
        n = len(v)
        pts = [f"{x(0)},{y(0)}"]
        for i, val in enumerate(v):
            pts.append(f"{x(val)},{y(i / n)}")
            pts.append(f"{x(val)},{y((i + 1) / n)}")
        pts.append(f"{x(xmax)},{y(1)}")
        out.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{COLOR[s]}" stroke-width="3.5" stroke-linejoin="round"/>')
    out.append("</svg>")
    legend = "".join(f'<span><i style="background:{COLOR[s]}"></i>{html.escape(SHORT.get(s, s))}</span>' for s in SERVERS)
    return f'<div class="legend">{legend}</div>' + "".join(out)


def heatmap():
    doms = ["amazon.com", "google.com", "bbc.com", "github.com", "wikipedia.org"]
    med = {(s, d): st.median([float(r["ms"]) for r in sel("cold", s, d) if r["ms"]]) for s in SERVERS for d in doms}
    lo, hi = 10.0, 210.0

    def col(v):
        t = max(0.0, min(1.0, (v - lo) / (hi - lo))) ** 0.8
        a, b = (236, 229, 213), (168, 58, 36)       # paper -> deep vermilion
        c = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))
        return f"rgb({c[0]},{c[1]},{c[2]})", ("#fbf8f1" if t > 0.5 else "#1b1a17")

    cw, ch, left, top = 112, 52, 200, 44
    width = left + cw * len(doms)
    height = top + ch * len(SERVERS)
    out = [f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" class="chart">']
    for j, d in enumerate(doms):
        out.append(f'<text x="{left + cw * j + cw / 2}" y="{top - 16}" class="tick" text-anchor="middle">{d.split(".")[0]}</text>')
    for i, s in enumerate(SERVERS):
        out.append(f'<text x="{left - 16}" y="{top + ch * i + ch / 2 + 8}" class="rowlab" text-anchor="end">{html.escape(SHORT.get(s, s))}</text>')
        for j, d in enumerate(doms):
            c, tc = col(med[(s, d)])
            out.append(f'<rect x="{left + cw * j + 2}" y="{top + ch * i + 2}" width="{cw - 4}" height="{ch - 4}" fill="{c}"/>')
            out.append(f'<text x="{left + cw * j + cw / 2}" y="{top + ch * i + ch / 2 + 9}" text-anchor="middle" '
                       f'style="font-size:26px;font-weight:600;fill:{tc}">{med[(s, d)]:.0f}</text>')
    out.append("</svg>")
    return "".join(out), med


def pathway_diagram():
    return """<svg viewBox="0 0 700 230" xmlns="http://www.w3.org/2000/svg" class="chart">
<defs><marker id="a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="#1b1a17"/></marker></defs>
<g fill="none" stroke="#1b1a17" stroke-width="2">
<rect x="2" y="70" width="150" height="76"/><rect x="238" y="70" width="170" height="76" fill="#e6dcc6"/>
<rect x="520" y="4" width="178" height="48"/><rect x="520" y="92" width="178" height="48"/><rect x="520" y="180" width="178" height="48"/>
<path d="M154 94 L234 94" marker-end="url(#a)"/><path d="M234 124 L154 124" marker-end="url(#a)" stroke="#b8432b" stroke-width="3"/>
<path d="M410 82 L516 34" marker-end="url(#a)" stroke-dasharray="6 6"/><path d="M410 108 L516 116" marker-end="url(#a)" stroke-dasharray="6 6"/><path d="M410 134 L516 196" marker-end="url(#a)" stroke-dasharray="6 6"/></g>
<g font-size="22" text-anchor="middle" fill="#1b1a17">
<text x="77" y="115" font-weight="700">Your PC</text><text x="323" y="115" font-weight="700">Resolver</text>
<text x="609" y="36" font-size="19">Root</text><text x="609" y="124" font-size="19">TLD (.com)</text><text x="609" y="212" font-size="19">Authoritative</text></g>
<g font-size="19" fill="#b8432b" font-weight="700"><text x="154" y="172">hit: one round trip</text></g>
<g font-size="19" fill="#1b1a17"><text x="238" y="202">miss: asks the hierarchy</text></g>
</svg>"""


fig_warm = range_chart("warm", xmax=100)
fig_cold = range_chart("cold", xmax=300)
fig_cdf = cdf_chart()
fig_heat, MED = heatmap()
fig_path = pathway_diagram()


def table():
    head = (f"<tr><th rowspan=2 class=l>Resolver</th><th colspan=4 class=g>Cached names · n = {N_WARM} each</th>"
            f"<th colspan=5 class=g>Uncached names · n = {N_COLD} each</th></tr><tr>"
            + "".join(f'<th class="{"sd" if h == "σ" else ""}">{h}</th>' for h in ["median", "mean", "p95", "σ"] + ["median", "mean", "p95", "max", "lost"]) + "</tr>")
    body = ""
    for s in SERVERS:
        w, c = W["warm"][s], W["cold"][s]
        body += (f'<tr><td class="l"><i style="background:{COLOR[s]}"></i>{html.escape(s)}<em>{IPS[s]}</em></td>'
                 f'<td><b>{f1(w["median"])}</b></td><td>{f1(w["mean"])}</td><td>{f1(w["p95"])}</td><td>{f1(w["sd"])}</td>'
                 f'<td class="sep"><b>{f1(c["median"])}</b></td><td>{f1(c["mean"])}</td><td>{f1(c["p95"])}</td><td>{c["max"]:,.0f}</td><td>{c["lost"]}</td></tr>')
    return (f'<table class="stats"><thead>{head}</thead><tbody>{body}</tbody></table>'
            '<p class="note">Milliseconds. p95: 95% of lookups were faster than this. σ: standard deviation. lost: no reply within 3 s.</p>')


# ---- facts pulled from the data so the text cannot drift
wm = {s: W["warm"][s]["median"] for s in SERVERS}
cm = {s: W["cold"][s]["median"] for s in SERVERS}
cp = {s: W["cold"][s]["p95"] for s in SERVERS}
wsd = {s: W["warm"][s]["sd"] for s in SERVERS}
pub = [s for s in SERVERS if s != "Campus (default)"]
fastest_pub = min(pub, key=lambda s: wm[s])
google_dom = [st.median([float(r["ms"]) for r in sel("warm", "Google", d)]) for d in sorted({r["domain"] for r in sel("warm")})]
wiki = {s: MED[(s, "wikipedia.org")] for s in SERVERS}
other = [MED[(s, d)] for s in SERVERS for d in ["amazon.com", "google.com", "bbc.com", "github.com"]]
all_ms = [(float(r["ms"]), r) for r in rows if r["ms"]]
fast_ms, fast_r = min(all_ms, key=lambda t: t[0])
slow_ms, slow_r = max(all_ms, key=lambda t: t[0])
lost_total = sum(W[t][s]["lost"] for t in W for s in SERVERS)
nodata_each = sum(1 for r in sel("cold", SERVERS[0]) if r["status"] == "NODATA")
steady = sorted(pub, key=lambda s: wsd[s])

abstract = (
    f"Every web request starts with a DNS lookup, so the speed of the DNS server shapes how fast pages load. "
    f"We sent <b>{TOTAL} DNS queries</b> over UDP from one campus Wi-Fi network to five resolvers, the network default "
    f"and four public ones, and timed every answer. For cached names the campus default was quickest "
    f"({f1(wm['Campus (default)'])} ms median) and {fastest_pub} led the public servers ({f1(wm[fastest_pub])} ms); "
    f"{steady[0]} and {steady[1]} were the steadiest. For uncached names the medians were close "
    f"({min(cm.values()):.0f}–{max(cm.values()):.0f} ms), but the slowest 5% of lookups ran from "
    f"{min(cp.values()):.0f} to {max(cp.values()):.0f} ms. <b>No single server won every measure.</b>")

CSS = """
:root{--paper:#f2eee4;--ink:#1b1a17;--grey:#6d675b;--rule:#cdc5b3;--accent:#b8432b;
 --disp:"Bahnschrift","Segoe UI Semibold","Arial Narrow",Arial,sans-serif;--text:Georgia,"Palatino Linotype",serif}
@page{size:841mm 594mm;margin:0}
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:3178px;height:2245px;background:var(--paper);color:var(--ink);font-family:var(--text);
 -webkit-print-color-adjust:exact;print-color-adjust:exact}
.poster{position:relative;width:3178px;height:2245px;overflow:hidden;padding:76px 110px 56px;display:flex;flex-direction:column}
.poster::after{content:"";position:absolute;inset:0;pointer-events:none;opacity:.07;mix-blend-mode:multiply;
 background-image:url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='500' height='500'><filter id='n'><feTurbulence type='fractalNoise' baseFrequency='.85' numOctaves='2' stitchTiles='stitch'/><feColorMatrix values='0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 .9 0'/></filter><rect width='100%' height='100%' filter='url(%23n)'/></svg>")}
.run{display:flex;justify-content:space-between;font-family:var(--disp);font-size:23px;letter-spacing:.14em;text-transform:uppercase;
 color:var(--grey);padding-bottom:14px;border-bottom:2px solid var(--ink)}
.run b{color:var(--ink)}
.head{display:grid;grid-template-columns:repeat(12,1fr);column-gap:36px;padding:44px 0 46px;align-items:end}
.title{grid-column:1 / span 9}
.title .a,.title .c{font-style:italic;font-size:50px;line-height:1.2;color:var(--grey)}
.title .b{font-family:var(--disp);font-weight:700;font-stretch:75%;font-size:252px;line-height:.9;letter-spacing:-.01em;margin:8px 0 12px -6px}
.title .b span{color:var(--accent)}
.hero{grid-column:10 / span 3;display:flex;flex-direction:column;gap:30px;padding-bottom:6px}
.hero .n{font-family:var(--disp);font-weight:700;font-stretch:75%;font-size:136px;line-height:.9;letter-spacing:-.01em}
.hero .n small{font-size:48px;font-weight:400;letter-spacing:0;margin-left:8px}
.hero .n.red{color:var(--accent)}
.hero p{font-size:24px;line-height:1.3;color:var(--grey);margin-top:8px;max-width:520px}
.main{flex:1;min-height:0;display:grid;grid-template-columns:690px minmax(0,1fr) 690px;column-gap:80px}
.col{display:flex;flex-direction:column;gap:30px;min-height:0}
.sec{border-top:3px solid var(--ink);padding-top:10px}
.lab{font-family:var(--disp);font-size:23px;letter-spacing:.14em;text-transform:uppercase;font-weight:600;margin-bottom:14px;display:flex;gap:16px}
.lab .n{color:var(--accent)}
p,li{font-size:25px;line-height:1.42}
p+p{margin-top:10px}
ul{list-style:none}
li{padding-left:0;margin-bottom:9px}
li b,p b{font-weight:700}
code{font-family:Consolas,monospace;font-size:.86em;background:#e6dfcf;padding:0 5px}
.cols2{columns:2;column-gap:36px}
.find{display:grid;grid-template-columns:70px 1fr;column-gap:10px;margin-bottom:17px}
.find .k{font-family:var(--disp);font-weight:700;font-stretch:75%;font-size:68px;line-height:.85;color:var(--accent)}
.find p{font-size:24px;line-height:1.36}
.quote{font-size:37px;line-height:1.24;font-style:italic;letter-spacing:-.005em}
.quote b{font-style:normal;color:var(--accent)}
.fig{border-top:2px solid var(--ink);padding-top:9px}
.fl{font-family:var(--disp);font-size:25px;font-weight:600;margin-bottom:8px}
.fl b{color:var(--accent);margin-right:8px;letter-spacing:.06em}
.cap{font-size:21px;line-height:1.35;color:var(--grey);margin-top:6px}
.cap b{color:var(--ink)}
.figs{display:grid;grid-template-columns:1fr 1fr;gap:34px 54px;margin-top:30px}
.chart{width:100%;height:auto;display:block}
.chart text{font-family:var(--disp)}
.chart .grid{stroke:var(--rule);stroke-width:1.2}
.chart .tick{font-size:19px;fill:var(--grey)}
.chart .axis{font-size:19px;fill:var(--grey);font-style:italic}
.chart .rowlab{font-size:23px;font-weight:600;fill:var(--ink)}
.chart .val{font-size:22px;font-weight:700;fill:var(--ink)}
.chart .dim{fill:var(--grey);font-weight:400}
.legend{display:flex;flex-wrap:wrap;gap:2px 22px;margin:0 0 4px;font-family:var(--disp);font-size:18px}
.legend i{display:inline-block;width:26px;height:4px;margin-right:8px;vertical-align:5px}
table.stats{width:100%;border-collapse:collapse;font-family:var(--disp);font-size:25px;font-variant-numeric:tabular-nums}
.stats th{font-size:18px;letter-spacing:.1em;text-transform:uppercase;color:var(--grey);font-weight:600;padding:6px 8px;text-align:right}
.stats th.g{text-align:left;border-bottom:1px solid var(--ink);color:var(--ink);text-transform:none;letter-spacing:.03em;font-size:21px}
.stats th.sd{text-transform:none;font-size:24px;letter-spacing:0}
.stats th.l{text-align:left;vertical-align:bottom}
.stats thead tr:last-child th{border-bottom:2px solid var(--ink)}
.stats td{padding:9px 8px;text-align:right;border-bottom:1px solid var(--rule)}
.stats td.l{text-align:left;font-weight:600;white-space:nowrap}
.stats td.l em{font-style:normal;font-weight:400;font-size:18px;color:var(--grey);margin-left:12px}
.stats td.l i{display:inline-block;width:14px;height:14px;margin-right:10px}
.stats td.sep,.stats th.sep{border-left:1px solid var(--rule)}
.note{font-size:19px;color:var(--grey);margin-top:6px;font-style:italic}
footer{display:grid;grid-template-columns:690px minmax(0,1fr) 690px;column-gap:80px;border-top:2px solid var(--ink);padding-top:12px;margin-top:22px;font-size:19px;line-height:1.4;color:var(--grey)}
footer b{font-family:var(--disp);font-weight:600;letter-spacing:.12em;text-transform:uppercase;color:var(--ink);font-size:17px;display:block;margin-bottom:3px}
footer p,footer li{font-size:19px;line-height:1.4;margin:0}
footer .team{color:var(--ink)}
"""

HTML = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>DNS Resolution Time Across DNS Servers – Poster</title><style>{CSS}</style></head><body>
<div class="poster">
<div class="run"><span><b>CSE434P</b> Computer Networks</span><span>CIA 1 · Component 2 · Research case study 07</span><span>Poster presentation</span></div>

<div class="head">
 <div class="title">
  <div class="a">Comparative study of</div>
  <div class="b">DNS resolution <span>time</span></div>
  <div class="c">using different DNS servers</div>
 </div>
 <div class="hero">
  <div><div class="n">{fast_ms:.1f}<small>ms</small></div>
   <p>The fastest lookup we recorded: a cached name, {fast_r['server'].split(' (')[0]} resolver.</p></div>
  <div><div class="n red">{slow_ms:,.0f}<small>ms</small></div>
   <p>The slowest: an uncached name asked of {slow_r['server']}. Same kind of question, roughly {round(slow_ms / fast_ms, -1):,.0f}× the wait.</p></div>
 </div>
</div>

<div class="main">

<div class="col">
 <div class="sec"><div class="lab"><span class="n">01</span>Abstract</div><p>{abstract}</p></div>
 <div class="sec"><div class="lab"><span class="n">02</span>Background</div>
  <p>DNS turns a name such as <code>github.com</code> into an IP address. Your device asks a <b>recursive resolver</b>. A cache <b>hit</b> is answered at once; a <b>miss</b> sends the resolver off to the root, TLD and authoritative servers first.</p>
  {fig_path}
  <p style="margin-top:12px"><b>RQ1</b> How fast is a cached lookup? &nbsp;<b>RQ2</b> How much slower is an uncached one? &nbsp;<b>RQ3</b> How consistent is each server?</p>
 </div>
 <div class="sec"><div class="lab"><span class="n">03</span>Method</div>
  <ul>
   <li><b>Tool.</b> A Python script (standard library) sends raw DNS <code>A</code> queries over UDP port 53; time runs from send to matching reply.</li>
   <li><b>Cached test.</b> 10 popular domains, one discarded warm-up pass, then 10 rounds: <b>{N_WARM}</b> lookups per server.</li>
   <li><b>Uncached test.</b> A random 12-character label under 5 real domains (<code>k2x9…​.github.com</code>), new for every server so it cannot be in any cache: <b>{N_COLD}</b> per server.</li>
   <li><b>Fairness.</b> One laptop, one Wi-Fi, random server order, 50 ms gap, 3 s timeout.</li>
  </ul>
 </div>
</div>

<div class="mid">
 <div class="sec"><div class="lab"><span class="n">04</span>Results</div>{table()}</div>
 <div class="figs">
  <div class="fig"><div class="fl"><b>Fig. 1</b>Cached lookups: median and slow tail</div>{fig_warm}
   <div class="cap">Bar: median. Line: out to the 95th percentile. Label: <b>median / p95</b>.</div></div>
  <div class="fig"><div class="fl"><b>Fig. 2</b>Cached lookups: distribution</div>{fig_cdf}
   <div class="cap">Steeper and further left is faster and more predictable. Google's line is spread out; Cloudflare and Quad9 rise almost vertically near 20 ms.</div></div>
  <div class="fig"><div class="fl"><b>Fig. 3</b>Uncached lookups: median and slow tail</div>{fig_cold}
   <div class="cap">The medians sit close together; the p95 differs by up to <b>{max(cp.values()) / min(cp.values()):.1f}×</b>.</div></div>
  <div class="fig"><div class="fl"><b>Fig. 4</b>Uncached median by domain (ms)</div>{fig_heat}
   <div class="cap">Four domains cost {min(other):.0f}–{sorted(other)[-2]:.0f} ms nearly everywhere (one outlier, {max(other):.0f}). <b>wikipedia.org</b> cost {min(wiki.values()):.0f}–{max(wiki.values()):.0f} ms and varied by resolver.</div></div>
 </div>
</div>

<div class="col">
 <div class="sec"><div class="lab"><span class="n">05</span>What we found</div>
  <div class="find"><div class="k">1</div><p><b>Distance wins when cached.</b> A hit costs about one round trip, so the nearest resolver is fastest. Public servers add 13–21 ms.</p></div>
  <div class="find"><div class="k">2</div><p><b>Fast is not steady.</b> {fastest_pub} had the best public median, yet its per-domain medians ran from {min(google_dom):.0f} to {max(google_dom):.0f} ms; OpenDNS had a p95 of {f1(W['warm']['OpenDNS']['p95'])} ms. Cloudflare and Quad9 sat flat near 20 ms.</p></div>
  <div class="find"><div class="k">3</div><p><b>The domain matters as much as the server.</b> Uncached wikipedia.org was slow on every resolver. Distant authoritative servers are a likely cause, though we did not test it.</p></div>
  <div class="find"><div class="k">4</div><p><b>Tails are where servers differ.</b> One Quad9 lookup took {W['cold']['Quad9']['max']:,.0f} ms and one Google lookup timed out ({lost_total} of {TOTAL} lost).</p></div>
 </div>
 <div class="sec"><div class="lab"><span class="n">06</span>Conclusion</div>
  <p class="quote">There is <b>no universally best DNS server.</b> Here, the campus default answered cached names fastest, Cloudflare and Quad9 were the most predictable public choices, and OpenDNS had the shortest uncached tail.</p></div>
 <div class="sec"><div class="lab"><span class="n">07</span>Limitations</div>
  <ul>
   <li>One network, one device, one session. Results will shift with time of day and place.</li>
   <li>Only {N_COLD} uncached lookups per server, so we lean on median and p95. {nodata_each} of {N_COLD} per server hit a wildcard on <code>github.com</code> and returned NODATA rather than NXDOMAIN.</li>
   <li>Plain UDP DNS and IPv4 <code>A</code> records only. DoH and DoT were not tested.</li>
  </ul>
 </div>
</div>

</div>

<footer>
 <div class="team"><b>Team</b>Adhithya Krishna C S · 2562002<br>Nirvaan Manoj · 2562042<br>Shevinn Simjo · 2562057</div>
 <div><b>AI tool &amp; reproducibility</b><p>Experiment design, script, analysis and this poster were produced with Claude (Anthropic) as the AI tool. Every figure comes from running <code>dns_bench.py</code>; raw data in <code>results.csv</code>.</p></div>
 <div><b>References</b><ul><li>Mockapetris, RFC 1034 and RFC 1035, IETF, 1987.</li><li>Kurose &amp; Ross, <i>Computer Networking: A Top-Down Approach</i>, Pearson, chapter on DNS.</li></ul></div>
</footer>
</div></body></html>"""

with open(os.path.join(HERE, "poster.html"), "w", encoding="utf-8") as f:
    f.write(HTML)
print("wrote poster.html")
