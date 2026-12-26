#!/usr/bin/env python3
"""Build Scriptura's Bible Imagery pack (dev-only; not shipped in the Flatpak).

The pack is a directory holding `imagery.sqlite` (the catalog the app's
`imagery_bridge` reads) plus an `images/` tree, optionally tarred to
`imagery.tar.gz` for hosting on a GitHub release.

Verse ranges use the same encoding as the catena pack — a location is
`chapter * 1_000_000 + verse`, and a row covers `[loc_start, loc_end]` — so a
plate spanning several verses (or chapters) surfaces on every verse it covers.

Each illustration *source* is driven by a small mapping table that pairs the
source's ordered plates with scripture references. The first source wired up is
Schnorr von Carolsfeld's *Die Bibel in Bildern* (1860): its Wikimedia Commons
files are named `Schnorr von Carolsfeld Bibel in Bildern 1860 NNN.png`, numbered
in Bible order, and each plate carries a chapter:verse reference in the source —
so the mapping in `tools/schnorr_plates.toml` is a transcription, not a guess.

Usage:
    build_imagery_pack.py OUTDIR [--source schnorr] [--limit N]
                          [--width 1500] [--no-fetch] [--tar]
"""

import argparse
import json
import os
import re
import sqlite3
import sys
import tarfile
import tomllib
import zipfile
import urllib.parse
import urllib.request
from datetime import date

_HERE = os.path.dirname(os.path.abspath(__file__))
_UA = ('ScripturaImageryBuilder/1.0 '
       '(https://github.com/andresmessina-SDG/scriptura)')

_SCHEMA = """
CREATE TABLE imagery (
    id INTEGER PRIMARY KEY, kind TEXT, tradition TEXT, title TEXT,
    caption TEXT, book TEXT, loc_start INTEGER, loc_end INTEGER,
    passage_label TEXT, file_path TEXT, file_size INTEGER, source TEXT,
    source_url TEXT, license TEXT, attribution TEXT, artist TEXT,
    year INTEGER, iconclass TEXT);
CREATE INDEX idx_imagery_verse ON imagery (book, loc_start);
CREATE TABLE places (
    place_id TEXT PRIMARY KEY, ancient_name TEXT, modern_name TEXT,
    latitude REAL, longitude REAL, confidence INTEGER, photo_path TEXT,
    photo_caption TEXT, photo_credit TEXT, photo_license TEXT,
    photo_source_url TEXT);
CREATE TABLE place_verses (place_id TEXT, book TEXT, chapter INTEGER, verse INTEGER);
CREATE INDEX idx_place_verses ON place_verses (book, chapter, verse);
CREATE TABLE place_photos (place_id TEXT, file_path TEXT);
CREATE TABLE pack_meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE imagery_lang (
    file_path TEXT, lang TEXT, lang_path TEXT, source_url TEXT,
    license TEXT, attribution TEXT, PRIMARY KEY (file_path, lang));
"""


def encode(chapter, verse):
    return chapter * 1_000_000 + verse


def commons_filepath_url(filename, width):
    """Special:FilePath returns a width-scaled copy of a Commons file."""
    quoted = urllib.parse.quote(filename)
    return (f'https://commons.wikimedia.org/wiki/Special:FilePath/{quoted}'
            f'?width={width}')


#: Set from --reuse-images. A rebuild re-downloads every plate — some 700 MB
#: and the better part of an hour — so a single transient timeout otherwise
#: costs a whole run to recover, and the run that recovers it may drop a
#: different plate the same way. With this set, an image already staged is
#: taken as fetched; the catalog is still built from nothing, so the artifact
#: stays a clean product of the tool rather than something edited by hand.
REUSE_IMAGES = False


def fetch(url, dest):
    if REUSE_IMAGES:
        staged = os.path.exists(dest) and os.path.getsize(dest) > 0
        if staged:
            # The size is normally what the download returned; read it back
            # off disk so a reused file still records its true file_size.
            return os.path.getsize(dest)
    req = urllib.request.Request(url, headers={'User-Agent': _UA})
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = resp.read()
    with open(dest, 'wb') as f:
        f.write(data)
    return len(data)


def fetch_cropped(url, dest, p, width):
    """Fetch a page or a photograph and keep only the picture. The plate's
    `rotate` is the degrees counterclockwise that set it straight; its `crop`
    is left, top, width and height as fractions of the straightened page.
    `grey` is for a colour slide whose colours have gone, `ink` for an
    engraving printed pale, and `white`, for a print on yellowed paper, is the
    red, green and blue that ought to be white."""
    if REUSE_IMAGES and os.path.exists(dest) and os.path.getsize(dest) > 0:
        return os.path.getsize(dest)
    from PIL import Image, ImageOps
    page = dest + '.page'
    fetch(url, page)
    with Image.open(page) as im:
        im = im.rotate(p.get('rotate', 0), Image.Resampling.BICUBIC,
                       expand=True)
        left, top, w, h = p['crop']
        plate = im.crop((round(left * im.width), round(top * im.height),
                         round((left + w) * im.width),
                         round((top + h) * im.height)))
        if plate.width > width:
            plate = plate.resize(
                (width, round(plate.height * width / plate.width)),
                Image.Resampling.LANCZOS)
        if p.get('grey') or p.get('ink'):
            plate = plate.convert('L')
        if p.get('ink'):
            plate = ImageOps.autocontrast(plate, cutoff=1)
        if 'white' in p:
            plate = plate.point([min(255, round(v * 255 / full))
                                 for full in p['white'] for v in range(256)])
        plate.save(dest, quality=90)
    os.remove(page)
    return os.path.getsize(dest)


