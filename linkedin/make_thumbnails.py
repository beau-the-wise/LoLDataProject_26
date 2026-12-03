"""Build the LinkedIn thumbnails (1200x627) as HTML, then render them to PNG with headless Edge.

    python linkedin/make_thumbnails.py

Original artwork in a hextech-inspired style: no Riot logos, marks or game art.
"""
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
W, H = 1200, 627

# Chance of getting your primary (two-role players, all tiers) - drives the emblem's bars.
ROLES = [("TOP", 0.66, "#C8AA6E"), ("JG", 0.69, "#2DBF73"), ("MID", 0.66, "#0AC8B9"),
         ("ADC", 0.74, "#E84057"), ("SUP", 0.63, "#9B7BFF")]

THEMES = {
    "hextech": dict(bg1="#0B1E33", bg2="#010A13", gold1="#F0E6D2", gold2="#C8AA6E", gold3="#785A28",
                    glow="#0AC8B9", accent="#0AC8B9", chip="#0A1428", pattern="hex"),
    "arcane": dict(bg1="#2A1146", bg2="#07040F", gold1="#FFF1D6", gold2="#E0B65A", gold3="#7A4E1C",
                   glow="#C04BFF", accent="#3FE0D0", chip="#150A24", pattern="flow"),
}


def hexagon(cx, cy, r):
    import math
    pts = [(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))) for a in range(-90, 270, 60)]
    return " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)


def emblem(t):
    cx, cy = 300, 318
    bars, bw, gap, base, scale = [], 30, 14, cy + 78, 190
    x0 = cx - (5 * bw + 4 * gap) / 2
    for i, (lab, v, col) in enumerate(ROLES):
        x = x0 + i * (bw + gap)
        h = (v - 0.45) / 0.35 * scale * 0.75
        bars.append(f'<rect x="{x:.1f}" y="{base - h:.1f}" width="{bw}" height="{h:.1f}" rx="3" fill="{col}" opacity="0.95"/>'
                    f'<line x1="{x + bw / 2:.1f}" y1="{base - h - 14:.1f}" x2="{x + bw / 2:.1f}" y2="{base - h + 10:.1f}" '
                    f'stroke="{t["gold1"]}" stroke-width="2" opacity="0.8"/>'
                    f'<text x="{x + bw / 2:.1f}" y="{base + 22}" text-anchor="middle" font-size="12" '
                    f'letter-spacing="1" fill="{t["gold2"]}" font-family="Segoe UI, sans-serif" font-weight="600">{lab}</text>')
    return f"""
  <circle cx="{cx}" cy="{cy}" r="190" fill="url(#glow)"/>
  <polygon points="{hexagon(cx, cy, 168)}" fill="none" stroke="{t['gold3']}" stroke-width="2"/>
  <polygon points="{hexagon(cx, cy, 156)}" fill="{t['bg2']}" fill-opacity="0.85" stroke="url(#gold)" stroke-width="4"/>
  <polygon points="{hexagon(cx, cy, 142)}" fill="none" stroke="{t['gold2']}" stroke-width="1" opacity="0.5"/>
  {"".join(f'<circle cx="{x}" cy="{y}" r="5" fill="{t["gold2"]}"/>' for x, y in
           [tuple(map(float, p.split(","))) for p in hexagon(cx, cy, 168).split()])}
  <line x1="{x0 - 10:.1f}" y1="{base}" x2="{x0 + 5 * bw + 4 * gap + 10:.1f}" y2="{base}" stroke="{t['gold2']}" stroke-width="2"/>
  {''.join(bars)}"""


def background(t):
    if t["pattern"] == "hex":
        return f"""
  <pattern id="hexes" width="56" height="97" patternUnits="userSpaceOnUse" patternTransform="scale(0.9)">
    <path d="M28 0 L56 16 L56 48 L28 64 L0 48 L0 16 Z M28 64 L28 97 M0 48 L-28 64 M56 48 L84 64"
          fill="none" stroke="{t['gold2']}" stroke-width="1" opacity="0.10"/>
  </pattern>
  <rect width="{W}" height="{H}" fill="url(#hexes)"/>"""
    waves = []
    for i, (op, dy, col) in enumerate([(0.35, 0, t["glow"]), (0.25, 40, t["accent"]), (0.18, 85, t["gold2"]),
                                       (0.12, 140, t["glow"])]):
        y = 430 + dy
        waves.append(f'<path d="M-50 {y} C 250 {y - 210}, 520 {y + 120}, 820 {y - 120} S 1150 {y - 260}, 1260 {y - 170}" '
                     f'fill="none" stroke="{col}" stroke-width="{3 - i * 0.5}" opacity="{op}"/>')
    return "\n  ".join(waves)


