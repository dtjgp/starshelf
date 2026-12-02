"""Draw the Starshelf app icon (Plan A, "Cobalt Glass Shelf"): stars resting on frosted glass shelves,
i.e. starred repos sorted into lists.

    python3 make_icon.py            # writes AppIcon.icns and AppIcon.icon next to this script
    python3 make_icon.py --preview DIR   # also saves every size / appearance as PNG for checking

Two outputs:
  * AppIcon.icns - classic icon for macOS 14/15 (Pillow drawings below, packed with iconutil).
  * AppIcon.icon - layered Icon Composer document for macOS 26+: vector layers (hero star with an AI
    sparkle, shelf stars, glass shelves, a cobalt glow) on a cobalt fill with a darker fill in Dark
    mode. The system renders the Default, Dark, Clear and Tinted appearances from it; build_app.sh
    compiles it into Assets.car with actool.

Look: a midnight-cobalt tile (#274BA8 -> #17274E -> #0D1322) with a soft cobalt glow at the top and a
thin inner rim; frosted-glass shelves (white -> #DBEAFE -> #93C5FD); list-coloured stars (crimson,
cobalt, emerald) and a pearl-white hero star. No gold: in Starshelf gold only means "changed".
Three drawings, simplified for their size:
  * full  (128 pt and up): two shelves; three coloured stars on top, the hero star and a sparkle below
  * small (32 pt): one shelf with the hero star between a crimson and an emerald star
  * tiny  (16 pt): one shelf with a bold hero star
Point sizes are used so a 32 pt icon on a Retina screen (64 px) still gets the simple drawing.
"""
from __future__ import annotations

import math
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

S = 4                      # supersampling factor
W = 1024 * S
TILE = (100, 924)          # macOS icon grid: 824 px body inside a 1024 canvas
RADIUS = 186
BG = [(0.0, (39, 75, 168, 255)), (0.52, (23, 39, 78, 255)), (1.0, (13, 19, 34, 255))]          # #274BA8 #17274E #0D1322
BG_DARK = [(0.0, (24, 46, 108, 255)), (0.52, (14, 24, 50, 255)), (1.0, (7, 10, 19, 255))]
GLOW = [(0.0, (96, 165, 250, 87)), (1.0, (96, 165, 250, 0))]                                       # #60A5FA 34% -> 0
GLASS = [(0.0, (255, 255, 255, 235)), (0.55, (219, 234, 254, 184)), (1.0, (147, 197, 253, 115))]  # frosted shelf
HERO = [(0.0, (255, 255, 255, 255)), (0.65, (226, 236, 255, 255)), (1.0, (156, 192, 255, 255))]   # pearl-white
CRIMSON, COBALT, EMERALD = (224, 79, 109), (91, 141, 255), (52, 199, 155)                        # #E04F6D #5B8DFF #34C79B
SPARK, SPARK_2 = (147, 197, 253), (255, 255, 255)                                                # #93C5FD, white
TIP = 0.809                # a star's lower tips sit this far below its centre (times the radius)

# (file name in the .iconset, pixel size, drawing)
SIZES = [("icon_16x16.png", 16, "tiny"), ("icon_16x16@2x.png", 32, "tiny"),
         ("icon_32x32.png", 32, "small"), ("icon_32x32@2x.png", 64, "small"),
         ("icon_128x128.png", 128, "full"), ("icon_128x128@2x.png", 256, "full"),
         ("icon_256x256.png", 256, "full"), ("icon_256x256@2x.png", 512, "full"),
         ("icon_512x512.png", 512, "full"), ("icon_512x512@2x.png", 1024, "full")]


def sc(v: float) -> float:
    return v * S


def star(cx: float, cy: float, r: float, ratio: float = 0.46) -> list[tuple[float, float]]:
    return [(sc(cx + (r if i % 2 == 0 else r * ratio) * math.cos(math.radians(-90 + i * 36))),
             sc(cy + (r if i % 2 == 0 else r * ratio) * math.sin(math.radians(-90 + i * 36)))) for i in range(10)]


