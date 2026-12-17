#!/usr/bin/env python
"""TPCR daily cards: forecast card (weather5 style) + scorecard reply (Option A).
usage: cards.py DATE OUTDIR --history WTI_PARQUET (--predicted JSON [--observed JSON] | --csv PATH) [--forecast-only]
Live inputs (what operations/scripts/wti_*_tweet.py pass): the Step 14 content JSONs predicted_DATE.json / observed_DATE.json
and the pipeline's wti.parquet (source=="historical" rows give each park's normal box).
Timing rule (Fred, Oct 26 2026): the forecast for DATE posts at 4 PM ET on DATE-1, so the forecast card never says "today" (kicker is the date only).
Writes OUTDIR/F-DATE.html, F-DATE.alt.txt and (if observed exists) R-DATE.html, R-DATE.alt.txt.
REAL numbers only: any missing forecast (or, for the reply, observed) value is a hard error. Never estimates."""
import csv, json, sys, os, argparse, datetime as dt
import pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import headline_copy as HC  # all fallback headline copy (closed-row R2)
import fonts  # bundled Space Grotesk / Geist Mono (TPCR-CARD-FONTS-001)

P = ["MK", "EP", "HS", "AK"]
N = {"MK": "Magic Kingdom", "EP": "EPCOT", "HS": "Hollywood Studios", "AK": "Animal Kingdom"}
ALT_MAX = 1000    # X media alt-text limit
CSS = """<style>*{margin:0;box-sizing:border-box}body{width:1600px;height:900px;background:#0F1B2D;color:#E8EDF4;font-family:'Space Grotesk',sans-serif;padding:60px 96px;position:relative}
.m{font-family:'Geist Mono',monospace}.k{font-size:30px;color:#9FB0C6}.h{font-size:54px;font-weight:700;margin:4px 0 26px;white-space:nowrap}
.brand{position:absolute;top:60px;right:96px;font-size:28px;color:#9FB0C6}"""
FCSS = CSS + """
.r{display:grid;grid-template-columns:420px 230px 380px 1fr;align-items:center;height:118px;border-top:1px solid #22324A}
.strip{position:absolute;left:96px;right:96px;bottom:30px;border-top:1px solid #2A3A52;padding-top:12px;font-size:27px;color:#8A9AB0;white-space:nowrap}</style>"""
RCSS = CSS.split("\n")[0] + "\n.m{font-family:'Geist Mono',monospace}</style>"
# |observed - forecast| <= ON_TARGET WTI counts as on target in the card headline. Fred, Oct 28 2026 2:57 PM ET: it is the
# reply text's A, read from the one source, config/tweet_format.json reply_tier_a (TPCR_TWEET_FORMAT_CONFIG outside a
# checkout, as tweet_format.py). Unusable config: ON_TARGET = None and only a reply build refuses (forecasts are unaffected).
def _on_target():
    try:
        p = os.environ.get("TPCR_TWEET_FORMAT_CONFIG") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "config", "tweet_format.json")
        a = json.load(open(p))["reply_tier_a"]
        return float(a) if isinstance(a, (int, float)) and not isinstance(a, bool) and a > 0 else None
    except Exception:  # noqa: BLE001 - reply_headline refuses
        return None


ON_TARGET = _on_target()
LIM = 20          # fixed scorecard scale, -20..+20
WORD = {1: "One", 2: "Two", 3: "Three", 4: "Four"}


def die(msg):
    sys.exit(f"REFUSING TO BUILD: {msg}")


def font_style():
    """<style> with the bundled fonts as data-URI @font-face rules, so the card never depends on installed fonts
    (Chrome would silently fall back to serif). The generic fallbacks in CSS are only a safety net; the hard gate is
    the font probe in build_day.sh. A missing or altered font file refuses the build. The charset comes first: with
    ~400 KB of ASCII base64 ahead of the first "·" or "–", Chrome no longer sniffs UTF-8 and renders mojibake."""
    try:
        return f'<meta charset="utf-8"><style>{fonts.font_face_css()}</style>'
    except fonts.FontBundleError as e:
        die(str(e))


