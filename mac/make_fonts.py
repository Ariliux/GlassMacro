"""Build mac/fonts: free twins of the Windows fonts GlassMacro uses, sized
and spaced like the Windows ones so the Mac app looks the same.

  GlassMacro Text (+ Bold)      <- Microsoft Selawik (SIL OFL), Segoe UI's line spacing, plus
                                   the symbols GlassMacro draws with Segoe UI Symbol
                                   (from DejaVu Sans, sized like Segoe UI Symbol's)
  GlassMacro Text Semibold      <- Microsoft Selawik Semibold (SIL OFL), same symbols
  GlassMacro Mono               <- Inconsolata (SIL OFL), Consolas' width and line spacing
  GlassMacro Icons              <- Microsoft Fluent System Icons (MIT), each icon at the
                                   size, place and codepoint of its Segoe Fluent Icons twin

Only numbers (sizes, spacing, icon boxes) are read from the Windows fonts; no
Windows glyph is copied. Run on Windows with fontTools:
  python make_fonts.py <folder with the downloads> <out folder>
"""
import json
import os
import shutil
import sys

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont

WIN = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
SRC, OUT = sys.argv[1], sys.argv[2]

# Segoe Fluent Icons codepoint (what glassmacro.py draws) -> Fluent System Icons name
ICONS = {
    0xE80F: "home", 0xE81C: "history", 0xE9D2: "data_area", 0xE9F9: "document_data",
    0xF272: "target_arrow", 0xE7A7: "arrow_undo", 0xEA8F: "alert", 0xE713: "settings",
    0xE946: "info", 0xE790: "color", 0xE718: "pin", 0xE840: "pin", 0xE7B3: "eye",
}


# what glassmacro.py draws with its symbol font (Segoe UI Symbol on Windows)
SYMBOLS = "\u2010\u21ba\u2261\u2302\u24d8\u25a0\u25a4\u25b2\u25b3\u25b6\u25b8\u25c6\u25ce\u25cf" \
          "\u25f7\u2699\u2709\u2713\u2726\u275a\u279c\u2922"
# not in DejaVu Sans: the Fluent icon instead
SYMBOL_ICONS = {0x24D8: "info", 0x2922: "arrow_maximize"}


def fit(src_box, dst_box, stretch=False):
    """The transform that puts src_box on dst_box (same middle; same size,
    keeping the shape unless stretch)."""
    fx0, fy0, fx1, fy1 = src_box
    sx0, sy0, sx1, sy1 = dst_box
    kx, ky = (sx1 - sx0) / max(1, fx1 - fx0), (sy1 - sy0) / max(1, fy1 - fy0)
    if not stretch:
        kx = ky = min(kx, ky)
    return (kx, 0, 0, ky, (sx0 + sx1) / 2 - (fx0 + fx1) / 2 * kx,
            (sy0 + sy1) / 2 - (fy0 + fy1) / 2 * ky)


def add_symbols(font):
    """Put Segoe-UI-Symbol-sized twins of SYMBOLS into a text font."""
    seg = TTFont(os.path.join(WIN, "seguisym.ttf"))
    dv = TTFont(os.path.join(SRC, "DejaVuSans.ttf"))
    flu = TTFont(os.path.join(SRC, "FluentSystemIcons-Regular.ttf"))
    names = json.load(open(os.path.join(SRC, "FluentSystemIcons-Regular.json"), encoding="utf-8"))
    sgs, dgs, fgs = seg.getGlyphSet(), dv.getGlyphSet(), flu.getGlyphSet()
    scmap, dcmap, fcmap = seg.getBestCmap(), dv.getBestCmap(), flu.getBestCmap()
    k = font["head"].unitsPerEm / seg["head"].unitsPerEm
    have = font.getBestCmap()
    order = list(font.getGlyphOrder())
    glyf, hmtx = font["glyf"], font["hmtx"]
    for tag in ("hdmx", "LTSH", "VDMX"):          # per-glyph-count tables: rebuilt by nobody, drop
        if tag in font:
            del font[tag]
    for ch in SYMBOLS:
        cp = ord(ch)
        if cp in have:
            continue
        if cp in SYMBOL_ICONS:
            gs, src = fgs, fcmap[names[f"ic_fluent_{SYMBOL_ICONS[cp]}_20_regular"]]
        else:
            gs, src = dgs, dcmap[cp]
        box = [v * k for v in bounds(sgs, scmap[cp])]
        t = fit(bounds(gs, src), box)
        pen = TTGlyphPen(None)
        gs[src].draw(TransformPen(Cu2QuPen(pen, 1.0, reverse_direction=False), t))
        name = f"gmsym{cp:04X}"
        order.append(name)
        font.setGlyphOrder(order)
        glyf.glyphOrder = order
        glyf[name] = pen.glyph()
        glyf[name].recalcBounds(glyf)
        hmtx[name] = (int(round(seg["hmtx"][scmap[cp]][0] * k)), getattr(glyf[name], "xMin", 0))
        for table in font["cmap"].tables:
            if table.isUnicode():
                table.cmap[cp] = name


