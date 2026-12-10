"""Draws a recording as one self-contained web page. Plain Python output: SVG and CSS, no JavaScript."""

from html import escape

from blackbox.analyze import facts, grew, mb, timeline

LEFT, WIDTH, LANE, MEM = 210, 960, 46, 64  # pixels: label column, full width, lane height, memory chart height
PLOT = WIDTH - LEFT - 70
REPLAY = 12  # seconds one replay takes
MAX_LANES = 12

CSS = """
:root { color-scheme: light dark; --page: #f9f9f9; --surface: #fff; --ink: #191919; --soft: #666; --grid: #e7e7e7;
  --axis: #c2c2c2; --wait: #257de0; --other: #c2c2c2; --bad: #dc3c3d; --ring: rgba(11,11,11,.1); }
@media (prefers-color-scheme: dark) { :root { --page: #0b0b0b; --surface: #191919; --ink: #efefef; --soft: #9c9c9c;
  --grid: #303030; --axis: #474747; --wait: #338ced; --other: #5a5a5a; --ring: rgba(255,255,255,.1); } }
* { box-sizing: border-box; }
body { margin: 0; padding: 24px 16px; background: var(--page); color: var(--ink);
  font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width: 1010px; margin: auto; }
h1 { font-size: 26px; line-height: 1.25; margin: 0 0 4px; } h2 { font-size: 16px; margin: 0 0 10px; }
.sub { color: var(--soft); margin: 0 0 20px; }
section { background: var(--surface); border: 1px solid var(--ring); border-radius: 10px; padding: 18px; margin: 0 0 16px; }
.scroll { overflow-x: auto; } svg { display: block; min-width: 760px; width: 100%; }
text { fill: var(--ink); font-size: 13px; } .small { fill: var(--soft); font-size: 11.5px; }
.controls { display: flex; gap: 16px; flex-wrap: wrap; margin: 0 0 12px; } label { cursor: pointer; }
.key { color: var(--soft); font-size: 13px; margin: 10px 0 0; } .swatch { display: inline-block; width: 18px;
  height: 10px; border-radius: 3px; margin: 0 5px 0 12px; } .swatch:first-child { margin-left: 0; }
ol { margin: 0; padding-left: 20px; } li { margin: 4px 0; }
table { border-collapse: collapse; width: 100%; } th, td { text-align: left; padding: 5px 8px; border-bottom: 1px solid var(--grid); }
td:first-child, th:first-child { text-align: right; width: 80px; font-variant-numeric: tabular-nums; }
.ai { white-space: pre-wrap; margin: 0; } .flag { color: var(--soft); font-size: 13px; margin: 12px 0 0; }
.cover, .head { visibility: hidden; }
section:has(#replay:checked) :is(.cover, .head) { visibility: visible; }
section:has(#replay:checked) :is(.cover, .head) { animation: sweep var(--run) linear both; }
section:has(#pause:checked) :is(.cover, .head) { animation-play-state: paused; }
@keyframes sweep { to { transform: translateX(var(--plot)); } }
"""


def render(a, about="", ai=None, ai_flags=()):
    """Return the page for one analysis. `ai` is the AI text, `ai_flags` what problems() found in it."""
    found = facts(a)
    trig = a["trigger"]
    failed = a["names"].get(trig["pid"], f"pid {trig['pid']}")
    title = {"crash": f"{failed} crashed", "freeze": f"{failed} froze", "silent": "The system went silent"}[trig["kind"]]
    title += f" at {trig['t']:.1f}s"
    rows = "".join(f"<tr><td>{t:.1f}s</td><td>{escape(text)}</td></tr>" for t, text in timeline(a))
    ai_html = ""
    if ai:
        flags = (f"Do not rely on this text: {'; '.join(ai_flags)}." if ai_flags
                 else "Checked: its numbers, process names and culprit match the recorded facts.")
        ai_html = (f'<section><h2>AI investigator</h2><p class="ai">{escape(ai)}</p>'
                   f'<p class="flag">{escape(flags)} The wording is the model\'s own.</p></section>')
    chain = "".join(f"<li>{escape(f)}</li>" for f in found)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Black Box: {escape(title)}</title><style>{CSS}</style></head><body><main>