def load_day(path, D):
    rows = {r["park_code"]: r for r in csv.DictReader(open(path)) if r["park_date"] == D}
    fc, ob = {}, {}
    for p in P:
        r = rows.get(p)
        if not r or not r.get("forecast_wti", "").strip():
            die(f"{D} {p}: forecast_wti missing in {path}")
        fc[p] = float(r["forecast_wti"])
        ob[p] = float(r["actual_wti"]) if r.get("actual_wti", "").strip() else None
    return fc, ob


def _content_wti(path, D, kind, closed=()):
    """Step 14 content JSON -> {park: wti}. Requires status ready/released and target_date == D."""
    d = json.load(open(path))
    if d.get("target_date") != D: die(f"{path}: target_date {d.get('target_date')} != {D}")
    if d.get("status") not in ("ready", "released"): die(f"{path}: status {d.get('status')} ({d.get('held_reasons')})")
    v = {r.get("park_code"): r.get("wti") for r in d.get("parks", [])}
    out = {}
    for p in P:
        if p in closed:  # closed park: never shows a value; stray values are logged, not shown (AC 5)
            if v.get(p) is not None: print(f"closed_park_stray_{kind} {D} {p}={v[p]} ignored", file=sys.stderr)
            out[p] = None; continue
        if v.get(p) is None: die(f"{D} {p}: {kind} wti missing in {path}")
        out[p] = float(v[p])
    return out


def load_content(predicted, observed, D, closed=()):
    fc = _content_wti(predicted, D, "forecast", closed)
    ob = _content_wti(observed, D, "observed", closed) if observed else {p: None for p in P}
    return fc, ob


def boxes(hist, D):
    """Each park's own normal box: p25-p75 of historical WTI, Jan 1 2022 .. day before D."""
    h = pd.read_parquet(hist); h["park_date"] = pd.to_datetime(h.park_date); h = h[h.source == "historical"]
    y = str(dt.date.fromisoformat(D) - dt.timedelta(days=1))
    h = h[(h.park_date >= "2022-01-01") & (h.park_date <= y)]
    S = {}
    for p in P:
        s = h[h.park_code == p].wti
        if len(s) < 365: die(f"{p}: only {len(s)} history days before {D}")
        S[p] = s.quantile([.25, .75]).tolist()
    return S


def check_alt(al):
    if len(al) > ALT_MAX: die(f"alt text is {len(al)} chars, over the X limit of {ALT_MAX}")
    return al


def dist(S, p, v):  # how far outside its own box, in box widths (0 = inside)
    return max(v - S[p][1], S[p][0] - v, 0) / (S[p][1] - S[p][0])


def qual(S, p, v):
    return "Busier than normal" if v > S[p][1] else "Quieter than normal" if v < S[p][0] else "Normal"


def pick_line(vals, S, status=None):
    """Most-extreme line. Only open parks compete (closed and unknown are left out; a closed park is never a
    tie partner). Exact ties name every tied park in fixed order MK, EP, HS, AK. With one open park the line
    names it. No open park -> None (no line)."""
    status = status or {}
    op = [p for p in P if status.get(p, "open") == "open" and vals.get(p) is not None]
    if not op: return None
    word = lambda p: "busy" if vals[p] > S[p][1] else "quiet" if vals[p] < S[p][0] else "normal"
    o = [p for p in op if dist(S, p, vals[p]) > 0]
    if not o:
        if len(op) == 1: return HC.ONE_PARK_NORMAL.format(park=N[op[0]])
        return HC.ALL_FOUR_NORMAL if len(op) == len(P) else HC.ALL_OPEN_NORMAL
    top = max(dist(S, p, vals[p]) for p in o)
    t = [p for p in o if abs(dist(S, p, vals[p]) - top) < 1e-9]
    w = {p: word(p) for p in t}
    if len(t) == 1: return f"{N[t[0]]} {w[t[0]]}"
    if len(set(w.values())) == 1: return f"{', '.join(N[p] for p in t[:-1])} and {N[t[-1]]} {w[t[0]]}"
    return ", ".join(f"{N[p]} {w[p]}" for p in t)


def forecast_headline(fc, S, status=None):
    """No "today" (Fred, Oct 26: "Drop today from the headline"; the date is the kicker).
    "Name both parks on a tie" (Fred, Oct 26), in order MK, EP, HS, AK."""
    return pick_line(fc, S, status)


def gap(fc, ob, p): return round(ob[p] - fc[p] + 1e-9, 1)