def frame(t):
    corners = []
    for x, y, sx, sy in [(26, 26, 1, 1), (W - 26, 26, -1, 1), (26, H - 26, 1, -1), (W - 26, H - 26, -1, -1)]:
        corners.append(f'<path d="M{x} {y + sy * 46} L{x} {y} L{x + sx * 46} {y}" fill="none" stroke="url(#gold)" stroke-width="4"/>'
                       f'<rect x="{x - 5}" y="{y - 5}" width="10" height="10" transform="rotate(45 {x} {y})" fill="{t["gold1"]}"/>')
    return f"""
  <rect x="16" y="16" width="{W - 32}" height="{H - 32}" fill="none" stroke="{t['gold3']}" stroke-width="1.5"/>
  <rect x="26" y="26" width="{W - 52}" height="{H - 52}" fill="none" stroke="url(#gold)" stroke-width="1.5" opacity="0.8"/>
  {''.join(corners)}
  <polygon points="{W / 2 - 60},16 {W / 2 + 60},16 {W / 2 + 46},30 {W / 2 - 46},30" fill="url(#gold)"/>"""


def page(name, t):
    tx = 540
    chips = ["28,938 ranked games", "EM mixture model", "Python · Power BI"]
    chip_svg, cx = [], tx
    for c in chips:
        w = 18 + len(c) * 9.2
        chip_svg.append(f'<rect x="{cx}" y="430" width="{w:.0f}" height="38" rx="4" fill="{t["chip"]}" '
                        f'stroke="{t["gold2"]}" stroke-width="1.2"/>'
                        f'<text x="{cx + w / 2:.0f}" y="455" text-anchor="middle" font-size="16" fill="{t["gold1"]}" '
                        f'font-family="Segoe UI, sans-serif" font-weight="600">{c}</text>')
        cx += w + 14
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">
  <defs>
    <radialGradient id="bg" cx="30%" cy="45%" r="85%"><stop offset="0" stop-color="{t['bg1']}"/><stop offset="1" stop-color="{t['bg2']}"/></radialGradient>
    <radialGradient id="glow"><stop offset="0" stop-color="{t['glow']}" stop-opacity="0.45"/><stop offset="1" stop-color="{t['glow']}" stop-opacity="0"/></radialGradient>
    <linearGradient id="gold" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{t['gold1']}"/><stop offset="0.55" stop-color="{t['gold2']}"/><stop offset="1" stop-color="{t['gold3']}"/></linearGradient>
  </defs>
  <rect width="{W}" height="{H}" fill="url(#bg)"/>
  {background(t)}
  {frame(t)}
  {emblem(t)}
  <text x="{tx}" y="178" font-size="17" letter-spacing="5" fill="{t['accent']}" font-family="Segoe UI, sans-serif" font-weight="700">RANKED ANALYTICS PROJECT</text>
  <text x="{tx - 3}" y="262" font-size="74" letter-spacing="3" fill="url(#gold)" font-family="Georgia, 'Times New Roman', serif" font-weight="700">LEAGUE</text>
  <text x="{tx - 3}" y="338" font-size="74" letter-spacing="3" fill="url(#gold)" font-family="Georgia, 'Times New Roman', serif" font-weight="700">ROLE LAB</text>
  <line x1="{tx}" y1="364" x2="{tx + 250}" y2="364" stroke="{t['gold2']}" stroke-width="1.5"/>
  <rect x="{tx + 257}" y="358" width="12" height="12" transform="rotate(45 {tx + 263} 364)" fill="{t['accent']}"/>
  <line x1="{tx + 276}" y1="364" x2="{tx + 526}" y2="364" stroke="{t['gold2']}" stroke-width="1.5"/>
  <text x="{tx}" y="404" font-size="21" fill="{t['gold1']}" font-family="Segoe UI, sans-serif">What you queue for vs. what you get, and which comps I beat</text>
  {''.join(chip_svg)}
  <text x="{tx}" y="532" font-size="14" letter-spacing="2" fill="{t['gold2']}" opacity="0.85" font-family="Segoe UI, sans-serif">MATCH-V5 API  ·  BRONZE → SILVER → GOLD  ·  FABRIC-READY</text>
</svg>"""
    html = HERE / f"thumb_{name}.html"
    html.write_text(f"<!DOCTYPE html><html><head><meta charset='utf-8'><style>html,body{{margin:0;background:#000}}"
                    f"svg{{display:block}}</style></head><body>{svg}</body></html>", encoding="utf-8")
    png = HERE / f"thumb_{name}.png"
    subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--window-size={W},{H}",
                    f"--screenshot={png}", html.as_uri()], check=True, capture_output=True, timeout=60)
    print("wrote", png)


if __name__ == "__main__":
    for name, theme in THEMES.items():
        page(name, theme)
