"""Build the MINA phoenix logo kit from the supplied artwork (mina-phoenix/mina-phoenix-source.webp).

The source is a raster image on a black background. This script uses headless Microsoft Edge (no Python
imaging library needed) to key out the black background, separate the phoenix mark from the MINA
wordmark, and export:

  * transparent mark icons at standard sizes, plus the same on a dark rounded tile
  * favicon.ico (16, 32, 48 px)
  * stacked and horizontal lockups for dark and light backgrounds, and the wordmark on its own

Run:  python images/logos/build_phoenix_assets.py            (kit only)
      python images/logos/build_phoenix_assets.py --install  (kit, then copy into Studio, desktop and Control Plane)
"""
from __future__ import annotations

import base64
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
KIT = HERE / "mina-phoenix"
SOURCE = KIT / "mina-phoenix-source.webp"
EDGE_CANDIDATES = [
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft/Edge/Application/msedge.exe",
]

ICON_SIZES = [16, 24, 32, 48, 64, 96, 128, 180, 192, 256, 512, 1024]

JS = r"""
const SIZES = __SIZES__;
const out = document.getElementById('out');
function cv(w, h) { const c = document.createElement('canvas'); c.width = Math.round(w); c.height = Math.round(h); return c; }
function resize(src, w, h) {
  let cur = src;
  while (cur.width / 2 >= w && cur.height / 2 >= h) {
    const n = cv(cur.width / 2, cur.height / 2), x = n.getContext('2d');
    x.imageSmoothingQuality = 'high'; x.drawImage(cur, 0, 0, n.width, n.height); cur = n;
  }
  const n = cv(w, h), x = n.getContext('2d'); x.imageSmoothingQuality = 'high'; x.drawImage(cur, 0, 0, n.width, n.height);
  return n;
}
function crop(src, b) { const c = cv(b.w, b.h); c.getContext('2d').drawImage(src, b.x, b.y, b.w, b.h, 0, 0, b.w, b.h); return c; }
function recolor(src, top, bottom) {
  const c = cv(src.width, src.height), x = c.getContext('2d');
  x.drawImage(src, 0, 0); x.globalCompositeOperation = 'source-in';
  const g = x.createLinearGradient(0, 0, 0, c.height); g.addColorStop(0, top); g.addColorStop(1, bottom);
  x.fillStyle = g; x.fillRect(0, 0, c.width, c.height); return c;
}
const files = [];
function emit(name, c) { files.push(name + '|' + c.toDataURL('image/png').split(',')[1]); }
function run(img) {
  const W = img.naturalWidth, H = img.naturalHeight;
  const key = cv(W, H), kx = key.getContext('2d'); kx.drawImage(img, 0, 0);
  const d = kx.getImageData(0, 0, W, H), p = d.data;
  // background noise level, sampled from the four corners
  let noise = 0;
  for (const [cx, cy] of [[0, 0], [W - 40, 0], [0, H - 40], [W - 40, H - 40]])
    for (let y = cy; y < cy + 40; y++) for (let x = cx; x < cx + 40; x++) {
      const i = (y * W + x) * 4; noise = Math.max(noise, p[i], p[i + 1], p[i + 2]);
    }
  const LO = noise + 4, HI = noise + 44;
  const rows = new Uint32Array(H), cols = new Uint32Array(W);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    const i = (y * W + x) * 4, m = Math.max(p[i], p[i + 1], p[i + 2]);
    let a = (m - LO) / (HI - LO); a = a < 0 ? 0 : a > 1 ? 1 : a;
    if (a > 0) { for (let k = 0; k < 3; k++) p[i + k] = Math.min(255, p[i + k] / a); }
    p[i + 3] = Math.round(a * 255);
    if (a > 0.5) rows[y]++;
  }
  kx.putImageData(d, 0, 0);
  // split the mark from the wordmark at the widest empty band of rows
  let top = 0; while (rows[top] < 2) top++;
  let bot = H - 1; while (rows[bot] < 2) bot--;
  let gapStart = 0, gapLen = 0, run0 = -1;
  for (let y = top; y <= bot; y++) {
    if (rows[y] < 2) { if (run0 < 0) run0 = y; if (y - run0 + 1 > gapLen) { gapLen = y - run0 + 1; gapStart = run0; } }
    else run0 = -1;
  }
  function box(y0, y1) {
    let x0 = W, x1 = 0, t = H, b = 0;
    for (let y = y0; y <= y1; y++) for (let x = 0; x < W; x++) if (p[(y * W + x) * 4 + 3] > 127) {
      if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < t) t = y; if (y > b) b = y;
    }
    const pad = 3; return { x: x0 - pad, y: t - pad, w: x1 - x0 + 1 + 2 * pad, h: b - t + 1 + 2 * pad };
  }
  const mb = box(top, gapStart - 1), wb = box(gapStart + gapLen, bot);
  const mark = crop(key, mb), word = crop(key, wb);
  const wordDark = recolor(word, '#3b3b44', '#111116');
  // square master: mark centred with 5% padding
  const S = 1024, inner = S * 0.9, sc = inner / Math.max(mark.width, mark.height);
  const master = cv(S, S); master.getContext('2d').drawImage(mark, (S - mark.width * sc) / 2, (S - mark.height * sc) / 2, mark.width * sc, mark.height * sc);
  // dark rounded tile with the mark
  const tile = cv(S, S), tx = tile.getContext('2d');
  const r = S * 0.22; tx.beginPath(); tx.roundRect(0, 0, S, S, r);
  const g = tx.createRadialGradient(S * .5, S * .4, S * .05, S * .5, S * .5, S * .75);
  g.addColorStop(0, '#241a1c'); g.addColorStop(1, '#050505'); tx.fillStyle = g; tx.fill();
  tx.lineWidth = S * 0.012; tx.strokeStyle = 'rgba(214,169,63,.55)';
  tx.beginPath(); tx.roundRect(S * .006, S * .006, S * .988, S * .988, r * .97); tx.stroke();
  const ti = S * 0.74, ts = ti / Math.max(mark.width, mark.height);
  tx.drawImage(mark, (S - mark.width * ts) / 2, (S - mark.height * ts) / 2, mark.width * ts, mark.height * ts);
  for (const s of SIZES) { emit('mina-phoenix-icon-' + s + '.png', resize(master, s, s)); emit('mina-phoenix-app-icon-' + s + '.png', resize(tile, s, s)); }
  // stacked lockups (as in the source artwork)
  function stacked(w) {
    const gap = Math.round(mark.height * 0.07), Wd = Math.max(mark.width, w.width) + 40, Hd = mark.height + gap + w.height + 40;
    const c = cv(Wd, Hd), x = c.getContext('2d');
    x.drawImage(mark, (Wd - mark.width) / 2, 20); x.drawImage(w, (Wd - w.width) / 2, 20 + mark.height + gap); return c;
  }
  emit('mina-phoenix-lockup-stacked-dark.png', stacked(word));
  emit('mina-phoenix-lockup-stacked-light.png', stacked(wordDark));
  // horizontal lockups with tagline
  function horizontal(w, tagColor) {
    const Hh = 400, mh = 360, ms = mh / mark.height, mw = mark.width * ms;
    const wh = 112, ws = wh / w.height, ww = w.width * ws;
    const c = cv(20 + mw + 44 + ww + 30, Hh), x = c.getContext('2d');
    x.drawImage(mark, 20, (Hh - mh) / 2, mw, mh);
    const wx = 20 + mw + 44, wy = Hh / 2 - wh + 6;
    x.drawImage(w, wx, wy, ww, wh);
    x.fillStyle = '#d6a93f'; x.fillRect(wx + 2, wy + wh + 22, ww - 4, 3);
    x.font = '600 30px "Segoe UI", Arial, sans-serif'; x.letterSpacing = '9px'; x.fillStyle = tagColor; x.textBaseline = 'top';
    const t = 'INTEGRATION PLATFORM', tw = x.measureText(t).width; x.fillText(t, wx + (ww - tw) / 2 + 4, wy + wh + 42);
    return c;
  }
  emit('mina-phoenix-lockup-horizontal-dark.png', horizontal(word, '#c9c9d1'));
  emit('mina-phoenix-lockup-horizontal-light.png', horizontal(wordDark, '#4a4a55'));
  // compact header lockup (mark + MINA, no tagline) for 40-60 px tall app headers; drawn at 4x
  function header(w) {
    const Hh = 200, mh = 188, ms = mh / mark.height, mw = mark.width * ms;
    const wh = 64, ws = wh / w.height, ww = w.width * ws;
    const c = cv(6 + mw + 30 + ww + 8, Hh), x = c.getContext('2d');
    x.drawImage(mark, 6, (Hh - mh) / 2, mw, mh); x.drawImage(w, 6 + mw + 30, (Hh - wh) / 2 + 4, ww, wh); return c;
  }
  emit('mina-phoenix-header-dark.png', header(word));
  emit('mina-phoenix-header-light.png', header(wordDark));
  emit('mina-phoenix-wordmark-dark.png', word);
  emit('mina-phoenix-wordmark-light.png', wordDark);
  emit('mina-phoenix-mark.png', mark);
  // colour samples for the brand notes
  const groups = { redLight: [], redDeep: [], goldLight: [], goldDeep: [], silver: [] };
  for (let i = 0; i < p.length; i += 4) {
    if (p[i + 3] < 250) continue;
    const r = p[i], g = p[i + 1], b = p[i + 2], y = (i / 4 / W) | 0;
    if (r > 2 * g && r > 2 * b) (r > 190 ? groups.redLight : r < 130 ? groups.redDeep : []).push([r, g, b]);
    else if (r > b + 60 && g > b + 30 && g > 0.55 * r) (g > 170 ? groups.goldLight : g < 120 ? groups.goldDeep : []).push([r, g, b]);
    else if (y > wb.y && Math.abs(r - b) < 12 && r > 180) groups.silver.push([r, g, b]);
  }
  const hex = a => '#' + [0, 1, 2].map(k => Math.round(a.reduce((s, v) => s + v[k], 0) / a.length).toString(16).padStart(2, '0')).join('');
  const palette = {}; for (const k in groups) palette[k] = groups[k].length ? hex(groups[k]) : null;
  files.unshift('meta|' + btoa(JSON.stringify({ W, H, noise, mark: mb, word: wb, palette })));
  out.textContent = files.join('\n');
}
const img = new Image();
img.onload = () => { try { run(img); } catch (e) { out.textContent = 'ERR|' + e; } };
img.onerror = () => { out.textContent = 'ERR|image failed to load'; };
img.src = '__SRC__';
"""


