"""Reader for WoW SavedVariables files.

SavedVariables are Lua source of the form

    NAME = <value>
    OTHER = <value>

where values are nested table constructors, strings, numbers, booleans and
nil. WoW writes strings with Lua escapes (\\n, \\", \\\\, \\ddd) and leaves other
bytes raw, so strings may hold arbitrary binary (e.g. Auctionator's CBOR).

Strings are returned as `str` decoded with errors="surrogateescape", so
`s.encode("utf-8", "surrogateescape")` gives back the exact original bytes.

Tables become dicts. Tables whose keys are exactly 1..n become lists.
"""
from __future__ import annotations

import re
from pathlib import Path

_TOKEN = re.compile(
    rb"""
    \s+                                   # whitespace
  | --\[\[.*?\]\]                         # block comment
  | --[^\n]*                              # line comment
  | (?P<str>"(?:[^"\\]|\\.)*")            # double-quoted string (escapes incl. \<newline>)
  | (?P<sstr>'(?:[^'\\]|\\.)*')           # single-quoted string
  | (?P<num>-?(?:0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?))
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<punct>[{}\[\]=,;])
    """,
    re.VERBOSE | re.DOTALL,
)

_SIMPLE_ESCAPES = {
    ord("n"): b"\n", ord("t"): b"\t", ord("r"): b"\r", ord("a"): b"\a",
    ord("b"): b"\b", ord("f"): b"\f", ord("v"): b"\v", ord("\\"): b"\\",
    ord('"'): b'"', ord("'"): b"'", ord("\n"): b"\n",
}


def _unescape(raw: bytes) -> bytes:
    if b"\\" not in raw:
        return raw
    out = bytearray()
    i, n = 0, len(raw)
    while i < n:
        c = raw[i]
        if c != 0x5C:  # backslash
            out.append(c)
            i += 1
            continue
        i += 1
        e = raw[i]
        if e in _SIMPLE_ESCAPES:
            out += _SIMPLE_ESCAPES[e]
            i += 1
            if e == ord("\n") and i < n and raw[i] == ord("\r"):
                i += 1
        elif e == ord("\r"):
            out += b"\n"
            i += 1
            if i < n and raw[i] == ord("\n"):
                i += 1
        elif 0x30 <= e <= 0x39:  # \ddd, up to 3 decimal digits
            j = i
            while j < n and j - i < 3 and 0x30 <= raw[j] <= 0x39:
                j += 1
            out.append(int(raw[i:j]) & 0xFF)
            i = j
        elif e == ord("x"):
            out.append(int(raw[i + 1:i + 3], 16))
            i += 3
        elif e == ord("z"):  # skip following whitespace
            i += 1
            while i < n and raw[i] in b" \t\r\n":
                i += 1
        else:
            out.append(e)
            i += 1
    return bytes(out)


class LuaSyntaxError(ValueError):
    pass


class _Parser:
    def __init__(self, data: bytes, pos: int = 0):
        self.data = data
        self.pos = pos

    def _next(self):
        """Return (kind, value_bytes) for the next significant token."""
        data = self.data
        while True:
            m = _TOKEN.match(data, self.pos)
            if not m:
                if self.pos >= len(data):
                    return ("eof", b"")
                raise LuaSyntaxError(f"unexpected byte {data[self.pos:self.pos + 20]!r} at {self.pos}")
            self.pos = m.end()
            kind = m.lastgroup
            if kind is not None:
                return kind, m.group(kind)

    def _peek(self):
        save = self.pos
        tok = self._next()
        self.pos = save
        return tok

    def value(self):
        kind, tok = self._next()
        if kind in ("str", "sstr"):
            return _unescape(tok[1:-1]).decode("utf-8", "surrogateescape")
        if kind == "num":
            text = tok.decode()
            if text.lower().lstrip("-").startswith("0x"):
                return int(text, 16)
            f = float(text)
            return int(f) if f.is_integer() and "." not in text and "e" not in text.lower() else f
        if kind == "name":
            return {b"true": True, b"false": False, b"nil": None}.get(tok, tok.decode())
        if kind == "punct" and tok == b"{":
            return self._table()
        raise LuaSyntaxError(f"unexpected {tok!r} at {self.pos}")

    def _table(self):
        out: dict = {}
        auto = 1
        while True:
            kind, tok = self._peek()
            if kind == "punct" and tok == b"}":
                self._next()
                break
            if kind == "punct" and tok == b"[":
                self._next()
                key = self.value()
                self._expect(b"]")
                self._expect(b"=")
                out[key] = self.value()
            else:
                save = self.pos
                k2, t2 = self._next()
                if k2 == "name" and self._peek() == ("punct", b"="):
                    self._next()
                    out[t2.decode()] = self.value()
                else:
                    self.pos = save
                    out[auto] = self.value()
                    auto += 1
            kind, tok = self._peek()
            if kind == "punct" and tok in (b",", b";"):
                self._next()
        if out and all(isinstance(k, int) for k in out) and set(out) == set(range(1, len(out) + 1)):
            return [out[i] for i in range(1, len(out) + 1)]
        return out

    def _expect(self, punct: bytes):
        kind, tok = self._next()
        if kind != "punct" or tok != punct:
            raise LuaSyntaxError(f"expected {punct!r} at {self.pos}, got {tok!r}")


_ASSIGN = re.compile(rb"^([A-Za-z_][A-Za-z0-9_]*)\s*=", re.MULTILINE)


def read_variables(path: Path | str, names: set[str] | None = None) -> dict:
    """Parse top-level assignments of a SavedVariables file.

    `names` limits parsing to those variables (others are skipped without
    being parsed, which matters for multi-MB files).
    """
    data = Path(path).read_bytes()
    starts = [(m.group(1).decode(), m.end()) for m in _ASSIGN.finditer(data)]
    out = {}
    for name, pos in starts:
        if names is not None and name not in names:
            continue
        out[name] = _Parser(data, pos).value()
    return out


def loads(text: str | bytes):
    """Parse a single Lua value (used by tests)."""
    data = text.encode("utf-8") if isinstance(text, str) else text
    return _Parser(data).value()
