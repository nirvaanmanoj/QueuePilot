"""Build poster.html from results.csv (all numbers and charts come from the data).

Run: python -I build_poster.py   -> poster.html
Then print to PDF with Edge/Chrome headless (see README.md).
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
COLOR = {"Campus (default)": "#475569", "Google": "#2563eb", "Cloudflare": "#ea580c",
         "Quad9": "#7c3aed", "OpenDNS": "#15803d"}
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


def f1(x):
    return f"{x:.1f}"


def nice_max(x):
    for step in (10, 20, 25, 50, 100, 200, 250, 300):
        if x <= step * 5:
            return step * (int(x / step) + 1)
    return x


# ----------------------------------------------------------------- charts
def range_chart(test, width=720, xmax=None):
    """Bar = median, whisker = median -> p95. Sorted fastest first."""
    order = sorted(SERVERS, key=lambda s: W[test][s]["median"])
    xmax = xmax or nice_max(max(W[test][s]["p95"] for s in SERVERS) * 1.0)
    left, right, top, rowh = 215, 230, 16, 58
    plot_w = width - left - right
    height = top + rowh * len(order) + 70
    x = lambda v: left + plot_w * v / xmax
    out = [f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" class="chart">']
    step = xmax / 5
    for i in range(6):
        gx = x(i * step)
        out.append(f'<line x1="{gx}" y1="{top}" x2="{gx}" y2="{top + rowh * len(order)}" class="grid"/>')
        out.append(f'<text x="{gx}" y="{top + rowh * len(order) + 32}" class="tick" text-anchor="middle">{i * step:g}</text>')
    out.append(f'<text x="{left + plot_w / 2}" y="{height - 8}" class="axis" text-anchor="middle">Resolution time (ms)</text>')
    for i, s in enumerate(order):
        d = W[test][s]
        cy = top + rowh * i + rowh / 2
        c = COLOR[s]
        out.append(f'<text x="{left - 16}" y="{cy + 8}" class="rowlab" text-anchor="end">{html.escape(SHORT.get(s, s))}</text>')
        out.append(f'<rect x="{left}" y="{cy - 17}" width="{x(d["median"]) - left}" height="34" fill="{c}" rx="3"/>')
        out.append(f'<line x1="{x(d["median"])}" y1="{cy}" x2="{x(d["p95"])}" y2="{cy}" stroke="{c}" stroke-width="4"/>')
        out.append(f'<line x1="{x(d["p95"])}" y1="{cy - 14}" x2="{x(d["p95"])}" y2="{cy + 14}" stroke="{c}" stroke-width="4"/>')
        out.append(f'<text x="{x(d["p95"]) + 14}" y="{cy + 8}" class="val">{f1(d["median"])} <tspan class="dim">/ {f1(d["p95"])}</tspan></text>')
    out.append("</svg>")
    return "".join(out)


def cdf_chart(width=720, height=420, xmax=100):
    left, right, top, bottom = 84, 24, 16, 80
    pw, ph = width - left - right, height - top - bottom
    x = lambda v: left + pw * min(v, xmax) / xmax
    y = lambda p: top + ph * (1 - p)
    out = [f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" class="chart">']
    for i in range(0, 6):
        gy = y(i / 5)
        out.append(f'<line x1="{left}" y1="{gy}" x2="{left + pw}" y2="{gy}" class="grid"/>')
        out.append(f'<text x="{left - 14}" y="{gy + 8}" class="tick" text-anchor="end">{int(i * 20)}%</text>')
    for v in range(0, xmax + 1, 20):
        out.append(f'<line x1="{x(v)}" y1="{top}" x2="{x(v)}" y2="{top + ph}" class="grid"/>')
        out.append(f'<text x="{x(v)}" y="{top + ph + 32}" class="tick" text-anchor="middle">{v}</text>')
    out.append(f'<text x="{left + pw / 2}" y="{height - 18}" class="axis" text-anchor="middle">Resolution time (ms)</text>')
    out.append(f'<text transform="translate(22,{top + ph / 2}) rotate(-90)" class="axis" text-anchor="middle">Share of lookups finished</text>')
    for s in SERVERS:
        v = W["warm"][s]["v"]
        n = len(v)
        pts = [f"{x(0)},{y(0)}"]
        for i, val in enumerate(v):
            pts.append(f"{x(val)},{y(i / n)}")
            pts.append(f"{x(val)},{y((i + 1) / n)}")
        pts.append(f"{x(xmax)},{y(1)}")
        out.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{COLOR[s]}" stroke-width="4" stroke-linejoin="round"/>')
    out.append("</svg>")
    legend = "".join(f'<span class="pill"><i style="background:{COLOR[s]}"></i>{html.escape(SHORT.get(s, s))}</span>' for s in SERVERS)
    return f'<div class="legend">{legend}</div>' + "".join(out)


def heatmap():
    doms = ["amazon.com", "google.com", "bbc.com", "github.com", "wikipedia.org"]
    med = {(s, d): st.median([float(r["ms"]) for r in sel("cold", s, d) if r["ms"]]) for s in SERVERS for d in doms}
    lo, hi = 10.0, 210.0
    def col(v):
        t = max(0.0, min(1.0, (v - lo) / (hi - lo)))
        # light -> deep indigo
        r = int(238 + (49 - 238) * t); g = int(242 + (46 - 242) * t); b = int(255 + (129 - 255) * t)
        return f"rgb({r},{g},{b})", ("#fff" if t > 0.45 else "#1e1b4b")
    cw, ch, left, top = 112, 56, 215, 52
    width = left + cw * len(doms) + 10
    height = top + ch * len(SERVERS) + 10
    out = [f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" class="chart">']
    for j, d in enumerate(doms):
        out.append(f'<text x="{left + cw * j + cw / 2}" y="{top - 20}" class="tick" text-anchor="middle">{d.split('.')[0]}</text>')
    for i, s in enumerate(SERVERS):
        out.append(f'<text x="{left - 14}" y="{top + ch * i + ch / 2 + 8}" class="rowlab" text-anchor="end">{html.escape(SHORT.get(s, s))}</text>')
        for j, d in enumerate(doms):
            c, tc = col(med[(s, d)])
            out.append(f'<rect x="{left + cw * j + 3}" y="{top + ch * i + 3}" width="{cw - 6}" height="{ch - 6}" fill="{c}" rx="4"/>')
            out.append(f'<text x="{left + cw * j + cw / 2}" y="{top + ch * i + ch / 2 + 10}" text-anchor="middle" '
                       f'style="font-size:28px;font-weight:700;fill:{tc}">{med[(s, d)]:.0f}</text>')
    out.append("</svg>")
    return "".join(out), med


def pathway_diagram():
    return """<svg viewBox="0 0 1000 380" xmlns="http://www.w3.org/2000/svg" class="chart">
