"""Codetta's pattern language: tags, optional parts and functions, turned into text.

Organize's file and folder names are written in it, and so is "Fill a tag from a pattern". It's
the template language people know from foobar2000 and MusicBrainz Picard, kept small:

- ``{tag}`` is a tag's value; ``{a|b}`` uses the first one that has a value.
- ``[ … ]`` disappears when a tag (or function) inside it comes out empty.
- ``$name(value, value, …)`` is a function, with foobar's and Picard's names: ``$if({compilation},
  Compilations,{albumartist})``, ``$left({date},4)``, ``$swapprefix({albumartist})``. A function's
  values can hold tags, text and other functions. Inside one, ``,`` and ``)`` are part of the
  function, so ``'quoted text'`` is how to write them as text (``''`` is an apostrophe).

Picard's own way of writing works too, so a Picard naming script can be pasted in: ``%tag%`` is
every value of a tag joined by "; " (``%tracknumber%`` is just the number), ``\\(`` (or any
character after a backslash) is that character as text, ``$set(name,value)`` keeps a value to use
later as ``%name%``, and line breaks are left out, so a long script can be laid out on many lines.

Outside a function everything else is plain text, exactly as before functions existed: a ``(``,
``,`` or ``'`` in a pattern like ``{album}[ ({year})]`` is just text. Functions only work on text:
nothing here runs code or touches a file, and every result is capped in length, so no pattern can
make the server work hard. What a tag holds is up to the caller (``evaluate``'s ``lookup``).
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

MAX_DEPTH = 16  # functions and [ ] inside each other
MAX_RESULT = 1000  # characters any one function may return
MAX_LOOP = 1000  # turns one $while takes, as in Picard
MAX_STEPS = 5000  # turns every loop on one song takes together (loops inside loops too)


class PatternError(ValueError):
    """The pattern can't be used (empty, unbalanced, an unknown function…). The message says why."""


# ---- The parts of a pattern ---------------------------------------------------------------------

@dataclass(frozen=True)
class Text:
    text: str


@dataclass(frozen=True)
class Tag:
    expr: str  # "albumartist|artist"
    every: bool = False  # %tag% (Picard): every value, joined by "; "


@dataclass(frozen=True)
class Optional:
    parts: tuple


@dataclass(frozen=True)
class Call:
    name: str
    args: tuple  # each one a tuple of parts


Part = Text | Tag | Optional | Call


# ---- Functions ----------------------------------------------------------------------------------

def _int(value: str) -> int:
    m = re.match(r"^\s*(-?\d+)", value or "")
    return int(m.group(1)) if m else 0


def _yes(value: bool) -> str:
    return "1" if value else ""


_PREFIXES = ("A", "The")


def _swapprefix(text: str, *prefixes: str) -> str:
    for p in [p for p in prefixes if p.strip()] or _PREFIXES:
        p = p.strip()
        if text[:len(p) + 1].casefold() == (p + " ").casefold() and text[len(p) + 1:].strip():
            return f"{text[len(p) + 1:].strip()}, {text[:len(p)]}"
    return text


def _stripprefix(text: str, *prefixes: str) -> str:
    for p in [p for p in prefixes if p.strip()] or _PREFIXES:
        p = p.strip()
        if text[:len(p) + 1].casefold() == (p + " ").casefold() and text[len(p) + 1:].strip():
            return text[len(p) + 1:].strip()
    return text


_WORD_START = re.compile(r"(^|[\s(\[{\"“/\-])(\w)")


def _caps(text: str) -> str:
    return _WORD_START.sub(lambda m: m.group(1) + m.group(2).upper(), text.lower())


def _caps2(text: str) -> str:
    return _WORD_START.sub(lambda m: m.group(1) + m.group(2).upper(), text)


# Letters NFKD can't take apart into a plain letter plus an accent.
_ASCII_EXTRA = str.maketrans({"ß": "ss", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "ø": "o", "Ø": "O",
                              "đ": "d", "Đ": "D", "ł": "l", "Ł": "L", "þ": "th", "Þ": "Th", "ð": "d",
                              "Ð": "D", "ı": "i", "‘": "'", "’": "'", "“": '"', "”": '"', "–": "-",
                              "—": "-", "…": "..."})


def _ascii(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text.translate(_ASCII_EXTRA))
    return "".join(c if c.isascii() else ("" if unicodedata.combining(c) else "_") for c in plain)


def _initial(text: str) -> str:
    first = _ascii(text.strip()[:1])[:1].upper()
    return first if first.isalpha() else ("#" if text.strip() else "")


def _num(value: str, width: str) -> str:
    m = re.match(r"^\s*(\d+)", value or "")
    return m.group(1).zfill(max(0, min(_int(width), 20))) if m else ""


def _replace(text: str, *pairs: str) -> str:
    for i in range(0, len(pairs) - 1, 2):
        if pairs[i]:
            text = text.replace(pairs[i], pairs[i + 1])
            if len(text) > MAX_RESULT:
                break
    return text


def _substr(text: str, start: str, end: str = "") -> str:
    return text[max(0, _int(start)):(_int(end) if end.strip() else None)]


def _num_of(value: str) -> float | None:
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)", value or "")
    return float(m.group(1)) if m else None


