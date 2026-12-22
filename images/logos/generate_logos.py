"""Generate the MINA royal-myna logo concepts and the preview gallery.

Run:  python images/logos/generate_logos.py
Writes every SVG next to this script plus index.html (self-contained gallery).
All artwork, including the MINA wordmark, is drawn as plain vector shapes, so
the SVGs do not depend on any installed font.
"""
from __future__ import annotations

import base64
from pathlib import Path

OUT = Path(__file__).resolve().parent

# ---------------------------------------------------------------- palette
INDIGO_D, INDIGO, INDIGO_L = "#121a4a", "#1f2b78", "#33449e"
MAROON_D, MAROON, MAROON_L = "#4a0d1b", "#6e1528", "#8f2338"
TEAL_D, TEAL, TEAL_L = "#06302f", "#0b4a48", "#136661"
GOLD_HI, GOLD, GOLD_LO = "#f7df93", "#d6a93f", "#9c7121"
IVORY, SAFFRON = "#fbf3df", "#f0cf86"
INK, BROWN = "#141118", "#5a3520"
YELLOW, BEAK = "#ffd01f", "#f7b90f"


def gold_defs(prefix: str) -> str:
    return (
        f'<linearGradient id="{prefix}gold" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{GOLD_HI}"/><stop offset=".55" stop-color="{GOLD}"/>'
        f'<stop offset="1" stop-color="{GOLD_LO}"/></linearGradient>'
    )


def field_grad(gid: str, top: str, bottom: str) -> str:
    return (
        f'<linearGradient id="{gid}" x1="0" y1="0" x2=".35" y2="1">'
        f'<stop offset="0" stop-color="{top}"/><stop offset="1" stop-color="{bottom}"/></linearGradient>'
    )


# ---------------------------------------------------------------- myna (full, perched, faces right; 100x100 box)
BIRD_BODY = (
    "M72 26C70 17 61 13 54 16C47 19 45 27 46 34C40 38 33 45 28 54"
    "L15 76L23 81L35 67C43 66 56 64 64 56C71 49 74 41 74 34Z"
)
BIRD_HOOD = "M72 26C70 17 61 13 54 16C47 19 45 27 46 34C50 42 60 46 70 46C73 42 74 38 74 34Z"
BIRD_WING = "M47 37C39 43 33 51 29 59L22 69C35 63 45 58 53 51C58 45 56 38 47 37Z"
BIRD_BEAK = "M72 25.5Q83 27.5 90.5 33.5Q82 37 72.5 37Z"
BIRD_PATCH = "M68.5 25.5C68.5 22 64 20.5 60.5 22C56.5 23.8 53.5 28.5 54 33C58 34 64 32.5 67 29.8C68 28.8 68.5 27 68.5 25.5Z"


def bird(transform: str, outline: str | None = None, ow: float = 3.2, legs: bool = True,
         body: str = BROWN, hood: str = INK, detail: bool = True) -> str:
    parts = [f'<g transform="{transform}">']
    if outline:
        parts.append(
            f'<g fill="{outline}" stroke="{outline}" stroke-width="{ow}" stroke-linejoin="round">'
            f'<path d="{BIRD_BODY}"/><path d="{BIRD_BEAK}"/></g>'
        )
    if legs:
        parts.append(
            f'<g stroke="{YELLOW}" stroke-width="2.4" stroke-linecap="round" fill="none">'
            '<path d="M51 62L50 76M50 76L46 77M50 76L54 77"/>'
            '<path d="M57 61L58 76M58 76L54 77M58 76L62 77"/></g>'
        )
    parts.append(f'<path d="{BIRD_BODY}" fill="{body}"/>')
    parts.append(f'<path d="{BIRD_WING}" fill="#2b190f"/>')
    if detail:
        parts.append('<path d="M30 57.5L24.5 66.5L32.5 62.5Z" fill="#f4efe6"/>')  # white wing flash
    parts.append(f'<path d="{BIRD_HOOD}" fill="{hood}"/>')
    parts.append(f'<path d="{BIRD_BEAK}" fill="{BEAK}"/>')
    parts.append(f'<path d="{BIRD_PATCH}" fill="{YELLOW}"/>')
    parts.append(f'<circle cx="65.2" cy="26.4" r="2.3" fill="{INK}"/>')
    if detail:
        parts.append('<circle cx="65.9" cy="25.7" r=".75" fill="#fff"/>')
    parts.append("</g>")
    return "".join(parts)


# ---------------------------------------------------------------- myna head (profile, faces right; 100x100 box)
HEAD = "M28 96C23 74 24 50 34 35C45 19 66 17 76 29C80 34 82 40 82 45L82 56C81 72 76 86 70 96Z"
HEAD_BEAK = "M79 34.5Q93 38 101 47Q92 53.5 80 53.5Z"
HEAD_PATCH = "M72 35C70 30.5 62 30.5 56.5 34C50.5 38 48.5 45.5 50.5 51C57 51 65 47.5 69.5 43.5C72 41 72.8 38 72 35Z"
HEAD_WATTLE = "M56 37C48 34.5 40 39 39 46.5C38.5 53 43.5 56.5 48 53C51.5 50 52 46 57 44Z"


def head(transform: str, outline: str | None = None, ow: float = 3.5, sheen: str | None = None,
         wattle: bool = False) -> str:
    fill = f"url(#{sheen})" if sheen else INK
    parts = [f'<g transform="{transform}">']
    if outline:
        parts.append(
            f'<g fill="{outline}" stroke="{outline}" stroke-width="{ow}" stroke-linejoin="round">'
            f'<path d="{HEAD}"/><path d="{HEAD_BEAK}"/></g>'
        )
    parts.append(f'<path d="{HEAD}" fill="{fill}"/>')
    parts.append(f'<path d="{HEAD_BEAK}" fill="{BEAK}"/>')
    parts.append(f'<path d="M80 44.5Q91 45 99 47" stroke="#b9800a" stroke-width="1.3" fill="none"/>')
    if wattle:
        parts.append(f'<path d="{HEAD_WATTLE}" fill="{YELLOW}"/>')
    parts.append(f'<path d="{HEAD_PATCH}" fill="{YELLOW}"/>')
    parts.append(f'<circle cx="66.5" cy="38" r="4" fill="{INK}"/><circle cx="67.8" cy="36.7" r="1.3" fill="#fff"/>')
    parts.append("</g>")
    return "".join(parts)


# ---------------------------------------------------------------- engraved serif wordmark (cap height 100)
def wordmark(fill: str) -> tuple[str, float]:
    """Return (svg group content, advance width) for MINA at cap height 100."""
    s = 4.5  # serif thickness
    glyphs = []
    x = 0.0
    # M
    m = [
        "M10 0H17V100H10Z",  # thin left stem
        "M10 0H27L66 100H55Z",  # thick diagonal
        "M55 100H63L104 0H97Z",  # thin diagonal
        "M97 0H114V100H97Z",  # thick right stem
        f"M0 0H27V{s}H0Z", f"M1 {100-s}H26V100H1Z", f"M90 0H124V{s}H90Z", f"M88 {100-s}H124V100H88Z",
    ]
    glyphs.append((x, m)); x += 124 + 20
    i = ["M12 0H29V100H12Z", f"M0 0H41V{s}H0Z", f"M0 {100-s}H41V100H0Z"]
    glyphs.append((x, i)); x += 41 + 20
    n = [
        "M10 0H17V100H10Z", "M10 0H27L95 100H78Z", "M88 0H95V100H88Z",
        f"M0 0H27V{s}H0Z", f"M1 {100-s}H26V100H1Z", f"M78 0H105V{s}H78Z",
    ]
    glyphs.append((x, n)); x += 105 + 18
    a = [
        "M52 0H59L15 100H8Z", "M52 0H64L108 100H91Z", "M28 62H86V67.5H28Z",
        f"M0 {100-s}H25V100H0Z", f"M82 {100-s}H116V100H82Z",
    ]
    glyphs.append((x, a)); x += 116
    out = [f'<g fill="{fill}">']
    for gx, paths in glyphs:
        out.append(f'<g transform="translate({gx} 0)">' + "".join(f'<path d="{p}"/>' for p in paths) + "</g>")
    out.append("</g>")
    return "".join(out), x


# ---------------------------------------------------------------- concept icons (128x128)
def crown(cx: float, base: float, w: float, h: float, fill: str, node: str) -> str:
    l, r = cx - w / 2, cx + w / 2
    top = base - h
    d = (f"M{l} {base}L{l - 2} {top + h * .25}L{cx - w * .24} {base - h * .45}L{cx} {top}"
         f"L{cx + w * .24} {base - h * .45}L{r + 2} {top + h * .25}L{r} {base}Z")
    return (f'<path d="{d}" fill="{fill}"/>'
            f'<rect x="{l}" y="{base - 1}" width="{w}" height="4" rx="1" fill="{fill}"/>'
            f'<circle cx="{l - 2}" cy="{top + h * .25 - 2.5}" r="3" fill="{fill}"/>'
            f'<circle cx="{cx}" cy="{top - 2.5}" r="3.4" fill="{fill}"/>'
            f'<circle cx="{r + 2}" cy="{top + h * .25 - 2.5}" r="3" fill="{fill}"/>'
            f'<circle cx="{cx}" cy="{base - 5}" r="2" fill="{node}"/>')


def icon_crest(p: str) -> str:
    shield = "M18 34H110V72C110 99 89 114 64 123C39 114 18 99 18 72Z"
    inner = "M24 40H104V72C104 95 86 108 64 116C42 108 24 95 24 72Z"
    return (
        f"<defs>{gold_defs(p)}{field_grad(p + 'f', INDIGO_L, INDIGO_D)}</defs>"
        + crown(64, 31, 40, 20, f"url(#{p}gold)", INDIGO)
        + f'<path d="{shield}" fill="url(#{p}f)" stroke="url(#{p}gold)" stroke-width="4.5" stroke-linejoin="round"/>'
        + f'<path d="{inner}" fill="none" stroke="{GOLD}" stroke-width="1.2" opacity=".7"/>'
        + f'<path d="M30 101Q64 90 98 101" fill="none" stroke="url(#{p}gold)" stroke-width="3.5" stroke-linecap="round"/>'
        + bird("translate(19 32) scale(.84)", outline=GOLD, ow=3.6)
        + "".join(f'<circle cx="{x}" cy="{y}" r="4.6" fill="{GOLD}" stroke="{INDIGO_D}" stroke-width="1.6"/>'
                  for x, y in ((30, 101), (98, 101)))
    )


def icon_jharokha(p: str) -> str:
    arch = "M30 110V64C30 50 41 43 49 38C56 33 61 27 64 15C67 27 72 33 79 38C87 43 98 50 98 64V110Z"
    jaali = []
    for k in range(8):
        x0 = 30 + k * 8.5
        jaali.append(f"M{x0} 98L{x0 + 8.5} 110M{x0 + 8.5} 98L{x0} 110")
    nodes = "".join(f'<circle cx="{34.25 + k * 8.5}" cy="104" r="1.9"/>' for k in range(8))
    return (
        f"<defs>{gold_defs(p)}{field_grad(p + 'f', MAROON_L, MAROON_D)}"
        f'<linearGradient id="{p}sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{IVORY}"/>'
        f'<stop offset="1" stop-color="{SAFFRON}"/></linearGradient>'
        f'<clipPath id="{p}clip"><path d="{arch}"/></clipPath></defs>'
        f'<rect x="2" y="2" width="124" height="124" rx="24" fill="url(#{p}f)"/>'
        f'<rect x="8" y="8" width="112" height="112" rx="19" fill="none" stroke="{GOLD}" stroke-width="1.4" opacity=".75"/>'
        f'<path d="{arch}" fill="url(#{p}sky)"/>'
        f'<g clip-path="url(#{p}clip)">'
        f'<path d="{"".join(jaali)}" stroke="{MAROON}" stroke-width="1.4" opacity=".85"/>'
        f'<g fill="{MAROON}">{nodes}</g>'
        + bird("translate(27 40) scale(.7)", legs=True)
        + f'<path d="M30 94.5H98" stroke="{MAROON}" stroke-width="3"/>'
        + "</g>"
        f'<path d="{arch}" fill="none" stroke="url(#{p}gold)" stroke-width="4" stroke-linejoin="round"/>'
        f'<circle cx="64" cy="11.5" r="3" fill="{GOLD}"/>'
        f'<rect x="22" y="108" width="84" height="7" rx="2" fill="url(#{p}gold)"/>'
    )


def icon_mohar(p: str) -> str:
    import math
    nodes = []
    for k in range(12):
        ang = math.radians(k * 30 - 90)
        nodes.append(f'<circle cx="{64 + 50 * math.cos(ang):.2f}" cy="{64 + 50 * math.sin(ang):.2f}" r="3.6"/>')
    return (
        f"<defs>{gold_defs(p)}{field_grad(p + 'f', INDIGO_L, INDIGO_D)}"
        f'<radialGradient id="{p}c" cx=".45" cy=".4" r=".7"><stop offset="0" stop-color="#fffaf0"/>'
        f'<stop offset="1" stop-color="{SAFFRON}"/></radialGradient>'
        f'<clipPath id="{p}clip"><circle cx="64" cy="64" r="38"/></clipPath></defs>'
        f'<circle cx="64" cy="64" r="62" fill="url(#{p}gold)"/>'
        f'<circle cx="64" cy="64" r="57.5" fill="url(#{p}f)"/>'
        f'<circle cx="64" cy="64" r="50" fill="none" stroke="{GOLD}" stroke-width="1.6"/>'
        f'<g fill="{GOLD}" stroke="{INDIGO_D}" stroke-width="1.2">{"".join(nodes)}</g>'
        f'<circle cx="64" cy="64" r="38" fill="url(#{p}c)"/>'
        f'<g clip-path="url(#{p}clip)">' + head("translate(22 28) scale(.78)") + "</g>"
        f'<circle cx="64" cy="64" r="38" fill="none" stroke="url(#{p}gold)" stroke-width="3.5"/>'
    )


def icon_monogram(p: str) -> str:
    m = "M22 104V46L54 86L86 50V104"
    return (
        f"<defs>{gold_defs(p)}{field_grad(p + 'f', INDIGO_L, INDIGO_D)}</defs>"
        f'<rect x="2" y="2" width="124" height="124" rx="26" fill="url(#{p}f)"/>'
        f'<rect x="8" y="8" width="112" height="112" rx="21" fill="none" stroke="{GOLD}" stroke-width="1.2" opacity=".55"/>'
        f'<path d="{m}" fill="none" stroke="url(#{p}gold)" stroke-width="11" stroke-linejoin="round" stroke-linecap="round"/>'
        # myna head crowning the right stem; beak points right
        f'<g stroke="{GOLD}" stroke-width="3" stroke-linejoin="round">'
        f'<circle cx="88" cy="38" r="16" fill="{INK}"/>'
        f'<path d="M100 31L119 39.5L100 47Z" fill="{BEAK}"/></g>'
        f'<path d="M101.5 33L116 39.5L101.5 45.5Z" fill="{BEAK}"/>'
        f'<path d="M95 33C93 29.5 87 29.5 83.5 32.5C80.5 35.5 79.5 40 80.5 43C85 43 90 41 93 38.5C95 37 95.5 35 95 33Z" fill="{YELLOW}"/>'
        f'<circle cx="91.5" cy="34.5" r="2.6" fill="{INK}"/>'

        + "".join(f'<circle cx="{x}" cy="{y}" r="7" fill="{GOLD}" stroke="{INDIGO_D}" stroke-width="2.5"/>'
                  for x, y in ((22, 104), (22, 46), (54, 86), (86, 104)))
    )


def icon_crowned(p: str) -> str:
    return (
        f"<defs>{gold_defs(p)}{field_grad(p + 'f', TEAL_L, TEAL_D)}"
        f'<linearGradient id="{p}sh" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#3a4157"/>'
        f'<stop offset=".45" stop-color="#11131b"/><stop offset="1" stop-color="#050608"/></linearGradient></defs>'
        f'<clipPath id="{p}clip"><rect x="2" y="2" width="124" height="124" rx="26"/></clipPath>'
        f'<rect x="2" y="2" width="124" height="124" rx="26" fill="url(#{p}f)"/>'
        f'<rect x="8" y="8" width="112" height="112" rx="21" fill="none" stroke="{GOLD}" stroke-width="1.2" opacity=".55"/>'
        # network crown: three nodes joined to a base band
        f'<g stroke="url(#{p}gold)" stroke-width="3.2" stroke-linecap="round" fill="none">'
        f'<path d="M42 38L38 20M58 36L60 13M76 38L82 22M38 20L60 13L82 22"/></g>'
        f'<path d="M37 40Q60 31 80 39" fill="none" stroke="url(#{p}gold)" stroke-width="5" stroke-linecap="round"/>'
        + "".join(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{GOLD}" stroke="{TEAL_D}" stroke-width="1.5"/>'
                  for x, y, r in ((38, 20, 4.5), (60, 13, 5.2), (82, 22, 4.5)))
        + f'<g clip-path="url(#{p}clip)">' + head("translate(0 20) scale(1.06)", outline=GOLD, ow=3.6, sheen=p + "sh", wattle=True) + "</g>"
    )