def reply_headline(fc, ob, status=None):
    """Error-based: within ON_TARGET (config reply_tier_a, 3.0) WTI = on target. Name the largest miss; count on-target parks.
    Only open parks are graded (closed/unknown left out of the pick, AC 8). Unchanged when all four are open."""
    if ON_TARGET is None: die("config/tweet_format.json reply_tier_a unset or invalid: no on-target rule for the reply headline")
    status = status or {}
    Q = [p for p in P if status.get(p, "open") == "open" and ob.get(p) is not None and fc.get(p) is not None]
    if not Q: return None
    e = {p: gap(fc, ob, p) for p in Q}
    miss = sorted([p for p in Q if abs(e[p]) > ON_TARGET], key=lambda p: -abs(e[p]))
    on = len(Q) - len(miss)
    if not miss: return HC.ALL_FOUR_ON_TARGET if len(Q) == len(P) else HC.ALL_OPEN_ON_TARGET
    t = miss[0]; x = f"{abs(e[t]):.1f}"; lh = "low" if e[t] < 0 else "high"
    if on == 0:
        if all(e[p] < 0 for p in Q): return f"Every park came in low. {N[t]} by {x}"
        if all(e[p] > 0 for p in Q): return f"Every park came in high. {N[t]} by {x}"
        return f"Every park missed. {N[t]} {x} {lh}"
    if on == 1: return f"{N[t]} came in {x} {'below' if e[t] < 0 else 'above'} forecast"
    if on == 2: return f"{N[t]} {x} {lh}. Two parks on target"
    return f"{WORD[on]} parks on target. {N[t]} {x} {lh}"


# Option A forecast layout (Fred, Dec 16 2026, 5:49 PM ET): larger type (min 44 CSS px = 33 px at 1200 width), the
# qualifier under the park name, and wide horizontal normal-range plots on a shared 10-35 scale labelled at the bottom.
# The standalone "Normal" qualifier is dropped (implied); every other qualifier ("Quieter than normal", "Busier than
# normal", ...) is kept. A row without a qualifier centres the park name vertically.
A_L, A_R = 48, 1552
A_PX0, A_PW = 800, 752          # plot panel: left edge and width
A_TOP0, A_RH = 262, 144         # first row top, row height
A_LO, A_HI = 10, 35
A_TICKS = [10, 15, 20, 25, 30, 35]
A_LAB = "#A9B8CC"; A_PINK = "#D48BB6"
R_NUMX, R_PX0 = 850, 880        # observed card: numbers block right edge, diverging plot left edge (plot ends at A_R)


def _a_txt(x, y, s, fs, color="#E8EDF4", weight=None, mono=False, anchor="start", extra="", cls=""):
    pos = f"left:{x}px" if anchor == "start" else (f"right:{1600 - x}px" if anchor == "end" else f"left:{x}px;transform:translateX(-50%)")
    c = f' class="{cls}"' if cls else ""
    mono_css = "font-family:'Geist Mono',monospace;" if mono else ""
    wt = f"font-weight:{weight};" if weight else ""
    return (f'<div{c} style="position:absolute;margin:0;{pos};top:{y}px;font-size:{fs}px;color:{color};white-space:nowrap;'
            f'{mono_css}{wt}{extra}">{s}</div>')


def _a_hline(y, cls=""):
    c = f' class="{cls}"' if cls else ""
    return f'<div{c} style="position:absolute;margin:0;left:{A_L}px;right:{1600 - A_R}px;top:{y}px;border-top:2px solid #22324A"></div>'


