#!/usr/bin/env python3
"""Render the website's screenshots from the real app, in every language.

    python3 tools/render-site-shots.py --sword SWORD_DIR [--only en,es]
    python3 tools/render-site-shots.py --store

Each shot is its own run of the app under `mutter --headless` (which maps
and lays out the window for real), with scratch XDG directories seeded by a
settings file: the language, the paper, the two panes and the passage. The
reader's own settings and data are never opened; the stores a shot needs
(the catena, the interlinear, the eBible texts) are copied into the scratch
data directory first.

SWORD_DIR is a SWORD library holding the Bibles the shots name that are not
in ~/.sword (RusOpenBible, for one); it is added through SWORD_PATH.

Writes docs/assets/img/<lang>/<shot>.webp, and reading.jpg for link
previews, then a contact sheet at site-shots.png for review. Only open
Bibles appear: the same rule tests/test_site.py holds the page to.

--store renders the store and README set instead, into data/screenshots:
English, twice the pixels, on a window with its corners and shadow.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WAYLAND = 'scriptura-site-0'
SIZE = (1200, 772)
# Shots taken in a window of their own size: Reading mode reads best narrow,
# and some end higher, where the lines at the foot of both panes are whole.
SIZES = {'reading-narrow': (760, 860), 'read': (1200, 752),
         'voices': (1200, 742), 'stone': (1200, 762), 'art': (1200, 766),
         'generations': (1200, 752), 'present': (1200, 700),
         ('es', 'voices'): (1200, 768), ('ru', 'voices'): (1200, 746),
         ('ru', 'read'): (1200, 772), ('ru', 'writing'): (1200, 792)}
# Pixels to a point: a picture stays sharp on a dense screen.
SCALE = 2

# The reader's Bible in each language: open texts only.
BIBLE = {'en': 'KJVA', 'es': 'SpaRV1909', 'ru': 'RusOpenBible'}
READING = {'en': 'BSB', 'es': 'SpaRV1909', 'ru': 'RusOpenBible'}

SHOTS = {
    # name: the settings for the run
    'interlinear': lambda lang: {
        'pane1_module': BIBLE[lang], 'pane2_module': 'InterlinearGreek',
        'last_book': 'John', 'last_chapter': 1, 'split_pane_mode': True},
    'voices': lambda lang: {
        'pane1_module': BIBLE[lang], 'pane2_module': 'Historical Commentaries',
        'last_book': 'John', 'last_chapter': 1, 'split_pane_mode': True},
    # Matthew 9:9 is one of the few verses where the art pane leads with a
    # painting rather than an engraving: Caravaggio's Calling of Saint Matthew.
    'art': lambda lang: {
        'pane1_module': BIBLE[lang], 'pane2_module': 'Bible Imagery',
        'last_book': 'Matthew', 'last_chapter': 9, 'split_pane_mode': True,
        'verse': 9,
        # The King James opens a paragraph there; the others are shown from
        # the head of the chapter.
        'top_verse': 9 if lang == 'en' else 1},
    'reading': lambda lang: {
        'pane1_module': READING[lang], 'pane2_module': BIBLE[lang],
        'last_book': 'Psalms', 'last_chapter': 23, 'split_pane_mode': False,
        'reading_mode': True},
    'reading-narrow': lambda lang: {
        'pane1_module': READING[lang], 'pane2_module': BIBLE[lang],
        'last_book': 'Psalms', 'last_chapter': 23, 'split_pane_mode': False,
        'reading_mode': True,
        # Set as prose the psalm is short, so it is shown in a larger size.
        **({} if lang == 'en' else {'font_size': 17, 'reading_width': 640})},
    'writing': lambda lang: {
        'pane1_module': BIBLE[lang], 'pane2_module': READING[lang],
        'last_book': 'John', 'last_chapter': 1, 'split_pane_mode': True,
        'sermon': True},
    # An order of service while the room looks at it, on a second screen: the
    # end of the reading, and the sermon's first slide to come.
    'present': lambda lang: {
        'pane1_module': BIBLE[lang], 'last_book': 'John', 'last_chapter': 10,
        'order': ORDER[lang]},
    # The Bible Family Tree, full width: the Family by family, with the root
    # folded so the Bibles people read fill the page. The KJV is marked as the
    # Bible being read.
    'family': lambda lang: {
        'pane1_module': 'BibleFamilyTree', 'pane2_module': BIBLE[lang],
        'last_book': 'John', 'last_chapter': 1, 'split_pane_mode': False,
        'family_tree_view': 'family', 'family_tree_arrangement': 'family',
        'family_tree_notes': True,
        'came_from': 'KJVA', 'scroll_year': 1965},
    # Read the difference beside the Bible being read: one verse down the
    # Line, the Hebrew above it, the words each Bible changed in full ink.
    # Psalm 23:1, where "I shall not want" becomes "I lack nothing".
    'read': lambda lang: {
        'pane1_module': BIBLE[lang], 'pane2_module': 'BibleFamilyTree',
        'last_book': 'Psalms', 'last_chapter': 23, 'split_pane_mode': True,
        'family_tree_view': 'read', 'family_read_marks': True,
        'family_read_original': True},
}
# The store's own shots, beside those it shares with the site.
STORE_SHOTS = {
    **SHOTS,
    'today': lambda lang: {
        'pane1_module': BIBLE[lang], 'last_book': 'Psalms', 'last_chapter': 19,
        'open_to_today': True, 'church_calendar': 'anglican',
        'date': '2026-12-25'},
    'stone': lambda lang: {
        'pane1_module': BIBLE[lang], 'pane2_module': 'ScriptureInStone',
        'last_book': 'Daniel', 'last_chapter': 1, 'split_pane_mode': True,
        'artifact': 'ishtar_gate.jpg'},
    'hymn': lambda lang: {
        'pane1_module': BIBLE[lang], 'last_book': 'Psalms', 'last_chapter': 23,
        'hymn': 'Abide with Me'},
    # The Book of Generations at its first page, the whole line on one map.
    'generations': lambda lang: {
        'pane1_module': 'BookOfGenerations', 'pane2_module': BIBLE[lang],
        'last_book': 'John', 'last_chapter': 1, 'split_pane_mode': False},
}
# File: the shot, and light or dark. The store shows the app in Slate, its dark
# paper, and Today in light, so a reader sees there is a light one too. Every
# name is in the metainfo of versions already out, so each keeps its subject.
STORE = {
    '01-read-the-difference': ('read', 'dark'),
    '02-bible-family-tree': ('family', 'dark'),
    '03-interlinear-greek': ('interlinear', 'dark'),
    '04-voices-of-the-church': ('voices', 'dark'),
    '05-scripture-in-art': ('art', 'dark'),
    '06-sermon-writing': ('writing', 'dark'),
    '07-reading-mode-dark': ('reading', 'dark'),
    '08-today': ('today', 'light'),
    '09-scripture-in-stone': ('stone', 'dark'),
    '10-hymnal': ('hymn', 'dark'),
    '11-book-of-generations': ('generations', 'dark'),
    '12-order-of-service': ('present', 'dark'),
}
# Every shot in the app's light and dark: the page shows the one that
# matches the reader's paper.
SCHEMES = ('light', 'dark')

# The sermon the writing room is shown with: an example, in each language,
# quoting the open Bible that language's page uses.
SERMON_ID = '5c1a7e0b3f2d4c8e9a6b1d2f3e4a5b6c'
SERMON = {
    'en': ('In the Beginning Was the Word',
           'Before anything was made, the Word already was; and the Word has come to us.',
           '# The Word before all things\n'
           'John opens where Genesis opens: “In the beginning.” Before the first '
           'thing was made, the Word already was.\n\n'
           '> In the beginning was the Word, and the Word was with God, and the '
           'Word was God. (John 1:1)\n\n'
           '# The Word who made all things\n'
           '- Nothing that exists came to be without him (v. 3).\n'
           '- The life we have is his gift (v. 4).\n\n'
           '# The light the darkness cannot overcome\n'
           'The darkness has not seized it (v. 5). Whatever this week has held, '
           'the light still shines.\n\n'
           '# Taking it home\n'
           '1. Read John 1:1–18 aloud this week.\n'
           '2. Name one place where you need the light to shine.',
           'The Gospel of John'),
    'es': ('En el principio era el Verbo',
           'Antes de que algo fuera hecho, el Verbo ya era; y el Verbo ha venido a nosotros.',
           '# El Verbo antes de todas las cosas\n'
           'Juan comienza donde comienza el Génesis: «En el principio». Antes de '
           'que algo fuera hecho, el Verbo ya era.\n\n'
           '> En el principio era el Verbo, y el Verbo era con Dios, y el Verbo '
           'era Dios. (Juan 1:1)\n\n'
           '# El Verbo que hizo todas las cosas\n'
           '- Nada de lo que existe fue hecho sin él (v. 3).\n'
           '- La vida que tenemos es don suyo (v. 4).\n\n'
           '# La luz que las tinieblas no vencen\n'
           'Las tinieblas no la comprendieron (v. 5). Sea lo que sea que trajo '
           'esta semana, la luz sigue brillando.\n\n'
           '# Para llevar a casa\n'
           '1. Lea en voz alta Juan 1:1–18 esta semana.\n'
           '2. Nombre un lugar donde necesita que brille la luz.',
           'El Evangelio de Juan'),
    'ru': ('В начале было Слово',
           'Прежде чем что-либо было создано, Слово уже было; и Слово пришло к нам.',
           '# Слово прежде всего\n'
           'Иоанн начинает там же, где начинается Бытие: «В начале». Прежде чем '
           'что-либо было создано, Слово уже было.\n\n'
           '> В начале было Слово, и Слово было у Бога, и Слово было Бог. '
           '(Иоанна 1:1)\n\n'
           '# Слово, которым всё сотворено\n'
           '- Ничто из существующего не возникло без Него (ст. 3).\n'
           '- Жизнь, которая у нас есть, — Его дар (ст. 4).\n\n'
           '# Свет, который тьма не одолела\n'
           'Тьма не объяла его (ст. 5). Что бы ни принесла эта неделя, свет '
           'по-прежнему светит.\n\n'
           '# Что взять с собой\n'
           '1. Прочитайте вслух Иоанна 1:1–18 на этой неделе.\n'
           '2. Назовите одно место, где вам нужен свет.',
           'Евангелие от Иоанна'),
}

# The service it is shown in: its name, a welcome, a hymn (None for the
# Apostles' Creed, as the Hymnal has none in Russian), the name of the
# painting, a prayer, and what the leader is to remember.
ORDER = {
    'en': ('Sunday Morning', 'Welcome\nWe are glad you are here',
           'openhymnal:267', 'The Good Shepherd\nJohn 10', 'Prayer',
           'Pause before the sermon.'),
    'es': ('Culto del domingo', 'Bienvenidos\nNos alegra que estén aquí',
           'nuevo:179', 'El Buen Pastor\nJuan 10', 'Oración',
           'Una pausa antes del sermón.'),
    'ru': ('Воскресное богослужение', 'Добро пожаловать\nМы рады вам',
           None, 'Добрый Пастырь\nИоанна 10', 'Молитва',
           'Пауза перед проповедью.'),
}

# The rest of that series, to fill the list: each opens with its verse in the
# language's open Bible.
SERIES = {
    'en': (('A Witness to the Light', [6, 7, 8], '2026-09-27',
            'The same came for a witness, to bear witness of the Light, that '
            'all men through him might believe.'),
           ('The Word Became Flesh', [14], '2026-10-04',
            'And the Word was made flesh, and dwelt among us, and we beheld '
            'his glory.'),
           ('Behold the Lamb of God', [29], '2026-10-11',
            'Behold the Lamb of God, which taketh away the sin of the world.')),
    'es': (('Un testigo de la luz', [6, 7, 8], '2026-09-27',
            'Este vino por testimonio, para que diese testimonio de la luz, '
            'para que todos creyesen por él.'),
           ('El Verbo se hizo carne', [14], '2026-10-04',
            'Y aquel Verbo fué hecho carne, y habitó entre nosotros.'),
           ('He aquí el Cordero de Dios', [29], '2026-10-11',
            'He aquí el Cordero de Dios, que quita el pecado del mundo.')),
    'ru': (('Свидетель о Свете', [6, 7, 8], '2026-09-27',
            'Он пришёл для свидетельства, чтобы свидетельствовать о Свете, и '
            'чтобы все поверили через него.'),
           ('Слово стало плотью', [14], '2026-10-04',
            'Слово стало плотью и находилось с нами, полное благодати и '
            'истины.'),
           ('Вот Божий Ягнёнок', [29], '2026-10-11',
            'Вот Божий Ягнёнок, Который берёт на Себя грех мира.')),
}


def _seed_sermon(data_home: Path, lang: str) -> None:
    title, idea, body, series = SERMON[lang]
    store = {'version': 1, 'sermons': {SERMON_ID: {
        'title': title, 'idea': idea, 'body': body,
        'anchors': [{'book': 'John', 'chapter': 1, 'verses': [1, 2, 3, 4, 5]}],
        'series': {'name': series, 'part': 1}, 'preached': ['2026-09-20'],
        'collect': None, 'tags': [],
        'created': '2026-09-14T09:00:00', 'modified': '2026-09-19T21:30:00'}}}
    for part, (name, verses, day, text) in enumerate(SERIES[lang], 2):
        store['sermons'][f'{part}' * 32] = {
            'title': name, 'idea': '', 'body': text,
            'anchors': [{'book': 'John', 'chapter': 1, 'verses': verses}],
            'series': {'name': series, 'part': part}, 'preached': [day],
            'collect': None, 'tags': [],
            'created': f'{day}T09:00:00', 'modified': f'{day}T09:00:00'}
    path = data_home / 'bible-reader' / 'sermons.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding='utf-8')


# The SWORD modules a shot may show: open texts only (the page's rule,
# tests/test_site.py), so Read the difference, which lists every English
# Bible installed, never shows a copyrighted one. A scratch HOME holds links
# to them alone.
OPEN_MODULES = ('kjva', 'asv', 'bsb', 'ylt', 'acv', 'webster', 'sparv1909',
                'strongsgreek', 'strongshebrew')


def _curated_home(home: Path) -> None:
    src = Path.home() / '.sword'
    dst = home / '.sword'
    (dst / 'mods.d').mkdir(parents=True)
    for name in OPEN_MODULES:
        conf = src / 'mods.d' / f'{name}.conf'
        if not conf.exists():
            continue
        (dst / 'mods.d' / conf.name).symlink_to(conf)
        for line in conf.read_text(errors='replace').splitlines():
            if line.startswith('DataPath='):
                rel = line.split('=', 1)[1].strip().lstrip('./').rstrip('/')
                data = src / rel
                if not data.is_dir():       # a dictionary names a file stem
                    rel = os.path.dirname(rel)
                    data = src / rel
                if not (dst / rel).exists():
                    (dst / rel).parent.mkdir(parents=True, exist_ok=True)
                    (dst / rel).symlink_to(data)
                break


# The stores a shot reads, copied from the reader's data directory.
DATA_FILES = ('catena.db', 'ebible.db', 'open_data/interlinear_greek.sqlite',
              'open_data/interlinear_hebrew.sqlite',
              'open_data/greek_lexicon.sqlite')


def _seed_data(data_home: Path) -> None:
    src = Path(os.environ.get('XDG_DATA_HOME',
                              Path.home() / '.local' / 'share'), 'bible-reader')
    dst = data_home / 'bible-reader'
    # The art pack is half a gigabyte of images the app only reads: copy its
    # catalogue and link the images in place.
    pack = Path(src, 'imagery')
    if pack.is_dir():
        Path(dst, 'imagery').mkdir(parents=True, exist_ok=True)
        shutil.copy2(pack / 'imagery.sqlite', Path(dst, 'imagery', 'imagery.sqlite'))
        Path(dst, 'imagery', 'images').symlink_to(pack / 'images')
    # The faces the app ships, which only an installed copy has.
    (data_home / 'fonts').symlink_to(REPO_ROOT / 'data' / 'fonts')
    for rel in DATA_FILES:
        # A SQLite store's newest writes may still sit in its -wal journal.
        for part in (rel, rel + '-wal', rel + '-shm'):
            if Path(src, part).exists():
                Path(dst, part).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(Path(src, part), Path(dst, part))


def run_one(lang: str, shot: str, scheme: str, sword: Path,
            data_home: Path, out: Path, home: Path,
            timeout: float = 120.0) -> str:
    size = SIZES.get((lang, shot)) or SIZES.get(shot, SIZE)
    with tempfile.TemporaryDirectory(prefix='scriptura-shot-') as scratch:
        env = os.environ.copy()
        for var in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_RUNTIME_DIR'):
            d = Path(scratch, var.split('_')[1].lower())
            d.mkdir(mode=0o700)
            env[var] = str(d)
        env['XDG_DATA_HOME'] = str(data_home)
        env['HOME'] = str(home)
        seed = {'ui_language': lang, 'tips_enabled': False,
                'open_to_today': False, 'show_crossrefs': False,
                'window_width': size[0], 'window_height': size[1],
                'window_maximized': False}
        spec = STORE_SHOTS[shot](lang)
        reading_mode = spec.pop('reading_mode', False)
        verse = spec.pop('verse', 1)
        sermon = spec.pop('sermon', False)
        came_from = spec.pop('came_from', '')
        scroll_year = spec.pop('scroll_year', 0)
        stage = {k: spec.pop(k) for k in ('top_verse', 'date', 'artifact', 'hymn',
                                         'order')
                 if k in spec}
        if sermon:
            _seed_sermon(data_home, lang)
        seed.update(spec, color_scheme=scheme)
        name = shot if scheme == 'light' else f'{shot}-dark'
        cfg = Path(env['XDG_CONFIG_HOME'], 'bible-reader')
        cfg.mkdir(parents=True)
        (cfg / 'settings.json').write_text(json.dumps(seed))
        env.update({'WAYLAND_DISPLAY': WAYLAND, 'GDK_BACKEND': 'wayland',
                    'LANGUAGE': lang, 'SWORD_PATH': str(sword),
                    'SITE_SHOT_OUT': str(out / f'{lang}-{name}.png'),
                    'SITE_SHOT_READING': '1' if reading_mode else '',
                    'SITE_SHOT_VERSE': str(verse),
                    'SITE_SHOT_SIZE': '%dx%d' % size,
                    'SITE_SHOT_STAGE': json.dumps(stage),
                    'SITE_SHOT_SERMON': SERMON_ID if sermon else '',
                    'SITE_SHOT_CAMEFROM': came_from,
                    'SITE_SHOT_SCROLL_YEAR': str(scroll_year or '')})
        env.pop('DISPLAY', None)
        mutter = subprocess.Popen(
            ['mutter', '--headless', '--wayland', f'--wayland-display={WAYLAND}',
             '--virtual-monitor', '%dx%d' % tuple(v + 600 for v in size),
             *(('--virtual-monitor', '1920x1080') if 'order' in stage else ())],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            sock = Path(env['XDG_RUNTIME_DIR'], WAYLAND)
            deadline = time.monotonic() + 15.0
            while not sock.exists():
                if mutter.poll() is not None or time.monotonic() > deadline:
                    return f'{lang}-{name}: mutter --headless would not start'
                time.sleep(0.1)
            time.sleep(1.0)
            proc = subprocess.run([sys.executable, __file__, '--driver'],
                                  env=env, cwd=REPO_ROOT, timeout=timeout,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True)
            return proc.stdout.strip() or f'{lang}-{name}: exit {proc.returncode}'
        finally:
            mutter.terminate()
            mutter.wait()


def driver() -> int:
    sys.path.insert(0, str(REPO_ROOT))
    import gi
    gi.require_version('Gtk', '4.0')
    gi.require_version('Gsk', '4.0')
    from gi.repository import GLib, Graphene, Gsk, Gtk

    import main

    app = main.BibleApp()
    out = Path(os.environ['SITE_SHOT_OUT'])
    size = tuple(int(v) for v in os.environ.get('SITE_SHOT_SIZE', '%dx%d' % SIZE).split('x'))
    stage = json.loads(os.environ.get('SITE_SHOT_STAGE', '{}'))
    if 'date' in stage:
        import datetime

        class Day(datetime.date):
            @classmethod
            def today(cls):
                return cls.fromisoformat(stage['date'])

        class Morning(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.fromisoformat(stage['date'] + 'T09:00').astimezone(tz) \
                    if tz else cls.fromisoformat(stage['date'] + 'T09:00')
        datetime.date, datetime.datetime = Day, Morning
    result: list[str] = []

    def shoot(win):
        w, h = win.get_width(), win.get_height()
        snap = Gtk.Snapshot()
        snap.scale(SCALE, SCALE)
        Gtk.WidgetPaintable.new(win).snapshot(snap, w, h)
        node = snap.to_node()
        renderer = Gsk.CairoRenderer()
        renderer.realize(None)
        tex = renderer.render_texture(node, Graphene.Rect().init(0, 0, w * SCALE, h * SCALE))
        tex.save_to_png(str(out))
        renderer.unrealize()
        result.append(f'{out.name} {w}x{h}')

    steps = []

    target: dict = {}

    def first(win):
        # GNOME's own window buttons, whatever the desktop asks for.
        Gtk.Settings.get_default().set_property('gtk-decoration-layout', ':close')
        win.set_default_size(*size)
        if 'date' in stage:
            return              # any move to a passage leaves the Today page
        win.pane1.load_reference_at_verse(win.pane1.book, win.pane1.chapter,
                                          int(os.environ.get('SITE_SHOT_VERSE', '1')))
        if os.environ.get('SITE_SHOT_READING'):
            win._set_reading_mode(True, toast=False)
        if os.environ.get('SITE_SHOT_CAMEFROM'):
            # The Bible the reader was on before turning to the Family Tree:
            # its node wears the reading ring.
            win.pane1._came_from = os.environ['SITE_SHOT_CAMEFROM']
            win.pane1._family_tree.render()
        if os.environ.get('SITE_SHOT_SERMON'):
            win._open_annotations()
            target['win'] = win._annotations_win
            target['win'].set_default_size(*size)

    def select(win):
        # What the Bible pane broadcasts when a reader clicks a verse: the
        # art pane receives it and shows that verse's painting.
        verse = int(os.environ.get('SITE_SHOT_VERSE', '1'))
        if verse > 1:
            win.pane2.select_verse(verse)

    def artifact(win):
        if 'artifact' in stage:
            win.pane2._archaeology.scroll_to_entry(stage['artifact'])

    def place(win):
        if 'top_verse' in stage:    # start the page at a paragraph, not mid-line
            view = win.pane1.view
            verse = stage['top_verse']
            at = win.pane1._verse_ranges(verse)[0]
            view.get_vadjustment().set_value(0 if verse == 1 else (
                view.get_iter_location(at).y + view.get_top_margin() - 28))
        if 'hymn' in stage:
            import hymnal
            win._on_hymnal_clicked(None)
            target['win'] = next(w for w in Gtk.Window.list_toplevels()
                                 if type(w).__name__ == 'HymnalWindow')
            target['win'].unmaximize()
            target['win'].set_default_size(*size)
            target['win'].open_hymn(next(h for h in hymnal.hymns()
                                         if h['title'] == stage['hymn']))

    def order(win):
        if 'order' in stage:
            import orders
            import slide_items as items
            name, welcome, hymn, painting, prayer, note = stage['order']
            bible = win.pane1.module
            leader = target['win'] = win._present.open_order(orders.create(name, [
                {**items.text_item(welcome), 'layout': 'title'},
                {'kind': 'hymn', 'hymn': hymn, 'stanzas': []} if hymn
                else {'kind': 'creed', 'creed': 'apostles'},
                {**items.bible_item(bible, 'John', 10, list(range(11, 19))),
                 'note': note},
                {**items.pictures('Good Shepherd')[0], 'layout': 'behind',
                 'title': painting.split('\n')[0], 'caption': painting},
                {'kind': 'cue', 'title': prayer},
                items.bible_item(bible, 'Psalms', 23)]))
            leader.set_default_size(*size)
            win._present.begin()

    def reading(win):
        if 'order' in stage:
            import datetime
            win._present.show.go(2, 99)     # the last slide of the reading
            leader = target['win']
            leader.present()
            win._present.began = (datetime.datetime.now()
                                  - datetime.timedelta(minutes=24))
            since = leader._clock_said()[1]
            leader._clock_said = lambda: ('10:24', since)
            leader._tick()

    def scroll(win):
        # The Family opens at 1611; the Bibles most people read are after
        # 1950, so a picture of it starts lower down.
        year = os.environ.get('SITE_SHOT_SCROLL_YEAR')
        tree = getattr(win.pane1, '_family_tree', None)
        if year and tree is not None and tree.family is not None:
            import family_layout as fl
            fam = tree.family
            fam._scroll.get_vadjustment().set_value(
                fl.year_y(int(year)) - fam._shift() - 24)

    def sermon(win):
        if os.environ.get('SITE_SHOT_SERMON'):
            target['win'].select_sermon(os.environ['SITE_SHOT_SERMON'])

    def unfocus(win):
        # Opening a sermon puts the cursor in its title, which then shows
        # as selected text; a picture of the room has no cursor in it.
        if os.environ.get('SITE_SHOT_SERMON'):
            target['win']._sermon_editor.title.select_region(0, 0)
            target['win'].set_focus(None)

    steps.append(first)
    steps.extend([lambda win: None] * 2)
    steps.append(select)
    steps.append(scroll)
    # Twice: the entries above it are drawn on the first, and move it down.
    steps.extend([artifact, lambda win: None, artifact, place])
    steps.extend([order, lambda win: None, reading, sermon])
    steps.extend([lambda win: None] * 3)
    steps.append(unfocus)
    steps.extend([lambda win: None] * 3)     # let panes, catena and layout settle
    steps.append(lambda win: shoot(target.get('win', win)))

    def run_next(win):
        if not steps:
            app.quit()
            return GLib.SOURCE_REMOVE
        fn = steps.pop(0)
        try:
            fn(win)
        except Exception as exc:
            result.append(f'ERROR {out.name} {fn.__name__}: {exc!r}')
        return GLib.SOURCE_CONTINUE

    app.connect('activate', lambda _a: GLib.timeout_add(
        700, run_next, app.get_active_window()))
    GLib.timeout_add_seconds(90, lambda: (app.quit(), GLib.SOURCE_REMOVE)[1])
    app.run([])
    print('\n'.join(result))
    return 1 if any(r.startswith('ERROR') for r in result) else 0


def _window_mask(win):
    """The window's shape, with Adwaita's 15px corners: a picture of it holds a
    corner's worth of the shadow GTK draws, which would show as a square."""
    from PIL import Image, ImageDraw
    big = Image.new('L', (win.width * 4, win.height * 4))
    ImageDraw.Draw(big).rounded_rectangle(
        (0, 0, big.width - 1, big.height - 1), 15 * SCALE * 4, fill=255)
    return big.resize(win.size, Image.Resampling.LANCZOS)


