"""What the app calls a module: its friendly name, and which ones it keeps to
itself.
"""


# Modules used internally by the app for lookups, not as user-facing
# reading material. Hidden from pane / search / compare dropdowns
# because they register as Biblical Texts but their primary purpose is
# morphology lookup via the lexicon panel (see word_morphology.lookup).
INTERNAL_USE_MODULES = frozenset({
    'MorphGNT',  # Greek NT morphology
    'OSHB',      # Open Scriptures Hebrew Bible — Hebrew morphology
})


def is_internal_use(module_name: str) -> bool:
    return module_name in INTERNAL_USE_MODULES


# Curated human-friendly labels for popular CrossWire modules. The
# SWORD `Name=` (e.g. "MHCC") is what the library uses internally; the
# labels below are what users see in module pickers, the search target
# dropdown, and the Compare Translations dialog. Modules not in this
# map fall back to their short name. The Module Manager intentionally
# keeps short names — users browsing the catalog match against
# CrossWire's own pages which use the canonical short names.
DISPLAY_NAMES = {
    # Bibles
    'KJV':           'King James Version',
    'KJVA':          'King James (with Apocrypha)',
    'ASV':           'American Standard Version',
    'WEB':           'World English Bible',
    'WEBA':          'World English Bible (with Apocrypha)',
    'LEB':           'Lexham English Bible',
    'NET':           'NET Bible',
    'YLT':           "Young's Literal Translation",
    'Darby':         'Darby Translation',
    'Geneva1599':    'Geneva Bible (1599)',
    'Bishops':       "Bishops' Bible (1568)",
    'BBE':           'Bible in Basic English',
    'DRC':           'Douay-Rheims (Challoner)',
    'Webster':       "Webster's Revision",
    'KJV2006':       'King James Version (2006)',
    'EMTV':          "English Majority Text",
    'BSB':           'Berean Standard Bible',
    'NHEB':          'New Heart English Bible',
    'MKJV':          'Modern King James Version',
    'LITV':          "Green's Literal Translation",
    'AKJV':          'American King James Version',
    'UKJV':          'Updated King James Version',
    'RNKJV':         'Restored Name King James Version',
    'KJVPCE':        'King James (Pure Cambridge Edition)',
    'RWebster':      'Revised Webster Version',
    'ACV':           'A Conservative Version',
    'ALT':           'Analytical-Literal Translation',
    'Jubilee2000':   'Jubilee Bible 2000',
    'ISV':           'International Standard Version',
    'GodsWord':      "God's Word Translation",
    'OEB':           'Open English Bible',
    'CPDV':          'Catholic Public Domain Version',
    'Common':        'Common Edition New Testament',
    'Weymouth':      'Weymouth New Testament',
    'Rotherham':     "Rotherham's Emphasized Bible",
    'Diaglott':      'Emphatic Diaglott',
    'Twenty':        'Twentieth Century New Testament',
    'Montgomery':    'Montgomery New Testament',
    'Tyndale':       'Tyndale New Testament (1526)',
    'Wycliffe':      'Wycliffe Bible (1395)',
    'Murdock':       'Murdock Peshitta New Testament',
    'Etheridge':     'Etheridge Peshitta New Testament',
    'JPS':           'Jewish Publication Society Tanakh (1917)',
    'Leeser':        'Leeser Tanakh (1853)',
    'Vulgate':       'Latin Vulgate',
    'VulgClementine': 'Clementine Vulgate',
    'Luther':        'Luther Bible (German)',
    'GerSch':        'Schlachter Bible (1951)',
    'GerElb1871':    'Elberfelder Bible (1871)',
    'ItaDio':        'Diodati Bible (1649)',
    'ItaRive':       'Riveduta Bible (1927)',
    'SpaRV1909':     'Reina-Valera (1909)',
    'RusSynodal':    'Russian Synodal Bible',
    'RusSynodalLIO': 'Russian Synodal Bible (Licht im Osten)',
    # Named here or the pane header reads "RusOpenBible" — a module id, not
    # a title. English, like every other entry in this table; NATIVE_NAMES
    # below answers the reader who is running the app in Russian.
    'RusOpenBible':  'Russian Open Bible',
    'RussianBibleWords': 'Russian Bible Dictionary',
    # Commentaries
    'MHC':           'Matthew Henry (Complete)',
    'MHCC':          'Matthew Henry (Concise)',
    'TSK':           'Treasury of Scripture Knowledge',
    'Clarke':        "Adam Clarke's Commentary",
    'Barnes':        "Barnes' Notes",
    'Wesley':        "Wesley's Notes",
    'JFB':           'Jamieson-Fausset-Brown',
    'Gill':          "Gill's Exposition",
    'Scofield':      'Scofield Reference Notes',
    'RWP':           "Robertson's Word Pictures",
    'Family':        'Family Bible Notes',
    'GerNeueBruns':  'Brunswick Commentary',
    'CalvinCommentaries': "Calvin's Commentaries",
    # Generic Books / Confessions
    'BaptistConfession1689': 'Baptist Confession of Faith (1689)',
    'Concord':              'Book of Concord',
    'DarkNightOfTheSoul':   'The Dark Night of the Soul',
    'alzat':                'الذات',
    'BaptistConfession1646': 'First London Baptist Confession (1646)',
    'Didache':              'Didache (Greek)',
    'EMBReality':           'The Reality of Prayer',
    'Enoch':                'The Book of Enoch',
    'Finney':               'Sermons on Gospel Themes',
    'FreDidache':           'Didachè (French)',
    'FreFlavius':           'Complete Works of Josephus (French)',
    'FrePilgrim':           'The Pilgrim’s Progress (French)',
    'GerAugustinus':        'Confessions of Augustine (German)',
    'GerLutPredigten':      'Lutheran Sermons (German)',
    'GezEnoch':             'The Book of Enoch (Ge’ez)',
    'Heretics':             'Heretics',
    'Imitation':            'The Imitation of Christ',
    'Institutes':           'Institutes of the Christian Religion',
    'JCRHoliness':          'Holiness',
    'JEAffections':         'Religious Affections',
    'JESermons':            'Select Sermons of Jonathan Edwards',
    'JOChrist':             'Christologia',
    'JOCommGod':            'Communion with God',
    'JOGlory':              'The Glory of Christ',
    'JOMortSin':            'The Mortification of Sin (CrossWire edition)',
    'Josephus':             'The Works of Josephus',
    'Jubilees':             'The Book of Jubilees',
    'LawGospel':            'Law and Gospel',
    'MollColossians':       'Devotions on Colossians',
    'Orthodoxy':            'Orthodoxy',
    'Passion':              'The Dolorous Passion of Our Lord Jesus Christ',
    'Phaistos':             'Phaistos Disk',
    'Pilgrim':              'The Pilgrim’s Progress (CrossWire edition)',
    'Practice':             'The Practice of the Presence of God',
    'SloHenoh':             'The Book of Enoch (Slovene)',
    'Summa':                'Summa Theologica',
    'Westminster':          'Westminster Confession and Catechisms',
    'Westminster21':        'Westminster Standards (modern English)',
    # Classics: Common Weal Press editions (tools/build_classics.py), named
    # as the press titles them.
    'CWPSimonMagus':        'The Anatomy of Simon Magus',
    'CWPAllOfGrace':        'All of Grace',
    'CWPGraceAbounding':    'Grace Abounding to the Chief of Sinners',
    'CWPPilgrim':           'The Pilgrim’s Progress',
    'CWPIndwellingSin':     'Indwelling Sin',
    'CWPTemptation':        'Of Temptation',
    'CWPDeathOfDeath':      'The Death of Death in the Death of Christ',
    'CWPMortification':     'The Mortification of Sin',
    'CWPSinners':           'Sinners in the Hands of an Angry God',
    'CWPGloriousFeast':     'The Glorious Feast of the Gospel',
    'CWPCrookInTheLot':     'The Crook in the Lot',
    'CWPPreciousRemedies':  'Precious Remedies Against Satan’s Devices',
    'CWPSecretKey':         'The Secret Key of Heaven',
    'CWPDivineCordial':     'A Divine Cordial',
    'CWPDomesticalDuties':  'Of Domestical Duties',
    'CWPChristianEconomy':  'Christian Economy',
    # Devotionals
    'Daily':         'Daily Light on the Daily Path',
    'SME':           'Spurgeon — Morning & Evening',
    'Spurgeon':      "Spurgeon's Morning & Evening",
    'Chambers':      'My Utmost for His Highest',
    'DailyTSK':      'Daily TSK',
    # Greek / Hebrew sources
    'TR':            'Textus Receptus',
    'SBLGNT':        'SBL Greek New Testament',
    'WHNU':          'Westcott-Hort / Nestle-Aland',
    'Byz':           'Byzantine Majority Text',
    'LXX':           'Septuagint',
    'ABP':           'Apostolic Bible Polyglot',
    'WLC':           'Westminster Leningrad Codex',
    'OSHB':          'Open Scriptures Hebrew Bible',
    'Aleppo':        'Aleppo Codex',
    'MorphGNT':      'Morphological Greek New Testament',
    'Tisch':         'Tischendorf Greek New Testament',
    'Nestle1904':    'Nestle Greek New Testament (1904)',
    'Antoniades':    'Antoniades Patriarchal Greek NT',
    'Elzevir':       'Elzevir Textus Receptus (1624)',
    # Lexicons + dictionaries
    'StrongsHebrew': "Strong's Hebrew Dictionary",
    'StrongsGreek':  "Strong's Greek Dictionary",
    'Easton':        "Easton's Bible Dictionary",
    'Smith':         "Smith's Bible Dictionary",
    'ISBE':          'ISBE Encyclopedia',
    'Nave':          "Nave's Topical Bible",
    'Webster1913':   "Webster's 1913 Dictionary",
    'Torrey':        "Torrey's New Topical Textbook",
    'Hitchcock':     "Hitchcock's Bible Names Dictionary",
    'TyndaleBD':     'Tyndale Open Bible Dictionary',
    'TCR':           'Thompson Chain Topics',
    'FreDAW':        'Westphal Bible Dictionary (French)',
    'RusCARSTDICT':  'CARS Bible Dictionary (Russian)',
}