def forecast_html(D, fc, S, status=None):
    status = status or {}; cl = [p for p in P if status.get(p) == "closed"]
    d = dt.date.fromisoformat(D); title = forecast_headline(fc, S, status)
    X = lambda v: (v - A_LO) / (A_HI - A_LO) * A_PW
    o = [f'<html><head>{font_style()}{CSS}</style></head><body>']
    kick = d.strftime('%A, %b %-d')
    o.append(_a_txt(A_L, 30, kick, 44, "#9FB0C6", cls="k"))
    o.append(_a_txt(A_L, 84, title or "", 68, weight=700, cls="h"))
    o.append(_a_txt(A_R, 36, "TPCR · HazeyData", 44, "#9FB0C6", anchor="end", cls="brand"))
    o.append(_a_txt(470, 204, "WTI forecast", 44, A_LAB, mono=True, cls="sub"))
    o.append(_a_txt(A_R, 204, "shaded box = park's normal range", 44, A_LAB, anchor="end", cls="sub"))
    for i, p in enumerate(P):
        rt = A_TOP0 + i * A_RH
        o.append(_a_hline(rt, "rl"))
        if p in cl:
            o.append(f'<div class="r closed" data-park="{p}">'
                     + _a_txt(A_L, rt + A_RH / 2, N[p], 50, weight=600, extra="transform:translateY(-50%)", cls="pname")
                     + _a_txt(540, rt + A_RH / 2, "Closed", 50, "#9FB0C6", extra="transform:translateY(-50%)", cls="pclosed")
                     + '</div>')
            continue
        v = fc[p]; qq = qual(S, p, v); hi = qq != "Normal"
        row = [f'<div class="r" data-park="{p}">']
        if qq == "Normal":
            row.append(_a_txt(A_L, rt + A_RH / 2, N[p], 50, weight=600, extra="transform:translateY(-50%)", cls="pname"))
        else:
            row.append(_a_txt(A_L, rt + 14, N[p], 50, weight=600, cls="pname"))
            row.append(_a_txt(A_L, rt + 80, qq, 44, A_PINK, 600, cls="pqual"))
        row.append(_a_txt(540, rt + 24, f"{v:.1f}", 80, "#fff" if hi else "#E8EDF4", 600, mono=True, cls="pval"))
        ph = 100; cy = ph / 2
        dot = "#994879" if hi else "#BD73A0"
        svg = (f'<svg class="pplot" width="{A_PW}" height="{ph}" style="position:absolute;left:{A_PX0}px;top:{rt + A_RH / 2 - ph / 2}px;overflow:visible">'
               f'<line class="ptrack" x1="0" x2="{A_PW}" y1="{cy}" y2="{cy}" stroke="#2A3A52" stroke-width="4"/>'
               f'<rect class="pbox" x="{X(S[p][0]):.1f}" y="{cy - 32:.1f}" width="{X(S[p][1]) - X(S[p][0]):.1f}" height="64" rx="6" '
               f'fill="rgba(232,237,244,0.14)" stroke="#7C8CA3" stroke-width="3"/>'
               f'<circle class="pdot" cx="{X(v):.1f}" cy="{cy}" r="22" fill="{dot}" stroke="#0F1B2D" stroke-width="4"/>'
               '</svg>')
        row.append(svg)
        row.append('</div>')
        o.append("".join(row))
    bot = A_TOP0 + 4 * A_RH
    o.append(_a_hline(bot, "scale"))
    for t in A_TICKS:
        o.append(_a_txt(min(A_PX0 + (t - A_LO) / (A_HI - A_LO) * A_PW, A_R - 27), bot + 4, str(t), 44, A_LAB, mono=True, anchor="middle", cls="scale"))
    o.append('</body></html>')
    html = "".join(o)
    def part(p):
        if p in cl: return f"{N[p]} closed. No forecast shown"
        q = qual(S, p, fc[p]); rng = f"(normal range {S[p][0]:.1f}–{S[p][1]:.1f})"
        return f"{N[p]} {fc[p]:.1f}, {q} {rng}" if q != "Normal" else f"{N[p]} {fc[p]:.1f} {rng}"
    pr = "; ".join(part(p) for p in P)
    alt = (f"{title + ': ' if title else ''}TPCR Wait Time Index (WTI) forecast for {kick}. Each park shows its forecast WTI and a horizontal plot "
           f"with a shaded box for its normal range (middle half of its days since Jan 2022) on a shared 10–35 scale; a qualifier appears "
           f"when the forecast is outside that range. {pr}.")
    return title, html, alt