def publish(out: Path, langs) -> None:
    """PNGs into the site's webp shots, a link-preview jpg, a contact sheet."""
    from PIL import Image
    sheet_rows = []
    for lang in langs:
        row = []
        for shot in SHOTS:
            for name in (shot, f'{shot}-dark'):
                png = out / f'{lang}-{name}.png'
                if not png.exists():
                    continue
                im = Image.open(png).convert('RGBA')
                # The page rounds the corners itself; fill the window's own
                # with its colour, or they show black behind.
                ground = Image.new('RGBA', im.size, im.getpixel((im.width // 2, 4)))
                ground.paste(im, mask=_window_mask(im))
                im = ground.convert('RGB')
                dst = REPO_ROOT / 'docs' / 'assets' / 'img' / lang
                dst.mkdir(parents=True, exist_ok=True)
                im.save(dst / f'{name}.webp', quality=82, method=6)
                if name == 'reading-dark':
                    # The shape a link preview is shown in.
                    im.crop((0, 0, im.width, im.width * 630 // 1200)).resize(
                        (1200, 630)).save(dst / 'reading.jpg', quality=82)
                row.append(im)
        sheet_rows.append(row)
    if any(sheet_rows):
        w, h = 683, 367
        cols = max(len(r) for r in sheet_rows)
        sheet = Image.new('RGB', (w * cols, h * len(sheet_rows)), 'white')
        for y, row in enumerate(sheet_rows):
            for x, im in enumerate(row):
                sheet.paste(im.resize((w, h)), (x * w, y * h))
        sheet.save(out / 'site-shots.png')


def frame(png: Path, dst: Path) -> None:
    """The window on a clear ground, with the soft shadow a desktop gives it."""
    from PIL import Image, ImageFilter
    win = Image.open(png).convert('RGBA')
    win.putalpha(_window_mask(win))
    pad = 40 * SCALE
    # One canvas for the set; a window that ends higher sits in its middle.
    out = Image.new('RGBA', (win.width + 2 * pad, SIZE[1] * SCALE + 2 * pad))
    top = (out.height - win.height) // 2
    for drop, blur, dark in ((2, 3, 0.16), (8, 12, 0.20)):
        shade = Image.new('L', out.size)
        shade.paste(win.getchannel('A').point(lambda a, d=dark: round(a * d)),
                    (pad, top + drop * SCALE))
        layer = Image.new('RGBA', out.size)
        layer.putalpha(shade.filter(ImageFilter.GaussianBlur(blur * SCALE)))
        out.alpha_composite(layer)
    out.alpha_composite(win, (pad, top))
    out.save(dst, optimize=True)


def store(names, sword: Path, data: Path, out: Path, home: Path) -> int:
    failed = 0
    for name in names:
        shot, scheme = STORE[name]
        line = run_one('en', shot, scheme, sword, data, out, home)
        print(line)
        png = out / f"en-{shot}{'' if scheme == 'light' else '-dark'}.png"
        if 'ERROR' in line or not png.exists():
            failed += 1
            continue
        frame(png, REPO_ROOT / 'data' / 'screenshots' / f'{name}.png')
    return 1 if failed else 0


def main_() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--store', action='store_true',
                    help='render data/screenshots instead of the site')
    ap.add_argument('--sword', type=Path,
                    help='SWORD library with the Bibles not in ~/.sword; '
                         'the site needs it')
    ap.add_argument('--only', default='en,es,ru', help='languages to render')
    ap.add_argument('--shots', help='shots to render')
    ap.add_argument('--out', type=Path, default=Path('site-shots'),
                    help='where the raw PNGs and the contact sheet go')
    args = ap.parse_args()
    if not (args.store or args.sword):
        ap.error('the site shots need --sword')
    langs = args.only.split(',')
    args.out.mkdir(parents=True, exist_ok=True)
    failed = 0
    with tempfile.TemporaryDirectory(prefix='scriptura-shot-data-') as data, \
            tempfile.TemporaryDirectory(prefix='scriptura-shot-home-') as home:
        _seed_data(Path(data))
        _curated_home(Path(home))
        if args.store:
            names = args.shots.split(',') if args.shots else list(STORE)
            return store(names, Path(home, '.sword'), Path(data),
                         args.out.resolve(), Path(home))
        for lang in langs:
            for shot in args.shots.split(',') if args.shots else SHOTS:
                for scheme in SCHEMES:
                    line = run_one(lang, shot, scheme, args.sword.resolve(),
                                   Path(data), args.out.resolve(), Path(home))
                    print(line)
                    failed += 'ERROR' in line or 'exit' in line or 'mutter' in line
    publish(args.out.resolve(), langs)
    return 1 if failed else 0


if __name__ == '__main__':
    if '--driver' in sys.argv:
        sys.exit(driver())
    # A bus of its own, so a Scriptura the reader has open is left alone.
    if 'SITE_SHOT_BUS' not in os.environ:
        os.environ['SITE_SHOT_BUS'] = '1'
        os.execvp('dbus-run-session', ['dbus-run-session', '--', sys.executable, *sys.argv])
    sys.exit(main_())
