"""A word's parsing: where it is looked up, and its code spelt out.

Hebrew codes follow the key OpenScriptures publishes for its Hebrew Bible,
with the few letters STEPBible adds in the interlinear. Greek codes are
Robinson's, as MorphGNT, the King James module and the interlinear write them.
"""

import functools
import re
from typing import Any

import Sword

import interlinear_data
import sword_bridge
from i18n import C_, current_language

_SEP = ' · '


# ── Hebrew and Aramaic ───────────────────────────────────────────────────────

@functools.lru_cache(maxsize=4)
def _hebrew_terms(_language: str) -> dict[str, dict[str, str]]:
    # The words are spelt out inside C_(): xgettext reads literals only.
    return {
        'pos': {
            'A': C_('grammar', 'Adjective'),
            'C': C_('grammar', 'Conjunction'),
            'c': C_('grammar', 'Consecutive Conjunction'),
            'D': C_('grammar', 'Adverb'),
            'N': C_('grammar', 'Noun'),
            'P': C_('grammar', 'Pronoun'),
            'R': C_('grammar', 'Preposition'),
            'S': C_('grammar', 'Suffix'),
            'T': C_('grammar', 'Particle'),
            'V': C_('grammar', 'Verb'),
        },
        'aspect': {
            'p': C_('grammar', 'Perfect'),
            'q': C_('grammar', 'Sequential Perfect'),
            'i': C_('grammar', 'Imperfect'),
            'w': C_('grammar', 'Sequential Imperfect'),
            'u': C_('grammar', 'Conjunctive Imperfect'),
            'h': C_('grammar', 'Cohortative'),
            'j': C_('grammar', 'Jussive'),
            'v': C_('grammar', 'Imperative'),
            'r': C_('grammar', 'Active Participle'),
            's': C_('grammar', 'Passive Participle'),
            'a': C_('grammar', 'Infinitive Absolute'),
            'c': C_('grammar', 'Infinitive Construct'),
        },
        'person': _persons(),
        'gender': {
            'm': C_('grammar', 'Masculine'),
            'f': C_('grammar', 'Feminine'),
            'c': C_('grammar', 'Common'),
            'b': C_('grammar', 'Common'),
            # STEPBible, on proper names only: Npl a place, Npt a title.
            'l': C_('grammar', 'Place'),
            't': C_('grammar', 'Title'),
        },
        'number': {
            's': C_('grammar', 'Singular'),
            'p': C_('grammar', 'Plural'),
            'd': C_('grammar', 'Dual'),
        },
        'state': {
            'a': C_('grammar', 'Absolute'),
            'c': C_('grammar', 'Construct'),
            'd': C_('grammar', 'Determined'),
        },
        'N': {
            'c': '',
            'g': C_('grammar', 'Gentilic'),
            'p': C_('grammar', 'Proper'),
            't': C_('grammar', 'Title'),
        },
        'A': {
            'a': '',
            'c': C_('grammar', 'Cardinal'),
            'g': C_('grammar', 'Gentilic'),
            'o': C_('grammar', 'Ordinal'),
        },
        'P': {
            'd': C_('grammar', 'Demonstrative'),
            'f': C_('grammar', 'Indefinite'),
            'i': C_('grammar', 'Interrogative'),
            'p': C_('grammar', 'Personal'),
            'r': C_('grammar', 'Relative'),
        },
        'R': {'d': C_('grammar', 'Definite Article')},
        'S': {
            'd': C_('grammar', 'Directional He'),
            'h': C_('grammar', 'Paragogic He'),
            'n': C_('grammar', 'Paragogic Nun'),
            'p': '',
        },
        'T': {
            'a': C_('grammar', 'Affirmation'),
            'c': C_('grammar', 'Conditional'),
            'd': C_('grammar', 'Definite Article'),
            'e': C_('grammar', 'Exhortation'),
            'i': C_('grammar', 'Interrogative'),
            'j': C_('grammar', 'Interjection'),
            'm': C_('grammar', 'Demonstrative'),
            'n': C_('grammar', 'Negative'),
            'o': C_('grammar', 'Object Marker'),
            'r': C_('grammar', 'Relative'),
        },
    }


def _persons() -> dict[str, str]:
    return {
        '1': C_('grammar', '1st Person'),
        '2': C_('grammar', '2nd Person'),
        '3': C_('grammar', '3rd Person'),
    }