<h1>{escape(title)}</h1><p class="sub">{escape(about or "Black Box recording")}<br>Data: <b>{escape(trig.get("origin", "unknown source"))}</b></p>
<section><h2>Chain of events</h2><ol>{chain}</ol></section>
{ai_html}
<section style="--run:{REPLAY}s;--plot:{PLOT}px"><h2>Who was waiting on whom</h2>
<div class="controls"><label><input type="radio" name="view" checked> Show everything</label>
<label><input type="radio" name="view" id="replay"> Replay</label>
<label><input type="checkbox" id="pause"> Pause</label></div>
<div class="scroll">{_svg(a)}</div>
<p class="key"><span class="swatch" style="background:var(--wait)"></span>waiting, part of the failure
<span class="swatch" style="background:var(--other)"></span>other waiting
<span class="swatch" style="background:var(--bad)"></span>moment of failure</p></section>
<section><h2>All events</h2><table><tr><th>Time</th><th>Event</th></tr>{rows}</table></section>
</main></body></html>
"""


def _svg(a):
    span = max(a["end"] - a["start"], 0.001)

    def x(t):
        return LEFT + (t - a["start"]) / span * PLOT

    long_waits = [w for w in a["waits"] if w["end"] - w["start"] >= 0.5 and w["start"] > a["start"]]
    growing = [p for p in a["memory"] if grew(a["memory"][p])]
    order = [p for p in reversed(a["chain"]) if p in a["names"]]
    order += [p for p in [w["pid"] for w in long_waits] + growing if p not in order]
    order = list(dict.fromkeys(order))
    order = order[:MAX_LANES] if len(a["chain"]) <= MAX_LANES else order[:len(a["chain"])]
    row = {pid: 10 + i * LANE for i, pid in enumerate(order)}
    hidden = len(a["names"]) - len(order)

    out = []
    for pid, y in row.items():
        link = next((w for w in a["links"] if w["pid"] == pid), None)
        note = f"waited on {a['names'].get(link['on'], link['on'])}" if link else (
            "start of the chain" if pid == a["root"] else "not part of the failure")
        out.append(f'<text x="0" y="{y + 17}">{escape(_short(a["names"][pid], 26))}</text>'
                   f'<text class="small" x="0" y="{y + 32}">{escape(_short(note, 32))}</text>'
                   f'<line x1="{LEFT}" x2="{LEFT + PLOT}" y1="{y + 20}" y2="{y + 20}" stroke="var(--grid)"/>')
    links = {id(w) for w in a["links"]}
    for w in a["waits"]:
        if w["pid"] not in row:
            continue
        y, mine = row[w["pid"]], id(w) in links
        color = "var(--wait)" if mine else "var(--other)"
        target = a["names"].get(w["on"], f"pid {w['on']}")
        if mine and w["on"] in row:
            down = row[w["on"]] + 20
            out.append(f'<line x1="{x(w["start"]):.1f}" x2="{x(w["start"]):.1f}" y1="{y + 20}" y2="{down}" stroke="{color}" '
                       f'stroke-width="2"/><circle cx="{x(w["start"]):.1f}" cy="{down}" r="4" fill="{color}" '
                       f'stroke="var(--surface)" stroke-width="2"/>')
        out.append(f'<rect x="{x(w["start"]):.1f}" y="{y + 12}" width="{max(x(w["end"]) - x(w["start"]), 3):.1f}" height="16" rx="4" '
                   f'fill="{color}"><title>{escape(a["names"][w["pid"]])} waited on {escape(target)} '
                   f'from {w["start"]:.1f}s to {w["end"]:.1f}s</title></rect>')

    height = 10 + len(order) * LANE
    charts = [p for p in order if p in growing][:4]
    if charts:
        height += 24
        out.append(f'<text x="0" y="{height}">Memory in use</text>')
        height += 10
        top = max(kb for p in charts for _, kb in a["memory"][p])
        for pid in charts:
            points = a["memory"][pid]
            base = height + MEM - 12
            line = " ".join(f"{x(t):.1f},{base - kb / top * (MEM - 24):.1f}" for t, kb in points)
            end_t, end_kb = points[-1]
            end_y = base - end_kb / top * (MEM - 24)
            out.append(f'<text class="small" x="0" y="{base - 10}">{escape(_short(a["names"][pid], 30))}</text>'
                       f'<line x1="{LEFT}" x2="{LEFT + PLOT}" y1="{base}" y2="{base}" stroke="var(--axis)"/>'
                       f'<polyline points="{line}" fill="none" stroke="var(--wait)" stroke-width="2" stroke-linejoin="round">'
                       f'<title>{escape(a["names"][pid])}: {mb(points[0][1])} to {mb(end_kb)}</title></polyline>'
                       f'<text class="small" x="{x(end_t) + 8:.1f}" y="{end_y + 4:.1f}">{mb(end_kb)}</text>')
            height += MEM

    trig = a["trigger"]
    label = {"crash": "crashed", "freeze": "frozen", "silent": "silent"}[trig["kind"]]
    mark_y = row[trig["pid"]] + 20 if trig["pid"] in row else 20
    tx = x(min(trig["t"], a["end"]))
    out.append(f'<line x1="{tx:.1f}" x2="{tx:.1f}" y1="4" y2="{height}" stroke="var(--bad)" stroke-width="2"/>'
               f'<circle cx="{tx:.1f}" cy="{mark_y}" r="9" fill="var(--bad)" stroke="var(--surface)" stroke-width="2"/>'
               f'<text x="{tx:.1f}" y="{mark_y + 4}" text-anchor="middle" style="fill:#fff;font-weight:700">&#215;</text>'
               f'<text x="{tx + 14:.1f}" y="{mark_y + 4}">{label}</text>')
    cover = (f'<rect class="cover" x="{LEFT}" y="0" width="{WIDTH - LEFT}" height="{height}" fill="var(--surface)"/>'
             f'<line class="head" x1="{LEFT}" x2="{LEFT}" y1="0" y2="{height}" stroke="var(--ink)"/>')

    step = next(s for s in (1, 2, 5, 10, 20, 60, 10 ** 9) if span / s <= 12)
    tick = -(-a["start"] // step) * step
    axis = ""
    while tick <= a["end"]:
        axis += f'<text class="small" x="{x(tick):.1f}" y="{height + 18}" text-anchor="middle">{tick:g}s</text>'
        tick += step
    if hidden > 0:
        axis += f'<text class="small" x="0" y="{height + 18}">{hidden} quiet process{"es" if hidden > 1 else ""} not shown</text>'
    label = escape("Timeline of which process waited on which. The same events are in the table below.")
    return f'<svg viewBox="0 0 {WIDTH} {height + 26}" role="img" aria-label="{label}">{"".join(out)}{cover}{axis}</svg>'


def _short(text, n):
    return text if len(text) <= n else text[:n - 3] + "..."
