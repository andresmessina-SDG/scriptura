"""Looking a word up: Bible dictionaries, and the Strong's lexicons.
"""

import unicodedata
from collections import OrderedDict
from typing import Any

import Sword

import lexicon_entries
import sword_bridge
from i18n import current_language


# Strong's lookup cache — same shape, smaller cap. A typical chapter
# references 30–50 unique Strong's numbers; 500 covers many chapters of
# recent activity before evicting.
_STRONGS_CACHE_CAP = 500
# Keyed with the interface's language: an entry's two labels are translated.
_strongs_cache: OrderedDict[tuple[str, str], str | None] = OrderedDict()
sword_bridge._session_caches.append(_strongs_cache)


def _cache_strong(strong_num: str, value: Any) -> None:
    """Insert a Strong's lookup with LRU eviction. Caller holds _lock."""
    key = (strong_num, current_language())
    _strongs_cache[key] = value
    _strongs_cache.move_to_end(key)
    if len(_strongs_cache) > _STRONGS_CACHE_CAP:
        _strongs_cache.popitem(last=False)


_DICT_SKIP = frozenset([
    'strongshebrew', 'strongsgreek', 'morphgnt', 'oshb', 'tsk',
])


def is_dictionary(name: str) -> bool:
    """Whether a pane opens this SWORD module as a dictionary: the ones
    `installed_dict_modules` lists."""
    kind = sword_bridge.module_type(name) or ''
    return (('Lexicon' in kind or 'Dict' in kind)
            and name.lower() not in _DICT_SKIP
            and not sword_bridge.is_devotional_module(name))


def installed_dict_modules() -> list[tuple[str, str]]:
    """Return [(name, description)] for installed dictionary/encyclopedia modules.

    Deliberately not filtered by language. This used to keep only `en`/`eng`,
    which hid a dictionary the reader had gone to the Module Manager and
    installed on purpose — every French, Russian and Spanish one, in an app
    that ships a Spanish interface. Filtering to the *reading* language would
    be no better: it would hide Easton's from a reader of the Spanish Bibles,
    who can still want the entry for "Abraham".

    A dictionary in the wrong language simply has no entry for the word and
    contributes no tab, so the peek stays clean without the filter doing it.
    """
    result = []
    with sword_bridge._lock:
        for name in sword_bridge.module_names():
            if name.lower() in _DICT_SKIP:
                continue
            if sword_bridge.is_devotional_module(name):
                continue
            mod = sword_bridge.mgr().getModule(name)
            if mod is None:
                continue
            t = str(mod.getType() or '')
            if 'Lexicon' not in t and 'Dict' not in t:
                continue
            desc = str(mod.getConfigEntry('Description') or name)
            result.append((name, desc))
    return result


# Pronouns Spanish attaches to the end of a verb, longest first so `selo`
# is stripped whole rather than leaving a stray `se`.
_ENCLITICS = ('selos', 'selas', 'melos', 'melas', 'noslo', 'nosla',
              'telos', 'telas', 'oslos', 'oslas',
              'selo', 'sela', 'melo', 'mela', 'telo', 'tela',
              'nos', 'les', 'las', 'los', 'os',
              'se', 'le', 'la', 'lo', 'me', 'te')


def _strip_accents(word: str) -> str:
    return ''.join(c for c in unicodedata.normalize('NFD', word)
                   if unicodedata.category(c) != 'Mn')


def _spanish_variants(w: str) -> list[str]:
    """De-accented and enclitic-stripped forms of a lowercased word.

    The `+ 'r'` forms are for infinitives: `amarte` strips to `amar`, but
    `salvarnos` strips to `salva`, whose entry is the noun — the verb the
    reader is looking at is `salvar`.
    """
    out = []
    plain = _strip_accents(w)
    if plain != w:
        out.append(plain)
    for clitic in _ENCLITICS:
        if w.endswith(clitic) and len(w) > len(clitic) + 2:
            stem = w[:-len(clitic)]
            bare = _strip_accents(stem)
            for cand in (stem, bare, stem + 'r', bare + 'r'):
                if cand not in out:
                    out.append(cand)
            break
    return out