# The names of the stems are the same in every language the app speaks.
_HEBREW_STEMS = {
    'q': 'Qal', 'N': 'Niphal', 'p': 'Piel', 'P': 'Pual', 'h': 'Hiphil',
    'H': 'Hophal', 't': 'Hithpael', 'o': 'Polel', 'O': 'Polal',
    'r': 'Hithpolel', 'm': 'Poel', 'M': 'Poal', 'k': 'Palel', 'K': 'Pulal',
    'Q': 'Qal Passive', 'l': 'Pilpel', 'L': 'Polpal', 'f': 'Hithpalpel',
    'D': 'Nithpael', 'j': 'Pealal', 'i': 'Pilel', 'u': 'Hothpaal',
    'c': 'Tiphil', 'v': 'Hishtaphel', 'w': 'Nithpalel', 'y': 'Nithpoel',
    'z': 'Hithpoel',
}
_ARAMAIC_STEMS = {
    'q': 'Peal', 'Q': 'Peil', 'u': 'Hithpeel', 'p': 'Pael', 'P': 'Ithpaal',
    'M': 'Hithpaal', 'a': 'Aphel', 'h': 'Haphel', 's': 'Saphel',
    'e': 'Shaphel', 'H': 'Hophal', 'i': 'Ithpeel', 't': 'Hishtaphel',
    'v': 'Ishtaphel', 'w': 'Hithaphel', 'o': 'Polel', 'z': 'Ithpoel',
    'r': 'Hithpolel', 'f': 'Hithpalpel', 'b': 'Hephal', 'c': 'Tiphel',
    'm': 'Poel', 'l': 'Palpel', 'L': 'Ithpalpel', 'O': 'Ithpolel',
    'G': 'Ittaphal',
}


def _decode_segment(seg: str, aramaic: bool) -> str | None:
    """One part of a word: 'Vqrmsc' → 'Verb · Qal · Active Participle · …'."""
    terms = _hebrew_terms(current_language())
    pos, rest = seg[:1], seg[1:]
    if pos not in terms['pos']:
        return None
    tokens = [terms['pos'][pos]]
    slots: tuple[str, ...] = ()
    if pos == 'V':
        stems = _ARAMAIC_STEMS if aramaic else _HEBREW_STEMS
        tokens.append(stems.get(rest[:1], ''))
        aspect, rest = rest[1:2], rest[2:]
        tokens.append(terms['aspect'].get(aspect, ''))
        # A participle has a state and no person; every other verb the reverse.
        slots = (('gender', 'number', 'state') if aspect in ('r', 's')
                 else ('person', 'gender', 'number'))
    elif pos in terms:
        # The suffix 'S3ms' has no type letter, 'Sp3ms' does.
        if rest[:1] in terms[pos]:
            kind, rest = rest[0], rest[1:]
            if pos == 'T' and kind == 'a' and aramaic:
                kind = 'd'      # Aramaic writes its article at the end
            tokens.append(terms[pos][kind])
        slots = (('gender', 'number', 'state') if pos in 'NA'
                 else ('person', 'gender', 'number'))
    # 'x' stands for a slot the word does not fill.
    tokens += [terms[slot].get(letter, '') for slot, letter in zip(slots, rest)]
    return _SEP.join(t for t in tokens if t)


def decode_hebrew_morph(morph: str) -> str | None:
    """'HC/Vqw3ms' → 'Conjunction + Verb · Qal · Sequential Imperfect · …'.
    The first letter is the language, for the whole word."""
    parts = []
    for code in (morph or '').split():
        code = code.split(':')[-1]
        aramaic = code.startswith('A')
        parts += [_decode_segment(seg, aramaic) for seg in code[1:].split('/')]
    return ' + '.join(p for p in parts if p) or None


# ── Greek ────────────────────────────────────────────────────────────────────

