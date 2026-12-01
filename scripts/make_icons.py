"""Icone dell'app: mascotte su fondo pieno, versione chiara e scura.

uv run --with pillow python scripts/make_icons.py <mascotte-chiara.png> <mascotte-scura.png>

- chiara: mascotte default su panna #f2f0e9 (fondo della pagina in tema chiaro)
- scura:  mascotte color panna su #131114 (fondo della pagina in tema scuro)
Scrive le icone di Tauri (desktop/src-tauri/icons, dalla chiara: ripiego per macOS < 26) e l'icona
desktop/src-tauri/AppIcon.icon (formato Icon Composer) con la variante scura, che build_dist.sh compila con
actool: macOS 26 sceglie da solo l'icona secondo l'aspetto del sistema.
"""
import json
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
ICONS = ROOT / "desktop/src-tauri/icons"
LIGHT_BG, DARK_BG = (242, 240, 233), (19, 17, 20)


def icon(mascot: Path, bg, shadow_alpha: int) -> Image.Image:
    """1024×1024 secondo la griglia delle icone macOS: riquadro 824 px con angoli da 185 px, ombra leggera."""
    S, box, r = 1024, 824, 185
    off = (S - box) // 2
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((off, off + 10, off + box, off + box + 10), r, fill=(0, 0, 0, 70))
    out.alpha_composite(sh.filter(ImageFilter.GaussianBlur(14)))
    tile = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(tile).rounded_rectangle((off, off, off + box, off + box), r, fill=bg + (255,))
    # ombra a terra, sempre scura: un'ellisse morbida sotto i piedi
    m = Image.open(mascot).convert("RGBA")
    m = m.crop(m.getbbox())
    h = int(box * 0.70); w = int(m.width * h / m.height)
    if w > box * 0.78:
        w = int(box * 0.78); h = int(m.height * w / m.width)
    m = m.resize((w, h), Image.LANCZOS)
    x, y = (S - w) // 2, off + int(box * 0.53) - h // 2
    g = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(g).ellipse((S // 2 - int(w * 0.42), y + h - 34, S // 2 + int(w * 0.42), y + h + 26), fill=(0, 0, 0, shadow_alpha))
    tile.alpha_composite(g.filter(ImageFilter.GaussianBlur(18)))
    tile.alpha_composite(m, (x, y))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((off, off, off + box, off + box), r, fill=255)
    tile.putalpha(Image.composite(tile.getchannel("A"), Image.new("L", (S, S), 0), mask))
    out.alpha_composite(tile)
    return out


def main(light: str, dark: str):
    li, di = icon(Path(light), LIGHT_BG, 60), icon(Path(dark), DARK_BG, 170)
    # icone di Tauri (fallback e sistemi senza catalogo): la chiara
    li.save(ICONS / "icon.png")
    li.save(ICONS / "icon.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])   # Windows
    for size, name in ((32, "32x32.png"), (128, "128x128.png"), (256, "128x128@2x.png")):
        li.resize((size, size), Image.LANCZOS).save(ICONS / name)
    iconset = Path("/tmp/kp-icon.iconset"); iconset.mkdir(exist_ok=True)
    for s in (16, 32, 128, 256, 512):
        li.resize((s, s), Image.LANCZOS).save(iconset / f"icon_{s}x{s}.png")
        li.resize((s * 2, s * 2), Image.LANCZOS).save(iconset / f"icon_{s}x{s}@2x.png")
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(ICONS / "icon.icns")], check=True)
    # icona macOS 26 (formato Icon Composer): fondo pieno e mascotte, con la variante per l'aspetto scuro.
    # Il catalogo classico per Mac ignora le varianti scure; questo invece le supporta (build_dist.sh lo compila).
    ic = ROOT / "desktop/src-tauri/AppIcon.icon"; (ic / "Assets").mkdir(parents=True, exist_ok=True)
    for src, tag in ((light, "light"), (dark, "dark")):
        m = Image.open(src).convert("RGBA"); m = m.crop(m.getbbox())
        S = 1024; h = int(S * 0.62); w = int(m.width * h / m.height)
        m = m.resize((w, h), Image.LANCZOS); c = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        c.alpha_composite(m, ((S - w) // 2, (S - h) // 2 + 20)); c.save(ic / "Assets" / f"mascot-{tag}.png")
    srgb = lambda c: "srgb:" + ",".join(f"{v / 255:.5f}" for v in c) + ",1.00000"
    (ic / "icon.json").write_text(json.dumps({
        "fill": {"solid": srgb(LIGHT_BG)},
        "fill-specializations": [{"appearance": "dark", "value": {"solid": srgb(DARK_BG)}}],
        "groups": [{
            "layers": [
                {"image-name": "mascot-dark.png", "name": "mascot-dark",
                 "hidden-specializations": [{"value": True}, {"appearance": "dark", "value": False}]},
                {"image-name": "mascot-light.png", "name": "mascot-light",
                 "hidden-specializations": [{"appearance": "dark", "value": True}]}],
            "shadow": {"kind": "neutral", "opacity": 0.5},
            "translucency": {"enabled": False, "value": 0.5}}],
        "supported-platforms": {"squares": "shared"}}, indent=2))
    li.save("/tmp/kp-icon-light.png"); di.save("/tmp/kp-icon-dark.png")
    print("icone scritte:", ICONS, ROOT / "desktop/src-tauri/AppIcon.icon")


if __name__ == "__main__":
    main(*sys.argv[1:3])
