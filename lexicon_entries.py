"""Dictionary entries, made ready to read.

Strong's two dictionaries reach us as SWORD modules made in the 1990s: lines
broken at 60 letters, an old font's spelling of each Greek word, no Hebrew
letters at all, and a list of "see HEBREW for 02616" at the foot. `strongs`
sets that right without changing Strong's words. `gloss` gives the meaning
alone, for the hover card and the line added to a sermon.
"""

import functools
import html
import os
import re
import unicodedata

from i18n import _

_HEADWORDS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          'data', 'lexicon', 'hebrew_headwords.tsv')

_TAG_RE = re.compile(r'<[^>]+>')
_NOTE_RE = re.compile(r'\s*see (HEBREW|GREEK) for\s+(\d+)')
_ORTH_RE = re.compile(r'<orth>(.*?)</orth>', re.DOTALL)
_SPELT_RE = re.compile(r'<orth[^>]*type="trans"[^>]*>(?:"\d+ )?([^{}<]*)')
# The first sound only: a second is in the definition, and one maker of the
# module joined the two in Chinese.
_PRON_RE = re.compile(r'<pron[^>]*>\{?([^{}<]*)')
# "or 'aheb {aw-habe'}": how a second spelling sounds.
_SOUND_RE = re.compile(r'\{\s*([^{}]*?)\s*\}')
_DEF_RE = re.compile(r'<def>(.*?)</def>', re.DOTALL)
_NUMBER_RE = re.compile(r'(?<![\w:.])0*(\d{1,4})(?!\d|:\d)')
# "X" and "+" before a word of the King James are Strong's own signs.
_TIMES_RE = re.compile(r'\bX\s+(?=[\w(])')


def tidy(text: str) -> str:
    """Spaces and commas the sources leave beside a mark: 'in plural , the
    good' and '(water) befouled ( by trampling)'."""
    text = re.sub(r'([(\[])[ ,;]+(?=[^ ,;])', r'\1', text)
    text = re.sub(r'[ ;]*;[ ]*\]', ']', text)
    text = re.sub(r' +((?:<[^>]+>)*[,;)\]])', r'\1', text)
    text = re.sub(r' ((?:<[^>]+>)+) +', r' \1', text)
    text = re.sub(r'\n[,;] ', '\n', text)
    return re.sub(r',{2,}', ',', text)


@functools.cache
def _hebrew_headwords() -> dict[str, tuple[str, str, str]]:
    with open(_HEADWORDS, encoding='utf-8') as f:
        rows = (line.rstrip('\n').split('\t') for line in f)
        return {n: (word, spelt, sound) for n, word, spelt, sound in rows}


def _headline(*parts: str) -> str:
    word, *rest = (' '.join(p.split()) for p in parts)
    return '\u2003'.join(p for p in (word, *rest) if p)


def strongs(raw: str, strong_num: str, dodson: tuple[str, str] | None = None) -> str:
    """One entry of Strong's dictionary in the panel's dialect: the word and
    its sound, the definition, then how the King James renders it. Each
    number the entry refers to carries its G or H, so a link cannot open the
    wrong language. `dodson` puts that lexicon's word and meaning first."""
    letter = strong_num[0].upper()
    refs = {str(int(n)): lang[0] for lang, n in _NOTE_RE.findall(raw)}
    raw = _NOTE_RE.sub('', raw)
    if letter == 'H':
        number = strong_num[1:].lstrip('0')
        head = _headline(*_hebrew_headwords().get(number, ('', '', '')))
        first, _nl, body = raw.partition('\n')
        head = head or ' '.join(first.split()[1:])
    else:
        orth, spelt, sound = ((m.group(1) if (m := r.search(raw)) else '')
                              for r in (_ORTH_RE, _SPELT_RE, _PRON_RE))
        head = _headline(dodson[0] if dodson else orth, spelt, sound)
        found = _DEF_RE.search(raw)
        body = found.group(1) if found else raw
    body = ' '.join(_TAG_RE.sub('', body).split())
    body = _SOUND_RE.sub(lambda m: f'({m.group(1).replace("- ", "-")})', body)
    # The module mismatches a few: "(as in the margin}".
    body = tidy(body.replace('{', '(').replace('}', ')'))
    body = _NUMBER_RE.sub(
        lambda m: refs.get(m.group(1), '') + (m.group(1) if m.group(1) in refs
                                              else m.group(0)), body)
    meaning, _sep, usage = body.partition(':--')
    lines = [head]
    if dodson:
        lines += [dodson[1], '', _('Strong’s: {text}').format(text=meaning)]
    else:
        lines.append(meaning)
    if usage:
        lines.append(_('King James: {words}').format(
            words=_TIMES_RE.sub('× ', usage.strip())))
    return '\n'.join(lines).strip()


def _left_out(word: str, spelt: str, sound: str, body: str) -> str:
    return (f'<orth>{word}</orth><orth type="trans">{spelt}</orth>'
            f'<pron>{{{sound}}}</pron><def>{body}</def>')