# ---------------------------------------------------------------- integration series (integration first, myna second)
PURPLE_D, PURPLE, PURPLE_L = "#1f0f3d", "#3d1d6e", "#5a2f94"
NIGHT_D, NIGHT, NIGHT_L = "#0a0d24", "#1a2150", "#27307a"


def tile(p: str, top: str, bottom: str) -> str:
    return (f'<rect x="2" y="2" width="124" height="124" rx="26" fill="url(#{p}f)"/>'
            f'<rect x="8" y="8" width="112" height="112" rx="21" fill="none" stroke="{GOLD}" stroke-width="1.2" opacity=".5"/>')


def head_disc(p: str, cx: float, cy: float, r: float, ring: float = 3.5) -> str:
    """Ivory disc with the myna head profile, gold rim."""
    s = r * 0.78 / 38
    tx, ty = cx - 62 * s + 0.17 * r, cy - 56.5 * s + 0.21 * r
    return (f'<defs><radialGradient id="{p}c" cx=".45" cy=".4" r=".7"><stop offset="0" stop-color="#fffaf0"/>'
            f'<stop offset="1" stop-color="{SAFFRON}"/></radialGradient>'
            f'<clipPath id="{p}hc"><circle cx="{cx}" cy="{cy}" r="{r}"/></clipPath></defs>'
            f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="url(#{p}c)"/>'
            f'<g clip-path="url(#{p}hc)">' + head(f"translate({tx:.2f} {ty:.2f}) scale({s:.4f})") + "</g>"
            f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="url(#{p}gold)" stroke-width="{ring}"/>')


def icon_hub(p: str) -> str:
    import math
    pts = [(64 + 45 * math.cos(math.radians(a)), 64 + 45 * math.sin(math.radians(a))) for a in range(-90, 270, 60)]
    ring = "M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in pts) + "Z"
    spokes = "".join(f"M64 64L{x:.1f} {y:.1f}" for x, y in pts)
    packets = "".join(f'<circle cx="{(64 + x) / 2:.1f}" cy="{(64 + y) / 2:.1f}" r="3" fill="{IVORY}" stroke="{GOLD}" stroke-width="1.2"/>'
                      for k, (x, y) in enumerate(pts) if k % 2 == 0)
    sats = "".join(f'<rect x="{x - 8:.1f}" y="{y - 8:.1f}" width="16" height="16" rx="4" fill="url(#{p}gold)" stroke="{INDIGO_D}" stroke-width="2"/>'
                   f'<rect x="{x - 3:.1f}" y="{y - 3:.1f}" width="6" height="6" rx="1.2" fill="{INDIGO_D}"/>' for x, y in pts)
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', INDIGO_L, INDIGO_D)}</defs>" + tile(p, INDIGO_L, INDIGO_D)
            + f'<path d="{ring}" fill="none" stroke="{GOLD}" stroke-width="2" opacity=".55" stroke-dasharray="4 3"/>'
            + f'<path d="{spokes}" stroke="url(#{p}gold)" stroke-width="3.6"/>' + packets + sats
            + head_disc(p, 64, 64, 25))


def icon_pipeline(p: str) -> str:
    def system(x: float) -> str:
        return (f'<rect x="{x}" y="58" width="26" height="32" rx="5" fill="url(#{p}gold)"/>'
                + "".join(f'<path d="M{x + 5} {y}H{x + 21}" stroke="{MAROON_D}" stroke-width="2.4" stroke-linecap="round"/>'
                          for y in (66, 74, 82)))
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', MAROON_L, MAROON_D)}</defs>" + tile(p, MAROON_L, MAROON_D)
            + f'<path d="M25 90V104H103V90" fill="none" stroke="{GOLD}" stroke-width="2" stroke-dasharray="3 3" opacity=".8"/>'
            + system(12) + system(90)
            + bird("translate(37 35) scale(.54)", outline=GOLD, ow=3.8, legs=True)
            + f'<path d="M38 77H84" stroke="url(#{p}gold)" stroke-width="4.5"/>'
            + f'<path d="M82 70.5L90 77L82 83.5Z" fill="{GOLD_HI}"/>'
            + "".join(f'<path d="M{x} 71.5L{x + 5.5} 77L{x} 82.5L{x - 5.5} 77Z" fill="{IVORY}" stroke="{MAROON_D}" stroke-width="1.2"/>' for x in (45, 75)))


def icon_interlock(p: str) -> str:
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', TEAL_L, TEAL_D)}</defs>" + tile(p, TEAL_L, TEAL_D)
            + f'<circle cx="47" cy="80" r="24" fill="none" stroke="url(#{p}gold)" stroke-width="9"/>'
            + f'<circle cx="81" cy="80" r="24" fill="none" stroke="{IVORY}" stroke-width="9"/>'
            # bring the gold ring back over the ivory one at the lower crossing (over/under weave)
            + f'<path d="M67.78 92A24 24 0 0 1 59 100.78" fill="none" stroke="{GOLD}" stroke-width="9"/>'
            + bird("translate(37 22.5) scale(.54)", outline=GOLD, ow=3.8, legs=True))


def icon_brackets(p: str) -> str:
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', PURPLE_L, PURPLE_D)}</defs>" + tile(p, PURPLE_L, PURPLE_D)
            + f'<g fill="none" stroke="url(#{p}gold)" stroke-width="8" stroke-linecap="round" stroke-linejoin="round">'
            f'<path d="M33 38L15 64L33 90"/><path d="M95 38L113 64L95 90"/></g>'
            + "".join(f'<circle cx="{x}" cy="64" r="2.6" fill="{GOLD_HI}"/>' for x in (31, 97))
            + head_disc(p, 64, 64, 27))


def icon_sync(p: str) -> str:
    import math

    def arc(a0: float, a1: float) -> str:
        r, cx = 44, 64
        x0, y0 = cx + r * math.cos(math.radians(a0)), cx + r * math.sin(math.radians(a0))
        x1, y1 = cx + r * math.cos(math.radians(a1)), cx + r * math.sin(math.radians(a1))
        t = (-math.sin(math.radians(a1)), math.cos(math.radians(a1)))
        n = (math.cos(math.radians(a1)), math.sin(math.radians(a1)))
        tip = (x1 + 11 * t[0], y1 + 11 * t[1])
        b1 = (x1 + 9 * n[0], y1 + 9 * n[1])
        b2 = (x1 - 9 * n[0], y1 - 9 * n[1])
        return (f'<path d="M{x0:.2f} {y0:.2f}A{r} {r} 0 0 1 {x1:.2f} {y1:.2f}" fill="none" stroke="url(#{p}gold)" stroke-width="7.5"/>'
                f'<path d="M{b1[0]:.2f} {b1[1]:.2f}L{tip[0]:.2f} {tip[1]:.2f}L{b2[0]:.2f} {b2[1]:.2f}Z" fill="{GOLD}"/>'
                f'<circle cx="{x0:.2f}" cy="{y0:.2f}" r="5" fill="{GOLD}" stroke="{NIGHT_D}" stroke-width="2"/>')
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', NIGHT_L, NIGHT_D)}</defs>" + tile(p, NIGHT_L, NIGHT_D)
            + arc(195, 325) + arc(15, 145) + head_disc(p, 64, 64, 28))


# ---------------------------------------------------------------- integration series, round 2
EMERALD_D, EMERALD, EMERALD_L = "#062b1f", "#0d4a35", "#16654a"


def node(x: float, y: float, r: float, ring: str, fill: str = GOLD) -> str:
    return f'<circle cx="{x}" cy="{y}" r="{r}" fill="{fill}" stroke="{ring}" stroke-width="{r * .35:.2f}"/>'


def arrow_line(d: str, tip: tuple[float, float], direction: tuple[float, float], color: str, w: float = 4,
               size: float = 7) -> str:
    import math
    dx, dy = direction
    ln = math.hypot(dx, dy)
    dx, dy = dx / ln, dy / ln
    nx, ny = -dy, dx
    bx, by = tip[0] - dx * size * 1.3, tip[1] - dy * size * 1.3
    head = (f"M{tip[0]:.2f} {tip[1]:.2f}L{bx + nx * size:.2f} {by + ny * size:.2f}"
            f"L{bx - nx * size:.2f} {by - ny * size:.2f}Z")
    return (f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{w}" stroke-linecap="round"/>'
            f'<path d="{head}" fill="{color}"/>')


def icon_flowwing(p: str) -> str:
    body = "M30 80C44 71 62 66 80 66C88 66 94 69 97 75C91 82 81 87 66 87C52 87 40 85 30 80Z"
    tail = "M34 79L12 68L16 75L11 80L17 82L14 89Z"
    streams = ["M74 68C66 50 52 38 33 31", "M66 69C58 56 45 48 26 46", "M58 71C50 62 38 58 21 61"]
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', NIGHT_L, NIGHT_D)}</defs>" + tile(p, NIGHT_L, NIGHT_D)
            + '<g transform="rotate(-12 64 70)">' + "".join(f'<path d="{d}" fill="none" stroke="url(#{p}gold)" stroke-width="5" stroke-linecap="round"/>' for d in streams)
            + "".join(node(x, y, 5.5, NIGHT_D) for x, y in ((33, 31), (26, 46), (21, 61)))
            + f'<g stroke="{GOLD}" stroke-width="3" stroke-linejoin="round">'
            f'<path d="{tail}" fill="#7a4a2c" stroke-width="1.6"/><path d="{body}" fill="#7a4a2c" stroke-width="1.6"/>'
            f'<circle cx="89" cy="70" r="12" fill="{INK}"/><path d="M98 64.5L115 72L98 79Z" fill="{BEAK}"/></g>'
            f'<path d="M99.5 66.5L112.5 72L99.5 77Z" fill="{BEAK}"/>'
            f'<path d="M96 68C94.5 64.5 88.5 64 85 66.5C82 69 81 73 82 76C86.5 76 91.5 74 94.5 71.5C95.8 70.5 96.3 69.2 96 68Z" fill="{YELLOW}"/>'
            f'<circle cx="92.2" cy="68.6" r="2.3" fill="{INK}"/>'
            f'<path d="M48 84L60 81L57 86Z" fill="#f4efe6"/></g>'
            + arrow_line("M84 98H108", (114, 98), (1, 0), GOLD_HI, 3.5, 5))


def icon_puzzle(p: str) -> str:
    left = ("M18 54H64V69C70 66 78 69 78 77C78 85 70 88 64 85V106H18Z")
    right = "M64 54H110V106H64Z"
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', TEAL_L, TEAL_D)}</defs>" + tile(p, TEAL_L, TEAL_D)
            + f'<path d="{right}" fill="{IVORY}"/>'
            + f'<path d="{left}" fill="url(#{p}gold)" stroke="{TEAL_D}" stroke-width="2.5" stroke-linejoin="round"/>'
            + bird("translate(39 16) scale(.5)", outline=GOLD, ow=4, legs=True))


def icon_graph(p: str) -> str:
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', MAROON_L, MAROON_D)}</defs>" + tile(p, MAROON_L, MAROON_D)
            + arrow_line("M28 94L42 80", (46, 76), (1, -1), GOLD, 4, 6)
            + arrow_line("M80 52L94 40", (98, 36.5), (1, -.85), GOLD, 4, 6)
            + arrow_line("M80 76L94 88", (98, 91.5), (1, .85), GOLD, 4, 6)
            + f'<path d="M106 104C106 116 40 118 26 104" fill="none" stroke="{GOLD}" stroke-width="2" stroke-dasharray="3 3" opacity=".7"/>'
            + node(22, 100, 7.5, MAROON_D)
            + "".join(f'<rect x="{x - 9}" y="{y - 9}" width="18" height="18" rx="4.5" fill="url(#{p}gold)" stroke="{MAROON_D}" stroke-width="2.5"/>'
                      for x, y in ((108, 30), (108, 98)))
            + head_disc(p, 62, 62, 22))


def icon_gateway(p: str) -> str:
    arch = "M30 112V84C30 74 40 68 47 64C54 60 61 56 64 48C67 56 74 60 81 64C88 68 98 74 98 84V112"
    lanes = "".join(arrow_line(f"M14 {y}H{104 - (6 if y == 98 else 0)}", (112 - (6 if y == 98 else 0), y), (1, 0),
                               IVORY if y == 98 else GOLD_HI, 3.2, 4.5) for y in (84, 98))
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', INDIGO_L, INDIGO_D)}</defs>" + tile(p, INDIGO_L, INDIGO_D)
            + f'<path d="{arch}Z" fill="{INDIGO_D}" opacity=".55"/>'
            + lanes
            + f'<path d="{arch}" fill="none" stroke="url(#{p}gold)" stroke-width="5" stroke-linejoin="round"/>'
            + f'<rect x="22" y="110" width="84" height="6" rx="2" fill="url(#{p}gold)"/>'
            + bird("translate(42 16) scale(.44)", outline=GOLD, ow=4.4, legs=True))


def icon_circuit(p: str) -> str:
    m = "M22 104V36L64 78L106 36V104"
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', PURPLE_L, PURPLE_D)}</defs>" + tile(p, PURPLE_L, PURPLE_D)
            + f'<path d="{m}" fill="none" stroke="url(#{p}gold)" stroke-width="7" stroke-linejoin="round"/>'
            + f'<path d="M22 64H36M106 64H92M44 58V46M84 58V46" stroke="{GOLD}" stroke-width="3" stroke-linecap="round"/>'
            + "".join(f'<circle cx="{x}" cy="{y}" r="4" fill="{PURPLE_D}" stroke="{GOLD_HI}" stroke-width="2.5"/>'
                      for x, y in ((38, 64), (90, 64), (44, 44), (84, 44)))
            + "".join(f'<rect x="{x - 7}" y="{y - 7}" width="14" height="14" rx="2.5" fill="url(#{p}gold)" stroke="{PURPLE_D}" stroke-width="2"/>'
                      for x, y in ((22, 104), (106, 104), (22, 36), (106, 36)))
            + head_disc(p, 64, 92, 18, ring=3))


def icon_bridge(p: str) -> str:
    spans = [(20, 50.7), (50.7, 77.3), (77.3, 108)]
    arches = "".join(f"M{a} 104Q{(a + b) / 2} 76 {b} 104" for a, b in spans)
    return (f"<defs>{gold_defs(p)}"
            f'<linearGradient id="{p}f" x1="0" y1="0" x2=".35" y2="1"><stop offset="0" stop-color="{GOLD_HI}"/>'
            f'<stop offset=".6" stop-color="{GOLD}"/><stop offset="1" stop-color="#b68a2e"/></linearGradient></defs>'
            + f'<rect x="2" y="2" width="124" height="124" rx="26" fill="url(#{p}f)"/>'
            + f'<rect x="8" y="8" width="112" height="112" rx="21" fill="none" stroke="{INDIGO_D}" stroke-width="1.2" opacity=".4"/>'
            + f'<path d="M20 72H108" stroke="{INDIGO}" stroke-width="7" stroke-linecap="round"/>'
            + f'<path d="{arches}" fill="none" stroke="{INDIGO}" stroke-width="5"/>'
            + f'<path d="M20 72V104M108 72V104" stroke="{INDIGO}" stroke-width="5"/>'
            + f'<path d="M18 114Q30 109 42 114T66 114T90 114T112 114" fill="none" stroke="{INDIGO_L}" stroke-width="2.5" opacity=".7"/>'
            + node(20, 72, 7, GOLD_HI, INDIGO_D) + node(108, 72, 7, GOLD_HI, INDIGO_D)
            + bird("translate(39 30.5) scale(.5)", legs=True))


# Round 3 concepts: not chosen, so not generated (kept here for reference).
ROUND2 = [
    dict(key="flow-wing", name="Flow Wing", icon=icon_flowwing, ink=NIGHT, dark_bg=NIGHT_D, series="integration2",
         why="A myna in flight whose wing is three data streams fanning in from source nodes: movement, speed and data in motion."),
    dict(key="puzzle-link", name="Puzzle Link", icon=icon_puzzle, ink=TEAL, dark_bg=TEAL_D, series="integration2",
         why="Two puzzle pieces lock together, the universal sign for fitting systems together, with the myna perched on the joint."),
    dict(key="workflow-graph", name="Workflow Graph", icon=icon_graph, ink=MAROON, dark_bg=MAROON_D, series="integration2",
         why="A small process graph: a start node feeds the myna, which routes to two targets with a retry loop below - orchestration and routing."),
    dict(key="royal-gateway", name="Royal Gateway", icon=icon_gateway, ink=INDIGO, dark_bg=INDIGO_D, series="integration2",
         why="A Mughal arch becomes an API gateway with traffic lanes flowing through it and the myna as its finial: royal and technical at once."),
    dict(key="circuit-m", name="Circuit M", icon=icon_circuit, ink=PURPLE, dark_bg=PURPLE_D, series="integration2",
         why="The M is drawn as gold circuit traces with pads and vias, and the myna sits at its heart: engineering precision with a regal palette."),
    dict(key="bridge", name="Bridge", icon=icon_bridge, ink=INDIGO, dark_bg=INDIGO_D, series="integration2",
         why="A three-arched stone bridge joins two system nodes over flowing water, with the myna crossing on top; the inverted gold tile stands out in a taskbar."),
]