def reply_html(D, fc, ob, status=None):
    status = status or {}; cl = [p for p in P if status.get(p) == "closed"]
    d = dt.date.fromisoformat(D); T = reply_headline(fc, ob, status)
    for p in P:
        if p in cl: continue
        if abs(ob[p] - fc[p]) > LIM: die(f"{D} {p}: gap {ob[p]-fc[p]:+.1f} exceeds the fixed ±{LIM} scale")
    W = A_R - R_PX0; c0 = W / 2; X = lambda e: c0 + e / LIM * c0; minus = lambda e: f"{e:+.1f}".replace("-", "−")
    o = [f'<html><head>{font_style()}{RCSS}</head><body>']
    o.append(_a_txt(A_L, 30, f"Observed · {d.strftime('%A, %b %-d')}", 44, "#9FB0C6", cls="k"))
    o.append(_a_txt(A_L, 86, T or "", 64, weight=700, cls="h"))
    o.append(_a_txt(A_R, 36, "TPCR · HazeyData", 44, "#9FB0C6", anchor="end", cls="brand"))
    o.append(_a_txt(A_L, 204, "← quieter than forecast", 44, A_LAB, mono=True, cls="sub"))
    o.append(_a_txt(A_R, 204, "busier than forecast →", 44, A_LAB, mono=True, anchor="end", cls="sub"))
    for i, p in enumerate(P):
        rt = A_TOP0 + i * A_RH; cy = rt + A_RH / 2
        o.append(_a_hline(rt, "rl"))
        name = _a_txt(A_L, cy, N[p], 50, weight=600, extra="transform:translateY(-50%)", cls="pname")
        if p in cl:
            o.append(f'<div class="r closed" data-park="{p}">{name}'
                     + _a_txt(R_NUMX, cy, "Closed", 50, "#9FB0C6", anchor="end", extra="transform:translateY(-50%)", cls="pclosed") + '</div>')
            continue
        e = gap(fc, ob, p); a, b = sorted([c0, X(e)]); lab = minus(e); sg = 1 if e >= 0 else -1
        lx = X(e) + 16 * sg; tw = 0.6 * 48 * len(lab)
        out = lx - tw >= 0 if sg < 0 else lx + tw <= W
        if not out: lx = X(e) - 20 * sg
        anc = "start" if (sg > 0) == out else "end"
        o.append(f'<div class="r" data-park="{p}">{name}'
                 f'<div class="pnums m" style="position:absolute;right:{1600 - R_NUMX}px;top:{cy}px;transform:translateY(-50%);display:flex;align-items:baseline;gap:20px;white-space:nowrap;font-family:\'Geist Mono\',monospace">'
                 f'<span class="pobs" style="font-size:80px;font-weight:600;color:#E8EDF4">{ob[p]:.1f}</span><span class="pfc" style="font-size:44px;color:#9FB0C6">{fc[p]:.1f}</span></div>'
                 f'<svg class="pplot" width="{W}" height="{A_RH}" style="position:absolute;left:{R_PX0}px;top:{rt}px;overflow:visible">'
                 f'<rect class="pbar" x="{a:.1f}" y="{A_RH / 2 - 28:.1f}" width="{max(b - a, 3):.1f}" height="56" rx="6" fill="#BD73A0"/>'
                 f'<text class="pgap" x="{lx:.1f}" y="{A_RH / 2 + 48 * 0.36:.1f}" font-family="\'Geist Mono\', monospace" font-size="48" font-weight="600" fill="#E8EDF4" text-anchor="{anc}">{lab}</text></svg></div>')
    bot = A_TOP0 + 4 * A_RH
    o.append(_a_hline(bot, "rl"))
    o.append(f'<div class="zero" style="position:absolute;left:{R_PX0 + c0 - 1.5}px;top:{A_TOP0}px;width:3px;height:{bot - A_TOP0}px;background:#9FB0C6"></div>')
    for t in (-20, -10, 0, 10, 20):
        x = R_PX0 + X(t)
        if t == -20 and x - 40 < A_L: x = A_L + 40
        if t == 20 and x + 40 > A_R: x = A_R - 40
        o.append(_a_txt(x, bot + 4, f"{t:+d}".replace("-", "−") if t else "0", 44, A_LAB, mono=True, anchor="middle", cls="scale"))
    o.append(_a_txt(A_L, bot + 4, "WTI Observed · Forecast", 44, A_LAB, mono=True, cls="key"))
    o.append('</body></html>')
    html = "".join(o)
    vals = "; ".join(f"{N[p]} closed" if p in cl else f"{N[p]} observed {ob[p]:.1f}, forecast {fc[p]:.1f}, gap {minus(gap(fc,ob,p))}" for p in P)
    alt = (f"{T + ': ' if T else ''}TPCR observed Wait Time Index (WTI) for {d:%A, %b %-d, %Y}, the reply to that day's forecast. "
           f"Each park shows its observed WTI in large type with its forecast beside it, and a diverging bar of observed minus forecast on a "
           f"−20 to +20 scale; a bar extends right if the day was busier than forecast or left if quieter, labelled with the gap. {vals}.")
    return T, html, alt


