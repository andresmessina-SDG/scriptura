"""A word's parsing: the MorphGNT and OSHB lookups, and their codes in English.
"""

import re

import Sword

import sword_bridge


_HEB_POS = {
    'A': 'Adjective', 'C': 'Conjunction', 'D': 'Adverb', 'N': 'Noun',
    'P': 'Pronoun', 'R': 'Preposition', 'S': 'Suffix', 'T': 'Particle', 'V': 'Verb',
}
_HEB_VERB_STEM = {
    'q': 'Qal', 'N': 'Niphal', 'p': 'Piel', 'P': 'Pual',
    'h': 'Hiphil', 'H': 'Hophal', 't': 'Hitpael', 'o': 'Polel',
    'O': 'Polal', 'r': 'Hithpolel', 'm': 'Poel', 'M': 'Poal',
    'k': 'Palel', 'K': 'Pulal', 'Q': 'Qal passive', 'l': 'Pilpel',
    'L': 'Polpal', 'f': 'Hithpalpel', 'D': 'Nithpael', 'j': 'Pealal',
    'i': 'Pilel', 'u': 'Hothpaal', 'c': 'Tiphil', 'v': 'Shaphel',
}
_HEB_VERB_ASPECT = {
    'p': 'Perfect', 'i': 'Imperfect', 'h': 'Cohortative', 'j': 'Jussive',
    'v': 'Vav-consecutive', 'w': 'Waw-consecutive',
    'r': 'Imperative', 'c': 'Infinitive Construct', 'a': 'Infinitive Absolute',
    's': 'Active Participle', 'S': 'Passive Participle',
}
_HEB_PERSON       = {'1': '1st Person', '2': '2nd Person', '3': '3rd Person'}
_HEB_GENDER       = {'m': 'Masculine', 'f': 'Feminine', 'c': 'Common', 'b': 'Both'}
_HEB_NUMBER       = {'s': 'Singular', 'p': 'Plural', 'd': 'Dual'}
_HEB_STATE        = {'a': 'Absolute', 'c': 'Construct', 'd': 'Determined'}
_HEB_NOUN_TYPE    = {'c': '', 'p': 'Proper'}
_HEB_ADJ_TYPE     = {'a': '', 'c': 'Cardinal', 'g': 'Gentilic', 'o': 'Ordinal'}
_HEB_PRON_TYPE    = {
    'd': 'Demonstrative', 'f': 'Reflexive', 'i': 'Interrogative',
    'p': 'Personal', 'r': 'Relative', 'x': 'Indefinite',
}
_HEB_PARTICLE_TYPE = {
    'a': 'Affirmation', 'd': 'Definite Article', 'e': 'Exhortation',
    'f': 'Negative', 'i': 'Interrogative', 'j': 'Interjection',
    'm': 'Demonstrative', 'n': 'Negative', 'o': 'Object Marker',
}


def _decode_one_heb(morph: str) -> str | None:
    code = morph
    for prefix in ('oshm:', 'WLC:'):
        if morph.startswith(prefix):
            code = morph[len(prefix):]
            break
    code = re.sub(r'^[HA][^/]*/', '', code)   # strip H/A + prefix letters + /
    if code and code[0] in 'HA' and '/' not in code:
        code = code[1:]                         # bare H/A with no slash (no prefix word)
    if not code:
        return None
    pos = code[0]
    rest = code[1:]
    pos_name = _HEB_POS.get(pos)
    if not pos_name:
        return None
    tokens = [pos_name]
    if pos == 'V':
        stem = rest[0:1]; aspect = rest[1:2]
        person = rest[2:3]; gender = rest[3:4]; number = rest[4:5]
        if stem:   tokens.append(_HEB_VERB_STEM.get(stem, stem))
        if aspect: tokens.append(_HEB_VERB_ASPECT.get(aspect, aspect))
        if person: tokens.append(_HEB_PERSON.get(person, ''))
        if gender: tokens.append(_HEB_GENDER.get(gender, ''))
        if number: tokens.append(_HEB_NUMBER.get(number, ''))
    elif pos == 'N':
        idx = 0
        if rest and rest[0] in 'cp':
            ntype = _HEB_NOUN_TYPE.get(rest[0], '')
            if ntype: tokens.append(ntype)
            idx = 1
        gender = rest[idx:idx+1]; number = rest[idx+1:idx+2]; state = rest[idx+2:idx+3]
        if gender: tokens.append(_HEB_GENDER.get(gender, ''))
        if number: tokens.append(_HEB_NUMBER.get(number, ''))
        if state:  tokens.append(_HEB_STATE.get(state, ''))
    elif pos == 'A':
        idx = 0
        if rest and rest[0] in 'acgo':
            atype = _HEB_ADJ_TYPE.get(rest[0], '')
            if atype: tokens.append(atype)
            idx = 1
        gender = rest[idx:idx+1]; number = rest[idx+1:idx+2]; state = rest[idx+2:idx+3]
        if gender: tokens.append(_HEB_GENDER.get(gender, ''))
        if number: tokens.append(_HEB_NUMBER.get(number, ''))
        if state:  tokens.append(_HEB_STATE.get(state, ''))
    elif pos == 'P':
        idx = 0
        if rest and rest[0] in 'dfipqrx':
            tokens.append(_HEB_PRON_TYPE.get(rest[0], rest[0]))
            idx = 1
        person = rest[idx:idx+1]; gender = rest[idx+1:idx+2]; number = rest[idx+2:idx+3]
        if person: tokens.append(_HEB_PERSON.get(person, ''))
        if gender: tokens.append(_HEB_GENDER.get(gender, ''))
        if number: tokens.append(_HEB_NUMBER.get(number, ''))
    elif pos == 'S':
        person = rest[0:1]; gender = rest[1:2]; number = rest[2:3]
        if person: tokens.append(_HEB_PERSON.get(person, ''))
        if gender: tokens.append(_HEB_GENDER.get(gender, ''))
        if number: tokens.append(_HEB_NUMBER.get(number, ''))
    elif pos == 'T':
        ttype = rest[0:1]
        if ttype: tokens.append(_HEB_PARTICLE_TYPE.get(ttype, ttype))
    elif pos == 'R':
        if rest and rest[0] == 'd':
            tokens.append('Definite Article')
    return ' · '.join(t for t in tokens if t) or None