# ---------------------------------------------------------------- integration series, round 4 (round-2 style:
# one bold integration glyph, myna head medallion at the centre)
def icon_infinity(p: str) -> str:
    loop = ("M64 64C78 42 112 40 112 64C112 88 78 86 64 64"
            "C50 42 16 40 16 64C16 88 50 86 64 64Z")
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', INDIGO_L, INDIGO_D)}</defs>" + tile(p, INDIGO_L, INDIGO_D)
            + f'<path d="{loop}" fill="none" stroke="url(#{p}gold)" stroke-width="9" stroke-linejoin="round"/>'
            + f'<path d="M96 45L105 49.5L96 54Z" fill="{IVORY}"/><path d="M32 74L23 78.5L32 83Z" fill="{IVORY}"/>'
            + head_disc(p, 64, 64, 21))


def icon_orbit(p: str) -> str:
    import math

    def pt(t: float, rot: float) -> tuple[float, float]:
        x, y = 50 * math.cos(math.radians(t)), 19 * math.sin(math.radians(t))
        r = math.radians(rot)
        return 64 + x * math.cos(r) - y * math.sin(r), 64 + x * math.sin(r) + y * math.cos(r)
    nodes = [pt(20, -32), pt(200, -32), pt(130, 32), pt(-60, 32)]
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', TEAL_L, TEAL_D)}</defs>" + tile(p, TEAL_L, TEAL_D)
            + "".join(f'<ellipse cx="64" cy="64" rx="50" ry="19" transform="rotate({a} 64 64)" fill="none" '
                      f'stroke="url(#{p}gold)" stroke-width="4.5"/>' for a in (-32, 32))
            + "".join(node(round(x, 2), round(y, 2), 6, TEAL_D, IVORY if k % 2 else GOLD) for k, (x, y) in enumerate(nodes))
            + head_disc(p, 64, 64, 24))


def icon_mediator(p: str) -> str:
    ins = "".join(f"M20 {y}C34 {y} 30 64 44 64" for y in (30, 64, 98))
    outs = "".join(f"M84 64C98 64 94 {y} 104 {y}" for y in (30, 64, 98))
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', MAROON_L, MAROON_D)}</defs>" + tile(p, MAROON_L, MAROON_D)
            + f'<path d="{ins}{outs}" fill="none" stroke="url(#{p}gold)" stroke-width="4.5"/>'
            + "".join(node(19, y, 6.5, MAROON_D) for y in (30, 64, 98))
            + "".join(f'<rect x="{102}" y="{y - 7.5}" width="15" height="15" rx="3.5" fill="url(#{p}gold)" stroke="{MAROON_D}" stroke-width="2.2"/>'
                      for y in (30, 64, 98))
            + head_disc(p, 64, 64, 24))


def icon_exchange(p: str) -> str:
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', PURPLE_L, PURPLE_D)}</defs>" + tile(p, PURPLE_L, PURPLE_D)
            + arrow_line("M22 30H98", (110, 30), (1, 0), GOLD_HI, 6, 8)
            + arrow_line("M106 98H30", (18, 98), (-1, 0), IVORY, 6, 8)
            + node(20, 30, 6, PURPLE_D) + node(108, 98, 6, PURPLE_D, IVORY)
            + head_disc(p, 64, 64, 25))


def icon_hexnode(p: str) -> str:
    import math
    hexp = lambda r: "M" + "L".join(f"{64 + r * math.cos(math.radians(a)):.2f} {64 + r * math.sin(math.radians(a)):.2f}"
                                    for a in range(-90, 270, 60)) + "Z"
    stubs = [(-90 + 120 * k) for k in range(3)]
    lines = "".join(f"M{64 + 38 * math.cos(math.radians(a)):.2f} {64 + 38 * math.sin(math.radians(a)):.2f}"
                    f"L{64 + 46 * math.cos(math.radians(a)):.2f} {64 + 46 * math.sin(math.radians(a)):.2f}" for a in stubs)
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', NIGHT_L, NIGHT_D)}</defs>" + tile(p, NIGHT_L, NIGHT_D)
            + f'<path d="{hexp(38)}" fill="{NIGHT_L}" stroke="url(#{p}gold)" stroke-width="6" stroke-linejoin="round"/>'
            + f'<path d="{hexp(31)}" fill="none" stroke="{GOLD}" stroke-width="1.2" opacity=".6"/>'
            + f'<path d="{lines}" stroke="url(#{p}gold)" stroke-width="5"/>'
            + "".join(node(round(64 + 47 * math.cos(math.radians(a)), 2), round(64 + 47 * math.sin(math.radians(a)), 2), 6.5, NIGHT_D)
                      for a in stubs)
            + head_disc(p, 64, 64, 22))


def icon_chain(p: str) -> str:
    links = "".join(f'<rect x="-11.5" y="-23" width="23" height="46" rx="11.5" transform="translate({x} {y}) rotate(45)" '
                    f'fill="none" stroke="url(#{p}gold)" stroke-width="8"/>' for x, y in ((40, 88), (88, 40)))
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', EMERALD_L, EMERALD_D)}</defs>" + tile(p, EMERALD_L, EMERALD_D)
            + links + head_disc(p, 64, 64, 22, ring=7))


ROUND4 = [
    dict(key="infinity-loop", name="Infinity Loop", icon=icon_infinity, ink=INDIGO, dark_bg=INDIGO_D, series="integration3",
         why="An endless gold loop with flow arrows, crossing through the myna medallion: continuous integration and always-on data flow."),
    dict(key="orbit", name="Orbit", icon=icon_orbit, ink=TEAL, dark_bg=TEAL_D, series="integration3",
         why="Connected systems orbit the myna on two crossing paths: one platform at the centre of an ecosystem of applications."),
    dict(key="mediator", name="Mediator", icon=icon_mediator, ink=MAROON, dark_bg=MAROON_D, series="integration3",
         why="Three sources fan in to the myna and fan out to three targets: mediation, transformation and routing in a single symmetric mark."),
    dict(key="exchange", name="Exchange", icon=icon_exchange, ink=PURPLE, dark_bg=PURPLE_D, series="integration3",
         why="Opposing request and response arrows pass over and under the myna: APIs and two-way exchange, readable even at 16 px."),
    dict(key="hex-node", name="Hex Node", icon=icon_hexnode, ink=NIGHT, dark_bg=NIGHT_D, series="integration3",
         why="A hexagonal component badge with three connector ports framing the myna: a building block that plugs into anything."),
    dict(key="chain-link", name="Chain Link", icon=icon_chain, ink=EMERALD, dark_bg=EMERALD_D, series="integration3",
         why="The familiar 'link' symbol with the myna medallion as the middle link joining two systems: MINA is the link between them."),
]

