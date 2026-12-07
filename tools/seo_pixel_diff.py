"""Pixel-diff two folders of screenshots (tools/seo_screens.py output).

    python tools/seo_pixel_diff.py docs/seo/baseline/local docs/seo/after/local

Prints identical / DIFF (with the bounding box) / SIZE per PNG and exits 1 if
any differ. Known-rotating content is masked first: the Future Saints home
"Take a Quiz" card picks a different quiz on each load (fs-home, both widths).
"""
import os
import sys

from PIL import Image, ImageChops, ImageDraw

# file name -> boxes (left, top, right, bottom) blanked in both images
MASKS = {
    "fs-home-1440.png": [(780, 1560, 1290, 1660)],
    "fs-home-390.png": [(70, 3155, 330, 3230)],
}


def load(path, name):
    image = Image.open(path).convert("RGB")
    draw = ImageDraw.Draw(image)
    for box in MASKS.get(name, []):
        draw.rectangle(box, fill=(255, 0, 255))
    return image


def main():
    before_dir, after_dir = sys.argv[1], sys.argv[2]
    failed = False
    for name in sorted(os.listdir(before_dir)):
        if not name.endswith(".png"):
            continue
        after_path = os.path.join(after_dir, name)
        if not os.path.exists(after_path):
            print(f"{name}: MISSING in {after_dir}")
            failed = True
            continue
        a, b = load(os.path.join(before_dir, name), name), load(after_path, name)
        if a.size != b.size:
            print(f"{name}: SIZE {a.size} -> {b.size}")
            failed = True
            continue
        box = ImageChops.difference(a, b).getbbox()
        print(f"{name}: " + ("identical" if box is None else f"DIFF {box}"))
        failed = failed or box is not None
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