def _typed(values: list[str], kind: str) -> list:
    """The values as Picard's comparison types see them: "int", "float", "text", "nocase", or "auto" (the
    first of int, float and text that fits them all). ValueError when one isn't of that type."""
    kind = kind.strip().lower()
    if kind in ("int", "float"):
        return [(int if kind == "int" else float)(v) for v in values]
    if kind == "nocase":
        return [v.casefold() for v in values]
    if kind != "text":  # "auto", nothing, or a type there isn't
        for t in (int, float):
            try:
                return [t(v) for v in values]
            except ValueError:
                continue
    return list(values)


def _compare(op: Callable[[float, float], bool]) -> Callable[..., str]:
    def run(a: str, b: str, kind: str = "") -> str:
        if kind.strip():
            return _yes(op(*_typed([a, b], kind)))
        x, y = _num_of(a), _num_of(b)
        return _yes(x is not None and y is not None and op(x, y))
    return run


def _arith(op: Callable[[int, int], int]) -> Callable[..., str]:
    def run(first: str, *rest: str) -> str:
        total = _int(first)
        for r in rest:
            total = op(total, _int(r))
            if abs(total) > 10 ** 12:
                return ""
        return str(total)
    return run


def _div(a: int, b: int) -> int:
    if not b:
        raise ValueError("division by zero")
    return int(a / b)


def _mod(a: int, b: int) -> int:
    if not b:
        raise ValueError("division by zero")
    return a % b


def _multi(text: str, sep: str = "; ") -> list[str]:
    return [v.strip() for v in text.split(sep or "; ")] if text else []


# A user's regular expression runs here, so it's kept small and simple: short, no repeat inside a
# repeated group (the shape that can take minutes on a long text), and only on a capped text.
_NESTED_REPEAT = re.compile(r"\((?:[^()\\]|\\.)*[+*}?](?:[^()\\]|\\.)*\)\s*[+*{]")
_REGEX_TEXT = 500


@lru_cache(maxsize=128)
def _regex(pattern: str) -> re.Pattern | None:
    if not pattern or len(pattern) > 200 or _NESTED_REPEAT.search(pattern):
        return None
    try:
        return re.compile(pattern)
    except re.error:
        return None


def _rsearch(text: str, pattern: str, group: str = "") -> str:
    rx = _regex(pattern)
    m = rx.search(text[:_REGEX_TEXT]) if rx else None
    if not m:
        return ""
    if group.strip():
        return m.group(int(group) if group.strip().isdigit() else group.strip()) or ""
    return (m.group(1) or "") if rx.groups else m.group(0)


def _rreplace(text: str, pattern: str, replacement: str = "") -> str:
    rx = _regex(pattern)
    if not rx:
        return text
    try:
        return rx.sub(replacement.replace("\\", "\\\\"), text[:_REGEX_TEXT])
    except (re.error, IndexError):
        return text


# ---- The rest of Picard's, as its documentation has them ----

def _split(values: str, sep: str = "; ") -> list[str]:
    return [v for v in values.split(sep or "; ") if v.strip()]


def _best(pick: Callable) -> Callable[..., str]:
    def run(kind: str, *values: str) -> str:
        every = [v for text in values for v in (text.split("; ") if text else [""])]
        keys = _typed(every, kind)
        return every[keys.index(pick(keys))]
    return run


def _cut(text: str, length: str) -> int:
    """A length as $truncate and $firstwords read it: a negative one counts back from the end."""
    n = _int(length)
    return max(0, len(text) + n if n < 0 else n)


def _firstwords(text: str, length: str) -> str:
    n = _cut(text, length)
    if n >= len(text) or text[n] == " ":
        return text[:n]
    return text[:n].rsplit(" ", 1)[0] if " " in text[:n] else ""


def _slice(values: str, start: str = "", end: str = "", sep: str = "; ") -> str:
    return (sep or "; ").join(_split(values, sep)[_int(start) if start.strip() else None:_int(end) if end.strip() else None])


def _unique(values: str, case: str = "", sep: str = "; ") -> str:
    # The last of those that differ only by case is the one kept, as in Picard.
    return (sep or "; ").join(sorted({(v if case else v.lower()): v for v in _split(values, sep)}.values()))


_DATE_CODES = re.compile(r"%(?:[-#]?[A-Za-z]|%)")


def _strftime(when: dt.date, fmt: str) -> str:
    """The date written in Python's strftime codes. Only plain ones: a length in one (%999999Y) or a % left
    hanging makes the format invalid, so nothing."""
    if "%" in _DATE_CODES.sub("", fmt):
        return ""
    return when.strftime(fmt)


def _date_part(date: str, order: str, want: str) -> str:
    """The "y", "m" or "d" of a date written as numbers with anything between them."""
    order = order.strip().lower()
    parts = re.split(r"\D+", date.strip())
    i = (order if order in ("ymd", "dmy", "mdy") else "ymd").index(want)
    return parts[i] if i < len(parts) else ""


def _dateformat(date: str, fmt: str = "", order: str = "") -> str:
    y, m, d = (int(_date_part(date, order, x)) for x in "ymd")
    return _strftime(dt.date(y, m, d), fmt or "%Y-%m-%d")


def _pad(text: str, length: str, char: str = " ") -> str:
    return text.rjust(max(0, min(_int(length), 100)), (char or " ")[0])