# ---------------------------------------------------------------- Orbit, polished (the chosen direction)
def orbit_mark(p: str, light: str, dark: str, *, rx: float = 50, ry: float = 18.5, rots=(-30, 30), crown_on: bool = False,
               small: bool = False) -> str:
    """Polished orbit icon: woven gold orbits, planet nodes and the myna medallion."""
    import math

    def at(t: float, rot: float) -> tuple[float, float]:
        x, y = rx * math.cos(math.radians(t)), ry * math.sin(math.radians(t))
        r = math.radians(rot)
        return 64 + x * math.cos(r) - y * math.sin(r), 64 + x * math.sin(r) + y * math.cos(r)

    def seg(rot: float, t0: float, t1: float) -> str:
        pts = [at(t0 + (t1 - t0) * k / 14, rot) for k in range(15)]
        return "M" + "L".join(f"{x:.2f} {y:.2f}" for x, y in pts)

    def crossing_t(rot: float, side: int) -> float:
        # parameter where this orbit crosses the horizontal axis on the given side (-1 left, 1 right)
        best, bt = 1e9, 0.0
        for k in range(3600):
            t = k / 10
            x, y = at(t, rot)
            if (x - 64) * side > 0 and abs(y - 64) < best:
                best, bt = abs(y - 64), t
        return bt

    sw = 7 if small else 5
    disc_r = 30 if small else 25
    defs = (f"<defs>{gold_defs(p)}"
            f'<radialGradient id="{p}f" cx=".32" cy=".25" r=".95"><stop offset="0" stop-color="{light}"/>'
            f'<stop offset="1" stop-color="{dark}"/></radialGradient>'
            f'<radialGradient id="{p}pl" cx=".35" cy=".3" r=".8"><stop offset="0" stop-color="{GOLD_HI}"/>'
            f'<stop offset="1" stop-color="{GOLD_LO}"/></radialGradient>'
            f'<radialGradient id="{p}iv" cx=".35" cy=".3" r=".8"><stop offset="0" stop-color="#ffffff"/>'
            f'<stop offset="1" stop-color="{SAFFRON}"/></radialGradient></defs>')
    out = [defs, f'<rect x="2" y="2" width="124" height="124" rx="26" fill="url(#{p}f)"/>']
    if not small:
        out.append(f'<rect x="8" y="8" width="112" height="112" rx="21" fill="none" stroke="{GOLD}" stroke-width="1.1" opacity=".45"/>')
    for a in rots:
        out.append(f'<ellipse cx="64" cy="64" rx="{rx}" ry="{ry}" transform="rotate({a} 64 64)" fill="none" '
                   f'stroke="url(#{p}gold)" stroke-width="{sw}"/>')
    if len(rots) == 2 and not small:
        # over/under weave where the two orbits cross left and right of the medallion
        for rot, side in ((rots[0], -1), (rots[1], 1)):
            tc = crossing_t(rot, side)
            d = seg(rot, tc - 9, tc + 9)
            out.append(f'<path d="{d}" fill="none" stroke="{dark}" stroke-width="{sw + 3}"/>')
            out.append(f'<path d="{d}" fill="none" stroke="url(#{p}gold)" stroke-width="{sw}"/>')
    # planet nodes: different sizes give depth; gold and ivory alternate (systems talking to each other)
    if small:
        planets = [(rots[0], 8, 10, "pl"), (rots[1], 188, 9, "iv")]
    elif len(rots) == 2:
        planets = [(rots[0], 8, 7.2, "pl"), (rots[0], 196, 5.4, "iv"), (rots[1], 160, 4.6, "pl"), (rots[1], 338, 5.6, "iv")]
    else:
        planets = [(rots[0], 10, 6.2, "pl"), (rots[1], 190, 5.4, "iv"), (rots[2], 150, 4.8, "pl"), (rots[2], 330, 5, "iv")]
    for rot, t, r, g in planets:
        x, y = at(t, rot)
        out.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{r}" fill="url(#{p}{g})" stroke="{dark}" stroke-width="{1.8 if small else 1.5}"/>')
    out.append(head_disc(p, 64, 64, disc_r, ring=5 if small else 3.8))
    if crown_on:
        out.append(crown(64, 33, 22, 11, f"url(#{p}gold)", dark))
    return "".join(out)


def icon_orbit_polished(p: str) -> str:
    return orbit_mark(p, TEAL_L, TEAL_D)


def icon_orbit_indigo(p: str) -> str:
    return orbit_mark(p, INDIGO_L, INDIGO_D)


def icon_orbit_crown(p: str) -> str:
    return orbit_mark(p, TEAL_L, TEAL_D, crown_on=True)


def icon_orbit_trio(p: str) -> str:
    return orbit_mark(p, TEAL_L, TEAL_D, rx=50, ry=15, rots=(-60, 0, 60))


def icon_orbit_small(p: str) -> str:
    return orbit_mark(p, TEAL_L, TEAL_D, rx=49, ry=19, small=True)


ORBIT = [
    dict(key="orbit-polished", name="Orbit, polished", icon=icon_orbit_polished, ink=TEAL, dark_bg=TEAL_D, series="orbit",
         why="The recommended master: woven gold orbits (over-under at each crossing), planet nodes of different sizes for depth, and a jewel-set myna medallion on a lit teal field."),
    dict(key="orbit-indigo", name="Orbit, royal indigo", icon=icon_orbit_indigo, ink=INDIGO, dark_bg=INDIGO_D, series="orbit",
         why="The same mark in royal indigo and gold, if MINA's brand colour should be blue rather than jewel teal."),
    dict(key="orbit-crown", name="Orbit, crowned", icon=icon_orbit_crown, ink=TEAL, dark_bg=TEAL_D, series="orbit",
         why="Adds a small gold crown above the medallion for an openly royal reading; best for splash screens and the installer."),
    dict(key="orbit-trio", name="Orbit, three paths", icon=icon_orbit_trio, ink=TEAL, dark_bg=TEAL_D, series="orbit",
         why="Three orbits instead of two: busier, more 'ecosystem', and a more balanced, symmetric silhouette."),
    dict(key="orbit-small", name="Orbit, small-size icon", icon=icon_orbit_small, ink=TEAL, dark_bg=TEAL_D, series="orbit",
         why="A simplified companion for 16-32 px (favicon, tray, taskbar): thicker orbits, two large planets, bigger medallion, no inner border."),
]

# ---------------------------------------------------------------- Orbit, new looks (same idea, different styling)
def orbit_pt(t: float, rot: float, rx: float = 50, ry: float = 18.5, cx: float = 64, cy: float = 64) -> tuple[float, float]:
    import math
    x, y = rx * math.cos(math.radians(t)), ry * math.sin(math.radians(t))
    r = math.radians(rot)
    return cx + x * math.cos(r) - y * math.sin(r), cy + x * math.sin(r) + y * math.cos(r)


def orbits(stroke: str, sw: float, rots=(-30, 30), rx: float = 50, ry: float = 18.5, extra: str = "") -> str:
    return "".join(f'<ellipse cx="64" cy="64" rx="{rx}" ry="{ry}" transform="rotate({a} 64 64)" fill="none" '
                   f'stroke="{stroke}" stroke-width="{sw}" {extra}/>' for a in rots)


PLANETS = [(-30, 8, 7), (-30, 196, 5.4), (30, 160, 4.8), (30, 338, 5.8)]


def planets(fills: list[str], ring: str, rw: float = 1.5) -> str:
    out = []
    for k, (rot, t, r) in enumerate(PLANETS):
        x, y = orbit_pt(t, rot)
        out.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{r}" fill="{fills[k % len(fills)]}" stroke="{ring}" stroke-width="{rw}"/>')
    return "".join(out)


def sphere_defs(p: str) -> str:
    return (f'<radialGradient id="{p}pl" cx=".35" cy=".3" r=".8"><stop offset="0" stop-color="{GOLD_HI}"/>'
            f'<stop offset="1" stop-color="{GOLD_LO}"/></radialGradient>'
            f'<radialGradient id="{p}iv" cx=".35" cy=".3" r=".8"><stop offset="0" stop-color="#ffffff"/>'
            f'<stop offset="1" stop-color="{SAFFRON}"/></radialGradient>')


def head_medallion(p: str, r: float, disc: str, ring: str, rw: float, outline: str | None = None) -> str:
    s = r * 0.78 / 38
    tx, ty = 64 - 62 * s + 0.17 * r, 64 - 56.5 * s + 0.21 * r
    return (f'<defs><clipPath id="{p}mc"><circle cx="64" cy="64" r="{r}"/></clipPath></defs>'
            f'<circle cx="64" cy="64" r="{r}" fill="{disc}"/>'
            f'<g clip-path="url(#{p}mc)">' + head(f"translate({tx:.2f} {ty:.2f}) scale({s:.4f})", outline=outline, ow=5) + "</g>"
            f'<circle cx="64" cy="64" r="{r}" fill="none" stroke="{ring}" stroke-width="{rw}"/>')


def icon_orbit_flat(p: str) -> str:
    return ('<rect x="2" y="2" width="124" height="124" rx="26" fill="#ffffff" stroke="#dfe3ec" stroke-width="2"/>'
            + orbits(INDIGO, 5.5)
            + planets([GOLD, INDIGO, GOLD, INDIGO], "#ffffff", 2)
            + head_medallion(p, 25, "#f6edd6", INDIGO, 4.5))


def icon_orbit_ivory(p: str) -> str:
    return (f'<defs>{gold_defs(p)}{sphere_defs(p)}<linearGradient id="{p}f" x1="0" y1="0" x2=".4" y2="1">'
            f'<stop offset="0" stop-color="#fffaf0"/><stop offset="1" stop-color="{SAFFRON}"/></linearGradient>'
            f'<linearGradient id="{p}o" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{INDIGO_L}"/>'
            f'<stop offset="1" stop-color="{INDIGO_D}"/></linearGradient></defs>'
            f'<rect x="2" y="2" width="124" height="124" rx="26" fill="url(#{p}f)"/>'
            f'<rect x="8" y="8" width="112" height="112" rx="21" fill="none" stroke="{GOLD}" stroke-width="1.4"/>'
            + orbits(f"url(#{p}o)", 5.5)
            + planets([f"url(#{p}pl)", INDIGO, f"url(#{p}pl)", INDIGO], "#fffaf0", 1.8)
            + head_medallion(p, 25, INDIGO, f"url(#{p}gold)", 4, outline=GOLD))


def icon_orbit_coin(p: str) -> str:
    import math
    beads = "".join(f'<circle cx="{64 + 58.5 * math.cos(math.radians(a)):.2f}" cy="{64 + 58.5 * math.sin(math.radians(a)):.2f}" r="1.6"/>'
                    for a in range(0, 360, 10))
    return (f"<defs>{gold_defs(p)}{sphere_defs(p)}"
            f'<radialGradient id="{p}f" cx=".4" cy=".35" r=".75"><stop offset="0" stop-color="{INDIGO_L}"/>'
            f'<stop offset="1" stop-color="{INDIGO_D}"/></radialGradient></defs>'
            f'<circle cx="64" cy="64" r="62" fill="url(#{p}gold)"/>'
            f'<g fill="{GOLD_LO}">{beads}</g>'
            f'<circle cx="64" cy="64" r="55" fill="url(#{p}f)" stroke="{GOLD_LO}" stroke-width="1.5"/>'
            + orbits(f"url(#{p}gold)", 4.6, rx=44, ry=16)
            + "".join(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{r}" fill="url(#{p}{g})" stroke="{INDIGO_D}" stroke-width="1.4"/>'
                      for (x, y), r, g in ((orbit_pt(8, -30, 44, 16), 6.2, "pl"), (orbit_pt(196, -30, 44, 16), 5, "iv"),
                                           (orbit_pt(160, 30, 44, 16), 4.6, "pl"), (orbit_pt(338, 30, 44, 16), 5.2, "iv")))
            + head_disc(p, 64, 64, 22))


def icon_orbit_line(p: str) -> str:
    r = 25
    s = r * 0.78 / 38
    tx, ty = 64 - 62 * s + 0.17 * r, 64 - 56.5 * s + 0.21 * r
    return (f"<defs>{field_grad(p + 'f', NIGHT_L, NIGHT_D)}<clipPath id=\"{p}mc\"><circle cx=\"64\" cy=\"64\" r=\"{r}\"/></clipPath></defs>"
            f'<rect x="2" y="2" width="124" height="124" rx="26" fill="url(#{p}f)"/>'
            + orbits(GOLD_HI, 3)
            + "".join(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{rr}" fill="{NIGHT_D}" stroke="{GOLD_HI}" stroke-width="2.6"/>'
                      for (x, y), rr in ((orbit_pt(t, rot), rr) for rot, t, rr in PLANETS))
            + f'<circle cx="64" cy="64" r="{r}" fill="{NIGHT_D}"/>'
            + f'<g clip-path="url(#{p}mc)"><g transform="translate({tx:.2f} {ty:.2f}) scale({s:.4f})">'
              f'<path d="{HEAD}" fill="none" stroke="{GOLD_HI}" stroke-width="{2.6 / s:.2f}" stroke-linejoin="round"/>'
              f'<path d="{HEAD_BEAK}" fill="{BEAK}"/><path d="{HEAD_PATCH}" fill="{YELLOW}"/>'
              f'<circle cx="66.5" cy="38" r="4" fill="{NIGHT_D}"/></g></g>'
            + f'<circle cx="64" cy="64" r="{r}" fill="none" stroke="{GOLD_HI}" stroke-width="3"/>')


def icon_orbit_perched(p: str) -> str:
    back = "M14 84A50 15 -10 0 1 112 66"  # far half of the ring (behind the bird)
    front = "M112 66A50 15 -10 0 1 14 84"  # near half (in front of the bird's feet)
    return (f"<defs>{gold_defs(p)}{sphere_defs(p)}{field_grad(p + 'f', EMERALD_L, EMERALD_D)}</defs>"
            + tile(p, EMERALD_L, EMERALD_D)
            + f'<ellipse cx="64" cy="56" rx="46" ry="13" transform="rotate(22 64 56)" fill="none" stroke="{GOLD}" stroke-width="3" opacity=".55"/>'
            + f'<path d="{back}" fill="none" stroke="url(#{p}gold)" stroke-width="5.5"/>'
            + bird("translate(31 14) scale(.66)", outline=GOLD, ow=3.6, legs=True)
            + f'<path d="{front}" fill="none" stroke="url(#{p}gold)" stroke-width="5.5"/>'
            + f'<circle cx="14" cy="84" r="6.5" fill="url(#{p}pl)" stroke="{EMERALD_D}" stroke-width="1.6"/>'
            + f'<circle cx="112" cy="66" r="5.5" fill="url(#{p}iv)" stroke="{EMERALD_D}" stroke-width="1.6"/>'
            + f'<circle cx="99" cy="30" r="4.5" fill="url(#{p}pl)" stroke="{EMERALD_D}" stroke-width="1.4"/>')


def icon_orbit_modern(p: str) -> str:
    return (f'<defs><linearGradient id="{p}f" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#4b2fb0"/>'
            f'<stop offset=".55" stop-color="#2156c4"/><stop offset="1" stop-color="#0f9c9a"/></linearGradient></defs>'
            f'<rect x="2" y="2" width="124" height="124" rx="28" fill="url(#{p}f)"/>'
            + orbits("#ffffff", 5, extra='opacity=".95"')
            + planets(["#ffd36a", "#ffffff", "#ffd36a", "#ffffff"], "#2a3fb5", 2)
            + head_medallion(p, 25, "#ffffff", "#ffd36a", 4))


def icon_orbit_jaali(p: str) -> str:
    return (f"<defs>{gold_defs(p)}{sphere_defs(p)}"
            f'<radialGradient id="{p}f" cx=".35" cy=".3" r=".95"><stop offset="0" stop-color="{MAROON_L}"/>'
            f'<stop offset="1" stop-color="{MAROON_D}"/></radialGradient>'
            f'<pattern id="{p}j" width="10" height="10" patternUnits="userSpaceOnUse">'
            f'<path d="M5 0L10 5L5 10L0 5Z" fill="none" stroke="{GOLD_HI}" stroke-width=".7"/>'
            f'<circle cx="5" cy="5" r=".9" fill="{GOLD_HI}"/></pattern></defs>'
            f'<rect x="2" y="2" width="124" height="124" rx="26" fill="url(#{p}f)"/>'
            f'<rect x="2" y="2" width="124" height="124" rx="26" fill="url(#{p}j)" opacity=".16"/>'
            f'<rect x="7" y="7" width="114" height="114" rx="21" fill="none" stroke="url(#{p}gold)" stroke-width="2"/>'
            + orbits(f"url(#{p}gold)", 5)
            + planets([f"url(#{p}pl)", f"url(#{p}iv)"], MAROON_D)
            + head_disc(p, 64, 64, 25, ring=4))


ORBIT2 = [
    dict(key="orbit-flat", name="Orbit, flat", icon=icon_orbit_flat, ink=INDIGO, dark_bg=INDIGO_D, series="orbit2",
         why="Flat and minimal: white tile, solid indigo orbits and flat gold nodes. The cleanest look, prints in two colours and suits a modern web console."),
    dict(key="orbit-ivory", name="Orbit, ivory", icon=icon_orbit_ivory, ink=INDIGO, dark_bg=INDIGO_D, series="orbit2",
         why="Inverted palette: an ivory tile with a gold border, indigo orbits and an indigo medallion. Elegant and light, like a royal invitation card."),
    dict(key="orbit-coin", name="Orbit, royal coin", icon=icon_orbit_coin, ink=INDIGO, dark_bg=INDIGO_D, series="orbit2",
         why="A round gold coin (mohur) with a beaded rim and the orbits struck inside. The most regal; a circle instead of a square app tile."),
    dict(key="orbit-line", name="Orbit, line art", icon=icon_orbit_line, ink=NIGHT, dark_bg=NIGHT_D, series="orbit2",
         why="Monoline gold drawing on midnight blue, with the yellow beak and eye patch as the only fills. Light, technical and premium."),
    dict(key="orbit-perched", name="Orbit, perched myna", icon=icon_orbit_perched, ink=EMERALD, dark_bg=EMERALD_D, series="orbit2",
         why="The whole myna stands on an orbit ring, with the ring passing in front of its feet. More character and storytelling; best at medium and large sizes."),
    dict(key="orbit-modern", name="Orbit, modern gradient", icon=icon_orbit_modern, ink=PURPLE, dark_bg=PURPLE_D, series="orbit2",
         why="A vivid violet-to-teal gradient with white orbits: a contemporary SaaS look. The least royal of the set, for comparison."),
    dict(key="orbit-jaali", name="Orbit, jaali", icon=icon_orbit_jaali, ink=MAROON, dark_bg=MAROON_D, series="orbit2",
         why="Maroon field with a faint Mughal jaali lattice and a gold frame behind the orbits: Indian craft texture with the same clear mark on top."),
]

# ---------------------------------------------------------------- fresh directions (no orbit): the myna itself carries the idea
def icon_constellation(p: str) -> str:
    outline = [(86, 38), (74, 26), (60, 30), (57, 45), (44, 58), (22, 90), (31, 95), (47, 80), (64, 79), (80, 65), (87, 51)]
    inner = [((57, 45), (80, 65)), ((44, 58), (64, 79)), ((60, 30), (87, 51)), ((57, 45), (47, 80)), ((44, 58), (47, 80))]
    poly = "M" + "L".join(f"{x} {y}" for x, y in outline) + "Z"
    edges = "".join(f"M{a[0]} {a[1]}L{b[0]} {b[1]}" for a, b in inner)
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', NIGHT_L, NIGHT_D)}</defs>" + tile(p, NIGHT_L, NIGHT_D)
            + f'<path d="M30 100H112" stroke="{GOLD}" stroke-width="3" stroke-linecap="round"/>'
            + node(30, 100, 4.2, NIGHT_D) + node(112, 100, 4.2, NIGHT_D)
            + f'<path d="M58 79L56 99M66 78L68 99" stroke="{YELLOW}" stroke-width="2.6" stroke-linecap="round"/>'
            + f'<path d="{poly}" fill="#2a1f3f" stroke="url(#{p}gold)" stroke-width="2.6" stroke-linejoin="round"/>'
            + f'<path d="M86 38L74 26L60 30L57 45L66 47L80 44Z" fill="{INK}"/>'
            + f'<path d="{edges}" stroke="{GOLD}" stroke-width="1.5" opacity=".8"/>'
            + f'<path d="M86 38L106 45L87 51Z" fill="{BEAK}"/>'
            + f'<path d="M82 36C80 32 74 32 71 35C68 38 68 42 69 44C73 44 78 42 81 40C82 39 82.5 37.5 82 36Z" fill="{YELLOW}"/>'
            + f'<circle cx="78.5" cy="36.5" r="2.2" fill="{INK}"/>'
            + "".join(f'<circle cx="{x}" cy="{y}" r="2.6" fill="{GOLD_HI}" stroke="{NIGHT_D}" stroke-width="1"/>'
                      for x, y in outline if (x, y) != (86, 38)))


def icon_twin(p: str) -> str:
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', MAROON_L, MAROON_D)}</defs>" + tile(p, MAROON_L, MAROON_D)
            + f'<path d="M14 72Q64 62 114 72" fill="none" stroke="url(#{p}gold)" stroke-width="4" stroke-linecap="round"/>'
            + f'<path d="M22 84Q64 76 106 84" fill="none" stroke="{GOLD}" stroke-width="1.6" stroke-dasharray="3 3" opacity=".7"/>'
            + node(14, 72, 5, MAROON_D) + node(114, 72, 5, MAROON_D)
            + bird("translate(6 31) scale(.5)", outline=GOLD, ow=4.2, legs=True)
            + bird("translate(122 31) scale(-.5 .5)", outline=GOLD, ow=4.2, legs=True)
            + f'<path d="M64 41L69.5 47.5L64 54L58.5 47.5Z" fill="url(#{p}gold)" stroke="{MAROON_D}" stroke-width="1.2"/>'
            + f'<path d="M64 33V37M64 58V62M53 47.5H56M72 47.5H75" stroke="{GOLD_HI}" stroke-width="1.8" stroke-linecap="round"/>'
            + crown(64, 24, 14, 8, f"url(#{p}gold)", MAROON_D))


def icon_talking(p: str) -> str:
    bubble = "M30 10H98C110 10 120 20 120 32V80C120 92 110 102 98 102H44L20 120L26 100C16 96 8 88 8 78V32C8 20 18 10 30 10Z"
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', INDIGO_L, INDIGO_D)}"
            f'<clipPath id="{p}bc"><path d="{bubble}"/></clipPath></defs>'
            + f'<path d="{bubble}" fill="url(#{p}f)"/>'
            + f'<g clip-path="url(#{p}bc)">' + head("translate(-2 30) scale(.7)", outline=GOLD, ow=4.5) + "</g>"
            + f'<g fill="none" stroke="url(#{p}gold)" stroke-width="5" stroke-linecap="round" stroke-linejoin="round">'
              f'<path d="M84 50L76 61L84 72"/><path d="M98 46L92 76"/><path d="M106 50L114 61L106 72"/></g>'
            + f'<path d="{bubble}" fill="none" stroke="url(#{p}gold)" stroke-width="4" stroke-linejoin="round"/>')


def icon_connector(p: str) -> str:
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', TEAL_L, TEAL_D)}</defs>" + tile(p, TEAL_L, TEAL_D)
            + f'<path d="M40 62C40 98 58 102 80 102" fill="none" stroke="{TEAL_D}" stroke-width="13" stroke-linecap="round"/>'
            + f'<path d="M40 62C40 98 58 102 80 102" fill="none" stroke="url(#{p}gold)" stroke-width="8" stroke-linecap="round"/>'
            + f'<rect x="78" y="91" width="20" height="22" rx="4" fill="url(#{p}gold)" stroke="{TEAL_D}" stroke-width="2"/>'
            + f'<path d="M98 96.5H110M98 107.5H110" stroke="{GOLD_HI}" stroke-width="4" stroke-linecap="round"/>'
            + f'<path d="M83 98H93M83 106H93" stroke="{TEAL_D}" stroke-width="1.6" opacity=".6"/>'
            + head("translate(8 4) scale(.64)", outline=GOLD, ow=4.5)
            + f'<path d="M84 22a14 14 0 0 1 0 28M90 14a24 24 0 0 1 0 44" fill="none" stroke="{GOLD}" stroke-width="3" stroke-linecap="round" opacity=".85"/>')


def icon_winged_m(p: str) -> str:
    wing = "M16 98L30 32L64 74L98 32L112 98"
    inner = "M26 92L35 50L64 86L93 50L102 92"
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', INDIGO_L, INDIGO_D)}</defs>" + tile(p, INDIGO_L, INDIGO_D)
            + f'<path d="{inner}" fill="none" stroke="{GOLD}" stroke-width="2" opacity=".55" stroke-linejoin="round"/>'
            + f'<path d="{wing}" fill="none" stroke="url(#{p}gold)" stroke-width="8" stroke-linejoin="round" stroke-linecap="round"/>'
            + "".join(node(x, y, 6.5, INDIGO_D) for x, y in ((30, 32), (98, 32), (16, 98), (112, 98)))
            # front-facing myna at the heart of the M
            + f'<g stroke="{GOLD}" stroke-width="2.6">'
              f'<ellipse cx="64" cy="86" rx="11" ry="16" fill="{BROWN}"/><circle cx="64" cy="60" r="14" fill="{INK}"/></g>'
            + f'<ellipse cx="64" cy="86" rx="11" ry="16" fill="{BROWN}"/><circle cx="64" cy="60" r="14" fill="{INK}"/>'
            + f'<path d="M64 95L60 100H68Z" fill="#f4efe6" opacity=".9"/>'
            + f'<path d="M53 57C53 52 58 51 60 54C61 56 60 60 57 61C55 62 53 60 53 57ZM75 57C75 52 70 51 68 54C67 56 68 60 71 61C73 62 75 60 75 57Z" fill="{YELLOW}"/>'
            + f'<circle cx="57.5" cy="56.5" r="1.9" fill="{INK}"/><circle cx="70.5" cy="56.5" r="1.9" fill="{INK}"/>'
            + f'<path d="M60 63L68 63L64 74Z" fill="{BEAK}"/>'
            + f'<path d="M58 101L56 108M70 101L72 108" stroke="{YELLOW}" stroke-width="2.4" stroke-linecap="round"/>')


FRESH = [
    dict(key="constellation-myna", name="Constellation Myna", icon=icon_constellation, ink=NIGHT, dark_bg=NIGHT_D, series="fresh",
         why="The myna drawn as a network: its outline is made of connected nodes and edges, perched on a data bus. The bird is the integration graph."),
    dict(key="twin-mynas", name="Twin Mynas", icon=icon_twin, ink=MAROON, dark_bg=MAROON_D, series="fresh",
         why="Two mynas face each other like a royal crest, exchanging a gold data spark beneath a small crown: two systems in conversation on a shared bus."),
    dict(key="talking-myna", name="Talking Myna", icon=icon_talking, ink=INDIGO, dark_bg=INDIGO_D, series="fresh",
         why="The myna is famous as a talking bird; here it speaks code (</>) from a speech bubble. MINA translates and passes messages between systems."),
    dict(key="connector-myna", name="Connector Myna", icon=icon_connector, ink=TEAL, dark_bg=TEAL_D, series="fresh",
         why="The myna's neck becomes a gold cable ending in a connector plug, with signal arcs from its beak: MINA plugs into any system."),
    dict(key="winged-m", name="Winged M", icon=icon_winged_m, ink=INDIGO, dark_bg=INDIGO_D, series="fresh",
         why="A front-facing myna spreads its wings into the letter M; the wing tips and feet are connection nodes. Name, bird and network in one mark."),
]

# ORBIT2 / ORBIT were not chosen (too close to the atom-style logo look); kept for reference, not generated.
# ---------------------------------------------------------------- different design languages
M_GLYPH = ["M10 0H17V100H10Z", "M10 0H27L66 100H55Z", "M55 100H63L104 0H97Z", "M97 0H114V100H97Z",
           "M0 0H27V4.5H0Z", "M1 95.5H26V100H1Z", "M90 0H124V4.5H90Z", "M88 95.5H124V100H88Z"]