def edge() -> Path:
    for c in EDGE_CANDIDATES:
        if c.exists():
            return c
    raise SystemExit("Microsoft Edge not found")


def ico(pngs: list[tuple[int, bytes]]) -> bytes:
    head = struct.pack("<HHH", 0, 1, len(pngs))
    offset = 6 + 16 * len(pngs)
    entries, data = b"", b""
    for size, png in pngs:
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(png), offset + len(data))
        data += png
    return head + entries + data


def main() -> None:
    src = "data:image/webp;base64," + base64.b64encode(SOURCE.read_bytes()).decode()
    page = ('<!DOCTYPE html><html><body><pre id="out">pending</pre><script>'
            + JS.replace("__SIZES__", str(ICON_SIZES)).replace("__SRC__", src) + "</script></body></html>")
    with tempfile.TemporaryDirectory() as tmp:
        html = Path(tmp) / "build.html"
        html.write_text(page, encoding="utf-8")
        res = subprocess.run([str(edge()), "--headless=new", "--disable-gpu", "--virtual-time-budget=20000",
                              f"--user-data-dir={Path(tmp) / 'profile'}", "--dump-dom", html.as_uri()],
                             capture_output=True, text=True, timeout=180)
    dom = res.stdout
    body = dom[dom.index('<pre id="out">') + len('<pre id="out">'):dom.index("</pre>")]
    if body.startswith("ERR") or body.startswith("pending"):
        raise SystemExit(f"build failed: {body[:300]}")
    png: dict[str, bytes] = {}
    for line in body.strip().splitlines():
        name, b64 = line.split("|", 1)
        raw = base64.b64decode(b64)
        if name == "meta":
            print("meta:", raw.decode())
            continue
        (KIT / name).write_bytes(raw)
        png[name] = raw
    favicon = ico([(s, png[f"mina-phoenix-icon-{s}.png"]) for s in (16, 32, 48)])
    app_ico = ico([(s, png[f"mina-phoenix-app-icon-{s}.png"]) for s in (16, 24, 32, 48, 64, 128, 256)])
    (KIT / "favicon.ico").write_bytes(favicon)
    (KIT / "mina-phoenix-app-icon.ico").write_bytes(app_ico)
    print(f"wrote {len(png)} PNGs, favicon.ico and mina-phoenix-app-icon.ico to {KIT}")
    if "--install" in sys.argv:
        install(png, favicon, app_ico)