def sparkle(cx: float, cy: float, r: float, steps: int = 24) -> list[tuple[float, float]]:
    """A four-point starlight: four quadratic curves through the tips, pinched towards the centre."""
    k = r * 0.24
    tips = [(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)]
    ctrl = [(cx, cy - k), (cx, cy + k), (cx, cy + k), (cx, cy - k)]
    pts = []
    for i in range(4):
        (x0, y0), (x1, y1), (qx, qy) = tips[i], tips[(i + 1) % 4], ctrl[i]
        for j in range(steps):
            t = j / steps
            pts.append((sc((1 - t) ** 2 * x0 + 2 * (1 - t) * t * qx + t * t * x1),
                        sc((1 - t) ** 2 * y0 + 2 * (1 - t) * t * qy + t * t * y1)))
    return pts


def _lut(stops: list, channel: int) -> list[int]:
    out = []
    for i in range(256):
        t = i / 255
        for (a, ca), (b, cb) in zip(stops, stops[1:]):
            if t <= b or b == stops[-1][0]:
                u = 0 if b == a else min(1.0, max(0.0, (t - a) / (b - a)))
                out.append(round(ca[channel] + (cb[channel] - ca[channel]) * u))
                break
    return out


def gradient(size: tuple[int, int], stops: list, axis: tuple[float, float, float, float] | None = None,
             radial: tuple[float, float, float] | None = None) -> Image.Image:
    """An RGBA gradient of ``size``. ``axis`` = (x1, y1, x2, y2) like SVG objectBoundingBox (0..1);
    ``radial`` = (cx, cy, r) in the same units. Computed on a 256 grid, then smoothly scaled."""
    n = 256
    t = Image.new("L", (n, n))
    vals = []
    for y in range(n):
        for x in range(n):
            u, v = (x + 0.5) / n, (y + 0.5) / n
            if radial:
                f = math.hypot(u - radial[0], v - radial[1]) / radial[2]
            else:
                x1, y1, x2, y2 = axis or (0.5, 0, 0.5, 1)
                dx, dy = x2 - x1, y2 - y1
                f = ((u - x1) * dx + (v - y1) * dy) / (dx * dx + dy * dy)
            vals.append(round(255 * min(1.0, max(0.0, f))))
    t.putdata(vals)
    t = t.resize(size, Image.BICUBIC)
    return Image.merge("RGBA", [t.point(_lut(stops, c)) for c in range(4)])


def blurred(draw_fn, blur: float) -> Image.Image:
    layer = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    draw_fn(ImageDraw.Draw(layer))
    return layer.filter(ImageFilter.GaussianBlur(sc(blur)))


def paint(canvas: Image.Image, fill: Image.Image, shape) -> None:
    """Composite the gradient ``fill`` (canvas-sized) through a mask drawn by ``shape(draw)``."""
    mask = Image.new("L", (W, W), 0)
    shape(ImageDraw.Draw(mask))
    layer = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    layer.paste(fill, (0, 0), ImageChops.multiply(mask, fill.getchannel("A")))
    canvas.alpha_composite(layer)


def boxed(stops: list, box: tuple[float, float, float, float], **kw) -> Image.Image:
    """A canvas-sized image holding a gradient laid out over ``box`` (x0, y0, x1, y1 in 1024 units)."""
    x0, y0, x1, y1 = (round(sc(v)) for v in box)
    img = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    img.paste(gradient((x1 - x0, y1 - y0), stops, **kw), (x0, y0))
    return img


def tile(bg: list = BG) -> Image.Image:
    """The rounded-square body: diagonal cobalt gradient, top glow, inner rim, soft drop shadow."""
    a, b = TILE
    canvas = blurred(lambda d: d.rounded_rectangle([sc(a), sc(a + 12), sc(b), sc(b + 12)], radius=sc(RADIUS),
                                                   fill=(0, 0, 0, 90)), 14)
    body = lambda d: d.rounded_rectangle([sc(a), sc(a), sc(b), sc(b)], radius=sc(RADIUS), fill=255)  # noqa: E731
    paint(canvas, boxed(bg, (a, a, b, b), axis=(0.15, 0, 0.85, 1)), body)
    paint(canvas, boxed(GLOW, (a, a, b, b), radial=(0.5, 0.22, 0.65)), body)
    d = ImageDraw.Draw(canvas)
    d.rounded_rectangle([sc(a + 4), sc(a + 4), sc(b - 4), sc(b - 4)], radius=sc(RADIUS - 4),
                        outline=(255, 255, 255, 41), width=round(sc(6)))
    return canvas