def _firstalphachar(text: str, nonalpha: str = "#") -> str:
    first = _ascii(text.strip()[:1])[:1].upper()
    return first if first.isalpha() else nonalpha


@dataclass(frozen=True)
class Function:
    run: Callable[..., str]
    least: int  # values it needs
    most: int | None  # values it takes (None: any number)
    numbers: tuple[int, ...]  # which values are numbers (0-based)
    example: str  # shown in the page's list, and in the error when it's used wrongly
    does: str


FUNCTIONS: dict[str, Function] = {
    "if": Function(lambda test, then="", other="": then if test else other, 2, 3, (),
                   "$if({compilation},Compilations,{albumartist})", "the second value if the first isn't empty, else the third"),
    "if2": Function(lambda *xs: next((x for x in xs if x), ""), 2, None, (),
                    "$if2({albumartist},{artist},Unknown)", "the first value that isn't empty"),
    "if3": Function(lambda *xs: next((x for x in xs if x), ""), 2, None, (),
                    "$if3({albumartist},{artist},Unknown)", "the first value that isn't empty (same as $if2)"),
    "eq": Function(lambda a, b: _yes(a.casefold() == b.casefold()), 2, 2, (),
                   "$if($eq({releasetype},single),Singles,Albums)", "not empty when both are the same (any case)"),
    "not": Function(lambda x: _yes(not x), 1, 1, (),
                    "$if($not({year}),No year,{year})", "not empty when the value is empty"),
    "and": Function(lambda *xs: _yes(all(xs)), 2, None, (),
                    "$if($and({label},{catalognumber}),{label} {catalognumber},{label})", "not empty when every value has something"),
    "or": Function(lambda *xs: _yes(any(xs)), 2, None, (),
                   "$if($or({label},{catalognumber}),{label},No label)", "not empty when any value has something"),
    "left": Function(lambda text, n: text[:max(0, _int(n))], 2, 2, (1,),
                     "$left({date},4)", "the first n characters"),
    "right": Function(lambda text, n: text[-_int(n):] if _int(n) > 0 else "", 2, 2, (1,),
                      "$right({catalognumber},3)", "the last n characters"),
    "substr": Function(_substr, 2, 3, (1, 2),
                       "$substr({title},0,20)", "characters from one place to another (counting from 0)"),
    "trim": Function(str.strip, 1, 1, (),
                     "$trim({title})", "without spaces at either end"),
    "upper": Function(str.upper, 1, 1, (),
                      "$upper({genre})", "IN CAPITALS"),
    "lower": Function(str.lower, 1, 1, (),
                      "$lower({genre})", "in small letters"),
    "caps": Function(_caps, 1, 1, (),
                     "$caps({title})", "Each Word Capitalized, The Rest Small"),
    "caps2": Function(_caps2, 1, 1, (),
                      "$caps2({title})", "Each word's first letter capitalized, the rest left as it is"),
    "swapprefix": Function(_swapprefix, 1, None, (),
                           "$swapprefix({albumartist})", "“The Beatles” → “Beatles, The” (or give your own words)"),
    "stripprefix": Function(_stripprefix, 1, None, (),
                            "$stripprefix({albumartist})", "“The Beatles” → “Beatles” (or give your own words)"),
    "initial": Function(_initial, 1, 1, (),
                        "$initial($stripprefix({albumartist}))", "the first letter, for A–Z folders (# for numbers)"),
    "ascii": Function(_ascii, 1, 1, (),
                      "$ascii({artist})", "“Björk” → “Bjork”, for devices that need plain letters"),
    "num": Function(_num, 2, 2, (1,),
                    "$num({tracknumber},2)", "a number with leading zeros: “7/17” → “07”"),
    "replace": Function(_replace, 3, None, (),
                        "$replace({title},' feat.',' ft.')", "swaps one piece of text for another"),
    # Picard's names, so its naming scripts work as they are.
    "gt": Function(_compare(lambda a, b: a > b), 2, 3, (), "$if($gt({totaldiscs},1),Disc {disc}/)", "not empty when the first number is bigger"),
    "gte": Function(_compare(lambda a, b: a >= b), 2, 3, (), "$if($gte({year},2000),2000s,Older)", "not empty when the first number is bigger or the same"),
    "lt": Function(_compare(lambda a, b: a < b), 2, 3, (), "$if($lt({year},1970),Oldies,{year})", "not empty when the first number is smaller"),
    "lte": Function(_compare(lambda a, b: a <= b), 2, 3, (), "$if($lte({totaltracks},4),EP,Album)", "not empty when the first number is smaller or the same"),
    "add": Function(_arith(lambda a, b: a + b), 2, None, (), "$add({disc},100)", "the numbers added up"),
    "sub": Function(_arith(lambda a, b: a - b), 2, None, (), "$sub($len({title}),2)", "the first number minus the others"),
    "mul": Function(_arith(lambda a, b: a * b), 2, None, (), "$mul({disc},100)", "the numbers multiplied"),
    "div": Function(_arith(_div), 2, None, (), "$div({track},10)", "the first number divided by the others (whole numbers)"),
    "mod": Function(_arith(_mod), 2, None, (), "$mod({track},2)", "what's left after dividing"),
    "len": Function(lambda text: str(len(text)), 1, 1, (), "$len({title})", "how many characters"),
    "in": Function(lambda text, part: _yes(bool(part) and part in text), 2, 2, (), "$if($in({album},Live),Live/)", "not empty when the text contains the second"),
    "inmulti": Function(lambda values, value, sep="; ": _yes(value.casefold() in [v.casefold() for v in _multi(values, sep)]), 2, 3, (),
                        "$if($inmulti(%genre%,Soundtrack),_Soundtracks/)", "not empty when one of a tag's values (%tag%) is exactly the second"),
    "lenmulti": Function(lambda values, sep="; ": str(len(_multi(values, sep))), 1, 2, (), "$lenmulti(%artists%)", "how many values a tag (%tag%) has"),
    "getmulti": Function(lambda values, i, sep="; ": (_multi(values, sep) + [""] * (_int(i) + 1))[_int(i)], 2, 3, (1,),
                         "$getmulti(%artists%,0)", "one of a tag's values (%tag%), counting from 0"),
    "rsearch": Function(_rsearch, 2, 3, (), "$rsearch({album},'\\((\\d{4})\\)')", "what a regular expression finds (its first ( ) group)"),
    "rreplace": Function(_rreplace, 3, 3, (), "$rreplace({title},' +',' ')", "replaces what a regular expression finds"),
    "startswith": Function(lambda text, part: _yes(bool(part) and text.casefold().startswith(part.casefold())), 2, 2, (),
                           "$if($startswith({album},The ),…)", "not empty when the text starts with the second"),
    "endswith": Function(lambda text, part: _yes(bool(part) and text.casefold().endswith(part.casefold())), 2, 2, (),
                         "$if($endswith({album},EP),EPs/)", "not empty when the text ends with the second"),
    "pad": Function(_pad, 2, 3, (1,), "$pad({track},3,0)", "made at least n characters long, filled on the left"),
    "truncate": Function(lambda text, n: text[:_cut(text, n)].rstrip(), 2, 2, (1,), "$truncate({title},40)", "cut to n characters"),
    "firstalphachar": Function(_firstalphachar, 1, 2, (), "$firstalphachar({albumartist},#)", "the first letter (Picard's $initial)"),
    "delprefix": Function(_stripprefix, 1, None, (), "$delprefix({albumartist})", "Picard's name for $stripprefix"),
    "title": Function(_caps, 1, 1, (), "$title({title})", "Picard's name for $caps"),
    "ne": Function(lambda a, b: _yes(a != b), 2, 2, (), "$if($ne(%album%,%title%),%album%)", "not empty when the two differ (capitals count)"),
    "eq_any": Function(lambda x, *xs: _yes(x in xs), 2, None, (), "$if($eq_any(%releasetype%,single,ep),Singles/)", "not empty when the first is the same as any of the others"),
    "eq_all": Function(lambda x, *xs: _yes(all(x == a for a in xs)), 2, None, (), "$eq_all(%artist%,%albumartist%,%composer%)", "not empty when the first is the same as all the others"),
    "ne_any": Function(lambda x, *xs: _yes(any(x != a for a in xs)), 2, None, (), "$ne_any(%artist%,%albumartist%,%composer%)", "not empty when the first differs from any of the others"),
    "ne_all": Function(lambda x, *xs: _yes(all(x != a for a in xs)), 2, None, (), "$if($ne_all(%releasetype%,single,ep),Albums/)", "not empty when the first differs from all the others"),
    "is_multi": Function(lambda values: _yes(len(_split(values)) > 1), 1, 1, (), "$if($is_multi(%artists%),Various)", "not empty when a tag (%tag%) has more than one value"),
    "is_audio": Function(lambda: "1", 0, 0, (), "$if($is_audio(),Music/)", "never empty here: Codetta only has songs"),
    "is_video": Function(lambda: "", 0, 0, (), "$if($is_video(),Videos/)", "always empty here: Codetta only has songs"),
    "find": Function(lambda text, part: str(i) if (i := text.find(part)) >= 0 else "", 2, 2, (), "$find(%title%,feat.)", "where the second starts in the first, counting from 0 (empty when it isn't there)"),
    "firstwords": Function(_firstwords, 2, 2, (1,), "$firstwords(%title%,40)", "the whole words that fit in n characters"),
    "initials": Function(lambda text: "".join(w[0] for w in text.split() if w[0].isalpha()), 1, 1, (), "$initials(%artist%)", "the first letter of each word"),
    "reverse": Function(lambda text: text[::-1], 1, 1, (), "$reverse(%title%)", "the text backwards"),
    "strip": Function(lambda text: " ".join(text.split()), 1, 1, (), "$strip(%title%)", "one space wherever there are several, and none at either end"),
    "join": Function(lambda values, text, sep="; ": text.join(_split(values, sep)), 2, 3, (), "$join(%artists%, & )", "a tag's values (%tag%) with your own text between them"),
    "slice": Function(_slice, 2, 4, (), "$slice(%artists%,1)", "some of a tag's values (%tag%), from one place up to another, counting from 0"),
    "sortmulti": Function(lambda values, sep="; ": (sep or "; ").join(sorted(_split(values, sep))), 1, 2, (), "$sortmulti(%genre%)", "a tag's values (%tag%) from A to Z"),
    "reversemulti": Function(lambda values, sep="; ": (sep or "; ").join(reversed(_split(values, sep))), 1, 2, (), "$reversemulti(%genre%)", "a tag's values (%tag%) the other way round"),
    "unique": Function(_unique, 1, 3, (), "$unique(%genre%)", "a tag's values (%tag%) from A to Z, each once"),
    "replacemulti": Function(lambda values, old, new="", sep="; ": (sep or "; ").join(_split((sep or "; ").join(new if v == old else v for v in _split(values, sep)), sep)),
                             3, 4, (), "$replacemulti(%genre%,Idm,IDM)", "one of a tag's values (%tag%) swapped for another"),
    "max": Function(_best(max), 2, None, (), "$max(int,%discnumber%,1)", "the biggest of the values, compared as int, float, text, nocase or auto"),
    "min": Function(_best(min), 2, None, (), "$min(text,%date%,%originaldate%)", "the smallest of the values, compared as int, float, text, nocase or auto"),
    "datetime": Function(lambda fmt="": _strftime(dt.datetime.now(), fmt or "%Y-%m-%d %H:%M:%S"), 0, 1, (), "$datetime(\\%Y-\\%m-\\%d)", "the date and time now, in strftime's codes"),
    "dateformat": Function(_dateformat, 1, 3, (), "$dateformat(%date%,\\%d.\\%m.\\%Y)", "a date written another way, in strftime's codes"),
    "year": Function(lambda date, order="": _date_part(date, order, "y"), 1, 2, (), "$year(%date%)", "the year in a date"),
    "month": Function(lambda date, order="": _date_part(date, order, "m"), 1, 2, (), "$month(%date%)", "the month in a date"),
    "day": Function(lambda date, order="": _date_part(date, order, "d"), 1, 2, (), "$day(%date%)", "the day in a date"),
    "map": Function(lambda values, code, sep="": "", 2, 3, (), "$map(%artists%,$upper(%_loop_value%))", "each of a tag's values (%tag%) changed the same way: %_loop_value% is the value, %_loop_count% its number"),
    "foreach": Function(lambda values, code, sep="": "", 2, 3, (), "$foreach(%artists%,$set(artist_%_loop_count%,%_loop_value%))", "does something for each of a tag's values (%tag%)"),
    "while": Function(lambda test, code: "", 2, 2, (), "$while($lt(%_loop_count%,2),$set(x,%x%!))", "does something again and again while the first isn't empty"),
    "cleanmulti": Function(lambda name: "", 1, 1, (), "$cleanmulti(genre)", "removes a tag's empty values"),
    "set": Function(lambda name, value="": "", 1, 2, (), "$set(year,$left({date},4))", "keeps a value to use later as %name% (writes nothing)"),
    "get": Function(lambda name: "", 1, 1, (), "$get(year)", "a value kept with $set"),
    "unset": Function(lambda name: "", 1, 1, (), "$unset(year)", "forgets a value kept with $set"),
    "noop": Function(lambda *xs: "", 0, None, (), "$noop(a note to yourself)", "nothing at all: for notes in a script"),
    # Picard's tagger scripts (Settings → Library → Tagger scripts): they change tags, and these keep values
    # for the next song too, as Picard's Persistent Variables plugin does (_a: the album, _s: the whole run).
    "setmulti": Function(lambda name, value="", sep="; ": "", 1, 3, (), "$setmulti(genre,Rock; Pop)", "a tagger script: several values, split at \"; \""),
    "delete": Function(lambda name: "", 1, 1, (), "$delete(comment)", "a tagger script: removes a tag"),
    "copy": Function(lambda new, old: "", 2, 2, (), "$copy(albumartistsort,artistsort)", "a tagger script: a tag's values into another"),
    "copymerge": Function(lambda new, old: "", 2, 2, (), "$copymerge(genre,mood)", "a tagger script: adds a tag's values to another's"),
    "set_a": Function(lambda name, value="": "", 1, 2, (), "$set_a(_source,SLSK)", "keeps a value for the rest of the album"),
    "get_a": Function(lambda name: "", 1, 1, (), "$get_a(_source)", "a value kept with $set_a"),
    "unset_a": Function(lambda name: "", 1, 1, (), "$unset_a(_source)", "forgets a value kept with $set_a"),
    "set_s": Function(lambda name, value="": "", 1, 2, (), "$set_s(_count,1)", "keeps a value for the rest of the run"),
    "get_s": Function(lambda name: "", 1, 1, (), "$get_s(_count)", "a value kept with $set_s"),
    "unset_s": Function(lambda name: "", 1, 1, (), "$unset_s(_count)", "forgets a value kept with $set_s"),
}
# Worked out in _render: they read and change the kept values.
_LOOPS = frozenset({"map", "foreach", "while"})
# Picard's that need what Codetta doesn't keep (who played what, a release being matched).
_NOT_HERE = frozenset({"performer", "countryname", "is_complete", "matchedtracks"})
_SCOPED = frozenset({"set", "get", "unset", "noop", "setmulti", "delete", "copy", "copymerge",
                     "set_a", "get_a", "unset_a", "set_s", "get_s", "unset_s", "cleanmulti"})


