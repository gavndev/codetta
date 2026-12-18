"""Codetta's pattern language: tags, optional parts and functions, turned into text.

Organize's file and folder names are written in it, and so is "Fill a tag from a pattern". It's
the template language people know from foobar2000 and MusicBrainz Picard, kept small:

- ``{tag}`` is a tag's value; ``{a|b}`` uses the first one that has a value.
- ``[ … ]`` disappears when a tag (or function) inside it comes out empty.
- ``$name(value, value, …)`` is a function, with foobar's and Picard's names: ``$if({compilation},
  Compilations,{albumartist})``, ``$left({date},4)``, ``$swapprefix({albumartist})``. A function's
  values can hold tags, text and other functions. Inside one, ``,`` and ``)`` are part of the
  function, so ``'quoted text'`` is how to write them as text (``''`` is an apostrophe).

Outside a function everything else is plain text, exactly as before functions existed: a ``(``,
``,`` or ``'`` in a pattern like ``{album}[ ({year})]`` is just text. Functions only work on text:
nothing here runs code or touches a file, and every result is capped in length, so no pattern can
make the server work hard. What a tag holds is up to the caller (``evaluate``'s ``lookup``).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

MAX_DEPTH = 16  # functions and [ ] inside each other
MAX_RESULT = 1000  # characters any one function may return


class PatternError(ValueError):
    """The pattern can't be used (empty, unbalanced, an unknown function…). The message says why."""


# ---- The parts of a pattern ---------------------------------------------------------------------

@dataclass(frozen=True)
class Text:
    text: str


@dataclass(frozen=True)
class Tag:
    expr: str  # "albumartist|artist"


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
}


# ---- Reading a pattern --------------------------------------------------------------------------

_CALL = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)\(")


def parse(pattern: str) -> tuple:
    """The pattern's parts, or PatternError saying what's wrong with it."""
    pos = 0
    n = len(pattern)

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
            if c == "{":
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


def settle(parts: tuple, lookup: Callable[[str], str]) -> tuple:
    """The parts with each [ ] either kept (its parts in its place) or gone, as they'd render, so
    a / inside a kept [ ] counts as a folder for ``split_folders``."""
    out: list = []
    for p in parts:
        if isinstance(p, Optional):
            if not _render(p.parts, lookup, None, False)[1]:
                out += settle(p.parts, lookup)
        else:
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

def evaluate(parts: tuple, lookup: Callable[[str], str],
             fallback: Callable[[str], str] | None = None) -> str:
    """The text the parts make. ``lookup(expr)`` gives a {tag}'s value ("" when it has none);
    ``fallback(expr)`` fills a {tag} that's empty where it stands on its own (not inside [ ] or a
    function, where empty has a meaning of its own)."""
    return _render(parts, lookup, fallback, True)[0]


def _render(parts: tuple, lookup: Callable[[str], str], fallback: Callable[[str], str] | None,
            top: bool) -> tuple[str, bool]:
    """The text, and whether something inside came out empty (a [ ] around it disappears)."""
    out: list[str] = []
    missing = False
    for p in parts:
        if isinstance(p, Text):
            out.append(p.text)
        elif isinstance(p, Tag):
            v = lookup(p.expr)
            if not v:
                missing = True
                if top and fallback is not None:
                    v = fallback(p.expr)
            out.append(v)
        elif isinstance(p, Optional):
            v, empty = _render(p.parts, lookup, None, False)
            out.append("" if empty else v)
        else:
            args = [_render(a, lookup, None, False)[0] for a in p.args]
            try:
                v = FUNCTIONS[p.name].run(*args)[:MAX_RESULT]
            except (ValueError, IndexError, TypeError):
                v = ""
            if not v:
                missing = True
            out.append(v)
    return "".join(out), missing


def function_list() -> list[dict]:
    """The functions, for the page's list: name, an example and what it does."""
    return [{"name": f"${name}", "example": fn.example, "does": fn.does} for name, fn in FUNCTIONS.items()]
