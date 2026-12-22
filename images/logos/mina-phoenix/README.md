# MINA Phoenix logo kit

This kit is built from the supplied artwork, `mina-phoenix-source.webp` (1254 × 1254 px, on black). Every other file is generated from it by `images/logos/build_phoenix_assets.py`, which uses headless Microsoft Edge. To rebuild the kit, run:

```powershell
python images/logos/build_phoenix_assets.py
```

## The design

A phoenix rises with its wings raised and spread. It's drawn as broad, curved strips of brushed metal in two finishes: **crimson red** and **royal gold**. Below the bird, **MINA** is set in wide-spaced silver capitals.

- **Wings.** Each wing is three layered feathers that alternate red, gold, red. They curve up and outward, framing the bird like a crest. The mirrored wings make the mark balanced and heraldic.
- **Head and neck.** One gold S-curve forms the neck and head. A swept-back crest and a hooked beak face right, toward the future. That's the direction readers move through a page.
- **Body and tail.** A red ribbon sweeps down from the left wing and becomes the tail.
- **Three gold bars.** At the foot of the mark, three slanted gold bars stack like speed lines. They carry the integration story: data streams or message lanes moving fast and in step, and the layered pipeline (connect, transform, deliver) that MINA runs. They also read as the bird's tail feathers turning into motion.
- **Wordmark.** M I N A in a wide, geometric sans-serif with letter-spacing that feels engineered. Its brushed-silver finish suits enterprise software.

### What it says about the product

| Element | Meaning for an integration platform |
| --- | --- |
| Phoenix rising | Resilience and recovery: integrations that retry, self-heal and keep running; legacy systems reborn as modern APIs |
| Spread wings | Reach: one platform spanning many systems and partners |
| Red and gold | Royal, premium and confident, in colours with deep roots in Indian tradition |
| Three gold bars | Data in motion: streams, pipelines and speed |
| Silver wordmark | Precise, technical and enterprise-grade |

## Colours (sampled from the artwork)

| Role | Highlight | Shadow | Suggested flat colour |
| --- | --- | --- | --- |
| Phoenix crimson | `#E92F33` | `#620707` | `#C8161E` |
| Royal gold | `#F3D47B` | `#8F611D` | `#D4A843` |
| Wordmark silver | `#DADADA` | (gradient to grey) | `#B9B9C0` |
| Background | `#000000` (dark) or white | | |

The light versions of the lockups and wordmark recolour MINA in charcoal (`#3B3B44` to `#111116`) so it reads on white.

## Files

| File | Use |
| --- | --- |
| `mina-phoenix-icon-{16,24,32,48,64,128,180,192,256,512,1024}.png` | Phoenix mark only, transparent background, centred in a square |
| `mina-phoenix-app-icon-{same sizes}.png` | Mark on a dark rounded tile with a thin gold rim, for app, installer, taskbar and PWA icons |
| `favicon.ico` | Browser favicon, 16, 32 and 48 px |
| `mina-phoenix-lockup-stacked-dark.png` / `-light.png` | Mark above MINA (as in the source); dark is for dark backgrounds (silver text), light is for light backgrounds (charcoal text) |
| `mina-phoenix-lockup-horizontal-dark.png` / `-light.png` | Mark beside MINA with a gold rule and an INTEGRATION PLATFORM tagline, for app headers and the sign-in screen |
| `mina-phoenix-wordmark-dark.png` / `-light.png` | MINA lettering on its own |
| `mina-phoenix-mark.png` | The mark at full source resolution (858 × 783 px), transparent |

## Usage guidance

- **Backgrounds.** The mark was designed on black and looks best on black or very dark surfaces. It also works on white. Avoid mid-tone reds or golds behind it.
- **Smallest sizes.** At 16 px the bird reads as a red-and-gold winged shape, and the three bars merge. Use the dark tile (`app-icon`) wherever it might sit on a busy or mid-tone background.
- **Clear space.** Keep space around the mark at least the height of one gold bar, roughly 6% of the mark's height.
- **Don't** stretch it, recolour the bird, add outlines or drop shadows, or put the silver wordmark on a light background.

## Limitations of a raster source

- The kit is made of PNGs, not vectors. The mark is 858 px wide in the source, so the 1024 px icon is upscaled about 1.2× and is a little soft. For print, signage or anything larger than about 800 px, the logo should be redrawn as a vector (SVG).
- The brushed-metal gradients and highlights don't reduce to one colour. Embroidery, engraving, fax, one-colour print and very small UI states need a flat version in the suggested flat colours.
- Rising phoenixes are a common motif. Before registering the logo, run a trademark search in your classes (software, IT services) to check it isn't confusingly similar to an existing mark.