#: Who wrote a general book, for a quotation from it. A book whose author is
#: unknown, or already in its name, has no entry.
BOOK_AUTHORS = {
    'alzat':                'Pope Shenouda III',
    'DarkNightOfTheSoul':   'John of the Cross',
    'EMBReality':           'E. M. Bounds',
    'Finney':               'Charles G. Finney',
    'FrePilgrim':           'John Bunyan',
    'Heretics':             'G. K. Chesterton',
    'Imitation':            'Thomas à Kempis',
    'Institutes':           'John Calvin',
    'JCRHoliness':          'J. C. Ryle',
    'JEAffections':         'Jonathan Edwards',
    'JOChrist':             'John Owen',
    'JOCommGod':            'John Owen',
    'JOGlory':              'John Owen',
    'JOMortSin':            'John Owen',
    'LawGospel':            'C. F. W. Walther',
    'MollColossians':       'Randy Moll',
    'Orthodoxy':            'G. K. Chesterton',
    'Passion':              'Anne Catherine Emmerich',
    'Pilgrim':              'John Bunyan',
    'Practice':             'Brother Lawrence',
    'Summa':                'Thomas Aquinas',
    'CWPAllOfGrace':        'Charles Spurgeon',
    'CWPChristianEconomy':  'William Perkins',
    'CWPCrookInTheLot':     'Thomas Boston',
    'CWPDeathOfDeath':      'John Owen',
    'CWPDivineCordial':     'Thomas Watson',
    'CWPDomesticalDuties':  'William Gouge',
    'CWPGloriousFeast':     'Richard Sibbes',
    'CWPGraceAbounding':    'John Bunyan',
    'CWPIndwellingSin':     'John Owen',
    'CWPMortification':     'John Owen',
    'CWPPilgrim':           'John Bunyan',
    'CWPPreciousRemedies':  'Thomas Brooks',
    'CWPSecretKey':         'Thomas Brooks',
    'CWPSinners':           'Jonathan Edwards',
    'CWPTemptation':        'John Owen',
}