def meta(D, fc, S, status, title):
    """Facts the forecast tweet text needs (tweet_copy.py): each park's card label, MK, EP, HS, AK order."""
    status = status or {}
    return {"date": D, "headline": title,
            "labels": {N[p]: "Closed" if status.get(p) == "closed" else qual(S, p, fc[p]) for p in P}}


def reply_meta(D, fc, ob, status, title):
    """Facts the reply tweet text needs (tweet_copy.py): each park's observed, forecast and gap (None = closed), and the
    graded parks (open, the ones the card headline counts)."""
    status = status or {}
    parks = {N[p]: None if status.get(p) == "closed" else {"ob": round(ob[p], 1), "fc": round(fc[p], 1), "gap": gap(fc, ob, p)} for p in P}
    return {"date": D, "headline": title, "parks": parks,
            "graded": [N[p] for p in P if status.get(p, "open") == "open" and parks[N[p]]]}


if __name__ == "__main__":
    a = argparse.ArgumentParser(); a.add_argument("date"); a.add_argument("out")
    a.add_argument("--history", required=True); a.add_argument("--predicted"); a.add_argument("--observed"); a.add_argument("--csv")
    a.add_argument("--forecast-only", action="store_true")
    a.add_argument("--park-hours", help="dimparkhours.csv: open/unknown only, never closure (AC 1d). Unset = non-closed parks open")
    a.add_argument("--closures", help="closures.csv (park,date,source_url,note); default data/closures.csv. Only closure source (R3)")
    a = a.parse_args(); D = str(dt.date.fromisoformat(a.date)); os.makedirs(a.out, exist_ok=True)
    if bool(a.predicted) == bool(a.csv): die("give exactly one of --predicted (live Step 14 content) or --csv")
    status = {}
    import park_status  # closures.csv is the only closure source (R3); dimparkhours only gives open/unknown
    try:
        closures = park_status.load_closures(a.closures or park_status.DEFAULT_CLOSURES)
    except park_status.ClosuresError as e:
        die(str(e))
    status = park_status.load_statuses(a.park_hours, P, D, closures)
    if a.park_hours or any(v == "closed" for v in status.values()):
        print(f"PARK STATUS {D}: {json.dumps(status)}")
    cl = {p for p in P if status.get(p) == "closed"}
    if len(cl) == len(P):
        open(f"{a.out}/skipped_all_closed", "w").write(D + "\n"); print(f"skipped_all_closed {D}"); sys.exit(0)
    if a.csv and cl: die("closed rows need --predicted content input")
    fc, ob = load_content(a.predicted, a.observed, D, cl) if a.predicted else load_day(a.csv, D); S = boxes(a.history, D)
    t, h, al = forecast_html(D, fc, S, status)
    json.dump(meta(D, fc, S, status, t), open(f"{a.out}/F-{D}.meta.json", "w"), indent=1)
    open(f"{a.out}/F-{D}.html", "w").write(h); open(f"{a.out}/F-{D}.alt.txt", "w").write(check_alt(al) + "\n"); print(f"FORECAST {D}: {t}")
    if a.forecast_only: sys.exit(0)
    if all(ob[p] is None for p in P if p not in cl): print(f"REPLY {D}: no observed yet, skipped"); sys.exit(0)
    if any(ob[p] is None for p in P if p not in cl): die(f"{D}: observed missing for {[p for p in P if ob[p] is None and p not in cl]} (partial)")
    t, h, al = reply_html(D, fc, ob, status)
    json.dump(reply_meta(D, fc, ob, status, t), open(f"{a.out}/R-{D}.meta.json", "w"), indent=1)
    open(f"{a.out}/R-{D}.html", "w").write(h); open(f"{a.out}/R-{D}.alt.txt", "w").write(check_alt(al) + "\n"); print(f"REPLY {D}: {t}")