#: Four entries the StrongsGreek module leaves out, from the text Ulrik
#: Petersen prepared (public domain), in the module's own markup.
LEFT_OUT = {
    'G1418': _left_out(
        'δυσ-', 'dys-', 'doos',
        'a primary inseparable particle of uncertain derivation; used only in '
        'composition as a prefix; hard, i.e. with difficulty:--+ hard, + '
        'grievous, etc.'),
    'G4452': _left_out(
        '-πω', '-po', 'po',
        'another form of the base of 4458; an enclitic particle of '
        'indefiniteness; yet, even; used only in the comparative. See 3369, '
        '3380, 3764, 3768, 4455. see GREEK for 4458 see GREEK for 3369 '
        'see GREEK for 3380 see GREEK for 3764 see GREEK for 3768 '
        'see GREEK for 4455'),
    'G4458': _left_out(
        '-πώς', '-pos', 'poce',
        'adverb from the base of 4225; an enclitic particle of indefiniteness '
        'of manner; somehow or anyhow; used only in composition:--haply, by '
        'any (some) means, perhaps. See 1513, 3381. Compare 4459. '
        'see GREEK for 4225 see GREEK for 4459 see GREEK for 1513 '
        'see GREEK for 3381'),
    'G5600': _left_out(
        'ὦ', 'o', 'o',
        'including the oblique forms, as well as ἦς {ace}; ἦ {ay}; etc.; the '
        'subjunctive of 1510; (may, might, can, could, would, should, must, '
        'etc.; also with 1487 and its comparative, as well as with other '
        'particles) be:--+ appear, are, (may, might, should) be, X have, is, '
        '+ pass the flower of her age, should stand, were. '
        'see GREEK for 1510 see GREEK for 1487'),
}


# ── Beta code ────────────────────────────────────────────────────────────────

_BETA = dict(zip('abgdezhqiklmncoprstufxyw', 'αβγδεζηθικλμνξοπρστυφχψω'))
_BETA_MARKS = {')': '\u0313', '(': '\u0314', '/': '\u0301', '\\': '\u0300',
               '=': '\u0342', '+': '\u0308', '|': '\u0345'}


def greek(beta: str) -> str:
    """'a)ga/ph, hs, h(' → 'ἀγάπη, ης, ἡ'. Dodson's file is in beta code. A
    capital writes its marks before the letter: '*)aarw/n' → 'Ἀαρών'."""
    out = []
    capital, marks = False, ''
    for ch in beta:
        if ch == '*':
            capital = True
        elif ch in _BETA_MARKS:
            if capital:
                marks += _BETA_MARKS[ch]
            else:
                out.append(_BETA_MARKS[ch])
        else:
            letter = _BETA.get(ch.lower(), ch)
            out.append((letter.upper() if capital else letter) + marks)
            capital, marks = False, ''
    text = unicodedata.normalize('NFC', ''.join(out))
    return re.sub(r'σ(?!\w)', 'ς', text)


# ── The meaning alone ────────────────────────────────────────────────────────

_BOLD_RE = re.compile(r'<b>(.*?)</b>', re.DOTALL)
# Abbott-Smith's headline can run on into notes on the spelling.
_GREEK_HEAD_RE = re.compile(r'[\u0370-\u03ff\u1f00-\u1fff\u2019 ,-]{2,}')
# Bold in Abbott-Smith also marks how a word is used, which is no meaning.
_USE_RE = re.compile(r'(?:of|in|with|to|for|as|by) (?:general|gen|good|bad|'
                     r'nouns|men|persons|things)\b|of |connecting|joining|'
                     r'agreeing|followed|absol|anarthrous|[^a-z]')
# What Strong gives first, where the word comes from.
_ORIGIN_RE = re.compile(
    r'(?:from|of|or|by|a primitive|a primary|a prolonged|a form|a root|an unused'
    r'|the same|the first person|third person|feminine|masculine|neuter|plural|'
    r'apparent\w*|perhaps|probab\w*|intensive|patronym\w*|passive|active|'
    r'denominative|infinitive|corresponding|contract\w*|a compound|an orth\w*|'
    r'a variation|a collateral|akin|middle voice)\b[^;]*;\s+')


def gloss(entry: str, strong_num: str = '', limit: int = 200) -> tuple[str, str]:
    """(headword, meaning) of an entry as plain text, for a card or a line.

    The meaning is what the entry says the word means: Abbott-Smith's own
    bold, or Strong's definition past the word's origin."""
    head, _nl, rest = entry.partition('\n')
    head = ' '.join(_TAG_RE.sub('', head).split()).strip(' ,')
    if strong_num[:1] == 'G':
        import lexicon_data
        greek_word = _GREEK_HEAD_RE.match(head)
        head = (greek_word.group().strip(' ,') if greek_word else
                lexicon_data.lemma(strong_num) or head)
    bold = [' '.join(_TAG_RE.sub('', b).split()).strip(' ,;:.')
            for b in _BOLD_RE.findall(rest)]
    meaning = '; '.join(list(dict.fromkeys(
        b for b in bold if 1 < len(b) < 60 and not _USE_RE.match(b)))[:3])
    if not meaning:
        import lexicon_data
        meaning = (lexicon_data.short_gloss(strong_num) or '').replace('|', '/')
    if not meaning:
        meaning = _TAG_RE.sub('', rest).strip().partition('\n')[0]
        while m := _ORIGIN_RE.match(meaning):
            meaning = meaning[m.end():]
    if len(meaning) > limit:
        meaning = meaning[:limit].rsplit(' ', 1)[0].rstrip(' ,;:') + '…'
    return head, html.unescape(meaning).strip(' ;:,')