A_GLYPH = ["M52 0H59L15 100H8Z", "M52 0H64L108 100H91Z", "M0 95.5H25V100H0Z", "M82 95.5H116V100H82Z"]


def glyph_gold(p: str) -> str:
    return (f'<linearGradient id="{p}gg" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="0" y2="100">'
            f'<stop offset="0" stop-color="{GOLD_HI}"/><stop offset=".6" stop-color="{GOLD}"/>'
            f'<stop offset="1" stop-color="{GOLD_LO}"/></linearGradient>')


def icon_geometric(p: str) -> str:
    paper = "#f6efdf"
    return (f'<rect x="2" y="2" width="124" height="124" rx="26" fill="{paper}"/>'
            f'<rect x="2" y="2" width="124" height="124" rx="26" fill="none" stroke="{INDIGO}" stroke-width="3"/>'
            f'<g fill="{INK}"><circle cx="54" cy="80" r="30"/><circle cx="78" cy="50" r="20"/>'
            f'<path d="M32 98L14 114L44 108Z"/></g>'
            f'<path d="M94 42L117 51L94 59Z" fill="{BEAK}"/>'
            f'<circle cx="83" cy="46" r="8" fill="{YELLOW}"/><circle cx="85.5" cy="45" r="3.3" fill="{INK}"/>'
            f'<path d="M22 86C40 70 60 98 86 79" fill="none" stroke="{paper}" stroke-width="6" stroke-linecap="round"/>'
            f'<path d="M22 86C40 70 60 98 86 79" fill="none" stroke="{GOLD}" stroke-width="2.5" stroke-linecap="round"/>'
            f'<circle cx="22" cy="86" r="6" fill="{GOLD}" stroke="{paper}" stroke-width="2"/>'
            f'<circle cx="86" cy="79" r="6" fill="{GOLD}" stroke="{paper}" stroke-width="2"/>')


def icon_jewel_blocks(p: str) -> str:
    jewels = {"sa": ("#3550c8", "#1a2a7a"), "em": ("#1d7a57", "#0b3d2c"), "ru": ("#b02446", "#5e0f22")}
    grads = "".join(f'<linearGradient id="{p}{k}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{a}"/>'
                    f'<stop offset="1" stop-color="{b}"/></linearGradient>' for k, (a, b) in jewels.items())
    blocks = [(14, 14, f"url(#{p}sa)"), (68, 14, f"url(#{p}gold)"), (14, 68, f"url(#{p}em)"), (68, 68, f"url(#{p}ru)")]
    return (f"<defs>{gold_defs(p)}{grads}<clipPath id=\"{p}tr\"><rect x=\"68\" y=\"14\" width=\"46\" height=\"46\" rx=\"12\"/></clipPath></defs>"
            f'<rect x="2" y="2" width="124" height="124" rx="26" fill="{NIGHT_D}"/>'
            + "".join(f'<rect x="{x}" y="{y}" width="46" height="46" rx="12" fill="{f}"/>' for x, y, f in blocks)
            + f'<g fill="url(#{p}gold)" stroke="{NIGHT_D}" stroke-width="1.5">'
              f'<rect x="54" y="31" width="20" height="12" rx="6"/><rect x="54" y="85" width="20" height="12" rx="6"/>'
              f'<rect x="31" y="54" width="12" height="20" rx="6"/><rect x="85" y="54" width="12" height="20" rx="6"/></g>'
            + f'<g clip-path="url(#{p}tr)">' + head("translate(62 20) scale(.52)") + "</g>"
            # small ivory glyphs: code, data store, cloud
            + f'<g fill="none" stroke="{IVORY}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">'
              f'<path d="M30 30L24 37L30 44M42 30L48 37L42 44M38 28L34 46"/>'
              f'<ellipse cx="37" cy="83" rx="10" ry="4"/><path d="M27 83V97C27 102 47 102 47 97V83"/>'
              f'<path d="M80 99H101C106 99 108 95 106 92C105 89 101 88 99 89C98 84 93 82 89 84C86 85 84 88 84 90C80 90 78 93 78 95C78 97 79 99 80 99Z"/></g>')


def icon_lettermark(p: str) -> str:
    s, tx, ty = .7, 20.6, 36
    return (f"<defs>{gold_defs(p)}{glyph_gold(p)}{field_grad(p + 'f', INDIGO_L, INDIGO_D)}</defs>" + tile(p, INDIGO_L, INDIGO_D)
            + f'<g transform="translate({tx} {ty}) scale({s})" fill="url(#{p}gg)">' + "".join(f'<path d="{d}"/>' for d in M_GLYPH) + "</g>"
            + f'<path d="M14 114H114" stroke="{GOLD}" stroke-width="2"/>'
            + node(14, 114, 4.5, INDIGO_D) + node(64, 114, 4.5, INDIGO_D) + node(114, 114, 4.5, INDIGO_D)
            + f'<path d="M62 106V114" stroke="{GOLD}" stroke-width="2"/>'
            + bird("translate(76 8.5) scale(.36)", outline=GOLD, ow=5, legs=True))


def icon_ribbon(p: str) -> str:
    ribbon = ("M16 104C34 92 42 74 50 58C58 42 66 30 80 30C90 30 96 36 96 44C96 56 88 66 74 72"
              "C60 78 54 90 64 98C74 106 90 100 90 90C90 82 80 80 76 88C72 98 92 108 114 104")
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', MAROON_L, MAROON_D)}</defs>" + tile(p, MAROON_L, MAROON_D)
            + f'<circle cx="82" cy="43" r="12" fill="{INK}"/>'
            + f'<path d="{ribbon}" fill="none" stroke="url(#{p}gold)" stroke-width="7" stroke-linecap="round" stroke-linejoin="round"/>'
            + f'<path d="M95 37L115 44L95 50Z" fill="{BEAK}"/>'
            + f'<path d="M88 40C86.5 36 81 35.5 78 38C75.5 40.5 75 44 76 46.5C80 46.5 84.5 45 87 43C88 42 88.3 41 88 40Z" fill="{YELLOW}"/>'
            + f'<circle cx="85" cy="40.5" r="2.2" fill="{INK}"/>'
            + node(16, 104, 5.5, MAROON_D) + node(114, 104, 5.5, MAROON_D))


def icon_crowned_a(p: str) -> str:
    s, tx, ty = .78, 18.8, 40
    bar_y = ty + 64.75 * s
    return (f"<defs>{gold_defs(p)}{glyph_gold(p)}{field_grad(p + 'f', TEAL_L, TEAL_D)}</defs>" + tile(p, TEAL_L, TEAL_D)
            + f'<g transform="translate({tx} {ty}) scale({s})" fill="url(#{p}gg)">' + "".join(f'<path d="{d}"/>' for d in A_GLYPH) + "</g>"
            + f'<path d="M14 {bar_y:.1f}H114" stroke="{GOLD}" stroke-width="5"/>'
            + node(14, round(bar_y, 1), 6, TEAL_D) + node(64, round(bar_y, 1), 5, TEAL_D, IVORY) + node(114, round(bar_y, 1), 6, TEAL_D)
            + bird("translate(43.5 11.5) scale(.38)", outline=GOLD, ow=5, legs=True))


STYLES = [
    dict(key="geometric-myna", name="Geometric Myna (flat)", icon=icon_geometric, ink=INDIGO, dark_bg=INDIGO_D, series="styles",
         why="Style: flat geometric. The myna is built from two circles and two triangles, with one gold data line running through it. No gradients; works in print, on merchandise and in one colour."),
    dict(key="jewel-blocks", name="Jewel Blocks (modular)", icon=icon_jewel_blocks, ink=NIGHT, dark_bg=NIGHT_D, series="styles",
         why="Style: modular SaaS. Four sapphire, gold, emerald and ruby blocks (code, myna, data store, cloud) joined by gold connectors: royal jewels as integration components."),
    dict(key="royal-lettermark", name="Royal Lettermark (M)", icon=icon_lettermark, ink=INDIGO, dark_bg=INDIGO_D, series="styles",
         why="Style: typographic. A large engraved serif M in gold, a small myna perched on its top serif and a connector bus beneath: the name leads, the bird signs it."),
    dict(key="ribbon-myna", name="Ribbon Myna (calligraphic)", icon=icon_ribbon, ink=MAROON, dark_bg=MAROON_D, series="styles",
         why="Style: one-stroke calligraphy. A single gold ribbon draws the myna's back, head and breast, loops once and flows out to the next node: one continuous flow."),
    dict(key="crowned-a", name="Connected A (wordmark-led)", icon=icon_crowned_a, ink=TEAL, dark_bg=TEAL_D, series="styles",
         why="Style: wordmark-led. The A of MINA has its crossbar extended into a connector with three nodes, and the myna perches on the apex. Pairs naturally with the full MINA wordmark."),
]

# FRESH (round 5) was not chosen; kept for reference, not generated.
# ---------------------------------------------------------------- flying myna, wings spread
# Side view, facing right (128 box). In flight the myna shows white wing patches and a white-tipped tail.
FLY_BODY = "M28 76C42 67 62 62 80 62C87 62 92 65 94 69C88 75 73 81 56 82C44 83 34 81 28 76Z"
FLY_TAIL = "M33 73L12 66L10 75L14 84L34 79Z"
FLY_TAIL_TIP = "M12 66L10 75L14 84L18 82.5L15 75L16.5 67.5Z"
FLY_BEAK = "M96 57L113 63L96 68Z"
FLY_PATCH = "M93 58C92 55 87 54.5 84.5 56.5C82.5 58.5 82 61.5 83 64C86.5 64 90.5 62.5 92.5 60.5C93.2 59.8 93.3 58.8 93 58Z"
FLY_WING_NEAR = ("M66 64C72 48 78 26 70 8L62 18L64 22L54 28L58 31L48 38L53 40L44 48L50 50L46 58L58 66Z")
FLY_WING_NEAR_PATCH = "M58 25L66 15.5L69 23L61 30Z"
FLY_WING_FAR = "M60 64C56 46 46 30 30 18L35 29L28 30L38 40L32 42L44 52L46 62Z"


def flyer_side(outline: str | None = None, ow: float = 3.2, flat: bool = False, down: bool = False) -> str:
    near = f'<g transform="translate(0 132) scale(1 -1)">' if down else "<g>"
    parts_outline = [FLY_WING_FAR, FLY_TAIL, FLY_BODY, FLY_BEAK]
    out = []
    if outline:
        out.append(f'<g fill="{outline}" stroke="{outline}" stroke-width="{ow}" stroke-linejoin="round">'
                   + "".join(f'<path d="{d}"/>' for d in parts_outline)
                   + f'<circle cx="88" cy="61" r="10.5"/>{near}<path d="{FLY_WING_NEAR}"/></g></g>')
    body = INK if flat else BROWN
    out.append(f'<path d="{FLY_WING_FAR}" fill="{"#2a2a33" if flat else "#2b190f"}"/>')
    out.append(f'<path d="{FLY_TAIL}" fill="{INK if flat else "#24160d"}"/><path d="{FLY_TAIL_TIP}" fill="#f4efe6"/>')
    out.append(f'<path d="{FLY_BODY}" fill="{body}"/>')
    out.append(f'<path d="M72 63C80 61 88 61 93 67C86 72 78 74 70 74Z" fill="{INK}"/>')  # black hood into the breast
    out.append(f'<circle cx="88" cy="61" r="10.5" fill="{INK}"/>')
    out.append(f'{near}<path d="{FLY_WING_NEAR}" fill="{INK if flat else "#3a2416"}"/>'
               f'<path d="{FLY_WING_NEAR_PATCH}" fill="#f4efe6"/></g>')
    out.append(f'<path d="{FLY_BEAK}" fill="{BEAK}"/><path d="{FLY_PATCH}" fill="{YELLOW}"/>')
    out.append(f'<circle cx="90.5" cy="58.8" r="2" fill="{INK}"/>')
    return "".join(out)


# Heraldic front view: wings fully spread, head turned in profile to the right.
SPREAD_WING = ("M58 62C48 50 31 35 12 22L16 32L9 35L18 42L11 47L21 52L16 57L29 62L26 67L39 70L49 74L58 76Z")
SPREAD_WING_PATCH = "M16.5 33L27 38.5L23.5 51L14.5 46Z"
SPREAD_TAIL = "M56 88L50 107L58 104.5L64 109L70 104.5L78 107L72 88Z"
SPREAD_TAIL_TIP = "M50 107L58 104.5L64 109L70 104.5L78 107L76.8 102.5L70 100.5L64 104.5L58 100.5L51.2 102.5Z"


def flyer_spread(outline: str | None = None, ow: float = 3.4, solid: str | None = None) -> str:
    mirror = 'transform="translate(128 0) scale(-1 1)"'
    out = []
    if outline:
        out.append(f'<g fill="{outline}" stroke="{outline}" stroke-width="{ow}" stroke-linejoin="round">'
                   f'<path d="{SPREAD_WING}"/><path d="{SPREAD_WING}" {mirror}/><path d="{SPREAD_TAIL}"/>'
                   f'<ellipse cx="64" cy="72" rx="10" ry="19"/><circle cx="64" cy="48" r="11"/><path d="M72 43.5L89 49L72 54.5Z"/></g>')
    wing = solid or "#2e1c12"
    out.append(f'<path d="{SPREAD_WING}" fill="{wing}"/><path d="{SPREAD_WING}" fill="{wing}" {mirror}/>')
    if not solid:
        out.append(f'<path d="{SPREAD_WING_PATCH}" fill="#f4efe6"/><path d="{SPREAD_WING_PATCH}" fill="#f4efe6" {mirror}/>')
    out.append(f'<path d="{SPREAD_TAIL}" fill="{solid or "#24160d"}"/>')
    if not solid:
        out.append(f'<path d="{SPREAD_TAIL_TIP}" fill="#f4efe6"/>')
    out.append(f'<ellipse cx="64" cy="72" rx="10" ry="19" fill="{solid or BROWN}"/>')
    out.append(f'<circle cx="64" cy="48" r="11" fill="{solid or INK}"/>')
    out.append(f'<path d="M72 43.5L89 49L72 54.5Z" fill="{BEAK}"/>')
    out.append(f'<path d="M71 45.5C70 42.5 65 42 62.5 44C60.5 46 60 49 61 51.5C64.5 51.5 68.5 50 70.5 48C71.2 47.3 71.3 46.3 71 45.5Z" fill="{YELLOW}"/>')
    out.append(f'<circle cx="68.3" cy="46.3" r="2" fill="{INK}"/>')
    return "".join(out)


def icon_fly_royal(p: str) -> str:
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', INDIGO_L, INDIGO_D)}</defs>" + tile(p, INDIGO_L, INDIGO_D)
            + f'<path d="M12 22Q64 2 116 22" fill="none" stroke="{GOLD}" stroke-width="2.4" stroke-dasharray="1 4.5" stroke-linecap="round"/>'
            + flyer_spread(outline=GOLD)
            + crown(64, 35, 12, 7, f"url(#{p}gold)", INDIGO_D)
            + node(12, 22, 5.5, INDIGO_D) + node(116, 22, 5.5, INDIGO_D) + node(64, 115, 4.5, INDIGO_D))


def icon_fly_gold(p: str) -> str:
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', NIGHT_L, NIGHT_D)}</defs>" + tile(p, NIGHT_L, NIGHT_D)
            + f'<path d="M12 22Q64 2 116 22" fill="none" stroke="{IVORY}" stroke-width="2" opacity=".75"/>'
            + flyer_spread(solid=f"url(#{p}gold)")
            + f'<circle cx="64" cy="48" r="11" fill="{INK}"/>'
            + f'<path d="M72 43.5L89 49L72 54.5Z" fill="{BEAK}"/>'
            + f'<path d="M71 45.5C70 42.5 65 42 62.5 44C60.5 46 60 49 61 51.5C64.5 51.5 68.5 50 70.5 48C71.2 47.3 71.3 46.3 71 45.5Z" fill="{YELLOW}"/>'
            + f'<circle cx="68.3" cy="46.3" r="2" fill="{INK}"/>'
            + node(12, 22, 5.5, NIGHT_D, IVORY) + node(116, 22, 5.5, NIGHT_D, IVORY))


def icon_fly_side(p: str) -> str:
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', TEAL_L, TEAL_D)}</defs>" + tile(p, TEAL_L, TEAL_D)
            + f'<path d="M16 112C28 112 28 96 34 90" fill="none" stroke="{GOLD}" stroke-width="2.6" stroke-dasharray="4 4" stroke-linecap="round"/>'
            + node(16, 112, 5.5, TEAL_D)
            + '<g transform="translate(4 8)">' + flyer_side(outline=GOLD) + "</g>")


def icon_fly_messenger(p: str) -> str:
    return (f"<defs>{gold_defs(p)}{field_grad(p + 'f', MAROON_L, MAROON_D)}</defs>" + tile(p, MAROON_L, MAROON_D)
            + f'<path d="M22 106C34 74 54 60 70 56M94 50C104 50 110 58 108 70" fill="none" stroke="{GOLD}" stroke-width="2.4" stroke-dasharray="4 4" stroke-linecap="round"/>'
            + f'<rect x="13" y="98" width="18" height="18" rx="4.5" fill="url(#{p}gold)" stroke="{MAROON_D}" stroke-width="2"/>'
            + f'<rect x="99" y="74" width="18" height="18" rx="4.5" fill="{IVORY}" stroke="{MAROON_D}" stroke-width="2"/>'
            + '<g transform="translate(6 -4) scale(.84)">' + flyer_side(outline=GOLD, ow=3.6, down=True)
            + f'<path d="M113 56L119 62.5L113 69L107 62.5Z" fill="url(#{p}gold)" stroke="{MAROON_D}" stroke-width="1.4"/></g>')


