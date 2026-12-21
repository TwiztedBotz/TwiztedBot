from pathlib import Path
from PIL import Image

ROOT_DIR = Path(__file__).resolve().parent
SRC_DIR = ROOT_DIR / "dist" / "templates" / "Rejoin resources"
OUT_DIRS = [
    ROOT_DIR / "templates" / "ui",
    ROOT_DIR / "dist" / "templates" / "ui",
]

# Coordinates formatted as (left, top, right, bottom) for 1920x1080
CROPS = {
    "Screenshot 2026-11-16 133249.png": {
        "main_menu.png": (60, 440, 325, 635),          # Options / Cinematics / Credits / Exit block
        "offline.png": (1725, 32, 1895, 68),           # Highlighted OFFLINE tab (top-right)
        "character_slot.png": (1555, 86, 1895, 162),   # Top character slot (last played)
        "character_select.png": (1558, 868, 1892, 922),# CREATE NEW button (unique to char select)
        "play.png": (822, 938, 1098, 996),             # Centered Offline PLAY button
    },
    "Screenshot 2026-11-16 133303.png": {
        "online.png": (1556, 32, 1725, 68),            # Highlighted ONLINE tab (top-right)
    },
    "Screenshot 2026-11-16 133419.png": {
        "title_screen.png": (718, 775, 1202, 825),     # "PRESS ANY KEY TO BEGIN" (optional)
    },
}

for out_dir in OUT_DIRS:
    out_dir.mkdir(parents=True, exist_ok=True)

for src_name, boxes in CROPS.items():
    img = Image.open(SRC_DIR / src_name)
    for out_name, box in boxes.items():
        cropped = img.crop(box)
        for out_dir in OUT_DIRS:
            cropped.save(out_dir / out_name)
        print(f"Saved {out_name} {box}")