#!/usr/bin/env python3
"""
Prepare photos for Photo Map Frames on GitHub Pages.

Run it from inside your repository folder:

    python build_photos.py "C:/Users/me/Pictures/My Album"

It creates:
    photos/       web-sized copies of your photos (location data removed from the files)
    thumbs/       small copies for the control window and the map pins
    photos.json   the list the page reads: file names, coordinates and the date taken

Run it again with any folder of new photos whenever you like. Photos already in photos.json are kept
and never added twice (even if the folder or file name is different); only new photos are added.

Then commit and push photos/, thumbs/ and photos.json together with index.html.

Setup (once):
    pip install pillow
    pip install pillow-heif      (only if you have iPhone HEIC photos)
"""
import argparse
import hashlib
import json
import re
import shutil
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


def file_hash(path, cache, cache_key):
    """A fingerprint of the original file's contents, so the same photo is recognised wherever it lives."""
    if cache_key in cache:
        return cache[cache_key]
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    cache[cache_key] = h.hexdigest()[:20]
    return cache[cache_key]


def main():
    ap = argparse.ArgumentParser(description="Add photos to Photo Map Frames. Photos already in photos.json are kept and never added twice.")
    ap.add_argument("source", help="folder containing your original photos (subfolders are included)")
    ap.add_argument("--max", type=int, default=2400, help="longest side of the displayed photos, in pixels (default 2400)")
    ap.add_argument("--precision", type=int, default=5,
                    help="decimal places kept for coordinates (default 5; 2 is roughly a 1 km area)")
    ap.add_argument("--force", action="store_true",
                    help="recreate the images and details of photos that are already in the set (they keep their place in the list)")
    ap.add_argument("--fresh", action="store_true",
                    help="ignore the existing photos.json and list only the photos in this folder (files already in photos/ and thumbs/ are not deleted)")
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

    # the photos already in the set are kept exactly as they are
    manifest = out / "photos.json"
    kept = []
    if manifest.exists() and not args.fresh:
        try:
            kept = json.loads(manifest.read_text(encoding="utf-8")).get("photos", [])
        except Exception as err:
            sys.exit(f"photos.json is there but could not be read ({err}). Nothing was changed. "
                     "Fix or rename it, or run again with --fresh to start a new list.")
        shutil.copyfile(manifest, out / "photos.json.bak")        # a safety copy of the list as it was
    by_id = {e["id"]: e for e in kept if e.get("id")}
    legacy = {}                                                    # entries from older runs have no fingerprint yet
    for e in kept:
        if not e.get("id"):
            legacy[(e.get("name"), e.get("taken"))] = e

    stem_of = lambda e: Path(str(e.get("file", ""))).stem
    used = {stem_of(e) for e in kept} | {f.stem for f in (out / "photos").glob("*.jpg")}

    cache_file = out / ".pmf_hashes.json"
    try:
        cache = json.loads(cache_file.read_text(encoding="utf-8"))
    except Exception:
        cache = {}

    base = args.base_url.rstrip("/")
    prefix = base + "/" if base else ""
    added, dupes, failed = 0, 0, 0
    for n, path in enumerate(files, 1):
        try:
            st = path.stat()
            h = file_hash(path, cache, f"{path}|{st.st_size}|{st.st_mtime_ns}")
            existing = by_id.get(h)
            if existing and not args.force:
                dupes += 1
                continue
            with Image.open(path) as im:
                exif = im.getexif()
                lat, lon = read_gps(exif)
                taken = read_taken(exif)
                if not existing and not args.force:
                    old = legacy.pop((path.name, taken), None)        # the same photo, added before fingerprints existed
                    if old is not None:
                        old["id"] = h
                        by_id[h] = old
                        dupes += 1
                        continue
                if existing:
                    name = stem_of(existing)
                else:
                    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", path.stem).strip("_") or "photo"
                    name, k = stem, 2
                    while name in used:
                        name, k = f"{stem}_{k}", k + 1
                    used.add(name)
                big, small = out / "photos" / f"{name}.jpg", out / "thumbs" / f"{name}.jpg"
                img = ImageOps.exif_transpose(im).convert("RGB")
                save(img, big, args.max, 85)
                save(img, small, 480, 80)
                with Image.open(big) as done:
                    w, h2 = done.size                     # size after rotating, so portrait vs landscape is right
        except Exception as err:
            print(f"  skipped {path.name}: {err}")
            failed += 1
            continue
        entry = {
            "file": f"{prefix}photos/{name}.jpg",
            "thumb": f"{prefix}thumbs/{name}.jpg",
            "name": path.name,
            "id": h,
            "lat": None if lat is None else round(lat, args.precision),
            "lon": None if lon is None else round(lon, args.precision),
            "taken": taken,
            "w": w,
            "h": h2,
        }
        if existing:
            kept[kept.index(existing)] = entry
        else:
            kept.append(entry)
            added += 1
        by_id[h] = entry
        print(f"  {n}/{len(files)}  {path.name}", end="\r")

    kept.sort(key=lambda e: (e.get("taken") is None, e.get("taken") or "", e.get("name") or ""))
    manifest.write_text(json.dumps({"photos": kept}, indent=1), encoding="utf-8")
    try:
        cache_file.write_text(json.dumps(cache), encoding="utf-8")
    except Exception:
        pass

    size = sum(f.stat().st_size for d in ("photos", "thumbs") for f in (out / d).glob("*.jpg")) / 1e6
    print(f"\nAdded {added} new photo{'s' if added != 1 else ''}; {dupes} already in the set were skipped"
          + (f"; {failed} could not be read" if failed else "") + ".")
    print(f"The set now has {len(kept)} photos, {sum(e.get('lat') is not None for e in kept)} with location, "
          f"{sum(e.get('taken') is not None for e in kept)} with date. photos/ and thumbs/ total {size:.0f} MB.")
    missing = [e for e in kept if not (out / "photos" / (stem_of(e) + ".jpg")).exists()] if not base else []
    if missing:
        print(f"Note: {len(missing)} photos in the list have no file in photos/ here (kept in the list anyway).")
    if size > 900:
        print("Warning: GitHub Pages sites are limited to 1 GB. Try --max 1800 or use fewer photos.")
    if base:
        print(f"Upload the photos/ and thumbs/ folders to {base}/ and keep photos.json next to index.html.")
    print("Reminder: photos.json lists where each photo was taken, and a public site is visible to anyone with the link.")


if __name__ == "__main__":
    main()