def icon_fly_flat(p: str) -> str:
    paper = "#f6efdf"
    return (f'<rect x="2" y="2" width="124" height="124" rx="26" fill="{paper}"/>'
            f'<rect x="2" y="2" width="124" height="124" rx="26" fill="none" stroke="{INDIGO}" stroke-width="3"/>'
            f'<path d="M14 104C40 104 34 86 46 86" fill="none" stroke="{GOLD}" stroke-width="3.5" stroke-linecap="round"/>'
            f'<circle cx="14" cy="104" r="6" fill="{GOLD}" stroke="{paper}" stroke-width="2"/>'
            + '<g transform="translate(6 6)">' + flyer_side(flat=True) + "</g>")


FLYING = [
    dict(key="fly-royal-spread", name="Royal Spread", icon=icon_fly_royal, ink=INDIGO, dark_bg=INDIGO_D, series="flying",
         why="Heraldic pose: wings fully spread with the white wing patches showing, head turned in profile under a small crown; the wing tips are nodes joined by an arc."),
    dict(key="fly-gold-silhouette", name="Gold Silhouette", icon=icon_fly_gold, ink=NIGHT, dark_bg=NIGHT_D, series="flying",
         why="The same spread-wing emblem cast in solid gold on midnight blue, with only the head in colour. Bold, regal and easy to emboss or print in one colour."),
    dict(key="fly-in-flight", name="In Flight", icon=icon_fly_side, ink=TEAL, dark_bg=TEAL_D, series="flying",
         why="A myna seen from the side with both wings raised mid-beat, taking off from a node along a dotted flight path: movement and data on its way."),
    dict(key="fly-messenger", name="Messenger", icon=icon_fly_messenger, ink=MAROON, dark_bg=MAROON_D, series="flying",
         why="On the downstroke, the myna carries a gold message from a source system to a target system along a dotted route: integration as delivery."),
    dict(key="fly-flat", name="Flat Flight", icon=icon_fly_flat, ink=INDIGO, dark_bg=INDIGO_D, series="flying",
         why="The side-view flying myna in flat black, yellow and white on ivory, lifting off a gold data line. The cleanest, most modern of the flying set."),
]

# ---------------------------------------------------------------- royal emblem: refined spread-wing myna (drawn in a 200 box)
EM_WING = ("M88 84C72 64 52 46 32 36Q24 40 20 48Q26 49 30 52Q20 56 16 64Q22 66 28 68Q18 72 16 80Q22 82 30 84"
           "Q22 89 22 96Q30 96 38 98Q32 104 34 110Q42 108 50 110Q48 116 52 120Q58 116 66 118Q66 122 70 124Q78 120 84 118L90 112Z")
EM_WING_COVERT = "M88 84C72 64 52 46 32 36L46 56C60 66 74 80 88 98Z"
EM_BODY = "M100 70C110 70 114 84 114 100C114 116 108 128 100 134C92 128 86 116 86 100C86 84 90 70 100 70Z"
EM_HOOD = "M100 70C108 70 113 78 114 88C108 92 92 92 86 88C87 78 92 70 100 70Z"
EM_TAIL = "M94 128L86 160Q93 156 100 164Q107 156 114 160L106 128Z"
EM_HEAD = "M88 62C86 48 96 40 106 40C116 40 122 47 123 54L123 64C121 72 112 76 102 76C94 76 89 70 88 62Z"
EM_BEAK = "M121 49.5Q136 52 147 58.5Q136 63.5 121.5 64.5Z"
EM_PATCH = "M118 52C116 46 107 45 103 49C99 53 99 59 101 62C107 62 113 60 116 57C118 55.5 118.5 53.5 118 52Z"


def myna_emblem_bird(p: str, outline: str, ow: float = 4.5) -> str:
    mirror = 'transform="translate(200 0) scale(-1 1)"'
    defs = (f'<defs><linearGradient id="{p}wg" x1="1" y1="1" x2="0" y2="0"><stop offset="0" stop-color="#3f2717"/>'
            f'<stop offset="1" stop-color="#160e09"/></linearGradient>'
            f'<linearGradient id="{p}wgr" x1="0" y1="1" x2="1" y2="0"><stop offset="0" stop-color="#3f2717"/>'
            f'<stop offset="1" stop-color="#160e09"/></linearGradient>'
            f'<radialGradient id="{p}bd" cx=".4" cy=".35" r=".8"><stop offset="0" stop-color="#6a4129"/>'
            f'<stop offset="1" stop-color="#3a2315"/></radialGradient>'
            f'<radialGradient id="{p}hd" cx=".35" cy=".3" r=".8"><stop offset="0" stop-color="#3a3a46"/>'
            f'<stop offset="1" stop-color="#0b0b10"/></radialGradient>'
            f'<clipPath id="{p}wc"><path d="{EM_WING}"/></clipPath>'
            f'<clipPath id="{p}tc"><path d="{EM_TAIL}"/></clipPath></defs>')
    sil = (f'<path d="{EM_WING}"/><path d="{EM_WING}" {mirror}/><path d="{EM_TAIL}"/><path d="{EM_BODY}"/>'
           f'<path d="{EM_HEAD}"/><path d="{EM_BEAK}"/>')
    wing_one = (f'<path d="{EM_WING}" fill="url(#{p}wg)"/>'
                f'<path d="{EM_WING_COVERT}" fill="#5a3823" opacity=".55"/>'
                f'<g clip-path="url(#{p}wc)"><path d="M41 44Q33 66 37 96L45 95Q41 68 49 47Z" fill="#f3efe7"/></g>'
                f'<path d="M84 92Q62 72 48 60M84 100Q62 86 48 78M82 106Q62 98 48 94" fill="none" stroke="#120b07" stroke-width="1.3" opacity=".55"/>')
    return (defs
            + f'<g fill="{outline}" stroke="{outline}" stroke-width="{ow}" stroke-linejoin="round">{sil}'
              f'<path d="{EM_WING}" {mirror}/></g>'
            + wing_one + f'<g {mirror}>{wing_one}</g>'
            + f'<path d="{EM_TAIL}" fill="#24160d"/>'
            + f'<g clip-path="url(#{p}tc)"><rect x="70" y="151" width="60" height="20" fill="#f3efe7"/></g>'
            + f'<path d="{EM_BODY}" fill="url(#{p}bd)"/>'
            + f'<path d="{EM_HOOD}" fill="#141118"/>'
            + f'<path d="{EM_HEAD}" fill="url(#{p}hd)"/>'
            + f'<path d="{EM_BEAK}" fill="{BEAK}"/><path d="M122 57Q135 58 146 58.5" stroke="#b9800a" stroke-width="1.2" fill="none"/>'
            + f'<path d="{EM_PATCH}" fill="{YELLOW}"/>'
            + f'<circle cx="112.5" cy="52.5" r="3.6" fill="{INK}"/><circle cx="113.8" cy="51.2" r="1.2" fill="#fff"/>')


def emblem(p: str, field: tuple[str, str], ring: str = "gold", frame: str = "circle", light: bool = False) -> str:
    """Royal emblem in a 200 box, scaled to the 128 icon box."""
    top, bottom = field
    ring_paint = f"url(#{p}gold)" if ring == "gold" else ring
    node_fill = f"url(#{p}gold)"
    edge = INDIGO_D if light else bottom
    defs = (f"<defs>{gold_defs(p)}<radialGradient id=\"{p}fld\" cx=\".4\" cy=\".3\" r=\".85\">"
            f'<stop offset="0" stop-color="{top}"/><stop offset="1" stop-color="{bottom}"/></radialGradient></defs>')
    if frame == "circle":
        base = (f'<circle cx="100" cy="100" r="96" fill="url(#{p}fld)"/>'
                f'<circle cx="100" cy="100" r="92" fill="none" stroke="{ring_paint}" stroke-width="6"/>'
                f'<circle cx="100" cy="100" r="83" fill="none" stroke="{GOLD}" stroke-width="1.2" opacity=".55"/>')
        nodes = [(35, 35), (165, 35), (100, 190)]
        tail_link = f'<path d="M100 162V183" stroke="{GOLD}" stroke-width="3"/>'
        crown_svg = crown(100, 18, 26, 13, f"url(#{p}gold)", edge)
    else:  # shield
        shield = "M18 22H182V96C182 146 146 176 100 194C54 176 18 146 18 96Z"
        base = (f'<path d="{shield}" fill="url(#{p}fld)" stroke="{ring_paint}" stroke-width="7" stroke-linejoin="round"/>'
                f'<path d="M28 32H172V96C172 140 140 166 100 182C60 166 28 140 28 96Z" fill="none" stroke="{GOLD}" stroke-width="1.2" opacity=".55"/>')
        nodes = [(35, 35), (165, 35), (100, 190)]
        tail_link = f'<path d="M100 162V183" stroke="{GOLD}" stroke-width="3"/>'
        crown_svg = ""
    node_svg = "".join(f'<circle cx="{x}" cy="{y}" r="8.2" fill="{node_fill}" stroke="{edge}" stroke-width="3"/>'
                       f'<circle cx="{x}" cy="{y}" r="3" fill="{edge}"/>' for x, y in nodes)
    return (defs + '<g transform="scale(.64)">' + base + tail_link
            + myna_emblem_bird(p, GOLD, 4.5) + node_svg + crown_svg + "</g>")


def icon_em_indigo(p: str) -> str:
    return emblem(p, (INDIGO_L, INDIGO_D))


def icon_em_black(p: str) -> str:
    return emblem(p, ("#2a2a33", "#07070a"))


def icon_em_maroon(p: str) -> str:
    return emblem(p, (MAROON_L, MAROON_D))


def icon_em_shield(p: str) -> str:
    return emblem(p, (INDIGO_L, INDIGO_D), frame="shield")


def icon_em_ivory(p: str) -> str:
    return emblem(p, ("#fffaf0", SAFFRON), ring=INDIGO, light=True)


EMBLEM = [
    dict(key="emblem-royal-blue", name="Royal Seal, blue and gold", icon=icon_em_indigo, ink=INDIGO, dark_bg=INDIGO_D, series="emblem",
         why="A newly drawn myna in flight, wings fully spread, inside a gold seal under a small crown. Its two wing tips and its tail each plug into a node on the ring: the myna connects three systems."),
    dict(key="emblem-black-gold", name="Royal Seal, black and gold", icon=icon_em_black, ink=INK, dark_bg="#07070a", series="emblem",
         why="The same seal in the myna's own colours, black with gold: the most premium and the strongest contrast for the yellow beak and eye patch."),
    dict(key="emblem-maroon", name="Royal Seal, maroon and gold", icon=icon_em_maroon, ink=MAROON, dark_bg=MAROON_D, series="emblem",
         why="The same seal on a deep maroon field: warmer and more traditionally Indian-royal."),
    dict(key="emblem-shield", name="Royal Shield", icon=icon_em_shield, ink=INDIGO, dark_bg=INDIGO_D, series="emblem",
         why="The spread-wing myna on a heraldic shield, wing tips plugged into the shield's top corners and the tail into its point. A crest rather than a seal."),
    dict(key="emblem-ivory", name="Royal Seal, ivory", icon=icon_em_ivory, ink=INDIGO, dark_bg=INDIGO_D, series="emblem",
         why="A light version of the seal (ivory field, indigo ring) for documents, light web pages and print."),
]

# ---------------------------------------------------------------- royal emblem, more frames (same redrawn bird, 200 box)
def emblem_bird_simple(outline: str, ow: float, solid: str | None = None, head_color: bool = True) -> str:
    """The emblem myna without fine detail (for small sizes or a one-colour silhouette)."""
    mirror = 'transform="translate(200 0) scale(-1 1)"'
    sil = (f'<path d="{EM_WING}"/><path d="{EM_WING}" {mirror}/><path d="{EM_TAIL}"/><path d="{EM_BODY}"/>'
           f'<path d="{EM_HEAD}"/><path d="{EM_BEAK}"/>')
    wing = solid or "#2a190f"
    out = [f'<g fill="{outline}" stroke="{outline}" stroke-width="{ow}" stroke-linejoin="round">{sil}</g>',
           f'<path d="{EM_WING}" fill="{wing}"/><path d="{EM_WING}" fill="{wing}" {mirror}/>',
           f'<path d="{EM_TAIL}" fill="{solid or "#24160d"}"/><path d="{EM_BODY}" fill="{solid or BROWN}"/>']
    if not solid:
        out.append(f'<path d="{EM_HOOD}" fill="#141118"/>')
    if head_color:
        out.append(f'<path d="{EM_HEAD}" fill="{INK}"/><path d="{EM_BEAK}" fill="{BEAK}"/><path d="{EM_PATCH}" fill="{YELLOW}"/>'
                   f'<circle cx="112.5" cy="52.5" r="3.8" fill="{INK}"/>')
    return "".join(out)


def emblem_wrap(p: str, top: str, bottom: str, body: str) -> str:
    return (f"<defs>{gold_defs(p)}<radialGradient id=\"{p}fld\" cx=\".4\" cy=\".3\" r=\".85\">"
            f'<stop offset="0" stop-color="{top}"/><stop offset="1" stop-color="{bottom}"/></radialGradient></defs>'
            + '<g transform="scale(.64)">' + body + "</g>")


def em_nodes(p: str, pts, edge: str, r: float = 8.2) -> str:
    return "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="url(#{p}gold)" stroke="{edge}" stroke-width="3"/>'
                   f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r * .36:.1f}" fill="{edge}"/>' for x, y in pts)


def icon_em_arch(p: str) -> str:
    arch = "M30 194V98C30 72 52 58 68 48C84 38 94 26 100 8C106 26 116 38 132 48C148 58 170 72 170 98V194Z"
    body = (f'<path d="{arch}" fill="url(#{p}fld)" stroke="url(#{p}gold)" stroke-width="6" stroke-linejoin="round"/>'
            f'<path d="M40 186V100C40 78 60 66 74 57C88 48 96 38 100 26C104 38 112 48 126 57C140 66 160 78 160 100V186" '
            f'fill="none" stroke="{GOLD}" stroke-width="1.2" opacity=".55"/>'
            f'<rect x="20" y="186" width="160" height="10" rx="3" fill="url(#{p}gold)"/>'
            f'<path d="M100 150V176" stroke="{GOLD}" stroke-width="3"/>'
            + '<g transform="translate(20 22) scale(.8)">' + myna_emblem_bird(p, GOLD, 5.5) + "</g>"
            + em_nodes(p, [(48, 50), (152, 50), (100, 176)], MAROON_D, 7.5))
    return emblem_wrap(p, MAROON_L, MAROON_D, body)


def icon_em_surya(p: str) -> str:
    import math
    rays, ends = [], []
    for k in range(16):
        a = math.radians(k * 22.5 - 90)
        if k in (0, 8):
            continue  # keep the head and tail areas clear
        x0, y0 = 100 + 44 * math.cos(a), 100 + 44 * math.sin(a)
        x1, y1 = 100 + 80 * math.cos(a), 100 + 80 * math.sin(a)
        rays.append(f"M{x0:.1f} {y0:.1f}L{x1:.1f} {y1:.1f}")
        ends.append((x1, y1))
    body = (f'<circle cx="100" cy="100" r="96" fill="url(#{p}fld)"/>'
            f'<circle cx="100" cy="100" r="92" fill="none" stroke="url(#{p}gold)" stroke-width="6"/>'
            f'<path d="{"".join(rays)}" stroke="{GOLD}" stroke-width="2.6" opacity=".9"/>'
            + "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4.2" fill="{GOLD_HI}" stroke="{INDIGO_D}" stroke-width="1.5"/>' for x, y in ends)
            + f'<circle cx="100" cy="98" r="40" fill="url(#{p}gold)" opacity=".95"/>'
            + f'<circle cx="100" cy="98" r="35" fill="none" stroke="{GOLD_LO}" stroke-width="1.2"/>'
            + myna_emblem_bird(p, GOLD_HI, 4.5))
    return emblem_wrap(p, INDIGO_L, INDIGO_D, body)


def icon_em_star(p: str) -> str:
    import math
    pts = []
    for k in range(16):
        r = 97 if k % 2 == 0 else 97 * 0.7654
        a = math.radians(k * 22.5 - 90)
        pts.append(f"{100 + r * math.cos(a):.2f} {100 + r * math.sin(a):.2f}")
    star = "M" + "L".join(pts) + "Z"
    inner = []
    for k in range(16):
        r = 86 if k % 2 == 0 else 86 * 0.7654
        a = math.radians(k * 22.5 - 90)
        inner.append(f"{100 + r * math.cos(a):.2f} {100 + r * math.sin(a):.2f}")
    body = (f'<path d="{star}" fill="url(#{p}fld)" stroke="url(#{p}gold)" stroke-width="5.5" stroke-linejoin="round"/>'
            f'<path d="M{"L".join(inner)}Z" fill="none" stroke="{GOLD}" stroke-width="1.2" opacity=".55"/>'
            f'<path d="M100 160V180" stroke="{GOLD}" stroke-width="3"/>'
            + myna_emblem_bird(p, GOLD, 4.5)
            + em_nodes(p, [(33.5, 33.5), (166.5, 33.5), (100, 182)], EMERALD_D)
            + "".join(f'<circle cx="{x}" cy="{y}" r="4.5" fill="{GOLD_HI}"/>' for x, y in ((100, 9), (191, 100), (9, 100), (166.5, 166.5), (33.5, 166.5))))
    return emblem_wrap(p, EMERALD_L, EMERALD_D, body)