def shelf(canvas: Image.Image, x0: float, x1: float, y: float, h: float, solid: float = 0.0) -> None:
    """A frosted glass plank with a soft shadow below. ``solid`` (0..1) makes it more opaque for
    small sizes, where a translucent shelf would vanish into the tile."""
    r = h / 2
    canvas.alpha_composite(blurred(lambda d: d.rounded_rectangle([sc(x0 + h / 3), sc(y + h * 0.7), sc(x1 - h / 3), sc(y + h * 1.3)],
                                                                 radius=sc(r), fill=(0, 0, 0, 84)), h / 5))
    stops = [(o, c[:3] + (round(c[3] + (255 - c[3]) * solid),)) for o, c in GLASS]
    paint(canvas, boxed(stops, (x0, y, x1, y + h)), lambda d: d.rounded_rectangle(
        [sc(x0), sc(y), sc(x1), sc(y + h)], radius=sc(r), fill=255))
    ImageDraw.Draw(canvas).rounded_rectangle([sc(x0), sc(y), sc(x1), sc(y + h)], radius=sc(r),
                                             outline=(255, 255, 255, 150), width=round(sc(max(3, h / 14))))


def standing_star(canvas: Image.Image, cx: float, shelf_y: float, r: float, color: tuple[int, int, int]) -> None:
    """A faceted list-coloured star whose lower tips rest on a shelf top at ``shelf_y``."""
    cy = shelf_y - TIP * r + 4
    canvas.alpha_composite(blurred(lambda d: d.polygon(star(cx, cy + r * 0.07, r), fill=(4, 10, 28, 90)), r * 0.07))
    d = ImageDraw.Draw(canvas)
    pts = star(cx, cy, r)
    d.polygon(pts, fill=color + (255,))
    light = tuple(min(255, c + 30) for c in color)
    d.polygon([(sc(cx), sc(cy))] + pts[7:10] + [pts[0]], fill=light + (255,))   # lit facet, upper left
    dark = tuple(max(0, c - 26) for c in color)
    d.polygon([(sc(cx), sc(cy))] + pts[3:6], fill=dark + (255,))                 # shaded facet, lower right


def hero_star(canvas: Image.Image, cx: float, shelf_y: float, r: float) -> None:
    """The pearl-white hero star (never gold), with a deep cobalt shadow."""
    cy = shelf_y - TIP * r + 4
    canvas.alpha_composite(blurred(lambda d: d.polygon(star(cx, cy + r * 0.09, r), fill=(8, 18, 38, 110)), r * 0.06))
    paint(canvas, boxed(HERO, (cx - r, cy - r, cx + r, cy + r), axis=(0.2, 0, 0.8, 1)),
          lambda d: d.polygon(star(cx, cy, r), fill=255))


def spark(canvas: Image.Image, cx: float, cy: float, r: float, color: tuple[int, int, int], alpha: int) -> None:
    layer = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    ImageDraw.Draw(layer).polygon(sparkle(cx, cy, r), fill=color + (alpha,))
    canvas.alpha_composite(layer)


def draw(kind: str, bg: list = BG) -> Image.Image:
    canvas = tile(bg)
    if kind == "full":
        shelf(canvas, 196, 828, 412, 40, solid=0.3)
        shelf(canvas, 196, 828, 778, 44, solid=0.3)
        for x, color in ((308, CRIMSON), (512, COBALT), (716, EMERALD)):
            standing_star(canvas, x, 412, 86, color)
        hero_star(canvas, 512, 778, 162)
        spark(canvas, 706, 560, 44, SPARK, 235)
        spark(canvas, 754, 622, 22, SPARK_2, 205)
    elif kind == "small":
        shelf(canvas, 160, 864, 700, 76, solid=0.55)
        standing_star(canvas, 246, 700, 104, CRIMSON)
        standing_star(canvas, 778, 700, 104, EMERALD)
        hero_star(canvas, 512, 700, 222)
    else:  # tiny
        shelf(canvas, 180, 844, 724, 104, solid=0.75)
        hero_star(canvas, 512, 724, 282)
    return canvas.resize((1024, 1024), Image.LANCZOS)