def decode_hebrew_morph(morph: str) -> str | None:
    if not morph:
        return None
    parts = [p for p in map(_decode_one_heb, morph.split()) if p]
    return ' + '.join(parts) or None


def lookup_morph_for_strong_heb(book: str, chapter: int, verse: int,
                                strong_num: str) -> str | None:
    def _norm(s: str) -> str:
        return s[0].upper() + (s[1:].lstrip('0') or '0')
    with sword_bridge._lock:
        mod = sword_bridge.mgr().getModule('OSHB')
        if not mod:
            return None
        try:
            vk = Sword.VerseKey(f'{book} {chapter}:{verse}')
            mod.setKey(vk)
            raw = str(mod.getRawEntry())
        except Exception:
            sword_bridge._sword_log.exception('no entry at %s %s:%s in OSHB',
                                              book, chapter, verse)
            return None
    target = _norm(strong_num)
    for m in re.finditer(r'<w\s([^>]*)>', raw):
        attrs = m.group(1)
        lemma_m = re.search(r'lemma="([^"]*)"', attrs, re.IGNORECASE)
        if not lemma_m:
            continue
        strongs = re.findall(r'[Ss]trong:([GHgh]\d+)', lemma_m.group(1))
        normed = [_norm(s) for s in strongs]
        if target not in normed:
            continue
        morph_m = re.search(r'morph="([^"]*)"', attrs)
        if not morph_m:
            continue
        parts = morph_m.group(1).split()
        idx = normed.index(target)
        return parts[idx] if idx < len(parts) else (parts[0] if parts else None)
    return None


_ROB_POS = {
    'N': 'Noun', 'V': 'Verb', 'ADJ': 'Adjective', 'A': 'Adjective',
    'ADV': 'Adverb', 'CONJ': 'Conjunction', 'PREP': 'Preposition',
    'PRT': 'Particle', 'PRT-N': 'Negative Particle', 'INJ': 'Interjection',
    'COND': 'Conditional', 'T': 'Article', 'P': 'Personal Pronoun',
    'R': 'Relative Pronoun', 'C': 'Reciprocal Pronoun',
    'D': 'Demonstrative Pronoun', 'K': 'Correlative Pronoun',
    'I': 'Interrogative Pronoun', 'X': 'Indefinite Pronoun',
    'Q': 'Correlative/Interrogative Pronoun', 'F': 'Reflexive Pronoun',
    'S': 'Possessive Pronoun',
}
_ROB_TENSE = {
    'P': 'Present', 'I': 'Imperfect', 'F': 'Future', '2F': '2nd Future',
    'A': 'Aorist', '2A': '2nd Aorist', 'R': 'Perfect', '2R': '2nd Perfect',
    'L': 'Pluperfect', '2L': '2nd Pluperfect', 'FP': 'Future Perfect',
}
_ROB_VOICE = {
    'A': 'Active', 'M': 'Middle', 'P': 'Passive', 'D': 'Middle Deponent',
    'O': 'Passive Deponent', 'N': 'Middle/Passive Deponent', 'E': 'Middle or Passive',
}
_ROB_MOOD   = {'I': 'Indicative', 'S': 'Subjunctive', 'O': 'Optative',
               'M': 'Imperative', 'N': 'Infinitive', 'P': 'Participle'}