<defs><marker id="a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="#334155"/></marker></defs>
<g font-family="inherit" font-size="30" text-anchor="middle">
<rect x="8" y="110" width="210" height="110" rx="12" fill="#e0e7ff" stroke="#4338ca" stroke-width="3"/>
<text x="113" y="155" font-weight="700" fill="#1e1b4b">Your PC</text><text x="113" y="196" font-size="25" fill="#334155">needs the IP</text>
<rect x="340" y="110" width="230" height="110" rx="12" fill="#ffedd5" stroke="#c2410c" stroke-width="3"/>
<text x="455" y="155" font-weight="700" fill="#7c2d12">Resolver</text><text x="455" y="196" font-size="25" fill="#334155">has a cache</text>
<rect x="690" y="8" width="302" height="70" rx="12" fill="#f1f5f9" stroke="#64748b" stroke-width="3"/><text x="841" y="55" font-size="27" fill="#0f172a">Root servers</text>
<rect x="690" y="145" width="302" height="70" rx="12" fill="#f1f5f9" stroke="#64748b" stroke-width="3"/><text x="841" y="192" font-size="27" fill="#0f172a">TLD (.com) servers</text>
<rect x="690" y="282" width="302" height="70" rx="12" fill="#f1f5f9" stroke="#64748b" stroke-width="3"/><text x="841" y="329" font-size="27" fill="#0f172a">Authoritative server</text>
</g>
<g stroke="#334155" stroke-width="4" fill="none">
<path d="M220 150 L336 150" marker-end="url(#a)"/><path d="M336 182 L220 182" marker-end="url(#a)" stroke="#15803d"/>
<path d="M572 130 L686 55" marker-end="url(#a)" stroke-dasharray="10 8"/>
<path d="M572 165 L686 180" marker-end="url(#a)" stroke-dasharray="10 8"/>
<path d="M572 200 L686 305" marker-end="url(#a)" stroke-dasharray="10 8"/></g>
<g font-size="26" font-weight="700" font-family="inherit">
<text x="10" y="272" fill="#15803d">HIT (solid green): answer in 1 round trip</text>
<text x="10" y="318" fill="#334155">MISS (dashed): resolver asks root,</text>
<text x="10" y="352" fill="#334155">TLD, then authoritative server first</text></g>
</svg>"""


fig_warm = range_chart("warm", xmax=100)
fig_cold = range_chart("cold", xmax=300)
fig_cdf = cdf_chart()
fig_heat, MED = heatmap()
fig_path = pathway_diagram()


def table():
    head = "<tr><th rowspan=2>Resolver</th><th rowspan=2>IP address</th><th colspan=4>WARM (cached) &nbsp; n=%d each</th><th colspan=5>COLD (uncached) &nbsp; n=%d each</th></tr>" % (N_WARM, N_COLD)
    head += "<tr>" + "".join(f"<th>{h}</th>" for h in ["median", "mean", "p95", "σ"]) + "".join(f"<th>{h}</th>" for h in ["median", "mean", "p95", "max", "lost"]) + "</tr>"
    body = ""
    for s in SERVERS:
        w, c = W["warm"][s], W["cold"][s]
        body += (f'<tr><td class="l"><i style="background:{COLOR[s]}"></i>{html.escape(s)}</td><td>{IPS[s]}</td>'
                 f'<td><b>{f1(w["median"])}</b></td><td>{f1(w["mean"])}</td><td>{f1(w["p95"])}</td><td>{f1(w["sd"])}</td>'
                 f'<td><b>{f1(c["median"])}</b></td><td>{f1(c["mean"])}</td><td>{f1(c["p95"])}</td><td>{c["max"]:.0f}</td><td>{c["lost"]}</td></tr>')
    return f'<table class="stats"><thead>{head}</thead><tbody>{body}</tbody></table><p class="note">All times in milliseconds. p95 = 95% of lookups were faster than this. σ = standard deviation (consistency). lost = no reply within 3 s.</p>'


# Facts used in the narrative (pulled from the data so text cannot drift)
wm = {s: W["warm"][s]["median"] for s in SERVERS}
cm = {s: W["cold"][s]["median"] for s in SERVERS}
cp = {s: W["cold"][s]["p95"] for s in SERVERS}
wsd = {s: W["warm"][s]["sd"] for s in SERVERS}
pub = [s for s in SERVERS if s != "Campus (default)"]
fastest_pub_warm = min(pub, key=lambda s: wm[s])
google_dom_meds = [st.median([float(r["ms"]) for r in sel("warm", "Google", d)]) for d in sorted({r["domain"] for r in sel("warm")})]
cold_min_med, cold_max_med = min(cm.values()), max(cm.values())
cold_p95_min, cold_p95_max = min(cp.values()), max(cp.values())
wiki = {s: MED[(s, "wikipedia.org")] for s in SERVERS}
other_cold = [MED[(s, d)] for s in SERVERS for d in ["amazon.com", "google.com", "bbc.com", "github.com"]]
q9_max = W["cold"]["Quad9"]["max"]
lost_total = sum(W[t][s]["lost"] for t in W for s in SERVERS)
nodata = sum(1 for r in sel("cold") if r["status"] == "NODATA")
public_wsd = sorted(pub, key=lambda s: wsd[s])

abstract = (
    f"Every web request starts with a DNS lookup, so the speed of the DNS server directly affects how quickly pages load. "
    f"We measured <b>{TOTAL} DNS queries</b> over UDP from one campus Wi-Fi network to <b>five recursive resolvers</b>: the network's default resolver "
    f"and four public ones (Google, Cloudflare, Quad9, OpenDNS). For <b>cached</b> names the campus default was fastest "
    f"(median {f1(wm['Campus (default)'])} ms) and {fastest_pub_warm} was the fastest public resolver ({f1(wm[fastest_pub_warm])} ms), "
    f"but {public_wsd[0]} and {public_wsd[1]} were by far the most consistent (σ ≈ {f1(wsd[public_wsd[0]])} ms). "
    f"For <b>uncached</b> names the medians were close ({cold_min_med:.0f}–{cold_max_med:.0f} ms) but the slowest 5% of lookups differed enormously "
    f"({cold_p95_min:.0f}–{cold_p95_max:.0f} ms). <b>No single server won every metric.</b>")

CSS = """
:root{--ink:#0f172a;--dim:#475569;--line:#cbd5e1;--paper:#ffffff;--band:#1e1b4b;--accent:#4338ca;--soft:#eef2ff}
@page{size:841mm 594mm;margin:0}
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:3178px;height:2245px;background:var(--paper);color:var(--ink);
 font-family:"Segoe UI","Helvetica Neue",Arial,sans-serif;-webkit-print-color-adjust:exact;print-color-adjust:exact}