def icon_em_lotus(p: str) -> str:
    import math
    petals = []
    for k in range(16):
        a = k * 22.5
        petals.append(f'<path d="M100 12C106 18 107 24 100 30C93 24 94 18 100 12Z" transform="rotate({a} 100 100)"/>')
    body = (f'<circle cx="100" cy="100" r="96" fill="url(#{p}fld)"/>'
            f'<g fill="url(#{p}gold)">{"".join(petals)}</g>'
            f'<circle cx="100" cy="100" r="96" fill="none" stroke="url(#{p}gold)" stroke-width="3"/>'
            f'<circle cx="100" cy="100" r="68" fill="none" stroke="{GOLD}" stroke-width="1.2" opacity=".5"/>'
            f'<path d="M100 162V178" stroke="{GOLD}" stroke-width="3"/>'
            + '<g transform="translate(10 12) scale(.9)">' + myna_emblem_bird(p, GOLD, 5) + "</g>"
            + em_nodes(p, [(41.5, 43.5), (158.5, 43.5), (100, 180)], "#07070a", 7.5))
    return emblem_wrap(p, "#2a2a33", "#07070a", body)


def icon_em_gold(p: str) -> str:
    body = (f'<circle cx="100" cy="100" r="96" fill="url(#{p}fld)"/>'
            f'<circle cx="100" cy="100" r="92" fill="none" stroke="url(#{p}gold)" stroke-width="5"/>'
            f'<path d="M100 162V183" stroke="{GOLD}" stroke-width="3"/>'
            + emblem_bird_simple(NIGHT_D, 3, solid=f"url(#{p}gold)")
            + em_nodes(p, [(35, 35), (165, 35), (100, 190)], NIGHT_D)
            + crown(100, 18, 26, 13, f"url(#{p}gold)", NIGHT_D))
    return emblem_wrap(p, NIGHT_L, NIGHT_D, body)


def icon_em_small(p: str) -> str:
    body = (f'<circle cx="100" cy="100" r="97" fill="url(#{p}fld)"/>'
            f'<circle cx="100" cy="100" r="90" fill="none" stroke="url(#{p}gold)" stroke-width="12"/>'
            + '<g transform="translate(-6 -4) scale(1.06)">' + emblem_bird_simple(GOLD, 8) + "</g>"
            + em_nodes(p, [(32, 33), (168, 33)], INDIGO_D, 12))
    return emblem_wrap(p, INDIGO_L, INDIGO_D, body)


EMBLEM2 = [
    dict(key="emblem-jharokha", name="Jharokha Arch", icon=icon_em_arch, ink=MAROON, dark_bg=MAROON_D, series="emblem2",
         why="The spread-wing myna bursts out of a Mughal jharokha arch in maroon and gold; its wing tips and tail plug into three nodes."),
    dict(key="emblem-surya", name="Surya Sun", icon=icon_em_surya, ink=INDIGO, dark_bg=INDIGO_D, series="emblem2",
         why="A Rajput sun disc behind the myna, its rays ending in nodes: one platform radiating connections in every direction."),
    dict(key="emblem-mughal-star", name="Mughal Star", icon=icon_em_star, ink=EMERALD, dark_bg=EMERALD_D, series="emblem2",
         why="The eight-pointed star of Mughal tilework in emerald and gold, with the myna's wing tips and tail plugged into its points."),
    dict(key="emblem-lotus", name="Lotus Seal", icon=icon_em_lotus, ink=INK, dark_bg="#07070a", series="emblem2",
         why="A black seal ringed by sixteen gold lotus petals, with the connected myna inside: Indian, regal and very premium."),
    dict(key="emblem-gold-silhouette", name="Gold Silhouette Seal", icon=icon_em_gold, ink=NIGHT, dark_bg=NIGHT_D, series="emblem2",
         why="The myna cast in solid gold with only its head in colour, under a crown, on midnight blue: the boldest seal and the easiest to emboss or print in one colour."),
    dict(key="emblem-small", name="Small-size Seal", icon=icon_em_small, ink=INDIGO, dark_bg=INDIGO_D, series="emblem2",
         why="A simplified companion for 16-32 px (favicon, tray, taskbar): a thicker ring, a slightly larger bird without fine feather detail, big wing-tip nodes and no crown."),
]

# ---------------------------------------------------------------- phoenix (200 box): rising, flame-tipped wings, plume tail
PX_WING = ("M90 88C80 70 66 52 54 28C51 21 47 16 40 13C45 21 43 29 36 34C42 39 39 46 30 52"
           "C37 57 33 64 24 70C33 74 30 82 22 88C32 92 34 99 29 106C41 104 49 108 56 113"
           "C67 111 79 110 92 106Z")
PX_WING_LINES = "M88 94C70 76 56 56 44 28M86 98C66 84 50 66 34 46M84 102C64 92 46 80 28 68M84 106C64 100 46 94 28 88"
PX_BODY = "M100 76C108 76 112 88 112 102C112 116 106 126 100 132C94 126 88 116 88 102C88 88 92 76 100 76Z"
PX_HEAD = "M93 70C91 56 97 45 107 44C115 43 121 49 122 55L121 62C118 68 111 71 105 72C99 73 94 73 93 70Z"
PX_BEAK = "M120 50.5Q133 52 141 58Q132 62.5 120.5 62Z"
PX_CREST = ["M103 45C99 33 92 27 82 25", "M107 44C107 31 102 21 95 14", "M112 45C116 33 115 23 110 15"]
PX_PLUMES = ["M95 127C85 149 70 161 52 175C71 167 89 156 100 134Z",
             "M97 130C95 150 97 168 100 183C103 168 105 150 103 130Z",
             "M105 127C115 149 130 161 148 175C129 167 111 156 100 134Z"]
PX_PATCH = "M117 52C115 47.5 108 47 105 50C102 53 102 57.5 103.5 60C108 60 113 58.5 115.5 56C117 54.5 117.5 53.2 117 52Z"


def phoenix(p: str, style: str = "fire", outline: str = GOLD, ow: float = 4) -> str:
    """style: fire (crimson-to-gold), gold (all gold), myna (myna head and dark wings with fiery tips)."""
    mirror = 'transform="translate(200 0) scale(-1 1)"'
    if style == "fire":
        wing_stops, body_stops = ("#ffe08a", "#f08a24", "#a8231c"), ("#ffd36a", "#f39a2c", "#c2321f")
        head_fill, line_col = "url(#%sbd)" % p, "#7a1712"
    elif style == "gold":
        wing_stops, body_stops = (GOLD_HI, GOLD, GOLD_LO), (GOLD_HI, GOLD, GOLD_LO)
        head_fill, line_col = "url(#%sbd)" % p, "#7a5414"
    else:  # myna
        wing_stops, body_stops = ("#f3b33a", "#5a3420", "#1c120c"), ("#6a4129", "#4a2c1b", "#2a190f")
        head_fill, line_col = INK, "#0f0905"
    defs = (f'<defs><linearGradient id="{p}pw" x1="0" y1="0" x2="1" y2="1">'
            f'<stop offset="0" stop-color="{wing_stops[0]}"/><stop offset=".55" stop-color="{wing_stops[1]}"/>'
            f'<stop offset="1" stop-color="{wing_stops[2]}"/></linearGradient>'
            f'<linearGradient id="{p}bd" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{body_stops[0]}"/>'
            f'<stop offset=".55" stop-color="{body_stops[1]}"/><stop offset="1" stop-color="{body_stops[2]}"/></linearGradient>'
            f'<linearGradient id="{p}pl" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{body_stops[2]}"/>'
            f'<stop offset="1" stop-color="{wing_stops[0]}"/></linearGradient></defs>')
    sil = (f'<path d="{PX_WING}"/><path d="{PX_WING}" {mirror}/>' + "".join(f'<path d="{d}"/>' for d in PX_PLUMES)
           + f'<path d="{PX_BODY}"/><path d="{PX_HEAD}"/><path d="{PX_BEAK}"/>')
    crest = "".join(f'<path d="{d}"/>' for d in PX_CREST)
    out = [defs,
           f'<g fill="none" stroke="{outline}" stroke-width="{3.2 + ow}" stroke-linecap="round">{crest}</g>',
           f'<g fill="none" stroke="url(#{p}pw)" stroke-width="3.2" stroke-linecap="round">{crest}</g>',
           f'<g fill="{outline}" stroke="{outline}" stroke-width="{ow}" stroke-linejoin="round">{sil}</g>',
           "".join(f'<path d="{d}" fill="url(#{p}pl)"/>' for d in PX_PLUMES),
           f'<path d="{PX_WING}" fill="url(#{p}pw)"/><path d="{PX_WING}" fill="url(#{p}pw)" {mirror}/>',
           f'<g fill="none" stroke="{line_col}" stroke-width="1.3" opacity=".45"><path d="{PX_WING_LINES}"/>'
           f'<path d="{PX_WING_LINES}" {mirror}/></g>',
           f'<path d="{PX_BODY}" fill="url(#{p}bd)"/>',
           f'<path d="{PX_HEAD}" fill="{head_fill}"/>',
           f'<path d="{PX_BEAK}" fill="{BEAK if style == "myna" else GOLD_HI}"/>']
    for x, y in ((82, 25), (95, 14), (110, 15)):
        out.append(f'<circle cx="{x}" cy="{y}" r="3.4" fill="{GOLD_HI}" stroke="{outline}" stroke-width="1.2"/>')
    if style == "myna":
        out.append(f'<path d="{PX_PATCH}" fill="{YELLOW}"/>')
    out.append(f'<circle cx="111.5" cy="53.5" r="3.2" fill="{INK}"/><circle cx="112.6" cy="52.4" r="1" fill="#fff"/>')
    return "".join(out)


def px_seal(p: str, top: str, bottom: str, style: str, crown_on: bool = False, ring_w: float = 6) -> str:
    body = (f'<circle cx="100" cy="100" r="96" fill="url(#{p}fld)"/>'
            f'<circle cx="100" cy="100" r="92" fill="none" stroke="url(#{p}gold)" stroke-width="{ring_w}"/>'
            f'<circle cx="100" cy="100" r="83" fill="none" stroke="{GOLD}" stroke-width="1.2" opacity=".5"/>'
            + phoenix(p, style)
            + em_nodes(p, [(51, 176), (100, 186), (149, 176)], bottom, 7.5)
            + (crown(100, 18, 24, 12, f"url(#{p}gold)", bottom) if crown_on else ""))
    return emblem_wrap(p, top, bottom, body)


def icon_px_seal(p: str) -> str:
    return px_seal(p, INDIGO_L, INDIGO_D, "fire")


def icon_px_myna(p: str) -> str:
    return px_seal(p, MAROON_L, MAROON_D, "myna")


def icon_px_gold(p: str) -> str:
    return px_seal(p, "#2a2a33", "#07070a", "gold")


def icon_px_rising(p: str) -> str:
    import math
    flames = []
    for k, (x, h) in enumerate(((40, 26), (58, 36), (78, 46), (100, 52), (122, 46), (142, 36), (160, 26))):
        flames.append(f"M{x - 11} 190C{x - 10} {190 - h * .5} {x - 3} {190 - h * .7} {x} {190 - h}"
                      f"C{x + 3} {190 - h * .7} {x + 10} {190 - h * .5} {x + 11} 190Z")
    body = (f'<path d="M100 4L190 50V150L100 196L10 150V50Z" fill="url(#{p}fld)" stroke="url(#{p}gold)" stroke-width="6" stroke-linejoin="round"/>'
            f'<defs><linearGradient id="{p}fl" x1="0" y1="1" x2="0" y2="0"><stop offset="0" stop-color="#a8231c"/>'
            f'<stop offset=".6" stop-color="#f08a24"/><stop offset="1" stop-color="#ffe08a"/></linearGradient>'
            f'<clipPath id="{p}hx"><path d="M100 4L190 50V150L100 196L10 150V50Z"/></clipPath></defs>'
            f'<g clip-path="url(#{p}hx)"><g fill="url(#{p}fl)" opacity=".85">{"".join(f"<path d=\"{d}\"/>" for d in flames)}</g>'
            f'<path d="M20 188H180" stroke="{GOLD}" stroke-width="3"/></g>'
            + '<g transform="translate(14 -2) scale(.86)">' + phoenix(p, "fire") + "</g>"
            + em_nodes(p, [(57.9, 149.4), (100, 158), (142.1, 149.4)], MAROON_D, 6.5))
    return emblem_wrap(p, NIGHT_L, NIGHT_D, body)


def icon_px_shield(p: str) -> str:
    shield = "M16 20H184V96C184 148 146 178 100 196C54 178 16 148 16 96Z"
    body = (f'<path d="{shield}" fill="url(#{p}fld)" stroke="url(#{p}gold)" stroke-width="7" stroke-linejoin="round"/>'
            f'<path d="M27 31H173V96C173 141 140 167 100 183C60 167 27 141 27 96Z" fill="none" stroke="{GOLD}" stroke-width="1.2" opacity=".5"/>'
            + '<g transform="translate(8 10) scale(.92)">' + phoenix(p, "fire") + "</g>"
            + em_nodes(p, [(54.9, 171.9), (100, 181), (145.1, 171.9)], EMERALD_D, 7))
    return emblem_wrap(p, EMERALD_L, EMERALD_D, body)


def icon_px_small(p: str) -> str:
    mirror = 'transform="translate(200 0) scale(-1 1)"'
    body = (f'<circle cx="100" cy="100" r="97" fill="url(#{p}fld)"/>'
            f'<circle cx="100" cy="100" r="90" fill="none" stroke="url(#{p}gold)" stroke-width="12"/>'
            f'<g transform="translate(-8 -2) scale(1.08)"><g fill="url(#{p}gold)" stroke="{INDIGO_D}" stroke-width="3" stroke-linejoin="round">'
            f'<path d="{PX_WING}"/><path d="{PX_WING}" {mirror}/>' + "".join(f'<path d="{d}"/>' for d in PX_PLUMES)
            + f'<path d="{PX_BODY}"/><path d="{PX_HEAD}"/></g>'
            f'<path d="{PX_BEAK}" fill="{GOLD_HI}" stroke="{INDIGO_D}" stroke-width="2"/>'
            f'<circle cx="111.5" cy="53.5" r="4" fill="{INDIGO_D}"/></g>')
    return emblem_wrap(p, INDIGO_L, INDIGO_D, body)


PHOENIX = [
    dict(key="phoenix-seal", name="Phoenix Seal", icon=icon_px_seal, ink=INDIGO, dark_bg=INDIGO_D, series="phoenix",
         why="A fiery phoenix rising inside a gold seal on royal blue, wing tips breaking out of the ring; its three tail plumes flow into three nodes, connecting systems."),
    dict(key="phoenix-myna", name="Myna Phoenix", icon=icon_px_myna, ink=MAROON, dark_bg=MAROON_D, series="phoenix",
         why="A hybrid that keeps the name: the myna's black head, yellow beak and eye patch on a phoenix body, dark wings glowing gold at the tips, on maroon."),
    dict(key="phoenix-gold", name="Gold Phoenix", icon=icon_px_gold, ink=INK, dark_bg="#07070a", series="phoenix",
         why="The phoenix cast entirely in gold on black: the most premium and the easiest to emboss or print in one colour."),
    dict(key="phoenix-rising", name="Phoenix Rising", icon=icon_px_rising, ink=NIGHT, dark_bg=NIGHT_D, series="phoenix",
         why="The phoenix rises from a row of flames inside a hexagonal badge, its plumes linked to three nodes: renewal and resilience for a platform that keeps integrations running."),
    dict(key="phoenix-shield", name="Phoenix Shield", icon=icon_px_shield, ink=EMERALD, dark_bg=EMERALD_D, series="phoenix",
         why="A heraldic shield in emerald and gold with the fiery phoenix displayed on it and its plumes plugged into three nodes."),
    dict(key="phoenix-small", name="Phoenix Small-size Seal", icon=icon_px_small, ink=INDIGO, dark_bg=INDIGO_D, series="phoenix",
         why="A simplified solid-gold phoenix in a thick ring for 16-32 px (favicon, tray, taskbar)."),
]