def trim_blank(path):
    """Cut the blank paper from the edges of an engraving's scan, at most a
    tenth of each side, and stop at the first line drawn. Return its size."""
    from PIL import Image
    with Image.open(path) as im:
        im.load()
    lit = im.convert('L').point(lambda v: 255 if v > 205 else 0)

    def blank(line):
        n = len(line)
        cut = next((i for i in range(n // 10) if line[i] < 237), 0)
        # A scan that leans leaves a sliver, lighter than what lies inside.
        inside = sorted(line[cut + n // 40:cut + n // 15])
        most = min(237, inside[len(inside) // 2] + 40)
        return next((i for i in range(cut, cut + n // 50) if line[i] < most),
                    cut)

    box = Image.Resampling.BOX
    across = lit.resize((im.width, 1), box).tobytes()
    down = lit.resize((1, im.height), box).tobytes()
    edges = (blank(across), blank(down),
             im.width - blank(across[::-1]), im.height - blank(down[::-1]))
    if edges != (0, 0, im.width, im.height):
        im.crop(edges).save(path, quality=92)
    return os.path.getsize(path)


def fetch_plate(p, dest, width):
    """A plate from Commons, trimmed where its list gives a `crop`."""
    if 'crop' in p:
        url = p.get('url') or commons_filepath_url(p['file'], _PAGE_WIDTH)
        return fetch_cropped(url, dest, p, width)
    return fetch(commons_filepath_url(p['file'], width), dest)


def fetch_engraving(p, dest, width):
    """A plate with its blank edges cut. One already staged was cut when it
    came, and a second cut would take some of the picture."""
    if REUSE_IMAGES and os.path.exists(dest) and os.path.getsize(dest) > 0:
        return os.path.getsize(dest)
    fetch_plate(p, dest, width)
    return trim_blank(dest)


# Protestant 66 in canonical order — index = OpenBible `sort` book number (BB).
# Names must match the app's book names exactly (so place_verses keys line up).
CANON66 = [
    'Genesis', 'Exodus', 'Leviticus', 'Numbers', 'Deuteronomy', 'Joshua',
    'Judges', 'Ruth', '1 Samuel', '2 Samuel', '1 Kings', '2 Kings',
    '1 Chronicles', '2 Chronicles', 'Ezra', 'Nehemiah', 'Esther', 'Job',
    'Psalms', 'Proverbs', 'Ecclesiastes', 'Song of Solomon', 'Isaiah',
    'Jeremiah', 'Lamentations', 'Ezekiel', 'Daniel', 'Hosea', 'Joel', 'Amos',
    'Obadiah', 'Jonah', 'Micah', 'Nahum', 'Habakkuk', 'Zephaniah', 'Haggai',
    'Zechariah', 'Malachi', 'Matthew', 'Mark', 'Luke', 'John', 'Acts',
    'Romans', '1 Corinthians', '2 Corinthians', 'Galatians', 'Ephesians',
    'Philippians', 'Colossians', '1 Thessalonians', '2 Thessalonians',
    '1 Timothy', '2 Timothy', 'Titus', 'Philemon', 'Hebrews', 'James',
    '1 Peter', '2 Peter', '1 John', '2 John', '3 John', 'Jude', 'Revelation',
]


# ── Schnorr von Carolsfeld, "Die Bibel in Bildern" (1860) ───────────────────

def ingest_schnorr(conn, images_dir, width, limit, fetch_images):
    with open(os.path.join(_HERE, 'schnorr_plates.toml'), 'rb') as f:
        plates = tomllib.load(f)['plate']
    if limit:
        plates = plates[:limit]
    rows = 0
    for p in plates:
        num = p['n']
        commons = f'Schnorr von Carolsfeld Bibel in Bildern 1860 {num:03d}.png'
        rel = f'images/schnorr_{num:03d}.png'
        size = None
        if fetch_images:
            dest = os.path.join(images_dir, f'schnorr_{num:03d}.png')
            try:
                size = fetch_engraving({'file': commons, **p}, dest, width)
            except Exception as e:  # noqa: BLE001 — report and skip one plate
                print(f'  ! plate {num:03d} fetch failed: {e}')
                continue
        v = p['verse']
        v_end = p.get('verse_end', v)
        ch_end = p.get('chapter_end', p['chapter'])
        conn.execute(
            'INSERT INTO imagery (kind, tradition, title, caption, book, '
            'loc_start, loc_end, passage_label, file_path, file_size, source, '
            'source_url, license, attribution, artist, year, iconclass) '
            'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            ('illustration', 'engraving', p['title'], None, p['book'],
             encode(p['chapter'], v), encode(ch_end, v_end),
             p.get('passage_label'), rel, size, 'schnorr_1860',
             p.get('source_url',
                   'https://commons.wikimedia.org/wiki/Die_Bibel_in_Bildern'),
             'PD',
             'Julius Schnorr von Carolsfeld, Die Bibel in Bildern (1860)',
             'Julius Schnorr von Carolsfeld', 1860, None))
        rows += 1
        print(f'  + plate {num:03d}  {p["book"]} {p["chapter"]}:{v}  {p["title"]}')
    return rows


# ── Gustave Doré, "The Holy Bible" (1866) ───────────────────────────────────

# Doré's Commons scans are large (~2.4 MB at 1920px); the zoom dialog is only
# 960px wide, so 960 (a Commons thumbnail bucket) is all the detail that ever
# shows, at a quarter the size. Independent of --width (which sizes Schnorr).
_DORE_WIDTH = 960
# A plate with a `crop` is fetched larger, since part of it is cut away.
_PAGE_WIDTH = 1920


def ingest_dore(conn, images_dir, width, limit, fetch_images):
    """Doré's Bible plates from tools/dore_plates.toml. Filenames are
    irregular, so each plate carries its exact Commons `file`, or a direct
    `url`. A plate cut from a scanned page also carries its `crop`, and a
    `rotate` where the page leans.
    Same 'engraving' tradition as Schnorr, so on a shared verse both artists'
    engravings show together."""
    with open(os.path.join(_HERE, 'dore_plates.toml'), 'rb') as f:
        plates = tomllib.load(f)['plate']
    if limit:
        plates = plates[:limit]
    rows = 0
    for p in plates:
        n = p['n']
        ext = os.path.splitext(p.get('file', ''))[1] or '.jpg'
        rel = f'images/dore_{n}{ext}'
        size = None
        if fetch_images:
            dest = os.path.join(images_dir, f'dore_{n}{ext}')
            try:
                size = fetch_engraving(p, dest, _DORE_WIDTH)
            except Exception as e:  # noqa: BLE001 — report and skip one plate
                print(f'  ! dore {n} fetch failed: {e}')
                continue
        v = p['verse']
        v_end = p.get('verse_end', v)
        ch_end = p.get('chapter_end', p['chapter'])
        conn.execute(
            'INSERT INTO imagery (kind, tradition, title, caption, book, '
            'loc_start, loc_end, passage_label, file_path, file_size, source, '
            'source_url, license, attribution, artist, year, iconclass) '
            'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            ('illustration', 'engraving', p['title'], None, p['book'],
             encode(p['chapter'], v), encode(ch_end, v_end),
             p.get('passage_label'), rel, size, 'dore_1866',
             p.get('source_url',
                   'https://commons.wikimedia.org/wiki/'
                   'Category:Doré%27s_English_Bible'),
             'PD', 'Gustave Doré, The Holy Bible (1866)',
             'Gustave Doré', 1866, None))
        rows += 1
        print(f'  + dore {n}  {p["book"]} {p["chapter"]}:{v}  {p["title"]}')
    return rows


# Tissot gouaches are colour scans; the zoom dialog is 960px wide, so cap there.
_TISSOT_WIDTH = 960
_TISSOT_URL = {
    'NT': 'https://commons.wikimedia.org/wiki/'
          'Category:The_Life_of_Jesus_Christ_by_James_Tissot',
    'OT': 'https://commons.wikimedia.org/wiki/'
          'Category:Old_Testament_by_James_Tissot',
}
_TISSOT_YEAR = {'NT': 1894, 'OT': 1900}


def ingest_tissot(conn, images_dir, width, limit, fetch_images):
    """James Tissot's colour gouache narrative from tools/tissot_plates.toml —
    the Life of Our Lord Jesus Christ (NT) and the Old Testament. The first
    'watercolor' tradition, so a verse Tissot shares with an engraving now
    offers both styles. License/attribution are per-plate (NT + English OT are
    PD; the Medhurst OT reproductions are CC BY-SA 4.0). `crop` trims the
    museum's mount."""
    with open(os.path.join(_HERE, 'tissot_plates.toml'), 'rb') as f:
        plates = tomllib.load(f)['plate']
    if limit:
        plates = plates[:limit]
    rows = 0
    for p in plates:
        n = p['n']
        ext = os.path.splitext(p['file'])[1] or '.jpg'
        rel = f'images/tissot_{n}{ext}'
        size = None
        if fetch_images:
            dest = os.path.join(images_dir, f'tissot_{n}{ext}')
            try:
                size = fetch_plate(p, dest, _TISSOT_WIDTH)
            except Exception as e:  # noqa: BLE001 — report and skip one plate
                print(f'  ! tissot {n} fetch failed: {e}')
                continue
        t = p['testament']
        v = p['verse']
        conn.execute(
            'INSERT INTO imagery (kind, tradition, title, caption, book, '
            'loc_start, loc_end, passage_label, file_path, file_size, source, '
            'source_url, license, attribution, artist, year, iconclass) '
            'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            ('painting', 'watercolor', p['title'], None, p['book'],
             encode(p['chapter'], v), encode(p['chapter'], v),
             None, rel, size, 'tissot', _TISSOT_URL[t],
             p['license'], p['attribution'], 'James Tissot',
             _TISSOT_YEAR[t], None))
        rows += 1
        print(f'  + tissot {n}  {p["book"]} {p["chapter"]}:{v}  {p["title"]}')
    return rows


# Icons are gold-ground panels; 960px (the zoom width) is plenty of detail.
_ICON_WIDTH = 960


def ingest_icon(conn, images_dir, width, limit, fetch_images):
    """Byzantine/Orthodox scene-icons from tools/icon_plates.toml — the
    'byzantine_icon' tradition. A curated set of canonical Great-Feast and
    Old-Testament icons, each a pre-modern Public-Domain panel mapped to its
    scene's verse. All PD (faithful repros of pre-1900 2-D works)."""
    with open(os.path.join(_HERE, 'icon_plates.toml'), 'rb') as f:
        icons = tomllib.load(f)['icon']
    if limit:
        icons = icons[:limit]
    rows = 0
    for p in icons:
        n = p['n']
        ext = os.path.splitext(p['file'])[1] or '.jpg'
        rel = f'images/icon_{n}{ext}'
        size = None
        if fetch_images:
            dest = os.path.join(images_dir, f'icon_{n}{ext}')
            try:
                size = fetch(commons_filepath_url(p['file'], _ICON_WIDTH), dest)
            except Exception as e:  # noqa: BLE001 — report and skip one icon
                print(f'  ! icon {n} fetch failed: {e}')
                continue
        v = p['verse']
        src_url = ('https://commons.wikimedia.org/wiki/File:'
                   + urllib.parse.quote(p['file'].replace(' ', '_')))
        conn.execute(
            'INSERT INTO imagery (kind, tradition, title, caption, book, '
            'loc_start, loc_end, passage_label, file_path, file_size, source, '
            'source_url, license, attribution, artist, year, iconclass) '
            'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            ('icon', 'byzantine_icon', p['title'], None, p['book'],
             encode(p['chapter'], v), encode(p['chapter'], v),
             None, rel, size, 'icons', src_url, 'PD',
             p['attribution'], p.get('artist'), p.get('year'), None))
        rows += 1
        print(f'  + icon {n}  {p["book"]} {p["chapter"]}:{v}  {p["title"]}')
    return rows


# Medieval glass: 960px (the zoom width) is plenty for these frontal shots.
_GLASS_WIDTH = 960


def ingest_glass(conn, images_dir, width, limit, fetch_images):
    """Medieval stained-glass windows from tools/stained_glass_plates.toml — the
    'stained_glass' tradition. Famous in-situ Gothic-cathedral windows, each a
    Commons photo mapped to its scene's verse. License is per-plate (some PD,
    some CC BY-SA by the photographer — see the toml's licensing note); for the
    CC ones the credit + licence are carried in `attribution`."""
    with open(os.path.join(_HERE, 'stained_glass_plates.toml'), 'rb') as f:
        plates = tomllib.load(f)['glass']
    if limit:
        plates = plates[:limit]
    rows = 0
    for p in plates:
        n = p['n']
        ext = os.path.splitext(p['file'])[1] or '.jpg'
        rel = f'images/glass_{n}{ext}'
        size = None
        if fetch_images:
            dest = os.path.join(images_dir, f'glass_{n}{ext}')
            try:
                size = fetch_plate(p, dest, _GLASS_WIDTH)
            except Exception as e:  # noqa: BLE001 — report and skip one plate
                print(f'  ! glass {n} fetch failed: {e}')
                continue
        v = p['verse']
        src_url = ('https://commons.wikimedia.org/wiki/File:'
                   + urllib.parse.quote(p['file'].replace(' ', '_')))
        conn.execute(
            'INSERT INTO imagery (kind, tradition, title, caption, book, '
            'loc_start, loc_end, passage_label, file_path, file_size, source, '
            'source_url, license, attribution, artist, year, iconclass) '
            'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            ('glass', 'stained_glass', p['title'], None, p['book'],
             encode(p['chapter'], v), encode(p['chapter'], v),
             None, rel, size, 'glass', src_url, p['license'],
             p['attribution'], None, None, None))
        rows += 1
        print(f'  + glass {n}  {p["book"]} {p["chapter"]}:{v}  {p["title"]}')
    return rows


# Paintings carry fine detail, but 960px (the zoom width) keeps the pack light.
_OILS_WIDTH = 960


def ingest_oils(conn, images_dir, width, limit, fetch_images):
    """Old Master oils from tools/oldmaster_plates.toml — the 'old_master'
    tradition (kind='painting', distinct from Tissot's watercolor). The supreme
    Bible-narrative paintings of Western art, each a Commons scan mapped to its
    scene's verse. All PD (faithful scans of pre-1900 works); artist + year are
    shown on the card, attribution names the holding institution."""
    with open(os.path.join(_HERE, 'oldmaster_plates.toml'), 'rb') as f:
        plates = tomllib.load(f)['painting']
    if limit:
        plates = plates[:limit]
    rows = 0
    for p in plates:
        n = p['n']
        ext = os.path.splitext(p['file'])[1] or '.jpg'
        rel = f'images/oils_{n}{ext}'
        size = None
        if fetch_images:
            dest = os.path.join(images_dir, f'oils_{n}{ext}')
            try:
                size = fetch(commons_filepath_url(p['file'], _OILS_WIDTH), dest)
            except Exception as e:  # noqa: BLE001 — report and skip one plate
                print(f'  ! oils {n} fetch failed: {e}')
                continue
        v = p['verse']
        src_url = ('https://commons.wikimedia.org/wiki/File:'
                   + urllib.parse.quote(p['file'].replace(' ', '_')))
        conn.execute(
            'INSERT INTO imagery (kind, tradition, title, caption, book, '
            'loc_start, loc_end, passage_label, file_path, file_size, source, '
            'source_url, license, attribution, artist, year, iconclass) '
            'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            ('painting', 'old_master', p['title'], None, p['book'],
             encode(p['chapter'], v), encode(p['chapter'], v),
             None, rel, size, 'oldmaster', src_url, p['license'],
             p['attribution'], p['artist'], p['year'], None))
        rows += 1
        print(f'  + oils {n}  {p["book"]} {p["chapter"]}:{v}  {p["title"]}')
    return rows


# Manuscript miniatures: 960px (the zoom width) keeps the pack light.
_MSS_WIDTH = 960


def ingest_manuscript(conn, images_dir, width, limit, fetch_images):
    """Medieval illuminated-manuscript miniatures from
    tools/manuscript_plates.toml — the 'illumination' tradition (kind shares
    'illustration' so no bridge query change). A curated set drawn from the
    13th-c. Morgan Crusader Bible (Old Testament narrative) and the 15th-c.
    Très Riches Heures du Duc de Berry (New Testament cycle), each a Commons
    scan mapped to its scene's verse and visually verified. All PD (faithful
    scans of pre-1900 works); per-plate `attribution` names the manuscript and
    holding library, `year` the approximate date shown on the card."""
    with open(os.path.join(_HERE, 'manuscript_plates.toml'), 'rb') as f:
        plates = tomllib.load(f)['plate']
    if limit:
        plates = plates[:limit]
    rows = 0
    for p in plates:
        n = p['n']
        ext = os.path.splitext(p['file'])[1] or '.jpg'
        rel = f'images/mss_{n}{ext}'
        size = None
        if fetch_images:
            dest = os.path.join(images_dir, f'mss_{n}{ext}')
            try:
                size = fetch_plate(p, dest, _MSS_WIDTH)
            except Exception as e:  # noqa: BLE001 — report and skip one plate
                print(f'  ! mss {n} fetch failed: {e}')
                continue
        v = p['verse']
        src_url = ('https://commons.wikimedia.org/wiki/File:'
                   + urllib.parse.quote(p['file'].replace(' ', '_')))
        conn.execute(
            'INSERT INTO imagery (kind, tradition, title, caption, book, '
            'loc_start, loc_end, passage_label, file_path, file_size, source, '
            'source_url, license, attribution, artist, year, iconclass) '
            'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            ('illustration', 'illumination', p['title'], None, p['book'],
             encode(p['chapter'], v), encode(p['chapter'], v),
             None, rel, size, 'manuscripts', src_url, 'PD',
             p['attribution'], None, p.get('year'), None))
        rows += 1
        print(f'  + mss {n}  {p["book"]} {p["chapter"]}:{v}  {p["title"]}')
    return rows


# Same rationale as _DORE_WIDTH: the zoom dialog is 960px wide, and the
# museum scans here are huge (a 1500px Dürer woodcut rendered ~1–3 MB —
# dense hatching compresses badly). 960 keeps the set at Doré-like sizes.
_CURATED_WIDTH = 960


def _ingest_plate_file(conn, images_dir, limit, fetch_images,
                       toml_name, source_name, prefix):
    """Shared loader for the self-describing plate TOMLs (every plate
    carries its own kind/tradition/artist/license metadata). A plate is
    fetched from Commons via `file`, or from any direct `url` (e.g. the
    Utrecht IIIF server) — `url` plates must also carry `source_url`. A
    `crop` trims a picture that comes with a margin, after a `rotate` where
    the page lies on its side. `places` names the places a photograph shows,
    as OpenBible does: it then stands at every verse that names one."""
    with open(os.path.join(_HERE, toml_name), 'rb') as f:
        plates = tomllib.load(f)['plate']
    if limit:
        plates = plates[:limit]
    rows = 0
    for p in plates:
        n = p['n']
        ext = os.path.splitext(p.get('file', ''))[1] or '.jpg'
        rel = f'images/{prefix}_{n}{ext}'
        size = None
        if fetch_images:
            dest = os.path.join(images_dir, f'{prefix}_{n}{ext}')
            url = p.get('url') or commons_filepath_url(
                p['file'], _PAGE_WIDTH if 'crop' in p else _CURATED_WIDTH)
            try:
                if 'crop' in p:
                    size = fetch_cropped(url, dest, p, _CURATED_WIDTH)
                else:
                    size = fetch(url, dest)
            except Exception as e:  # noqa: BLE001 — report and skip one plate
                print(f'  ! {source_name} {n} fetch failed: {e}')
                continue
        v = p['verse']
        v_end = p.get('verse_end', v)
        ch_end = p.get('chapter_end', p['chapter'])
        src_url = p.get('source_url') or (
            'https://commons.wikimedia.org/wiki/File:'
            + urllib.parse.quote(p['file'].replace(' ', '_')))
        conn.execute(
            'INSERT INTO imagery (kind, tradition, title, caption, book, '
            'loc_start, loc_end, passage_label, file_path, file_size, source, '
            'source_url, license, attribution, artist, year, iconclass) '
            'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (p['kind'], p['tradition'], p['title'], p.get('caption'), p['book'],
             encode(p['chapter'], v), encode(ch_end, v_end),
             p.get('passage_label'), rel, size, source_name, src_url,
             p['license'], p['attribution'], p['artist'], p.get('year'),
             None))
        for place in p.get('places', []):
            conn.execute('INSERT INTO place_photos SELECT place_id, ? '
                         'FROM places WHERE ancient_name = ?', (rel, place))
        rows += 1
        print(f'  + {source_name} {n}  {p["book"]} {p["chapter"]}:{v}  '
              f'{p["title"]}')
    return rows


def ingest_curated(conn, images_dir, width, limit, fetch_images):
    """Curated masterwork cycles from tools/curated_plates.toml — whole-book
    sets (Dürer's Apocalypse for Revelation, Blake's Job, the Raphael
    Cartoons for Acts) plus future one-off gap-fill plates."""
    return _ingest_plate_file(conn, images_dir, limit, fetch_images,
                              'curated_plates.toml', 'curated', 'cur')


def ingest_psalter(conn, images_dir, width, limit, fetch_images):
    """The Utrecht Psalter psalm cycle from tools/psalter_plates.toml
    (generated by gen_psalter.py) — one illustrated manuscript page per
    psalm, fetched from Utrecht University's IIIF image server."""
    return _ingest_plate_file(conn, images_dir, limit, fetch_images,
                              'psalter_plates.toml', 'psalter', 'psa')


def ingest_photos(conn, images_dir, width, limit, fetch_images):
    """Photographs of the Holy Land from tools/photo_plates.toml. Those of a
    place (`kind` "photo") need the places, so this runs after openbible."""
    return _ingest_plate_file(conn, images_dir, limit, fetch_images,
                              'photo_plates.toml', 'matson', 'photo')


# ── OpenBible.info geocoding — places named in each verse ───────────────────

# Pinned to the default branch; switch to a pinned commit SHA for fully
# reproducible builds. CC BY 4.0.
_OPENBIBLE_ANCIENT = ('https://raw.githubusercontent.com/openbibleinfo/'
                      'Bible-Geocoding-Data/main/data/ancient.jsonl')
# Photo metadata for the places: a curated Commons image per modern site
# (real photographs, plus Copernicus Sentinel satellite tiles as fallback).
_OPENBIBLE_IMAGE = ('https://raw.githubusercontent.com/openbibleinfo/'
                    'Bible-Geocoding-Data/main/data/image.jsonl')
# 512x512 thumbnail for every location (real photographs and Copernicus
# Sentinel satellite tiles alike). 184 MB, fetched once at build time; only
# the per-place tiles we extract ship. This is OpenBible's purpose-built
# per-location image set — one clean download, no Commons rate-limiting.
_OPENBIBLE_THUMBS_ZIP = 'https://a.openbible.info/geo/thumbnails.zip'

# image.jsonl license codes -> human-readable, for the attribution line.
_LICENSE_LABEL = {
    'PD': 'Public domain', 'CC-Zero': 'CC0', 'sentinel': 'Copernicus Sentinel',
    'attribution': 'Attribution', 'GFDL': 'GFDL', 'GPL': 'GPL', 'FAL': 'FAL',
    'OGL-1.0': 'OGL 1.0',
}


def _license_label(code):
    if code in _LICENSE_LABEL:
        return _LICENSE_LABEL[code]
    # 'CC-BY-SA-4.0' -> 'CC BY-SA 4.0'; 'CC-BY-3.0' -> 'CC BY 3.0'.
    m = re.match(r'CC-BY(-SA)?-([\d.]+)', code)
    if m:
        return f'CC BY{m.group(1) or ""} {m.group(2)}'
    return code


def _strip_tags(text):
    """Drop OpenBible's inline <modern>/<ancient> markup from a caption."""
    return re.sub(r'<[^>]+>', '', text or '').strip()


def _pick_photo(massoc, img_by_modern):
    """Best image across a place's modern associations: real photographs
    (highest-confidence modern first, 'color' preferred) before satellite."""
    mids = sorted(massoc, key=lambda k: massoc[k].get('score', 0) or 0,
                  reverse=True)
    real, sat = [], []
    for mid in mids:
        for im in img_by_modern.get(mid, []):
            (sat if im['license'] == 'sentinel' else real).append((mid, im))
    pool = real or sat
    if not pool:
        return None
    pool.sort(key=lambda mi: 0 if mi[1].get('color') == 'color' else 1)
    return pool[0]   # (modern_id, image_record)


def ingest_openbible(conn, images_dir, width, limit, fetch_images):
    """Populate places + place_verses from OpenBible's ancient.jsonl, then
    attach a Commons site photo per place from image.jsonl.

    Each place's verse references carry a `sort` key encoded BBCCCVVV, where BB
    is the canonical Protestant book number — so we map straight to CANON66
    without parsing OSIS abbreviations. Confidence = the best modern
    association's score (OpenBible's 0-1000) normalised to 0-100.

    Photos: image.jsonl keys images by *modern* place id, so we pick the best
    image across a place's modern associations (real photographs preferred over
    Copernicus Sentinel satellite tiles) and fetch a width-scaled copy. The
    photo is CC/PD — credit + license are stored and shown on the place card.
    """
    req = urllib.request.Request(_OPENBIBLE_ANCIENT, headers={'User-Agent': _UA})
    with urllib.request.urlopen(req, timeout=180) as resp:
        lines = resp.read().decode('utf-8').splitlines()
    if limit:
        lines = lines[:limit]

    to_photo = []   # (place_id, modern_associations) for the photo phase
    places = links = 0
    for line in lines:
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        pid = obj['id']
        ancient = obj.get('friendly_id') or pid
        modern = score = lat = lon = None
        massoc = obj.get('modern_associations') or {}
        if massoc:
            best = max(massoc.values(), key=lambda m: m.get('score', 0) or 0)
            modern = best.get('name')
            s = best.get('score')
            if s is not None:
                score = max(0, min(100, round(s / 10)))   # 0-1000 -> 0-100
            to_photo.append((pid, massoc))
        for r in obj.get('resolutions') or []:
            ll = r.get('lonlat')
            if ll:
                try:
                    lo, la = ll.split(',')[:2]
                    lon, lat = float(lo), float(la)
                except ValueError:
                    pass
                break
        conn.execute('INSERT OR REPLACE INTO places '
                     'VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                     (pid, ancient, modern, lat, lon, score,
                      None, None, None, None, None))
        places += 1
        seen = set()
        for v in obj.get('verses') or []:
            srt = v.get('sort')
            if not srt or len(srt) != 8:
                continue
            try:
                bb, ccc, vvv = int(srt[:2]), int(srt[2:5]), int(srt[5:8])
            except ValueError:
                continue
            if not 1 <= bb <= 66:
                continue
            key = (bb, ccc, vvv)
            if key in seen:
                continue
            seen.add(key)
            conn.execute('INSERT INTO place_verses VALUES (?,?,?,?)',
                         (pid, CANON66[bb - 1], ccc, vvv))
            links += 1
    print(f'  + {places} places, {links} place-verse links')

    if fetch_images:
        _attach_place_photos(conn, images_dir, to_photo)
    return places