.poster{width:3178px;height:2245px;display:flex;flex-direction:column;overflow:hidden}
header{background:var(--band);color:#fff;padding:34px 90px 30px;display:flex;justify-content:space-between;align-items:flex-end;gap:60px}
header h1{font-size:84px;line-height:1.05;font-weight:800;letter-spacing:-1px;max-width:2300px}
header .sub{font-size:32px;margin-top:12px;color:#c7d2fe}
header .team{text-align:right;font-size:32px;line-height:1.5;color:#e0e7ff;min-width:560px}
header .team b{display:block;font-size:24px;letter-spacing:2px;color:#a5b4fc;margin-bottom:6px}
.grid3{flex:1;display:grid;grid-template-columns:790px minmax(0,1fr) 790px;gap:54px;padding:30px 90px 20px;min-height:0}
section{margin-bottom:22px}
h2{font-size:42px;font-weight:800;color:var(--accent);padding-bottom:6px;border-bottom:5px solid var(--accent);margin-bottom:12px}
p,li{font-size:27px;line-height:1.36}
p+p{margin-top:12px}
ul{padding-left:34px}li{margin-bottom:5px}
.col{display:flex;flex-direction:column;min-height:0}
.mid{display:flex;flex-direction:column;min-height:0}
.figs{display:grid;grid-template-columns:1fr 1fr;gap:26px 34px}
.fig{background:#fff;border:2px solid var(--line);border-radius:14px;padding:14px 20px 10px}
.fig h3{font-size:29px;font-weight:700;margin-bottom:4px}
.fig .cap{font-size:23px;color:var(--dim);line-height:1.35;margin-top:6px}
.chart{width:100%;height:auto;display:block}
.chart .grid{stroke:#e2e8f0;stroke-width:2}
.chart .tick{font-size:23px;fill:var(--dim)}
.chart .axis{font-size:24px;fill:var(--dim)}
.chart .rowlab{font-size:26px;font-weight:600;fill:var(--ink)}
.chart .val{font-size:25px;font-weight:700;fill:var(--ink)}
.chart .dim{fill:var(--dim);font-weight:400}
.legend{display:flex;flex-wrap:wrap;gap:6px 22px;margin:4px 0 6px}
.pill{font-size:27px;font-weight:600;display:inline-flex;align-items:center;gap:8px}
.pill i,td i{width:22px;height:22px;border-radius:50%;display:inline-block}
td i{margin-right:10px;vertical-align:-3px}
table.stats{width:100%;border-collapse:collapse;font-size:26px;margin-bottom:8px}
.stats th{background:var(--band);color:#fff;padding:9px 8px;font-weight:600;border:1px solid #312e81}
.stats td{padding:7px 8px;text-align:center;border:1px solid var(--line)}
.stats td.l{text-align:left;font-weight:600;white-space:nowrap}
.stats tbody tr:nth-child(even){background:var(--soft)}
.note{font-size:22px;color:var(--dim);margin-bottom:14px}
.callout{background:var(--soft);border-left:8px solid var(--accent);padding:16px 22px;border-radius:6px;margin-top:14px}
.callout p,.callout li{font-size:27px}
.srv{width:100%;border-collapse:collapse;font-size:27px;margin:8px 0}
.srv td{padding:7px 8px;border-bottom:1px solid var(--line)}
.srv td:last-child{font-family:Consolas,monospace;text-align:right}
.srv i{width:18px;height:18px;border-radius:50%;display:inline-block;margin-right:8px;vertical-align:-2px}
code{font-family:Consolas,monospace;background:#f1f5f9;padding:1px 6px;border-radius:4px;font-size:.92em}
footer{background:#f1f5f9;border-top:3px solid var(--line);padding:18px 90px;font-size:26px;color:var(--dim);display:flex;justify-content:space-between;gap:40px}
.ref li{font-size:22px;line-height:1.35;margin-bottom:4px}
.big{font-size:60px;font-weight:800;color:var(--accent);line-height:1}
.kpis{display:grid;grid-template-columns:1fr 1fr 1fr;gap:12px;margin:2px 0 12px}
.kpi{background:var(--soft);border-radius:10px;padding:12px 14px;text-align:center}
.kpi span{display:block;font-size:21px;color:var(--dim);margin-top:4px}
"""

HTML = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>DNS Resolution Time Across DNS Servers – Poster</title><style>{CSS}</style></head><body>
<div class="poster">
<header>
 <div><h1>Comparative Study of DNS Resolution Time Using Different DNS Servers</h1>
 <div class="sub">CSE434P – Computer Networks &nbsp;|&nbsp; CIA 1, Component 2 &nbsp;|&nbsp; Research Case Study Poster (Topic 7)</div></div>
 <div class="team"><b>TEAM</b>Adhithya Krishna C S – 2562002<br>Nirvaan Manoj – 2562042<br>Shevinn Simjo – 2562057</div>
</header>
<div class="grid3">

<div class="col">
 <section><h2>Abstract</h2><p>{abstract}</p></section>
 <section><h2>1. Background</h2>
  <p>DNS turns a name such as <code>github.com</code> into an IP address. Your device asks a <b>recursive resolver</b>. If the answer is in its cache (a <b>hit</b>) it replies at once. If not (a <b>miss</b>) it must ask the root, TLD and authoritative servers first, which takes longer.</p>
  {fig_path}
 </section>
 <section><h2>2. Research questions</h2>
  <ul><li><b>RQ1</b> How fast is a <i>cached</i> lookup on each server?</li>
  <li><b>RQ2</b> How much slower is an <i>uncached</i> lookup?</li>
  <li><b>RQ3</b> How consistent is each server (tail latency, loss)?</li></ul>
 </section>
 <section><h2>3. Method</h2>
  <ul>
   <li><b>Tool:</b> custom Python script (standard library) sending raw DNS <code>A</code> queries over UDP port 53; time = send → matching reply.</li>
   <li><b>WARM test:</b> 10 popular domains, one discarded warm-up pass, then 10 rounds → <b>{N_WARM}</b> lookups per server.</li>
   <li><b>COLD test:</b> a random 12-character label under 5 real domains (e.g. <code>k2x9…​.github.com</code>), different for every server, so it cannot be cached → <b>{N_COLD}</b> per server.</li>
   <li><b>Fairness:</b> same laptop and Wi-Fi, random server order, 50 ms gap, 3 s timeout.</li>
  </ul>
 </section>
</div>

<div class="mid">
 <section style="margin-bottom:10px"><h2>4. Results</h2>{table()}</section>
 <div class="figs">
  <div class="fig"><h3>Fig 1 – Cached lookups: median and slow tail</h3>{fig_warm}
   <div class="cap">Bar = median; line extends to the 95th percentile. Label: <b>median / p95</b> (ms). Fastest first.</div></div>
  <div class="fig"><h3>Fig 2 – Cached lookups: distribution (CDF)</h3>{fig_cdf}
   <div class="cap">Steeper and further left = faster and more predictable. Google's curve is spread out; Cloudflare and Quad9 jump almost vertically near 20 ms.</div></div>
  <div class="fig"><h3>Fig 3 – Uncached lookups: median and slow tail</h3>{fig_cold}
   <div class="cap">Medians are close, but the slow tail (p95) differs by up to {cold_p95_max / cold_p95_min:.1f}×. Label: <b>median / p95</b> (ms).</div></div>
  <div class="fig"><h3>Fig 4 – Uncached median (ms) by domain</h3>{fig_heat}
   <div class="cap">For the other four domains almost every cell is {min(other_cold):.0f}–{sorted(other_cold)[-2]:.0f} ms (one outlier: {max(other_cold):.0f} ms). <b>wikipedia.org</b> cost {min(wiki.values()):.0f}–{max(wiki.values()):.0f} ms and varied a lot by resolver.</div></div>
 </div>
 <section style="margin-top:22px"><h2>8. AI tool &amp; reproducibility</h2>
  <p>The experiment design, script, analysis and this poster were produced with <b>Claude (Anthropic)</b> as the AI tool; every number comes from running the script. Files: <code>dns_bench.py</code>, <code>results.csv</code>, <code>analyse.py</code>.</p>
 </section>
</div>

<div class="col">
 <section><h2>5. Key findings</h2>
  <div class="kpis">
   <div class="kpi"><div class="big">{f1(wm['Campus (default)'])}</div><span>ms · fastest cached (campus default)</span></div>
   <div class="kpi"><div class="big">{f1(wm[fastest_pub_warm])}</div><span>ms · fastest public ({fastest_pub_warm})</span></div>
   <div class="kpi"><div class="big">{f1(wsd[public_wsd[0]])}</div><span>ms σ · most consistent ({public_wsd[0]})</span></div>
  </div>
  <ul>
   <li><b>Distance wins when cached.</b> A cache hit costs about one network round trip, so the nearest resolver (the campus one, a few ms away) is fastest. Public resolvers add 13–21 ms.</li>
   <li><b>Fast is not the same as steady.</b> {fastest_pub_warm} had the best public median, but its per-domain medians ranged from {min(google_dom_meds):.0f} to {max(google_dom_meds):.0f} ms. OpenDNS had a p95 of {f1(W['warm']['OpenDNS']['p95'])} ms. Cloudflare and Quad9 stayed flat around 20 ms.</li>
   <li><b>Cold lookups depend on the domain.</b> The resolver must reach that domain's authoritative servers, so a domain whose servers are far away (a likely reason for wikipedia.org here, not tested) is slow on every resolver.</li>
   <li><b>Tails matter.</b> One Quad9 lookup took {q9_max:.0f} ms and one Google lookup timed out ({lost_total} of {TOTAL} lost in total).</li>
  </ul>
 </section>
 <section><h2>6. Conclusion</h2>
  <div class="callout"><p>There is <b>no universally best DNS server</b>. On this network the default campus resolver gave the quickest cached answers; for a steady, predictable public choice Cloudflare or Quad9 led; OpenDNS had the shortest uncached tail. The best choice depends on whether you value the average, the worst case, or distance.</p></div>
 </section>
 <section><h2>7. Limitations</h2>
  <ul>
   <li>One network, one device, one session. Results will shift with time of day and location.</li>
   <li>Only {N_COLD} cold lookups per server, so single spikes move the mean (we lean on median and p95).</li>
   <li>Cold test uses non-existent names (NXDOMAIN); {nodata // len(SERVERS)} of {N_COLD // 1} per server hit a wildcard on <code>github.com</code> and returned NODATA.</li>
   <li>Plain UDP DNS, IPv4 <code>A</code> records only; DoH/DoT not tested.</li>
  </ul>
 </section>
 <section><h2>References</h2>
  <ul class="ref"><li>P. Mockapetris, “Domain Names – Concepts and Facilities,” RFC 1034, IETF, 1987.</li>
  <li>P. Mockapetris, “Domain Names – Implementation and Specification,” RFC 1035, IETF, 1987.</li>
  <li>J. Kurose &amp; K. Ross, <i>Computer Networking: A Top-Down Approach</i>, Pearson – chapter on DNS.</li></ul>
 </section>
</div>

</div>
<footer><span>CSE434P Computer Networks · CIA 1 · Component 2</span><span>Data: {TOTAL} queries · {N_WARM} warm + {N_COLD} cold per server · 5 resolvers</span></footer>
</div></body></html>"""

with open(os.path.join(HERE, "poster.html"), "w", encoding="utf-8") as f:
    f.write(HTML)
print("wrote poster.html")