@functools.lru_cache(maxsize=4)
def _greek_terms(_language: str) -> dict[str, dict[str, str]]:
    return {
        'pos': {
            'N': C_('grammar', 'Noun'),
            'V': C_('grammar', 'Verb'),
            'A': C_('grammar', 'Adjective'),
            'ADV': C_('grammar', 'Adverb'),
            'CONJ': C_('grammar', 'Conjunction'),
            'PREP': C_('grammar', 'Preposition'),
            'PRT': C_('grammar', 'Particle'),
            'INJ': C_('grammar', 'Interjection'),
            'COND': C_('grammar', 'Conditional'),
            'T': C_('grammar', 'Article'),
            'P': C_('grammar', 'Personal Pronoun'),
            'R': C_('grammar', 'Relative Pronoun'),
            'C': C_('grammar', 'Reciprocal Pronoun'),
            'D': C_('grammar', 'Demonstrative Pronoun'),
            'K': C_('grammar', 'Correlative Pronoun'),
            'I': C_('grammar', 'Interrogative Pronoun'),
            'X': C_('grammar', 'Indefinite Pronoun'),
            'Q': C_('grammar', 'Correlative/Interrogative Pronoun'),
            'F': C_('grammar', 'Reflexive Pronoun'),
            'S': C_('grammar', 'Possessive Pronoun'),
            'HEB': C_('grammar', 'Hebrew transliteration'),
            'ARAM': C_('grammar', 'Aramaic transliteration'),
        },
        'tense': {
            'P': C_('grammar', 'Present'),
            'I': C_('grammar', 'Imperfect'),
            'F': C_('grammar', 'Future'),
            '2F': C_('grammar', '2nd Future'),
            'A': C_('grammar', 'Aorist'),
            '2A': C_('grammar', '2nd Aorist'),
            'R': C_('grammar', 'Perfect'),
            '2R': C_('grammar', '2nd Perfect'),
            'L': C_('grammar', 'Pluperfect'),
            '2L': C_('grammar', '2nd Pluperfect'),
            '2P': C_('grammar', 'Present'),
        },
        'voice': {
            'A': C_('grammar', 'Active'),
            'M': C_('grammar', 'Middle'),
            'P': C_('grammar', 'Passive'),
            'D': C_('grammar', 'Middle Deponent'),
            'O': C_('grammar', 'Passive Deponent'),
            'N': C_('grammar', 'Middle/Passive Deponent'),
            'E': C_('grammar', 'Middle or Passive'),
        },
        'mood': {
            'I': C_('grammar', 'Indicative'),
            'S': C_('grammar', 'Subjunctive'),
            'O': C_('grammar', 'Optative'),
            'M': C_('grammar', 'Imperative'),
            'N': C_('grammar', 'Infinitive'),
            'P': C_('grammar', 'Participle'),
        },
        'person': _persons(),
        'case': {
            'N': C_('grammar', 'Nominative'),
            'G': C_('grammar', 'Genitive'),
            'D': C_('grammar', 'Dative'),
            'A': C_('grammar', 'Accusative'),
            'V': C_('grammar', 'Vocative'),
        },
        'number': {
            'S': C_('grammar', 'Singular'),
            'P': C_('grammar', 'Plural'),
        },
        'gender': {
            'M': C_('grammar', 'Masculine'),
            'F': C_('grammar', 'Feminine'),
            'N': C_('grammar', 'Neuter'),
        },
        'suffix': {
            'N': C_('grammar', 'Negative'),
            'I': C_('grammar', 'Interrogative'),
            'K': C_('grammar', 'Crasis'),
            'C': C_('grammar', 'Comparative'),
            'S': C_('grammar', 'Superlative'),
            'ATT': C_('grammar', 'Attic form'),
            'ABB': C_('grammar', 'Abbreviated'),
            'HEB': C_('grammar', 'Hebrew transliteration'),
            'ARAM': C_('grammar', 'Aramaic transliteration'),
            'G': C_('grammar', 'Gentilic'),
            'LG': C_('grammar', 'Gentilic'),
            'PG': C_('grammar', 'Gentilic'),
            'TG': C_('grammar', 'Gentilic'),
            'NUI': C_('grammar', 'Numeral'),
            'LI': C_('grammar', 'Letter'),
            'PRI': C_('grammar', 'Proper'),
            'OI': C_('grammar', 'Indeclinable'),
            'contracted': C_('grammar', 'Contracted form'),
        },
    }


# (person)(the possessor's number, in S only)(case)(number)(gender)
_DECLINED_RE = re.compile(r'^([123])?([SP](?=[NGDAV][SP]))?'
                          r'([NGDAV])([SP])([MFN])?$')
_VERB_RE = re.compile(r'^(2?[PIFARL])([AMPDONE])([ISOMNP])$')


def _declined(field: str, terms: dict[str, dict[str, str]]) -> list[str] | None:
    m = _DECLINED_RE.match(field)
    if m is None:
        return None
    person, _owner, case, number, gender = m.groups()
    return [terms['person'].get(person or '', ''), terms['case'][case],
            terms['number'][number], terms['gender'].get(gender or '', '')]