def _attach_place_photos(conn, images_dir, to_photo):
    """Attach one 512px site thumbnail per place from OpenBible's
    thumbnails.zip (downloaded once) and UPDATE its row. The zip carries a
    thumbnail for every location — real photographs and Copernicus Sentinel
    satellite tiles alike — so a single download covers every place with no
    Commons rate-limiting. _pick_photo still prefers a real photograph over a
    satellite tile; a place keeps its name-only card if it has no thumbnail."""
    req = urllib.request.Request(_OPENBIBLE_IMAGE, headers={'User-Agent': _UA})
    with urllib.request.urlopen(req, timeout=180) as resp:
        img_lines = resp.read().decode('utf-8').splitlines()
    img_by_modern = {}
    for line in img_lines:
        if not line.strip():
            continue
        im = json.loads(line)
        for mid in (im.get('thumbnails') or {}):
            img_by_modern.setdefault(mid, []).append(im)

    # The zip lives in outdir (sibling of images/), so it is never swept into
    # the shipped tar — only the per-place tiles we extract are.
    zip_path = os.path.join(os.path.dirname(images_dir), '_thumbnails.zip')
    if not os.path.exists(zip_path):
        print('    fetching OpenBible thumbnails.zip (184 MB)…')
        fetch(_OPENBIBLE_THUMBS_ZIP, zip_path)
    thumbs = zipfile.ZipFile(zip_path)
    members = set(thumbs.namelist())

    got = sat = miss = 0
    total = len(to_photo)
    for i, (pid, massoc) in enumerate(to_photo, 1):
        pick = _pick_photo(massoc, img_by_modern)
        if not pick:
            miss += 1
            continue
        mid, im = pick
        member = (im.get('thumbnails') or {}).get(mid, {}).get('file')
        if not member or member not in members:
            miss += 1
            continue
        rel = f'images/place_{pid}.jpg'
        with thumbs.open(member) as src, \
                open(os.path.join(images_dir, f'place_{pid}.jpg'), 'wb') as out:
            out.write(src.read())
        caption = _strip_tags((im.get('descriptions') or {}).get(mid, ''))
        conn.execute(
            'UPDATE places SET photo_path=?, photo_caption=?, photo_credit=?, '
            'photo_license=?, photo_source_url=? WHERE place_id=?',
            (rel, caption or None, im.get('credit') or im.get('author'),
             _license_label(im['license']), im.get('url'), pid))
        if im['license'] == 'sentinel':
            sat += 1
        else:
            got += 1
        if i % 200 == 0:
            conn.commit()
            print(f'    …{i}/{total} photos')
    thumbs.close()
    conn.commit()
    print(f'  + photos: {got} real, {sat} satellite, {miss} none')