# ---- Reading a pattern --------------------------------------------------------------------------

_CALL = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)\(")
_PICARD_TAG = re.compile(r"%([A-Za-z_][A-Za-z0-9_]{0,62})%")
_QUOTED = re.compile(r"'[^'\n]+'\s*[,)]")  # a whole value of a function in quotes
_CODETTA_TAG = re.compile(r"\{[^{}%$]+\}")


@lru_cache(maxsize=64)
def parse(pattern: str) -> tuple:
    """The pattern's parts, or PatternError saying what's wrong with it (kept: Organize reads the
    same pattern once for every file). A pattern written Picard's way (%tag% and no {tag}) is a
    Picard script: its [ ] and { } are plain text, as they are in Picard."""
    pos = 0
    n = len(pattern)
    picard = bool(_PICARD_TAG.search(pattern)) and not _CODETTA_TAG.search(pattern)

    def seq(stops: str, in_call: bool, depth: int) -> tuple:
        nonlocal pos
        parts: list = []
        text: list[str] = []

        def flush() -> None:
            if text:
                parts.append(Text("".join(text)))
                text.clear()

        while pos < n and pattern[pos] not in stops:
            c = pattern[pos]
            if picard and c in "[]{}":
                text.append(c)
                pos += 1
            elif c == "{":
                end = pattern.find("}", pos)
                if end < 0 or "{" in pattern[pos + 1:end]:
                    raise PatternError("Every { needs a } and every [ needs a ].")
                flush()
                parts.append(Tag(pattern[pos + 1:end]))
                pos = end + 1
            elif c in "}]":
                raise PatternError("Every { needs a } and every [ needs a ].")
            elif c == "[":
                if depth >= MAX_DEPTH:
                    raise PatternError("Too many functions and [ ] inside each other.")
                flush()
                pos += 1
                inner = seq("]", in_call, depth + 1)
                if pos >= n:
                    raise PatternError("Every { needs a } and every [ needs a ].")
                pos += 1
                parts.append(Optional(inner))
            elif c == "$" and (m := _CALL.match(pattern, pos)):
                if depth >= MAX_DEPTH:
                    raise PatternError("Too many functions and [ ] inside each other.")
                flush()
                parts.append(call(m.group(1).lower(), m.end(), depth))
            elif c == "\\":  # Picard's escape: the next character as text (\( \, \$ \%)
                if pos + 1 >= n:
                    raise PatternError("A \\ needs a character after it, like \\( for a bracket.")
                text.append(pattern[pos + 1])
                pos += 2
            elif c == "%" and (m := _PICARD_TAG.match(pattern, pos)):
                flush()
                parts.append(Tag(m.group(1), every=True))
                pos = m.end()
            elif c == "'" and in_call and picard and not pattern.startswith("''", pos) \
                    and (parts or "".join(text).strip() or not _QUOTED.match(pattern, pos)):
                text.append(c)  # Picard has no quotes: Guns N' Roses. Only a whole value in them is Codetta's.
                pos += 1
            elif c == "'" and in_call:
                end = pattern.find("'", pos + 1)
                if end < 0:
                    raise PatternError("A ' needs another ' to close it.")
                text.append(pattern[pos + 1:end] if end > pos + 1 else "'")
                pos = end + 1
            else:
                text.append(c)
                pos += 1
        flush()
        return tuple(parts)

    def call(name: str, start: int, depth: int) -> Call:
        nonlocal pos
        pos = start
        fn = FUNCTIONS.get(name)
        if name in _NOT_HERE:
            raise PatternError(f"Picard's ${name} isn't in Codetta.")
        if fn is None:
            raise PatternError(f"There's no function called ${name}.")
        args: list[tuple] = []
        while True:
            args.append(seq(",)", True, depth + 1))
            if pos >= n:
                raise PatternError(f"${name}( needs a ) to close it.")
            if pattern[pos] == ")":
                pos += 1
                break
            pos += 1  # a comma
        if args == [()]:
            args = []
        if len(args) < fn.least or (fn.most is not None and len(args) > fn.most):
            raise PatternError(f"${name} isn't used that way. For example: {fn.example}")
        for i in fn.numbers:
            if i < len(args) and len(args[i]) == 1 and isinstance(args[i][0], Text) \
                    and not re.fullmatch(r"\s*-?\d+\s*", args[i][0].text):
                raise PatternError(f"${name} needs a number there. For example: {fn.example}")
        return Call(name, tuple(args))

    parts = seq("", False, 0)
    return parts


def tags_in(parts: tuple) -> list[str]:
    """Every {tag} in the parts, inside functions and [ ] too."""
    out: list[str] = []
    for p in parts:
        if isinstance(p, Tag):
            out.append(p.expr)
        elif isinstance(p, Optional):
            out += tags_in(p.parts)
        elif isinstance(p, Call):
            for a in p.args:
                out += tags_in(a)
    return out


def settle(parts: tuple, lookup: Callable[[str], str], lookup_all: Callable[[str], str] | None = None) -> tuple:
    """The parts with each [ ] either kept (its parts in its place) or gone, as they'd render, so
    a / inside a kept [ ] counts as a folder for ``split_folders``."""
    ctx = _Ctx(lookup, lookup_all or lookup, None)
    return _settle(parts, ctx)


def _settle(parts: tuple, ctx: "_Ctx") -> tuple:
    out: list = []
    for p in parts:
        if isinstance(p, Optional):
            if not _render(p.parts, ctx, False)[1]:
                out += _settle(p.parts, ctx)
        else:
            if isinstance(p, Call) and p.name in _SCOPED:
                _render((p,), ctx, False)  # $set before a [ ] is seen by it
            out.append(p)
    return tuple(out)


def split_folders(parts: tuple) -> list[tuple]:
    """The parts between each / written in the pattern itself (not inside a function)."""
    out: list[list] = [[]]
    for p in parts:
        if isinstance(p, Text) and "/" in p.text:
            pieces = p.text.split("/")
            for i, piece in enumerate(pieces):
                if i:
                    out.append([])
                if piece:
                    out[-1].append(Text(piece))
        else:
            out[-1].append(p)
    return [tuple(x) for x in out]


# ---- Turning a pattern into text ----------------------------------------------------------------

@dataclass
class _Ctx:
    lookup: Callable[[str], str]
    lookup_all: Callable[[str], str]
    fallback: Callable[[str], str] | None
    kept: dict | None = None  # $set's values, by name
    # A tagger script ($set changes tags): tags removed, tags holding several values, and the values kept
    # for the album ($set_a) and for the whole run ($set_s).
    tagger: bool = False
    removed: set | None = None
    multi: set | None = None
    album: dict | None = None
    session: dict | None = None
    steps: int = 0  # turns its loops have taken (MAX_STEPS)

    def __post_init__(self) -> None:
        for name in ("kept", "album", "session"):
            if getattr(self, name) is None:
                setattr(self, name, {})
        for name in ("removed", "multi"):
            if getattr(self, name) is None:
                setattr(self, name, set())


def evaluate(parts: tuple, lookup: Callable[[str], str],
             fallback: Callable[[str], str] | None = None, lookup_all: Callable[[str], str] | None = None,
             album: dict | None = None, session: dict | None = None) -> str:
    """The text the parts make. ``lookup(expr)`` gives a {tag}'s value ("" when it has none);
    ``lookup_all(name)`` a %tag%'s (every value, Picard's way; ``lookup`` when not given);
    ``fallback(expr)`` fills a {tag} that's empty where it stands on its own (not inside [ ] or a
    function, where empty has a meaning of its own). Line breaks are left out, as Picard does."""
    text = _render(parts, _Ctx(lookup, lookup_all or lookup, fallback, album=album, session=session), True)[0]
    return text.replace("\r", "").replace("\n", "")


def _tag_value(p: Tag, ctx: _Ctx) -> str:
    alts = [a.strip() for a in p.expr.split("|")]
    if not any(a.lower() in ctx.kept for a in alts):
        return ctx.lookup_all(p.expr) if p.every else ctx.lookup(p.expr)
    for a in alts:  # a value kept with $set comes first, then the tag of that name
        v = ctx.kept[a.lower()] if a.lower() in ctx.kept else (ctx.lookup_all(a) if p.every else ctx.lookup(a))
        if v:
            return v
    return ""


def _loop(p: Call, ctx: _Ctx) -> str:
    """$map, $foreach and $while: their code is worked out again each turn, with %_loop_value% and
    %_loop_count% set. $map gives the text its code makes; the other two write nothing, as in Picard."""
    out: list[str] = []
    sep = "; "
    if p.name == "while":
        values = [None] * MAX_LOOP
    else:
        sep = (_render(p.args[2], ctx, False)[0] if len(p.args) > 2 else "") or "; "
        values = _split(_render(p.args[0], ctx, False)[0], sep)
    outer = {k: ctx.kept.get(k) for k in ("_loop_value", "_loop_count")}  # a loop inside a loop
    if p.name == "while":
        ctx.kept.pop("_loop_value", None)
    for i, value in enumerate(values, 1):
        ctx.steps += 1
        if ctx.steps > MAX_STEPS or sum(map(len, out)) > MAX_RESULT:
            break
        ctx.kept["_loop_count"] = str(i)
        if value is not None:
            ctx.kept["_loop_value"] = value
        elif not _render(p.args[0], ctx, False)[0]:
            break
        out.append(_render(p.args[1], ctx, False)[0])
    for k, v in outer.items():
        if v is None:
            ctx.kept.pop(k, None)
        else:
            ctx.kept[k] = v
    return sep.join(x for x in out if x.strip())[:MAX_RESULT] if p.name == "map" else ""


def _render(parts: tuple, ctx: _Ctx, top: bool) -> tuple[str, bool]:
    """The text, and whether something inside came out empty (a [ ] around it disappears)."""
    out: list[str] = []
    missing = False
    for p in parts:
        if isinstance(p, Text):
            out.append(p.text)
        elif isinstance(p, Tag):
            v = _tag_value(p, ctx)
            if not v:
                missing = True
                if top and ctx.fallback is not None and not p.every:
                    v = ctx.fallback(p.expr)
            out.append(v)
        elif isinstance(p, Optional):
            v, empty = _render(p.parts, ctx, False)
            out.append("" if empty else v)
        elif p.name in _LOOPS:
            v = _loop(p, ctx)
            missing = missing or (p.name == "map" and not v)
            out.append(v)
        elif p.name in _SCOPED:
            if p.name == "noop":
                continue  # a note: nothing in it is even worked out
            name = _render(p.args[0], ctx, False)[0].strip().lower() if p.args else ""
            arg = lambda i: _render(p.args[i], ctx, False)[0][:MAX_RESULT] if len(p.args) > i else ""  # noqa: E731
            store = ctx.album if p.name.endswith("_a") else ctx.session
            if not name:
                continue
            if p.name in ("set", "setmulti"):
                ctx.kept[name] = arg(1)
                ctx.removed.discard(name)
                (ctx.multi.add if p.name == "setmulti" else ctx.multi.discard)(name)
                if p.name == "setmulti" and len(p.args) > 2:  # its own separator: written back as "; "
                    ctx.kept[name] = "; ".join(x.strip() for x in ctx.kept[name].split(arg(2) or "; ") if x.strip())
            elif p.name in ("unset", "delete"):
                if ctx.tagger:  # a tagger script: the tag goes (and reads as empty from here on)
                    ctx.kept[name] = ""
                    ctx.removed.add(name)
                else:
                    ctx.kept.pop(name, None)
            elif p.name in ("copy", "copymerge"):
                old = _render(p.args[1], ctx, False)[0].strip().lower()
                values = ctx.kept[old] if old in ctx.kept else ctx.lookup_all(old)
                if p.name == "copymerge":
                    mine = ctx.kept[name] if name in ctx.kept else ctx.lookup_all(name)
                    values = "; ".join(dict.fromkeys(x.strip() for x in f"{mine}; {values}".split("; ") if x.strip()))
                ctx.kept[name] = values[:MAX_RESULT]
                ctx.removed.discard(name)
                ctx.multi.add(name)
            elif p.name == "cleanmulti":
                had = ctx.kept[name] if name in ctx.kept else ctx.lookup_all(name)
                if had:
                    ctx.kept[name] = "; ".join(_split(had))
                    ctx.multi.add(name)
            elif p.name in ("set_a", "set_s"):
                store[name] = arg(1)
            elif p.name in ("unset_a", "unset_s"):
                store.pop(name, None)
            elif p.name in ("get", "get_a", "get_s"):
                v = ctx.kept.get(name, "") if p.name == "get" else store.get(name, "")
                missing = missing or not v
                out.append(v)
        elif p.name in ("if", "if2"):
            # Only the side that's used is worked out, as in Picard: a $set in the other one mustn't happen.
            if p.name == "if":
                side = 1 if _render(p.args[0], ctx, False)[0] else 2
                v = _render(p.args[side], ctx, False)[0] if len(p.args) > side else ""
            else:
                v = next((x for a in p.args if (x := _render(a, ctx, False)[0])), "")
            v = v[:MAX_RESULT]
            missing = missing or not v
            out.append(v)
        else:
            args = [_render(a, ctx, False)[0] for a in p.args]
            try:
                v = FUNCTIONS[p.name].run(*args)[:MAX_RESULT]
            except (ValueError, IndexError, TypeError, ZeroDivisionError):
                v = ""
            if not v:
                missing = True
            out.append(v)
    return "".join(out), missing


def run_tagger(scripts: list[str], tags: dict[str, list[str]], extra: Callable[[str], str] = lambda key: "",
               album: dict | None = None, session: dict | None = None) -> tuple[dict[str, list[str] | None], dict[str, str]]:
    """Picard's tagger scripts, one after another, on one song's ``tags``: what they change (a tag's new
    values, or None when it goes) and the hidden variables they leave (``_name``, for naming scripts).
    ``extra(key)`` gives the file's own details (%_bitrate%…); ``album`` and ``session`` hold what
    $set_a and $set_s keep, and are shared by the caller between the songs of an album and of a run.
    Nothing is written here."""
    ctx = _Ctx(lambda e: "", lambda e: "", None, tagger=True, album=album, session=session)

    def first(key: str) -> str:
        key = key.strip().lower()
        if key in ctx.kept:
            return ctx.kept[key].split("; ")[0] if key in ctx.multi else ctx.kept[key]
        if key.startswith("_"):
            return extra(key)
        values = tags.get(key) or []
        return values[0] if values else ""

    def every(key: str) -> str:
        key = key.strip().lower()
        if key in ctx.kept:
            return ctx.kept[key]
        if key.startswith("_"):
            return extra(key)
        return "; ".join(tags.get(key) or [])

    ctx.lookup = lambda expr: next((v for a in expr.split("|") if (v := first(a))), "")
    ctx.lookup_all = lambda expr: next((v for a in expr.split("|") if (v := every(a))), "")
    for script in scripts:
        _render(parse(script), ctx, True)
    changes: dict[str, list[str] | None] = {}
    hidden: dict[str, str] = {}
    for name, value in ctx.kept.items():
        if name.startswith("_"):
            hidden[name] = value
            continue
        if name in ctx.removed or not value.strip():
            if tags.get(name):
                changes[name] = None
            continue
        new = [x.strip() for x in value.split("; ") if x.strip()] if name in ctx.multi else [value]
        if new != (tags.get(name) or []):
            changes[name] = new
    return changes, hidden


def function_list() -> list[dict]:
    """The functions, for the page's list: name, an example and what it does."""
    return [{"name": f"${name}", "example": fn.example, "does": fn.does} for name, fn in FUNCTIONS.items()]