def decode_robinson(morph: str) -> str | None:
    """'robinson:V-AAI-3S' → 'Verb · Aorist · Active · Indicative · …'."""
    if not morph or 'robinson:' not in morph:
        return None
    terms = _greek_terms(current_language())
    pos, *fields = morph.split('robinson:')[-1].strip().split('-')
    tokens = [terms['pos'].get(pos, '')]
    verb = _VERB_RE.match(fields[0]) if pos == 'V' and fields else None
    if verb:
        fields.pop(0)
        tokens += [terms['tense'][verb[1]], terms['voice'][verb[2]],
                   terms['mood'][verb[3]]]
    for field in fields:
        if re.fullmatch('[123][SP]', field):
            tokens += [terms['person'][field[0]], terms['number'][field[1]]]
        elif declined := _declined(field, terms):
            tokens += declined
        elif field == 'C' and pos not in ('A', 'ADV'):
            tokens.append(terms['suffix']['contracted'])
        else:
            # The letters that sort proper names (T, P, L) say nothing about
            # the form, and are left out.
            tokens.append(terms['suffix'].get(field, ''))
    return _SEP.join(t for t in tokens if t) or None


# ── One line for the reader ──────────────────────────────────────────────────

def describe(morph: str | None) -> str:
    """The parsing of a word as one line, or ''.

    `morph` is what a word click or `lookup` gives: a code, two for a word
    fused out of two ('robinson:P-1NS robinson:CONJ'), or several joined with
    '|' when the verse holds the word in more than one form. Forms that part
    in one place only are given as one: 'Noun · Accusative/Nominative · …'."""
    forms = []
    for code in (morph or '').split('|'):
        if 'robinson:' in code:
            line = ' + '.join(filter(None, map(decode_robinson, code.split())))
        else:
            line = decode_hebrew_morph(code) or ''
        if line and line not in forms:
            forms.append(line)
    if len(forms) < 2:
        return ''.join(forms)
    columns = [list(dict.fromkeys(c)) for c in
               zip(*(f.split(_SEP) for f in forms))]
    if (len({f.count(_SEP) for f in forms}) == 1
            and sum(len(c) > 1 for c in columns) == 1):
        return _SEP.join('/'.join(c) for c in columns)
    return ' / '.join(forms)


# ── Looking a word up ────────────────────────────────────────────────────────

#: The tagged text that answers when the interlinear is not installed.
_TAGGED_TEXT = {'G': 'MorphGNT', 'H': 'OSHB'}
_INTERLINEAR = {'G': interlinear_data.GREEK, 'H': interlinear_data.HEBREW}


# Strong gave some forms of these words numbers of their own. The tagged texts
# file every form under one or two, so a form's number picks its codes here.
_ME, _YOU, _BE, _THIS = ('G1473', 'G3165'), ('G4771',), ('G1510',), ('G3778',)
_FORMS: dict[str, tuple[tuple[str, ...], str]] = {
    'G1473': (_ME, ''),
    'G1691': (_ME, 'P-1?AS'), 'G3165': (_ME, 'P-1?AS'),
    'G1698': (_ME, 'P-1?DS'), 'G3427': (_ME, 'P-1?DS'),
    'G1700': (_ME, 'P-1?GS|S-1SGS'), 'G3450': (_ME, 'P-1?GS'),
    'G2248': (_ME, 'P-1?AP'), 'G2249': (_ME, 'P-1?NP'),
    'G2254': (_ME, 'P-1?DP'), 'G2257': (_ME, 'P-1?GP'),
    'G4571': (_YOU, 'P-2?AS'), 'G4671': (_YOU, 'P-2?DS'),
    'G4675': (_YOU, 'P-2?GS'), 'G5209': (_YOU, 'P-2?AP'),
    'G5210': (_YOU, 'P-2?NP'), 'G5213': (_YOU, 'P-2?DP'),
    'G5216': (_YOU, 'P-2?GP'),
    'G1488': (_BE, 'V-PAI-2S'), 'G1498': (_BE, 'V-P.O'),
    'G1511': (_BE, 'V-PAN'), 'G1526': (_BE, 'V-PAI-3P'),
    'G2070': (_BE, 'V-PAI-1P'), 'G2071': (_BE, 'V-F.I'),
    'G2075': (_BE, 'V-PAI-2P'), 'G2076': (_BE, 'V-PAI-3S'),
    'G2077': (_BE, 'V-PAM-3'), 'G2252': (_BE, 'V-I.I-1S'),
    'G2258': (_BE, 'V-I.I'), 'G2468': (_BE, 'V-PAM-2S'),
    'G5600': (_BE, 'V-PAS'), 'G5607': (_BE, 'V-PAP'),
    'G5023': (_THIS, 'D-[NA]PN'), 'G5025': (_THIS, 'D-[DA]PF'),
    'G5026': (_THIS, 'D-[GDA]SF'), 'G5124': (_THIS, 'D-[NA]SN'),
    'G5125': (_THIS, 'D-DP[MN]'), 'G5126': (_THIS, 'D-ASM'),
    'G5127': (_THIS, 'D-GS[MN]'), 'G5128': (_THIS, 'D-APM'),
    'G5129': (_THIS, 'D-DS[MN]'), 'G5130': (_THIS, 'D-GP'),
    'G1492': (('G1492', 'G6063'), ''),
    'G3187': (('G3173',), 'A-....?-C'),
}