def line_metrics(src, dst, scale=1.0):
    """Give dst the vertical metrics of src (Mac lays lines out with hhea)."""
    s = lambda v: int(round(v * scale))
    dst["hhea"].ascent, dst["hhea"].descent = s(src["hhea"].ascent), s(src["hhea"].descent)
    dst["hhea"].lineGap = s(src["hhea"].lineGap)
    a, b = src["OS/2"], dst["OS/2"]
    for k in ("sTypoAscender", "sTypoDescender", "sTypoLineGap", "usWinAscent", "usWinDescent"):
        setattr(b, k, s(getattr(a, k)))


def rename(font, family, style, ps):
    """A changed OFL font must not keep its Reserved Font Name: new names, own family."""
    full = family if style == "Regular" else f"{family} {style}"
    new = {1: family, 2: style, 3: f"{ps}; based on {font['name'].getDebugName(4)}",
           4: full, 6: ps}
    keep = []
    for rec in font["name"].names:
        if rec.nameID in (16, 17, 18, 21, 22):
            continue
        if rec.nameID in new:
            rec.string = new[rec.nameID]
        keep.append(rec)
    font["name"].names = keep


def text_fonts():
    seg = TTFont(os.path.join(WIN, "segoeui.ttf"))
    for src, style, family, ps in (("selawk.ttf", "Regular", "GlassMacro Text", "GlassMacroText-Regular"),
                                   ("selawkb.ttf", "Bold", "GlassMacro Text", "GlassMacroText-Bold"),
                                   ("selawksb.ttf", "Regular", "GlassMacro Text Semibold",
                                    "GlassMacroTextSemibold-Regular")):
        f = TTFont(os.path.join(SRC, "selawik", src))
        line_metrics(seg, f, f["head"].unitsPerEm / seg["head"].unitsPerEm)
        add_symbols(f)
        rename(f, family, style, ps)
        f.save(os.path.join(OUT, ps + ".ttf"))


def mono_font():
    con = TTFont(os.path.join(WIN, "consola.ttf"))
    f = TTFont(os.path.join(SRC, "Inconsolata-Regular.ttf"))
    upm = f["head"].unitsPerEm
    k = upm / con["head"].unitsPerEm
    want = int(round(con["hmtx"]["space"][0] * k))            # Consolas' one width
    glyf, hmtx = f["glyf"], f["hmtx"]
    for name in f.getGlyphOrder():
        adv, lsb = hmtx[name]
        if adv <= 0 or adv == want:
            continue
        dx = (want - adv) // 2
        g = glyf[name]
        if g.numberOfContours > 0:
            g.coordinates.translate((dx, 0))
            g.recalcBounds(glyf)
        elif g.isComposite():
            for c in g.components:
                c.x += dx
            g.recalcBounds(glyf)
        hmtx[name] = (want, lsb + dx)
    f["hhea"].advanceWidthMax = max(a for a, _ in hmtx.metrics.values())
    f["OS/2"].xAvgCharWidth = want
    line_metrics(con, f, k)
    rename(f, "GlassMacro Mono", "Regular", "GlassMacroMono-Regular")
    f.save(os.path.join(OUT, "GlassMacroMono-Regular.ttf"))