def _dict_candidates(word: str, lang: str | None=None) -> list[str]:
    """Return lookup key variants: exact case forms first, then de-inflected singular forms."""
    exact, extra = _dict_candidate_tiers(word, lang)
    return exact + extra


def _dict_candidate_tiers(word: str,
                          lang: str | None=None) -> tuple[list[str], list[str]]:
    """The same variants, split into (exact, de-inflected).

    Callers that rank several dictionaries against each other need to know
    which tier answered: a module holding the word as written is a better
    answer than one reached by guessing a stem.

    `lang` is the dictionary's own language, and it decides which
    de-inflection rules can apply at all. Without it the English plural strip
    runs against a Spanish lexicon, where dropping the `s` from `pues` lands
    on `pue` — a real but unrelated Spanish word, so the reader gets a
    confident entry for something they did not click. The rules are only
    sound within the language that motivated them.
    """
    w = word.lower()
    exact = []
    seen = set()
    for v in [word, word.upper(), word.capitalize(), word.lower(), word.title()]:
        if v not in seen:
            exact.append(v)
            seen.add(v)

    stems = []
    if lang != 'es':                     # English de-inflection
        if w.endswith('ies') and len(w) > 4:
            stems.append(w[:-3] + 'y')   # prophecies → prophecy
        if w.endswith('ves') and len(w) > 4:
            stems.append(w[:-3] + 'f')   # loaves → loaf
        if w.endswith('es') and len(w) > 4:
            stems.append(w[:-2])         # churches → church
        if w.endswith('s') and len(w) > 3 and not w.endswith('ss'):
            stems.append(w[:-1])         # sins → sin
        if w.endswith('ing') and len(w) > 5:
            stems.append(w[:-3])         # praying → pray
            stems.append(w[:-3] + 'e')   # loving → love
        if w.endswith('ed') and len(w) > 4:
            stems.append(w[:-2])         # prayed → pray
            stems.append(w[:-1])         # loved → love

    extra = []
    for s in stems:
        for v in [s.capitalize(), s.upper(), s]:
            if v not in seen:
                extra.append(v)
                seen.add(v)

    # Spanish, appended last so an English lookup still hits on its second
    # variant and pays nothing for these. Two things in the Reina-Valera
    # 1909 put a word out of a modern dictionary's reach, and between them
    # they account for 226 of the 324 misses measured over 3,979 distinct
    # words of it:
    #
    #   * its orthography predates 1959 — `dió`, `destituídos`, `aquéllos`
    #     carry accents modern Spanish drops, and `carcel` lacks one it now
    #     takes. Comparing without accents covers both directions at once.
    #   * it attaches pronouns to the verb — `alegróse`, `afirmóla`,
    #     `alcancélos`. The stem is a real word; the clitic is not.
    if lang in (None, 'es'):
        for v in _spanish_variants(w):
            if v not in seen:
                extra.append(v)
                extra.append(v.upper())
                seen.add(v)
    return exact, extra


def lookup_dict_word(module_name: str, word: str) -> str:
    """Look up word in a SWORD dictionary module. Returns raw HTML or '' on miss."""
    return lookup_dict_entry(module_name, word)[0]