# ── Hurlbut's Bible Atlas (1882) — antique maps from Project Gutenberg ──────

_GUTENBERG_IMG = 'https://www.gutenberg.org/files/41140/41140-h/images/{}'


def _fetch_gutenberg_map(img, dest):
    """Fetch a Hurlbut map image, preferring the hi-res `-big` variant."""
    for suffix in ('-big.jpg', '.jpg'):
        try:
            return fetch(_GUTENBERG_IMG.format(img + suffix), dest)
        except Exception:
            continue
    raise RuntimeError(f'no image for {img}')


def ingest_hurlbut(conn, images_dir, width, limit, fetch_images):
    """Insert Hurlbut maps from tools/hurlbut_maps.toml. A map covering several
    books gets one imagery row per range (same image file), so it surfaces on
    each book it depicts."""
    with open(os.path.join(_HERE, 'hurlbut_maps.toml'), 'rb') as f:
        maps = tomllib.load(f)['map']
    if limit:
        maps = maps[:limit]
    rows = 0
    for m in maps:
        img = m['img']
        rel = f'images/hurlbut_{img}.jpg'
        size = None
        if fetch_images:
            try:
                size = _fetch_gutenberg_map(
                    img, os.path.join(images_dir, f'hurlbut_{img}.jpg'))
            except Exception as e:  # noqa: BLE001
                print(f'  ! map {img} fetch failed: {e}')
                continue
        for rng in m['ranges']:
            ce = rng.get('chapter_end', rng['chapter'])
            ve = rng.get('verse_end', rng['verse'])
            conn.execute(
                'INSERT INTO imagery (kind, tradition, title, caption, book, '
                'loc_start, loc_end, passage_label, file_path, file_size, '
                'source, source_url, license, attribution, artist, year, '
                'iconclass) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                ('map', 'cartography', m['title'], None, rng['book'],
                 encode(rng['chapter'], rng['verse']), encode(ce, ve),
                 m.get('passage_label'), rel, size, 'hurlbut_1882',
                 'https://www.gutenberg.org/ebooks/41140', 'PD',
                 'Jesse L. Hurlbut, Bible Atlas (1882)', None, 1882, None))
            rows += 1
        print(f'  + map {img}  {m["title"]}  ({len(m["ranges"])} range(s))')
    return rows