# --------------------------------------------------------------------------- layered icon (macOS 26+)
ICTOOL = Path("/Applications/Xcode.app/Contents/Applications/Icon Composer.app/Contents/Executables/ictool")
APPEARANCES = ("Default", "Dark", "ClearLight", "ClearDark", "TintedLight", "TintedDark")


def _hex(c: tuple[int, ...]) -> str:
    return "#%02x%02x%02x" % c[:3]


def _srgb(c: tuple[int, ...]) -> str:
    return "srgb:" + ",".join(f"{v / 255:.5f}" for v in c[:3]) + ",1.00000"


def _pts(points: list[tuple[float, float]]) -> str:
    return " ".join(f"{x / S:.1f},{y / S:.1f}" for x, y in points)


def _stops(stops: list) -> str:
    return "".join(f'<stop offset="{o:g}" stop-color="{_hex(c)}" stop-opacity="{c[3] / 255:.2f}"/>' for o, c in stops)


def _svg(body: str, defs: str = "") -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024">'
            f'{"<defs>" + defs + "</defs>" if defs else ""}{body}</svg>\n')


def write_icon_document(out: Path) -> None:
    """The full drawing as an Icon Composer document. Its canvas is the whole 1024 square (the system
    applies the rounded shape and its own glass edge), so the 824 px tile layout is scaled up by 1.1
    around the centre."""
    k = 1.1
    f = lambda v: 512 + (v - 512) * k  # noqa: E731
    shelves, shelf_defs = "", f'<linearGradient id="glass" x1="0" y1="0" x2="0" y2="1">{_stops(GLASS)}</linearGradient>'
    for y, h in ((412, 40), (778, 44)):
        hh = h * k
        shelves += (f'<rect x="{f(196):.1f}" y="{f(y):.1f}" width="{(828 - 196) * k:.1f}" height="{hh:.1f}" rx="{hh / 2:.1f}" '
                    f'fill="url(#glass)" stroke="#ffffff" stroke-opacity="0.6" stroke-width="3"/>')
    top = "".join(f'<polygon points="{_pts(star(f(x), f(412) - TIP * 86 * k + 4, 86 * k))}" fill="{_hex(c)}"/>'
                  for x, c in ((308, CRIMSON), (512, COBALT), (716, EMERALD)))
    hero_defs = f'<linearGradient id="hero" x1="0.2" y1="0" x2="0.8" y2="1">{_stops(HERO)}</linearGradient>'
    hero = (f'<polygon points="{_pts(star(512, f(778) - TIP * 162 * k + 4, 162 * k))}" fill="url(#hero)"/>'
            f'<polygon points="{_pts(sparkle(f(706), f(560), 44 * k))}" fill="{_hex(SPARK)}" fill-opacity="0.92"/>'
            f'<polygon points="{_pts(sparkle(f(754), f(622), 22 * k))}" fill="#ffffff" fill-opacity="0.8"/>')
    glow_defs = f'<radialGradient id="glow" cx="0.5" cy="0.2" r="0.62">{_stops(GLOW)}</radialGradient>'
    glow = '<rect x="0" y="0" width="1024" height="1024" fill="url(#glow)"/>'
    if out.exists():
        shutil.rmtree(out)
    (out / "Assets").mkdir(parents=True)
    for name, body, defs in (("hero-star.svg", hero, hero_defs), ("shelf-stars.svg", top, ""),
                             ("shelves.svg", shelves, shelf_defs), ("glow.svg", glow, glow_defs)):
        (out / "Assets" / name).write_text(_svg(body, defs), encoding="utf-8")
    diagonal = {"start": {"x": 0.35, "y": 0}, "stop": {"x": 0.65, "y": 1}}
    doc = {
        "fill": {"linear-gradient": [_srgb(BG[0][1]), _srgb(BG[2][1])], "orientation": diagonal},
        "fill-specializations": [{"appearance": "dark", "value": {
            "linear-gradient": [_srgb(BG_DARK[0][1]), _srgb(BG_DARK[2][1])], "orientation": diagonal}}],
        # Groups are listed front to back. The hero star and the shelf stars keep their colours in
        # Default and Dark; in Tinted mode they turn near-white, so after tinting they stay the
        # brightest parts. The cobalt glow is hidden where the system draws its own tint.
        "groups": [
            {"name": "Hero star", "layers": [{"image-name": "hero-star.svg", "name": "hero-star",
                                              "fill-specializations": [{"appearance": "tinted", "value": {"solid": _srgb((255, 255, 255))}}]}],
             "shadow": {"kind": "layer-color", "opacity": 0.5}, "translucency": {"enabled": True, "value": 0.2}},
            {"name": "Shelf stars", "layers": [{"image-name": "shelf-stars.svg", "name": "shelf-stars",
                                                "fill-specializations": [{"appearance": "tinted", "value": {"solid": _srgb((236, 236, 236))}}]}],
             "shadow": {"kind": "layer-color", "opacity": 0.5}, "translucency": {"enabled": True, "value": 0.2}},
            {"name": "Glass shelves", "layers": [{"image-name": "shelves.svg", "name": "shelves",
                                                  "fill-specializations": [{"appearance": "tinted", "value": {"solid": _srgb((215, 215, 215))}}]}],
             "shadow": {"kind": "neutral", "opacity": 0.4}, "translucency": {"enabled": True, "value": 0.35}},
            {"name": "Cobalt glow", "layers": [{"image-name": "glow.svg", "name": "glow",
                                                "hidden-specializations": [{"appearance": "tinted", "value": True}]}],
             "shadow": {"kind": "none", "opacity": 0.5}, "translucency": {"enabled": False, "value": 0.5}},
        ],
        "supported-platforms": {"squares": ["macOS"]},
    }
    import json
    (out / "icon.json").write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