def _norm(strong: str) -> str:
    return strong[:1].upper() + (strong[1:].lstrip('0') or '0')


def has_source(strong_num: str) -> bool:
    """Whether anything installed can parse a word of this language."""
    letter = strong_num[:1].upper()
    return (letter in _INTERLINEAR
            and (interlinear_data.is_installed(_INTERLINEAR[letter])
                 or _TAGGED_TEXT[letter] in sword_bridge.module_names()))


def for_word(strongs: list[str], morph: str | None, strong_num: str) -> str | None:
    """The part of a module's own `morph` that belongs to one of the numbers
    on the same word. The King James writes them in the same order. Codes in
    other keys ('strongMorph:TH8762') say nothing here."""
    codes = (morph or '').split()
    if len(codes) != len(strongs) or strong_num not in strongs:
        return None
    code = codes[strongs.index(strong_num)]
    return code if code.startswith(('robinson:', 'oshm:')) else None


def lookup(book: str, chapter: int, verse: int, strong_num: str) -> str | None:
    """The parsing code of a word in a verse of the app's own numbering, or
    every distinct code joined with '|' where the verse holds several forms.
    Verse 0 is a psalm's title, which some Bibles print as part of verse 1."""
    letter = strong_num[:1].upper()
    if letter not in _INTERLINEAR:
        return None
    target = _norm(strong_num)
    numbers, form = _FORMS.get(target, ((target,), ''))
    verses = (verse,) if verse else (0, 1)
    found = [m for v in verses for n in numbers
             for m in interlinear_data.verse_morphs(
                 _INTERLINEAR[letter], book, chapter, v, n)]
    if found:
        prefix = 'robinson:' if letter == 'G' else 'oshm:'
        codes = [' '.join(prefix + c for c in m.split()) for m in found]
    else:
        codes = [c for v in verses for n in numbers for c in _module_morphs(
            _TAGGED_TEXT[letter], book, chapter, v, n)]
    codes = [c for c in codes if re.match(f'(?:robinson:)?(?:{form})', c)]
    return '|'.join(dict.fromkeys(codes)) or None


def _module_morphs(module: str, book: str, chapter: int, verse: int,
                   target: str) -> list[str]:
    with sword_bridge._lock:
        mod = sword_bridge.mgr().getModule(module)
        if not mod:
            return []
        ref = (book, chapter, verse)
        try:
            vk = Sword.VerseKey()
            vk.setVersificationSystem(
                str(mod.getConfigEntry('Versification') or 'KJV'))
            raw = _entry(mod, vk, *sword_bridge.module_ref(module, *ref))
        except Exception:
            sword_bridge._sword_log.exception('no entry at %s %s:%s in %s',
                                              *ref, module)
            return []
    codes: list[str] = []
    for attrs in re.findall(r'<w\s([^>]*)>', raw):
        strongs = [_norm(s) for s in
                   re.findall(r'strong:([GH]\d+)', attrs, re.IGNORECASE)]
        morph = re.search(r'morph="([^"]*)"', attrs)
        if target in strongs and morph:
            parts = morph.group(1).split()
            i = strongs.index(target)
            codes += parts[i:i + 1] or parts[:1]
    return codes


def _entry(mod: Any, vk: Any, book: str, chapter: int, verse: int) -> str:
    vk.setText(f'{book} {chapter}:{verse}')
    if (vk.getChapter(), vk.getVerse()) != (chapter, verse):
        return ''       # clamped to the nearest verse there is
    mod.setKey(vk)
    return str(mod.getRawEntry())