def install(png: dict[str, bytes], favicon: bytes, app_ico: bytes) -> None:
    """Copy the kit into the places the product loads its logo and icons from."""
    root = HERE.parents[1]
    targets: dict[Path, bytes] = {
        # MINA Studio web UI: favicon, home-screen icon, header lockup
        root / "frontend/public/favicon.ico": favicon,
        root / "frontend/public/branding/mina-icon-32.png": png["mina-phoenix-icon-32.png"],
        root / "frontend/public/branding/apple-touch-icon.png": png["mina-phoenix-app-icon-180.png"],
        root / "frontend/public/branding/mina-phoenix-header.png": png["mina-phoenix-header-dark.png"],
        root / "frontend/public/branding/mina-mark-96.png": png["mina-phoenix-icon-96.png"],
        root / "frontend/public/branding/mina-watermark.png": png["mina-phoenix-icon-512.png"],
        # MINA Studio desktop (Electron): window, taskbar, installer and startup screen
        root / "frontend/electron/mina-icon.ico": app_ico,
        root / "frontend/electron/mina-icon.png": png["mina-phoenix-app-icon-256.png"],
        root / "frontend/electron/mina-startup-mark.png": png["mina-phoenix-icon-256.png"],
        # MINA Control Plane web console: favicon and header mark
        root / "administrator/web/favicon.ico": favicon,
        root / "administrator/web/mina-mark.png": png["mina-phoenix-icon-96.png"],
        # MINA Control Plane Windows client (Electron): exe, installer, window and connect screen
        root / "frontend/control-plane-desktop/mina-icon.ico": app_ico,
        root / "frontend/control-plane-desktop/mina-icon.png": png["mina-phoenix-app-icon-256.png"],
        root / "frontend/control-plane-desktop/mina-mark.png": png["mina-phoenix-icon-128.png"],
    }
    # macOS (.icns via iconutil) and Linux (hicolor) icon sets used by electron-builder
    for s in (16, 32, 48, 64, 128, 256, 512, 1024):
        targets[root / f"frontend/build/icons/{s}x{s}.png"] = png[f"mina-phoenix-app-icon-{s}.png"]
    for path, data in targets.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        print("installed", path.relative_to(root))


if __name__ == "__main__":
    main()
