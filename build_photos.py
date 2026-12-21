#!/usr/bin/env python3
"""
Prepare photos for Photo Map Frames on GitHub Pages.

Run it from inside your repository folder:

    python build_photos.py "C:/Users/me/Pictures/My Album"

It creates:
    photos/       web-sized copies of your photos (location data removed from the files)
    thumbs/       small copies for the control window and the map pins
    photos.json   the list the page reads: file names, coordinates and the date taken

Then commit and push photos/, thumbs/ and photos.json together with index.html.

Setup (once):
    pip install pillow
    pip install pillow-heif      (only if you have iPhone HEIC photos)
"""
import argparse
import json
import re
import sys
from pathlib import Path

try:
    from PIL import Image, ImageOps
except ImportError:
    sys.exit("This script needs Pillow. Install it with:  pip install pillow")

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

EXTS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".heic", ".heif"}
GPS_IFD, EXIF_IFD = 0x8825, 0x8769


def to_float(v):
    try:
        return float(v)
    except TypeError:                       # very old Pillow: (numerator, denominator)
        return v[0] / v[1]


def dms(values, ref):
    d, m, s = (to_float(x) for x in values)
    deg = d + m / 60 + s / 3600
    if isinstance(ref, bytes):
        ref = ref.decode(errors="ignore")
    return -deg if str(ref).strip().upper()[:1] in ("S", "W") else deg


def read_gps(exif):
    try:
        g = exif.get_ifd(GPS_IFD)
        if 2 in g and 4 in g:
            lat, lon = dms(g[2], g.get(1, "N")), dms(g[4], g.get(3, "E"))
            if abs(lat) <= 90 and abs(lon) <= 180 and (lat or lon):
                return lat, lon
    except Exception:
        pass
    return None, None


def read_taken(exif):
    candidates = []
    try:
        e = exif.get_ifd(EXIF_IFD)
        candidates += [e.get(36867), e.get(36868)]      # DateTimeOriginal, DateTimeDigitized
    except Exception:
        pass
    candidates.append(exif.get(306))                    # DateTime (modified)
    for c in candidates:
        if isinstance(c, bytes):
            c = c.decode(errors="ignore")
        m = re.match(r"(\d{4}):(\d{2}):(\d{2})[ T](\d{2}):(\d{2}):(\d{2})", str(c or ""))
        if m and m.group(1) != "0000":
            return "{}-{}-{}T{}:{}:{}".format(*m.groups())
    return None


def save(img, path, longest, quality):
    c = img.copy()
    c.thumbnail((longest, longest), Image.Resampling.LANCZOS)
    c.save(path, "JPEG", quality=quality, optimize=True, progressive=True)   # no EXIF is written


def main():
    ap = argparse.ArgumentParser(description="Prepare photos for Photo Map Frames.")
    ap.add_argument("source", help="folder containing your original photos (subfolders are included)")
    ap.add_argument("--max", type=int, default=2400, help="longest side of the displayed photos, in pixels (default 2400)")
    ap.add_argument("--precision", type=int, default=5,
                    help="decimal places kept for coordinates (default 5; 2 is roughly a 1 km area)")
    ap.add_argument("--force", action="store_true", help="recreate images that already exist")
    ap.add_argument("--base-url", default="",
                    help="web address where you will upload the photos/ and thumbs/ folders, "
                         "for example https://photos.example.com  (leave out to serve them from the same site as index.html)")
    args = ap.parse_args()

    src = Path(args.source).expanduser()
    if not src.is_dir():
        sys.exit(f"Folder not found: {src}")
    out = Path(".")
    (out / "photos").mkdir(exist_ok=True)
    (out / "thumbs").mkdir(exist_ok=True)

    files = sorted(p for p in src.rglob("*")
                   if p.is_file() and p.suffix.lower() in EXTS and not p.name.startswith("."))
    if not files:
        sys.exit("No photos found in that folder.")

    base = args.base_url.rstrip("/")
    prefix = base + "/" if base else ""
    used, entries = set(), []
    for n, path in enumerate(files, 1):
        try:
            with Image.open(path) as im:
                exif = im.getexif()
                lat, lon = read_gps(exif)
                taken = read_taken(exif)
                stem = re.sub(r"[^A-Za-z0-9_-]+", "_", path.stem).strip("_") or "photo"
                name, k = stem, 2
                while name in used:
                    name, k = f"{stem}_{k}", k + 1
                used.add(name)
                big, small = out / "photos" / f"{name}.jpg", out / "thumbs" / f"{name}.jpg"
                if args.force or not (big.exists() and small.exists()):
                    img = ImageOps.exif_transpose(im).convert("RGB")
                    save(img, big, args.max, 85)
                    save(img, small, 480, 80)
                with Image.open(big) as done:
                    w, h = done.size                      # size after rotating, so portrait vs landscape is right
        except Exception as err:
            print(f"  skipped {path.name}: {err}")
            continue
        entries.append({
            "file": f"{prefix}photos/{name}.jpg",
            "thumb": f"{prefix}thumbs/{name}.jpg",
            "name": path.name,
            "lat": None if lat is None else round(lat, args.precision),
            "lon": None if lon is None else round(lon, args.precision),
            "taken": taken,
            "w": w,
            "h": h,
        })
        print(f"  {n}/{len(files)}  {path.name}", end="\r")

    entries.sort(key=lambda e: (e["taken"] is None, e["taken"] or "", e["name"]))
    (out / "photos.json").write_text(json.dumps({"photos": entries}, indent=1), encoding="utf-8")

    size = sum(f.stat().st_size for d in ("photos", "thumbs") for f in (out / d).glob("*.jpg")) / 1e6
    print(f"\nDone: {len(entries)} photos, {sum(e['lat'] is not None for e in entries)} with location, "
          f"{sum(e['taken'] is not None for e in entries)} with date. photos/ and thumbs/ total {size:.0f} MB.")
    if size > 900:
        print("Warning: GitHub Pages sites are limited to 1 GB. Try --max 1800 or use fewer photos.")
    if base:
        print(f"Upload the photos/ and thumbs/ folders to {base}/ and keep photos.json next to index.html.")
    print("Reminder: photos.json lists where each photo was taken, and a public site is visible to anyone with the link.")


if __name__ == "__main__":
    main()