def render_appearances(doc: Path, out_dir: Path, sizes: tuple[int, ...] = (1024, 64, 32)) -> None:
    """PNG previews of every appearance, rendered by Icon Composer's own ictool (if installed)."""
    if not ICTOOL.exists():
        print("ictool not found (needs Xcode with Icon Composer); skipped appearance previews")
        return
    out_dir.mkdir(parents=True, exist_ok=True)
    for look in APPEARANCES:
        for px in sizes:
            extra = ["--tint-color", "0.6", "--tint-strength", "0.8"] if look.startswith("Tinted") else []
            subprocess.run([str(ICTOOL), str(doc), "--export-image", "--output-file", str(out_dir / f"{look}-{px}.png"),
                            "--platform", "macOS", "--rendition", look, "--width", str(px), "--height", str(px),
                            "--scale", "1", *extra], check=True, capture_output=True)


def main(argv: list[str]) -> None:
    here = Path(__file__).resolve().parent
    preview = Path(argv[argv.index("--preview") + 1]) if "--preview" in argv else None
    drawings = {kind: draw(kind) for kind in ("full", "small", "tiny")}
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "AppIcon.iconset"
        iconset.mkdir()
        for name, px, kind in SIZES:
            drawings[kind].resize((px, px), Image.LANCZOS).save(iconset / name)
        if preview:
            preview.mkdir(parents=True, exist_ok=True)
            for f in iconset.iterdir():
                shutil.copy(f, preview / f.name)
        out = here / "AppIcon.icns"
        if shutil.which("iconutil"):
            subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out)], check=True)
        else:  # not on macOS: Pillow derives the small sizes from the full drawing
            drawings["full"].save(out)
    print("wrote", out)
    doc = here / "AppIcon.icon"
    write_icon_document(doc)
    print("wrote", doc)
    if preview:
        render_appearances(doc, preview / "appearances")


if __name__ == "__main__":
    main(sys.argv[1:])