#: What a module calls itself, for the reader running the app in that same
#: language. DISPLAY_NAMES is an English table by convention — "Luther Bible
#: (German)", "Reina-Valera (1909)" — which is right for an English reader
#: meeting a foreign text and wrong for the reader it was translated for: a
#: Russian split headed "Russian Open Bible | Russian Synodal Bible" names
#: two Russian Bibles in the one language the reader did not choose.
#:
#: The language is declared here rather than read from the module's `Lang`,
#: because `display_name` is called for every row of the module manager and
#: every pane header, and a SWORD config read per call is not free.
NATIVE_NAMES = {
    'RusOpenBible':      ('ru', 'Русский открытый перевод'),
    'RusSynodal':        ('ru', 'Синодальный перевод'),
    'RusSynodalLIO':     ('ru', 'Синодальный перевод (Licht im Osten)'),
    'RussianBibleWords': ('ru', 'Библейский словарь'),
    'RusCARSTDICT':      ('ru', 'Словарь Восточного перевода'),
}


def native_name(name: str) -> str:
    """The module's own-language title, or '' when it has none for the
    language in effect."""
    entry = NATIVE_NAMES.get(name)
    if not entry:
        return ''
    import i18n
    lang, native = entry
    return native if i18n.current_language() == lang else ''


def display_name(name: str) -> str:
    """Return the human-friendly label for any module key. SWORD modules
    map through the curated name table; eBible keys (PREFIX + id) are
    resolved to their title by ebible_bridge. The lazy import keeps this
    bridge otherwise independent of the eBible one."""
    if isinstance(name, str) and name.startswith('eBible: '):
        import ebible_bridge
        return ebible_bridge.display_name(name)
    # The feature packs carry curated names of their own. Lazy imports keep
    # this bridge independent of them, mirroring the eBible branch above.
    import catena_bridge
    if catena_bridge.is_catena_module(name):
        return catena_bridge.display_name(name)
    import imagery_bridge
    if imagery_bridge.is_imagery_module(name):
        return imagery_bridge.display_name(name)
    import archaeology_bridge
    if archaeology_bridge.is_archaeology_module(name):
        return archaeology_bridge.display_name(name)
    import interlinear_data
    if interlinear_data.is_interlinear_module(name):
        return interlinear_data.display_name(name)
    import genealogy_bridge
    if genealogy_bridge.is_genealogy_module(name):
        return genealogy_bridge.display_name(name)
    import bible_family
    if bible_family.is_family_module(name):
        return bible_family.display_name(name)
    import creeds
    if creeds.is_creeds_module(name):
        return creeds.display_name(name)
    import harmony
    if harmony.is_harmony_module(name):
        return harmony.display_name(name)
    return native_name(name) or DISPLAY_NAMES.get(name, name)