# ── Modern vector maps (Wikimedia SVGs) ─────────────────────────────────────

def ingest_modern(conn, images_dir, width, limit, fetch_images):
    """Insert modern SVG maps from tools/modern_maps.toml. Fetches the raw SVG
    (Special:FilePath without a width param returns the original vector file,
    which renders crisply via the rsvg loader). tradition='modern_map'."""
    with open(os.path.join(_HERE, 'modern_maps.toml'), 'rb') as f:
        maps = tomllib.load(f)['map']
    if limit:
        maps = maps[:limit]
    rows = 0
    for m in maps:
        slug = m['slug']
        rel = f'images/modern_{slug}.svg'
        size = None
        if fetch_images:
            url = ('https://commons.wikimedia.org/wiki/Special:FilePath/'
                   + urllib.parse.quote(m['file']))
            try:
                size = fetch(url, os.path.join(images_dir, f'modern_{slug}.svg'))
            except Exception as e:  # noqa: BLE001
                print(f'  ! modern {slug} fetch failed: {e}')
                continue
        file_url = ('https://commons.wikimedia.org/wiki/File:'
                    + m['file'].replace(' ', '_'))
        for lang, lm in m.get('lang', {}).items():
            lang_rel = f'images/modern_{slug}.{lang}.svg'
            if fetch_images:
                url = ('https://commons.wikimedia.org/wiki/Special:FilePath/'
                       + urllib.parse.quote(lm['file']))
                try:
                    fetch(url, os.path.join(images_dir,
                                            f'modern_{slug}.{lang}.svg'))
                except Exception as e:  # noqa: BLE001
                    print(f'  ! modern {slug} {lang} fetch failed: {e}')
                    continue
            conn.execute(
                'INSERT INTO imagery_lang (file_path, lang, lang_path, '
                'source_url, license, attribution) VALUES (?,?,?,?,?,?)',
                (rel, lang, lang_rel,
                 'https://commons.wikimedia.org/wiki/File:'
                 + lm['file'].replace(' ', '_'),
                 lm['license'], lm['attribution']))
        for rng in m['ranges']:
            ce = rng.get('chapter_end', rng['chapter'])
            ve = rng.get('verse_end', rng['verse'])
            conn.execute(
                'INSERT INTO imagery (kind, tradition, title, caption, book, '
                'loc_start, loc_end, passage_label, file_path, file_size, '
                'source, source_url, license, attribution, artist, year, '
                'iconclass) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                ('map', 'modern_map', m['title'], None, rng['book'],
                 encode(rng['chapter'], rng['verse']), encode(ce, ve),
                 m.get('passage_label'), rel, size, 'wikimedia_svg', file_url,
                 m.get('license', 'PD'), m.get('attribution'), None, None, None))
            rows += 1
        print(f'  + modern {slug}  {m["title"]}')
    return rows