_ROB_CASE   = {'N': 'Nominative', 'G': 'Genitive', 'D': 'Dative',
               'A': 'Accusative', 'V': 'Vocative'}
_ROB_NUMBER = {'S': 'Singular', 'P': 'Plural'}
_ROB_GENDER = {'M': 'Masculine', 'F': 'Feminine', 'N': 'Neuter'}
_ROB_PERSON = {'1': '1st', '2': '2nd', '3': '3rd'}
# Caseless parts of speech: a trailing field is a qualifier suffix, never a
# case-number-gender triple (PRT-N = negative particle — not nominative,
# which particles cannot carry).
_ROB_INDECLINABLE = ('PRT', 'CONJ', 'PREP', 'ADV', 'INJ', 'COND',
                     'ARAM', 'HEB')
_ROB_SUFFIX = {'N': 'Negative', 'I': 'Interrogative', 'K': 'Crasis',
               'C': 'Comparative', 'S': 'Superlative', 'ATT': 'Attic form',
               'ABB': 'Abbreviated', 'HEB': 'Hebrew transliteration',
               'ARAM': 'Aramaic transliteration'}


def decode_robinson(morph: str) -> str | None:
    """Decode a robinson:XXX morph tag to a readable string, e.g. 'Verb · Aorist · Active · Indicative · 3rd Person · Singular'."""
    if not morph or 'robinson:' not in morph:
        return None
    code   = morph.split('robinson:')[-1].strip()
    parts  = code.split('-')
    pos_raw, fields = parts[0], parts[1:]

    tokens = [_ROB_POS.get(pos_raw, pos_raw)]

    if pos_raw == 'V' and fields:
        raw = fields[0]
        t_key = next((p for p in ('2A', '2F', '2R', '2L', 'FP') if raw.startswith(p)), None)
        if t_key:
            tail = raw[len(t_key):]
        else:
            t_key = raw[:1]
            tail  = raw[1:]
        v_key  = tail[:1]
        mo_key = tail[1:2]

        if t_key:  tokens.append(_ROB_TENSE.get(t_key, t_key))
        if v_key:  tokens.append(_ROB_VOICE.get(v_key, v_key))
        if mo_key: tokens.append(_ROB_MOOD.get(mo_key, mo_key))

        if len(fields) > 1:
            extra = fields[1]
            if mo_key == 'P' and len(extra) >= 3:
                tokens.append(_ROB_CASE.get(extra[0], extra[0]))
                tokens.append(_ROB_NUMBER.get(extra[1], extra[1]))
                tokens.append(_ROB_GENDER.get(extra[2], extra[2]))
            elif len(extra) >= 2:
                tokens.append(_ROB_PERSON.get(extra[0], extra[0]) + ' Person')
                tokens.append(_ROB_NUMBER.get(extra[1], extra[1]))
    elif pos_raw in _ROB_INDECLINABLE:
        for f in fields:
            tokens.append(_ROB_SUFFIX.get(f, f))
    elif fields:
        cng = fields[0]
        if len(cng) >= 1: tokens.append(_ROB_CASE.get(cng[0], cng[0]))
        if len(cng) >= 2: tokens.append(_ROB_NUMBER.get(cng[1], cng[1]))
        if len(cng) >= 3: tokens.append(_ROB_GENDER.get(cng[2], cng[2]))

    return ' · '.join(t for t in tokens if t) or None


def lookup_morph_for_strong(book: str, chapter: int, verse: int,
                            strong_num: str) -> str | None:
    """Return the robinson:XXX morph string for a Strong's word in a verse via MorphGNT."""
    with sword_bridge._lock:
        mod = sword_bridge.mgr().getModule('MorphGNT')
        if not mod:
            return None
        try:
            vk = Sword.VerseKey(f'{book} {chapter}:{verse}')
            mod.setKey(vk)
            raw = str(mod.getRawEntry())
        except Exception:
            sword_bridge._sword_log.exception('no entry at %s %s:%s in MorphGNT',
                                              book, chapter, verse)
            return None
    target = strong_num.upper()
    for m in re.finditer(r'<w\s([^>]*)>', raw):
        attrs = m.group(1)
        # A single <w> tag can carry multiple Strong's (KJV-style markup
        # for collapsed Greek phrases — see _extract_segments). Use
        # findall + membership rather than search + ==, otherwise a
        # match for the SECOND Strong's would be silently missed.
        nums = [n.upper() for n in re.findall(r'strong:([GH]\d+)', attrs)]
        if target in nums:
            mm = re.search(r'morph="([^"]*)"', attrs)
            if mm:
                return mm.group(1)
    return None