def bounds(glyphset, name, transform=None):
    bp = BoundsPen(glyphset)
    glyphset[name].draw(TransformPen(bp, transform) if transform else bp)
    return bp.bounds


def icon_font():
    seg = TTFont(os.path.join(WIN, "SegoeIcons.ttf"))
    flu = TTFont(os.path.join(SRC, "FluentSystemIcons-Regular.ttf"))
    names = json.load(open(os.path.join(SRC, "FluentSystemIcons-Regular.json"), encoding="utf-8"))
    sgs, fgs = seg.getGlyphSet(), flu.getGlyphSet()
    scmap, fcmap = seg.getBestCmap(), flu.getBestCmap()
    upm = seg["head"].unitsPerEm
    order, cmap, glyphs, metrics = [".notdef", "space"], {0x20: "space"}, {}, {}
    empty = TTGlyphPen(None).glyph()
    glyphs[".notdef"] = glyphs["space"] = empty
    metrics[".notdef"] = metrics["space"] = (seg["hmtx"][scmap[0xE80F]][0], 0)
    made = {}
    for cp, icon in ICONS.items():
        key = next(f"ic_fluent_{icon}_{s}_regular" for s in (20, 24, 16)
                   if f"ic_fluent_{icon}_{s}_regular" in names)
        sname, fname = scmap[cp], fcmap[names[key]]
        sbox, fbox = bounds(sgs, sname), bounds(fgs, fname)
        ratio = ((sbox[2] - sbox[0]) / (sbox[3] - sbox[1])) / ((fbox[2] - fbox[0]) / (fbox[3] - fbox[1]))
        t = fit(fbox, sbox, stretch=cp == 0xE9D2 or 0.8 < ratio < 1.25)   # same box as Windows' icon
        gname = made.get(key)
        if gname is None:
            gname = made[key] = f"i{cp:04X}"
            pen = TTGlyphPen(None)
            fgs[fname].draw(TransformPen(Cu2QuPen(pen, 1.0, reverse_direction=False), t))
            glyphs[gname] = pen.glyph()
            order.append(gname)
            metrics[gname] = (seg["hmtx"][sname][0], int(round(bounds(fgs, fname, t)[0])))
        cmap[cp] = gname
    fb = FontBuilder(upm, isTTF=True)
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap(cmap)
    fb.setupGlyf(glyphs)
    fb.setupHorizontalMetrics(metrics)
    fb.setupHorizontalHeader(ascent=seg["hhea"].ascent, descent=seg["hhea"].descent)
    o = seg["OS/2"]
    fb.setupOS2(sTypoAscender=o.sTypoAscender, sTypoDescender=o.sTypoDescender,
                sTypoLineGap=o.sTypoLineGap, usWinAscent=o.usWinAscent, usWinDescent=o.usWinDescent,
                fsSelection=0x40, ulCodePageRange1=1, achVendID="GLAS", usWeightClass=400)
    fb.setupNameTable({"familyName": "GlassMacro Icons", "styleName": "Regular",
                       "uniqueFontIdentifier": "GlassMacroIcons-Regular 1.0",
                       "fullName": "GlassMacro Icons", "version": "Version 1.000",
                       "psName": "GlassMacroIcons-Regular",
                       "copyright": "Icons from Microsoft Fluent UI System Icons, "
                                    "Copyright (c) 2020 Microsoft Corporation (MIT License)"})
    fb.setupPost()
    fb.save(os.path.join(OUT, "GlassMacroIcons-Regular.ttf"))


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    text_fonts()
    mono_font()
    icon_font()
    for src, dst in (("SELAWIK_LICENSE.txt", "OFL-Selawik.txt"),
                     ("DEJAVU_LICENSE.txt", "LICENSE-DejaVu.txt"),
                     ("INCONSOLATA_OFL.txt", "OFL-Inconsolata.txt"),
                     ("FLUENT_LICENSE", "LICENSE-FluentSystemIcons.txt")):
        shutil.copyfile(os.path.join(SRC, src), os.path.join(OUT, dst))
    print("\n".join(f"{n} {os.path.getsize(os.path.join(OUT, n))}" for n in sorted(os.listdir(OUT))))