# ── Generated maps (tools/gen_maps.py — own work) ───────────────────────────

def ingest_genmaps(conn, images_dir, width, limit, fetch_images):
    """Build the in-house SVG journey maps straight into the pack, in both
    eras (--no-title; the imagery card supplies the header). One imagery row
    per map points at the ancient file; the viewer finds the present-day
    sibling by the `_modern.svg` suffix and offers the era toggle."""
    import gen_maps
    maps = [{
        'slug': 'paul_journey_1',
        'title': "Paul's First Missionary Journey",
        'passage_label': 'Acts 13–14',
        'ranges': [{'book': 'Acts', 'chapter': 13, 'verse': 1,
                    'chapter_end': 14, 'verse_end': 28}],
    }, {
        'slug': 'paul_journey_2',
        'title': "Paul's Second Missionary Journey",
        'passage_label': 'Acts 15:36–18:22',
        'ranges': [{'book': 'Acts', 'chapter': 15, 'verse': 36,
                    'chapter_end': 18, 'verse_end': 22}],
    }, {
        'slug': 'paul_journey_3',
        'title': "Paul's Third Missionary Journey",
        'passage_label': 'Acts 18:23–21:16',
        'ranges': [{'book': 'Acts', 'chapter': 18, 'verse': 23,
                    'chapter_end': 21, 'verse_end': 16}],
    }, {
        'slug': 'paul_journey_4',
        'title': "Paul's Voyage to Rome",
        'passage_label': 'Acts 27–28',
        'ranges': [{'book': 'Acts', 'chapter': 27, 'verse': 1,
                    'chapter_end': 28, 'verse_end': 16}],
    }]
    if limit:
        maps = maps[:limit]
    rows = 0
    for m in maps:
        slug = m['slug']
        rel = f'images/genmap_{slug}_ancient.svg'
        size = None
        if fetch_images:
            gen_maps.fetch_data(gen_maps.DATA_DIR,
                                gen_maps.MAPS[slug]['bbox'])
            for era in ('ancient', 'modern'):
                gen_maps.build(
                    gen_maps.DATA_DIR,
                    os.path.join(images_dir, f'genmap_{slug}_{era}.svg'),
                    mapdef=gen_maps.MAPS[slug], no_title=True, era=era)
            size = os.path.getsize(os.path.join(
                images_dir, f'genmap_{slug}_ancient.svg'))
        for rng in m['ranges']:
            ce = rng.get('chapter_end', rng['chapter'])
            ve = rng.get('verse_end', rng['verse'])
            conn.execute(
                'INSERT INTO imagery (kind, tradition, title, caption, book, '
                'loc_start, loc_end, passage_label, file_path, file_size, '
                'source, source_url, license, attribution, artist, year, '
                'iconclass) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                ('map', 'modern_map', m['title'], None, rng['book'],
                 encode(rng['chapter'], rng['verse']), encode(ce, ve),
                 m.get('passage_label'), rel, size, 'generated_maps',
                 'https://github.com/andresmessina-SDG/scriptura',
                 'PD (own work; data: Natural Earth PD, '
                 'OpenBible.info CC BY 4.0)',
                 'Scriptura · map data: Natural Earth (PD), '
                 'OpenBible.info (CC BY 4.0)', None, None, None))
            rows += 1
        print(f'  + genmap {slug}  {m["title"]}')
    return rows


