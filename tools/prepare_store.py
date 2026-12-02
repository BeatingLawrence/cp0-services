#!/usr/bin/env python3
"""Render reproducible listing assets with demo data and no device writes."""
from pathlib import Path
import sys
import tempfile
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUTPUT = ROOT / 'build' / 'store'


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    icon = Image.new('RGBA', (400, 400), '#0e1721')
    draw = ImageDraw.Draw(icon)
    draw.rounded_rectangle((13, 13, 387, 387), 80, fill='#182a3a', outline='#31576a', width=8)
    for index, on in enumerate((True, False, True)):
        y = 93 + index*87
        draw.rounded_rectangle((69, y, 331, y+51), 24, fill='#31576a')
        draw.ellipse((269 if on else 79, y+9, 302 if on else 112, y+42), fill='#5ce5b5' if on else '#91a4b7')
        draw.rounded_rectangle((93 if on else 143, y+22, 234 if on else 282, y+28), 3, fill='#eef5fa')
    icon.resize((256, 256), Image.Resampling.LANCZOS).save(OUTPUT / 'icon.png')
    import services
    ui = services.UI(demo=True)
    try:
        ui.render().save(OUTPUT / 'list.png')
        ui.page = 'detail'
        ui.render().save(OUTPUT / 'detail.png')
        ui.page = 'list'
        for service, action in zip(ui.services, ('stop', 'start', 'restart')):
            ui.pending[service.key] = services.PendingAction(action, service, None, ui.clock())
        ui.render().save(OUTPUT / 'transitions.png')
    finally:
        ui.close()
    print(OUTPUT)


if __name__ == '__main__':
    main()