def lookup_dict_entry(module_name: str, word: str) -> tuple[str, bool]:
    """As `lookup_dict_word`, but returns (html, exact).

    `exact` is True when the module held the word as written (in some case),
    False when only a de-inflected or de-accented guess reached it. On a miss
    it is ('', False).
    """
    lang = sword_bridge.module_language(module_name)
    exact_variants, _extra = _dict_candidate_tiers(word, lang)
    exact_keys = {v.lower() for v in exact_variants}
    with sword_bridge._lock:
        # Fresh SWMgr per call: a failed setKeyText corrupts the module's key
        # state and prevents subsequent lookups in the same module object.
        try:
            fresh_mgr = Sword.SWMgr()
        except Exception:
            sword_bridge._sword_log.exception('SWMgr init failed in lookup_dict_word')
            return '', False
        mod = fresh_mgr.getModule(module_name)
        if mod is None:
            return '', False
        for variant in _dict_candidates(word, lang):
            try:
                mod.setKeyText(variant)
                actual = str(mod.getKeyText()).strip()
                # getRawEntry() called unconditionally: it clears SWORD's internal
                # error state after a failed setKeyText, allowing subsequent variants
                # (e.g. 'CHRIST' after 'Christ' fails) to reposition correctly.
                text = str(mod.getRawEntry()).strip()
                if actual.lower() == variant.lower() and text:
                    return text, variant.lower() in exact_keys
            except Exception:
                sword_bridge._sword_log.exception('lookup of %r failed in %s',
                                                  variant, module_name)
    return '', False


def lookup_strong(strong_num: str) -> str | None:
    """Look up a Strong's definition. strong_num is like 'G3056' or 'H1234'."""
    if not strong_num or len(strong_num) < 2:
        return None

    with sword_bridge._lock:
        key = (strong_num, current_language())
        if key in _strongs_cache:
            _strongs_cache.move_to_end(key)  # mark as recently used
            return _strongs_cache[key]

    # Greek: Abbott-Smith (TBESG pack) when installed, the scholarly manual
    # lexicon; then Dodson's meaning over Strong's. Both do their own file
    # I/O; don't hold _lock for them.
    letter = strong_num[0].upper()
    dodson = None
    if letter == 'G':
        import lexicon_data
        import open_data
        brief = lexicon_data.lookup_brief(strong_num)
        if brief:
            with sword_bridge._lock:
                _cache_strong(strong_num, brief)
            return brief
        dodson = open_data.lookup_dodson(strong_num)

    installed = sword_bridge.module_names()
    mod_name = None
    if letter == 'G':
        mod_name = next((m for m in installed if 'Strongs' in m and 'Greek' in m), None)
    elif letter == 'H':
        mod_name = next((m for m in installed if 'Strongs' in m and 'Hebrew' in m), None)

    with sword_bridge._lock:
        mod = sword_bridge.mgr().getModule(mod_name) if mod_name else None
        if mod is None:
            return '\n'.join(dodson) if dodson else None

        num_bare = strong_num[1:].lstrip('0') or '0'
        # Try multiple key formats: 03056, 3056, etc.
        for form in [num_bare.zfill(5), num_bare.zfill(4), num_bare]:
            try:
                mod.setKeyText(form)
                actual = str(mod.getKeyText())
                text = str(mod.getRawEntry()).strip()
            except Exception:
                sword_bridge._sword_log.exception('lookup of %r failed', form)
                continue
            if actual.lstrip('0') == num_bare and text:
                text = lexicon_entries.strongs(text, strong_num, dodson)
                _cache_strong(strong_num, text)
                return text
        if letter + num_bare in lexicon_entries.LEFT_OUT:
            text = lexicon_entries.strongs(
                lexicon_entries.LEFT_OUT[letter + num_bare], strong_num, dodson)
            _cache_strong(strong_num, text)
            return text

        # Deliberately NOT caching misses. Previously this stored
        # None to skip future lookups, but it also blocked retries
        # after the user installed a Strong's module that didn't
        # exist when the first click happened. Cost of a re-lookup
        # is a single SWORD module probe (~5 ms) — small enough that
        # always-retrying is the right trade-off.
        return '\n'.join(dodson) if dodson else None


def has_strong_lexicon(strong_num: str) -> bool:
    """Whether anything installed defines words of this language, so that a
    number with no entry can be told from a missing lexicon."""
    name = 'Greek' if strong_num[:1].upper() == 'G' else 'Hebrew'
    if any('Strongs' in m and name in m for m in sword_bridge.module_names()):
        return True
    import lexicon_data
    import open_data
    return name == 'Greek' and (lexicon_data.is_installed()
                                or open_data.has_dodson())