_SOURCES = {'schnorr': ingest_schnorr, 'dore': ingest_dore,
            'tissot': ingest_tissot, 'icons': ingest_icon,
            'glass': ingest_glass, 'oils': ingest_oils,
            'manuscripts': ingest_manuscript, 'curated': ingest_curated,
            'psalter': ingest_psalter,
            'openbible': ingest_openbible, 'photos': ingest_photos,
            'hurlbut': ingest_hurlbut,
            'modern': ingest_modern, 'genmaps': ingest_genmaps}


def main():
    ap = argparse.ArgumentParser(description='Build the Bible Imagery pack.')
    ap.add_argument('outdir', help='staging directory for imagery.sqlite + images/')
    ap.add_argument('--source', action='append', choices=sorted(_SOURCES),
                    help='source(s) to ingest (default: all)')
    ap.add_argument('--limit', type=int, default=0,
                    help='cap plates per source (for quick test builds)')
    ap.add_argument('--width', type=int, default=1500, help='thumbnail width px')
    ap.add_argument('--no-fetch', action='store_true',
                    help='write catalog rows only; skip downloading images')
    ap.add_argument('--reuse-images', action='store_true',
                    help='keep images already staged in outdir; download only '
                         'what is missing (recovers a run that lost plates to '
                         'a transient failure without re-fetching 700 MB)')
    ap.add_argument('--tar', action='store_true',
                    help='also write <outdir>/../imagery.tar.gz')
    ap.add_argument('--split-mb', type=int, default=0,
                    help='split imagery.tar.gz into <=N MB parts (.000, .001, '
                         '…) for hosts that cap release-asset size '
                         '(GitHub allows 2 GB, so this is off by default). '
                         'reassembles the parts automatically.')
    args = ap.parse_args()

    global REUSE_IMAGES
    REUSE_IMAGES = args.reuse_images

    images_dir = os.path.join(args.outdir, 'images')
    os.makedirs(images_dir, exist_ok=True)
    db_path = os.path.join(args.outdir, 'imagery.sqlite')
    if os.path.exists(db_path):
        os.remove(db_path)
    conn = sqlite3.connect(db_path)
    conn.executescript(_SCHEMA)

    sources = args.source or sorted(_SOURCES)
    total = 0
    for name in sources:
        print(f'== {name} ==')
        got = _SOURCES[name](conn, images_dir, args.width, args.limit,
                             not args.no_fetch)
        if not got:     # a whole source missing must not pass as a warning
            sys.exit(f'{name}: nothing was built')
        total += got

    img_n = conn.execute('SELECT COUNT(*) FROM imagery').fetchone()[0]
    place_n = conn.execute('SELECT COUNT(*) FROM places').fetchone()[0]
    conn.executemany('INSERT INTO pack_meta VALUES (?,?)', [
        ('schema', '1'),
        ('built', date.today().isoformat()),
        ('image_count', str(img_n)),
        ('place_count', str(place_n)),
        ('sources', ','.join(sources)),
    ])
    conn.commit()
    conn.close()
    print(f'wrote {db_path} ({img_n} images, {place_n} places, {total} new this run)')

    if args.tar:
        tar_path = os.path.join(os.path.dirname(os.path.abspath(args.outdir)),
                                'imagery.tar.gz')
        with tarfile.open(tar_path, 'w:gz') as tar:
            tar.add(db_path, arcname='imagery.sqlite')
            tar.add(images_dir, arcname='images')
        print(f'wrote {tar_path}')
        if args.split_mb:
            _split_file(tar_path, args.split_mb * 1024 * 1024)


def _split_file(path, chunk_bytes):
    """Split `path` into `<path>.000`, `.001`, … of at most chunk_bytes each.
    The combined file is kept (handy for local testing); upload the parts."""
    part = 0
    with open(path, 'rb') as f:
        while True:
            data = f.read(chunk_bytes)
            if not data:
                break
            with open(f'{path}.{part:03d}', 'wb') as out:
                out.write(data)
            print(f'  + {path}.{part:03d} ({len(data):,} bytes)')
            part += 1
    print(f'split into {part} part(s); upload the .NNN parts (kept {path} too)')


if __name__ == '__main__':
    main()