CONCEPTS = PHOENIX + EMBLEM2 + EMBLEM + FLYING + STYLES + ROUND4 + [
    dict(key="hub-mesh", name="Hub Mesh", icon=icon_hub, ink=INDIGO, dark_bg=INDIGO_D, series="integration",
         why="The myna sits at the hub of a service mesh, spokes carrying messages to six connected systems: hub-and-spoke integration at a glance."),
    dict(key="message-pipeline", name="Message Pipeline", icon=icon_pipeline, ink=MAROON, dark_bg=MAROON_D, series="integration",
         why="Source system, mediation, target system: the myna perches on the pipe as messages flow along it, with a shared bus underneath, like a flow on the Studio canvas."),
    dict(key="interlock", name="Interlock", icon=icon_interlock, ink=TEAL, dark_bg=TEAL_D, series="integration",
         why="Two woven rings join two worlds, and the myna perches where they connect: a simple, iconic 'connect' symbol that holds up at 16 px."),
    dict(key="api-brackets", name="API Brackets", icon=icon_brackets, ink=PURPLE, dark_bg=PURPLE_D, series="integration",
         why="Code angle brackets frame the myna, signalling APIs, mappings and developer tooling in royal purple and gold."),
    dict(key="sync-loop", name="Sync Loop", icon=icon_sync, ink=NIGHT, dark_bg=NIGHT_D, series="integration",
         why="Two gold arrows circle the myna in continuous two-way exchange: data sync and event flow, the plainest 'integration' reading."),
    dict(key="royal-crest", name="Royal Crest", icon=icon_crest, ink=INDIGO, dark_bg=INDIGO_D,
         why="A crowned indigo shield with the myna perched on a gold arc of linked nodes: heraldic, regal, and the perch is the integration flow."),
    dict(key="jharokha", name="Jharokha", icon=icon_jharokha, ink=MAROON, dark_bg=MAROON_D,
         why="The myna framed in a Mughal ogee arch window over a jaali lattice whose nodes and crossing lines read as a connected mesh."),
    dict(key="mohar-seal", name="Mohar Seal", icon=icon_mohar, ink=INDIGO, dark_bg=INDIGO_D,
         why="A royal seal (mohar): twelve gold nodes on one ring form the network, with the myna's yellow-masked head at the centre."),
    dict(key="myna-monogram", name="Myna Monogram", icon=icon_monogram, ink=INDIGO, dark_bg=INDIGO_D,
         why="The M is a gold flow line through connection nodes whose right stem rises into the myna's head: the most software-native mark."),
    dict(key="crowned-myna", name="Crowned Myna", icon=icon_crowned, ink=TEAL, dark_bg=TEAL_D,
         why="A bold hill-myna head with a crown made of three linked nodes: strongest at favicon size, jewel-teal and gold."),
]


def svg(viewbox: str, body: str, label: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{viewbox}" role="img" aria-label="{label}">'
            f"<title>{label}</title>{body}</svg>\n")


def lockup(c: dict, dark: bool) -> str:
    p = f"{c['key'].replace('-', '')}{'d' if dark else 'l'}"
    wm_fill = f"url(#{p}wm)" if dark else c["ink"]
    wm, adv = wordmark(wm_fill)
    cap = 58
    sc = cap / 100
    x0 = 150
    w = x0 + adv * sc + 10
    rule_y = 116
    rule_x1, rule_x2 = x0 + 2, x0 + adv * sc
    mid = (rule_x1 + rule_x2) / 2
    gold = GOLD_HI if dark else GOLD
    defs = (f'<defs><linearGradient id="{p}wm" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="0" y2="100">'
            f'<stop offset="0" stop-color="{GOLD_HI}"/><stop offset=".6" stop-color="{GOLD}"/>'
            f'<stop offset="1" stop-color="#b8892c"/></linearGradient></defs>')
    if c.get("series", "royal") != "royal":
        # wordmark sits higher; a node-and-line "flow rule" plus the INTEGRATION PLATFORM tagline below it
        sub = GOLD_HI if dark else c["ink"]
        body = (
            defs
            + f'<svg x="6" y="6" width="128" height="128" viewBox="0 0 128 128">{c["icon"](p + "i")}</svg>'
            + f'<g transform="translate({x0} 22) scale({sc})">{wm}</g>'
            + f'<path d="M{rule_x1} 96H{rule_x2}" stroke="{gold}" stroke-width="1.4"/>'
            + "".join(f'<circle cx="{x:.1f}" cy="96" r="3.4" fill="{gold}"/>'
                      for x in (rule_x1 + 3, mid, rule_x2 - 3))
            + f'<text x="{rule_x1}" y="121" textLength="{rule_x2 - rule_x1:.1f}" lengthAdjust="spacing" fill="{sub}" '
              f'font-family="Georgia, \'Times New Roman\', serif" font-size="12.5" letter-spacing="3">INTEGRATION PLATFORM</text>'
        )
        return svg(f"0 0 {w:.0f} 140", body, f"MINA {c['name']} logo ({'dark' if dark else 'light'} background)")
    body = (
        defs
        + f'<svg x="6" y="6" width="128" height="128" viewBox="0 0 128 128">{c["icon"](p + "i")}</svg>'
        + f'<g transform="translate({x0} 34) scale({sc})">{wm}</g>'
        + f'<path d="M{rule_x1} {rule_y}H{mid - 9}M{mid + 9} {rule_y}H{rule_x2}" stroke="{gold}" stroke-width="1.4"/>'
        + f'<path d="M{mid} {rule_y - 5}L{mid + 5} {rule_y}L{mid} {rule_y + 5}L{mid - 5} {rule_y}Z" fill="{gold}"/>'
    )
    return svg(f"0 0 {w:.0f} 140", body, f"MINA {c['name']} logo ({'dark' if dark else 'light'} background)")


def main() -> None:
    files: dict[str, str] = {}
    for c in CONCEPTS:
        files[f"mina-logo-{c['key']}-icon.svg"] = svg("0 0 128 128", c["icon"](c["key"].replace("-", "")), f"MINA {c['name']} icon")
        files[f"mina-logo-{c['key']}-lockup-light.svg"] = lockup(c, dark=False)
        files[f"mina-logo-{c['key']}-lockup-dark.svg"] = lockup(c, dark=True)
    for name, text in files.items():
        (OUT / name).write_text(text, encoding="utf-8")
    (OUT / "index.html").write_text(gallery(files), encoding="utf-8")
    print(f"wrote {len(files)} SVGs + index.html to {OUT}")


def uri(text: str) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(text.encode()).decode()


def png_uri(path: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()


def phoenix_kit_section() -> str:
    """The user's own phoenix artwork, cut into a logo kit by build_phoenix_assets.py."""
    kit = OUT / "mina-phoenix"
    if not (kit / "mina-phoenix-icon-16.png").exists():
        return ""
    u = {n: png_uri(kit / f"mina-phoenix-{n}.png") for n in (
        "lockup-horizontal-light", "lockup-horizontal-dark", "lockup-stacked-light", "lockup-stacked-dark",
        *(f"icon-{s}" for s in (16, 24, 32, 48, 64, 128)), *(f"app-icon-{s}" for s in (16, 24, 32, 48, 64, 128)))}

    def sizes(kind: str) -> str:
        return "".join(f'<figure><img src="{u[f"{kind}-{s}"]}" width="{s}" height="{s}" alt=""><figcaption>{s}</figcaption></figure>'
                       for s in (128, 64, 48, 32, 24, 16))
    swatches = "".join(f'<div class="sw"><i style="background:{c}"></i><b>{n}</b><code>{c}</code></div>' for n, c in (
        ("Crimson highlight", "#E92F33"), ("Crimson", "#C8161E"), ("Crimson shadow", "#620707"),
        ("Gold highlight", "#F3D47B"), ("Gold", "#D4A843"), ("Gold shadow", "#8F611D"),
        ("Silver", "#DADADA"), ("Charcoal (light bg text)", "#1D1D24"), ("Black", "#000000")))
    return f"""
<h3 class="series">Selected logo: MINA Phoenix <span>your artwork, cut into a full logo kit (PNG, ICO) in images/logos/mina-phoenix</span></h3>
<section class="concept phoenix-kit">
  <header><span class="num">★</span><div><h2>MINA Phoenix</h2>
  <p>A phoenix rises with its wings raised and spread, built from broad, curved strips of brushed metal in
  <b>crimson red</b> and <b>royal gold</b>, above <b>MINA</b> in wide-spaced silver capitals. Each wing is three layered feathers
  (red, gold, red) curving up and out like a crest. One gold S-curve forms the neck and the crested head, which faces right, toward the
  future. A red ribbon sweeps down into the tail and ends in <b>three slanted gold bars</b>.</p>
  <p><b>The integration story:</b> the phoenix stands for resilience, with integrations that retry, self-heal and keep running, and legacy systems reborn
  as modern APIs. The spread wings stand for one platform reaching across many systems and partners. The three gold bars stand for data in motion: message lanes
  moving fast and in step through the connect, transform and deliver pipeline. Red and gold give it a royal, premium feel
  with Indian roots, and the engineered silver wordmark keeps it enterprise-grade.</p>
  <code>mina-phoenix/ · icon-*.png · app-icon-*.png · favicon.ico · lockup-stacked-* · lockup-horizontal-* · wordmark-* · README.md</code></div></header>
  <div class="row">
    <div class="tile light lockup"><img src="{u['lockup-horizontal-light']}" alt="MINA Phoenix horizontal lockup on light"></div>
    <div class="tile lockup" style="background:#050505"><img src="{u['lockup-horizontal-dark']}" alt="MINA Phoenix horizontal lockup on dark"></div>
  </div>
  <div class="row">
    <div class="tile light lockup"><img src="{u['lockup-stacked-light']}" style="max-width:260px" alt="MINA Phoenix stacked lockup on light"></div>
    <div class="tile lockup" style="background:#050505"><img src="{u['lockup-stacked-dark']}" style="max-width:260px" alt="MINA Phoenix stacked lockup on dark"></div>
  </div>
  <div class="row">
    <div class="tile light sizes">{sizes('icon')}</div>
    <div class="tile dark sizes">{sizes('icon')}</div>
  </div>
  <div class="row">
    <div class="tile light sizes">{sizes('app-icon')}</div>
    <div class="tile dark sizes">{sizes('app-icon')}</div>
  </div>
  <div class="row chrome">
    <div class="tab"><img src="{u['icon-16']}" width="16" height="16" alt=""> MINA Studio</div>
    <div class="tab darktab"><img src="{u['icon-16']}" width="16" height="16" alt=""> MINA Control Plane</div>
    <div class="tray"><img src="{u['app-icon-24']}" width="20" height="20" alt=""><span>tray 20 px</span></div>
  </div>
  <div class="swatches">{swatches}</div>
  <p class="note">The kit is raster (PNG), cut from a 1254 px image, so the 1024 px icon is slightly upscaled. For print or large signage,
  and for a one-colour version, the mark should be redrawn as a vector. See mina-phoenix/README.md for the files, usage rules and caveats.</p>
</section>"""


def gallery(files: dict[str, str]) -> str:
    headings = {
        "phoenix": "Phoenix emblems <span>a royal phoenix whose three tail plumes connect three nodes</span>",
        "emblem2": "Royal emblem, more frames <span>arch, sun, Mughal star, lotus, gold silhouette and a small-size seal</span>",
        "emblem": "Royal emblem, flying myna <span>a redrawn spread-wing myna whose wings and tail connect three nodes</span>",
        "flying": "Flying myna, wings spread <span>heraldic spread, gold silhouette, side flight, messenger and flat</span>",
        "styles": "Different design styles <span>flat geometric, modular, lettermark, calligraphic and wordmark-led</span>",
        "orbit2": "Orbit, new looks <span>new: the same orbit idea in seven different styles</span>",
        "orbit": "Orbit, polished <span>the chosen direction refined, with colour, crown, three-path and small-size versions</span>",
        "integration3": "Integration series, round 4 <span>one bold integration symbol around the myna medallion</span>",
        "integration": "Integration series, round 2 <span>integration symbol first, myna as the mediator</span>",
        "royal": "Royal series, round 1 <span>myna first, integration as a hint</span>",
    }
    cards = []
    ordered = sorted(CONCEPTS, key=lambda c: list(headings).index(c.get("series", "royal")))
    for n, c in enumerate(ordered, 1):
        s = c.get("series", "royal")
        if n == 1 or ordered[n - 2].get("series", "royal") != s:
            cards.append(f'<h3 class="series">{headings[s]}</h3>')
        k = c["key"]
        icon = uri(files[f"mina-logo-{k}-icon.svg"])
        light = uri(files[f"mina-logo-{k}-lockup-light.svg"])
        dark = uri(files[f"mina-logo-{k}-lockup-dark.svg"])
        sizes = "".join(f'<figure><img src="{icon}" width="{s}" height="{s}" alt=""><figcaption>{s}</figcaption></figure>'
                        for s in (128, 64, 32, 16))
        cards.append(f"""
<section class="concept">
  <header><span class="num">{n:02d}</span><div><h2>{c['name']}</h2><p>{c['why']}</p>
  <code>mina-logo-{k}-icon.svg · -lockup-light.svg · -lockup-dark.svg</code></div></header>
  <div class="row">
    <div class="tile light lockup"><img src="{light}" alt="{c['name']} lockup on light"></div>
    <div class="tile lockup" style="background:{c['dark_bg']}"><img src="{dark}" alt="{c['name']} lockup on dark"></div>
  </div>
  <div class="row">
    <div class="tile light sizes">{sizes}</div>
    <div class="tile dark sizes">{sizes}</div>
  </div>
  <div class="row chrome">
    <div class="tab"><img src="{icon}" width="16" height="16" alt=""> MINA Studio</div>
    <div class="tab darktab"><img src="{icon}" width="16" height="16" alt=""> MINA Control Plane</div>
    <div class="tray"><img src="{icon}" width="20" height="20" alt=""><span>tray 20 px</span></div>
  </div>
</section>""")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>MINA logo concepts</title>
<style>
:root{{--ink:#1b1d2b;--muted:#5d6072;--line:#e4e0d6;--paper:#faf8f3}}
*{{box-sizing:border-box}} body{{margin:0;background:var(--paper);color:var(--ink);font:15px/1.5 Georgia,'Times New Roman',serif}}
main{{max-width:1120px;margin:0 auto;padding:40px 24px 80px}}
h1{{font-size:32px;letter-spacing:.06em;margin:0 0 6px;font-weight:600}} .lede{{color:var(--muted);margin:0 0 28px;max-width:760px}}
.concept{{background:#fff;border:1px solid var(--line);border-radius:14px;padding:22px;margin:0 0 26px}}
.concept header{{display:flex;gap:16px;align-items:flex-start;margin-bottom:16px}}
.num{{font:600 13px/1 ui-monospace,Consolas,monospace;color:#9c7121;border:1px solid #d6a93f;border-radius:20px;padding:6px 9px}}
h2{{margin:0;font-size:22px}} header p{{margin:4px 0 6px;color:var(--muted)}} code{{font:12px ui-monospace,Consolas,monospace;color:#7a6a45}}
.row{{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:14px}}
.tile{{border-radius:10px;padding:22px;display:flex;align-items:center;justify-content:center;min-height:120px}}
.light{{background:#fbf8f1;border:1px solid var(--line)}} .dark{{background:#14151c}}
.lockup img{{width:100%;max-width:440px;height:auto}}
.sizes{{gap:26px;align-items:flex-end}} figure{{margin:0;text-align:center}}
figcaption{{font:11px ui-monospace,Consolas,monospace;color:#8a8a96;margin-top:6px}}
.chrome{{grid-template-columns:1fr 1fr auto;align-items:center}}
.tab{{display:flex;gap:8px;align-items:center;font:13px system-ui,Segoe UI,sans-serif;background:#eceef3;border-radius:8px 8px 0 0;padding:7px 12px;border:1px solid #d8dbe3}}
.darktab{{background:#23252f;color:#e6e7ee;border-color:#33364a}}
.series{{font-size:20px;margin:34px 0 14px;font-weight:600}} .series span{{font-size:14px;color:var(--muted);font-weight:400;margin-left:8px}}
.swatches{{display:flex;flex-wrap:wrap;gap:10px;margin-top:16px}} .sw{{display:flex;align-items:center;gap:8px;font:12px system-ui,sans-serif;border:1px solid var(--line);border-radius:8px;padding:6px 10px}} .sw i{{width:22px;height:22px;border-radius:5px;border:1px solid #0002}} .note{{color:var(--muted);font-size:13px;margin:14px 0 0}} .phoenix-kit{{border-color:#d6a93f;box-shadow:0 0 0 3px #f7df9355}}
.tray{{display:flex;gap:8px;align-items:center;background:#202020;color:#bbb;border-radius:6px;padding:6px 10px;font:11px system-ui,sans-serif}}
@media (max-width:760px){{.row,.chrome{{grid-template-columns:1fr}}}}
</style></head><body><main>
<h1>MINA · logo concepts</h1>
<p class="lede">At the top is the selected MINA Phoenix logo, built from your artwork as a full kit with icon sizes, favicon and lockups. Below it are the earlier logo concepts for MINA, built around the Indian myna (dark body, yellow beak, yellow eye patch) in royal indigo, maroon, teal and gold. Newest first: phoenix emblems (01-06), more royal emblems with the redrawn flying myna (07-12), the first royal emblems (13-17), the first flying-myna designs (18-22), five concepts in different design styles (23-27), then round 4 (28-33) and round 2 (34-38), which lead with an integration symbol and carry an INTEGRATION PLATFORM tagline, and the original royal round 1 (39-43). Each has a square icon (shown at 128, 64, 32 and 16 px) and full lockups for light and dark backgrounds.</p>
{phoenix_kit_section()}{''.join(cards)}
</main></body></html>
"""


if __name__ == "__main__":
    main()
