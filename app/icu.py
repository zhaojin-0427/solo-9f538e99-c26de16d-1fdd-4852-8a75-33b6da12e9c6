"""Tolerant ICU MessageFormat parser for the proofreading demo.

Supported subset (the task's requirement):
  * ordinary placeholders            {name}
  * nested select                    {state, select, live {...} replay {...}}
  * integer plural                   {count, plural, one {...} few {...} other {...}}
  * explicit plural values           =0 {..} =1 {..} =100 {..}
  * the '#' shorthand inside plural branches (becomes the plural argument)
  * quoted text with '' escaping     '{' and ''
  * selectordinal is parsed like plural (integer branches)
  * simple styles such as {x, number} are accepted as ordinary placeholders

The parser produces a small AST.  It is intentionally hand-rolled (no third
party ICU dependency) so the Docker image stays tiny and the behaviour is
fully testable.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class ICUError(ValueError):
    """Raised when an ICU message cannot be parsed."""

    def __init__(self, message: str, pos: int | None = None):
        super().__init__(message)
        self.message = message
        self.pos = pos

    def to_dict(self) -> dict[str, Any]:
        d = {"message": self.message}
        if self.pos is not None:
            d["pos"] = self.pos
        return d


@dataclass
class Text:
    value: str


@dataclass
class Placeholder:
    name: str


@dataclass
class Hash:
    """The '#' token inside a plural branch; ``name`` is the plural argument."""

    name: str


@dataclass
class Select:
    name: str
    options: list[tuple[str, list["Node"]]]
    kind: str = "select"  # select | selectordinal


@dataclass
class Plural:
    name: str
    # (raw_key, body, explicit_int_or_None)
    branches: list[tuple[str, list["Node"], int | None]]
    kind: str = "plural"  # plural | selectordinal


Node = Text | Placeholder | Hash | Select | Plural


class _Parser:
    def __init__(self, text: str):
        self.s = text
        self.n = len(text)
        self.i = 0

    # ------------------------------------------------------------------ utils
    def _eof(self) -> bool:
        return self.i >= self.n

    def _skip_ws(self) -> None:
        while self.i < self.n and self.s[self.i] in " \t\r\n":
            self.i += 1

    def _skip_ws_and_commas(self) -> None:
        while self.i < self.n and (self.s[self.i] in " \t\r\n,"):
            self.i += 1

    # ------------------------------------------------------------- entry point
    def parse(self) -> list[Node]:
        nodes = self._parse_message(stop_close=False)
        self._skip_ws()
        if self.i != self.n:
            ch = self.s[self.i]
            if ch == "}":
                raise ICUError("出现了多余的 '}'，请检查花括号是否配对", self.i)
            raise ICUError(f"无法解析的字符 {ch!r}", self.i)
        return nodes

    def _parse_message(self, stop_close: bool) -> list[Node]:
        nodes: list[Node] = []
        buf: list[str] = []

        def flush() -> None:
            if buf:
                nodes.append(Text("".join(buf)))
                buf.clear()

        while self.i < self.n:
            ch = self.s[self.i]
            if ch == "'":
                # A doubled apostrophe at top level is an escaped literal quote.
                if self.i + 1 < self.n and self.s[self.i + 1] == "'":
                    buf.append("'")
                    self.i += 2
                    continue
                buf.append(self._read_quoted())
                continue
            if ch == "{":
                flush()
                nodes.append(self._parse_argument())
                continue
            if ch == "}":
                if stop_close:
                    flush()
                    return nodes
                raise ICUError("出现了多余的 '}'，请检查花括号是否配对", self.i)
            buf.append(ch)
            self.i += 1
        flush()
        if stop_close:
            raise ICUError("分支正文缺少对应的闭合 '}'", self.i)
        return nodes

    def _read_quoted(self) -> str:
        """Read an ICU quoted segment starting at the current apostrophe.

        ``''`` inside a quoted segment is an escaped apostrophe.  A missing
        closing quote is tolerated and the rest of the string is quoted.
        """
        self.i += 1  # consume opening quote
        out: list[str] = []
        while self.i < self.n:
            c = self.s[self.i]
            if c == "'":
                if self.i + 1 < self.n and self.s[self.i + 1] == "'":
                    out.append("'")
                    self.i += 2
                    continue
                self.i += 1  # consume closing quote
                return "".join(out)
            out.append(c)
            self.i += 1
        return "".join(out)

    # -------------------------------------------------------------- arguments
    def _parse_argument(self) -> Node:
        start = self.i
        self.i += 1  # consume '{'
        name_start = self.i
        while self.i < self.n and self.s[self.i] not in ",}":
            self.i += 1
        name = self.s[name_start:self.i].strip()
        if not name:
            raise ICUError("占位符缺少名称，应为 {name} 形式", start)
        if self.i >= self.n:
            raise ICUError(f"占位符 {{{name}}} 缺少闭合 '}}'", start)

        if self.s[self.i] == "}":
            self.i += 1
            return Placeholder(name)

        # comma -> there is a type
        self.i += 1  # consume ','
        type_start = self.i
        while self.i < self.n and self.s[self.i] not in ",}":
            self.i += 1
        arg_type = self.s[type_start:self.i].strip().lower()
        if self.i >= self.n:
            raise ICUError(f"参数 {{{name}}} 的类型定义未闭合", start)

        if self.s[self.i] == "}":
            # {name, type} with no style payload -> ordinary placeholder
            self.i += 1
            return Placeholder(name)

        # another comma separates type from style
        self.i += 1  # consume ','

        if arg_type in ("plural", "select", "selectordinal"):
            return self._parse_branch_style(name, arg_type, start)

        # Unknown/simple style (number/date/time/…): skip to the argument's
        # closing brace and keep the argument name as an ordinary placeholder.
        self._skip_simple_style()
        return Placeholder(name)

    def _skip_simple_style(self) -> None:
        depth = 0
        while self.i < self.n:
            c = self.s[self.i]
            if c == "'":
                self._read_quoted()
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                if depth == 0:
                    self.i += 1
                    return
                depth -= 1
            self.i += 1
        raise ICUError("带样式的占位符缺少闭合 '}'", self.i)

    def _parse_branch_style(self, name: str, arg_type: str, start: int) -> Node:
        branches: list[tuple[str, list[Node], int | None]] = []
        self._skip_ws_and_commas()

        while True:
            if self.i >= self.n:
                raise ICUError(
                    f"{{{name}, {arg_type}, …}} 缺少分支或闭合 '}}'", start
                )
            if self.s[self.i] == "}":
                self.i += 1
                break

            key_start = self.i
            while self.i < self.n and self.s[self.i] != "{":
                if self.s[self.i] == "}":
                    raise ICUError(
                        f"{arg_type} 的分支键 {self.s[key_start:self.i].strip()!r} "
                        "后应跟随 {分支正文}",
                        self.i,
                    )
                self.i += 1
            raw_key = self.s[key_start:self.i].strip()
            if not raw_key:
                raise ICUError(f"{arg_type} 存在空的分支键", self.i)

            explicit: int | None = None
            key = raw_key
            if raw_key.startswith("="):
                num = raw_key[1:].strip()
                if not num.isdigit():
                    raise ICUError(
                        f"plural 显式分支键必须是 '=' 加非负整数，收到 {raw_key!r}",
                        key_start,
                    )
                explicit = int(num)
                key = f"={explicit}"

            if self.i >= self.n or self.s[self.i] != "{":
                raise ICUError(
                    f"分支 {raw_key!r} 后缺少 '{{' 开头的正文块", key_start
                )
            self.i += 1  # consume branch body opening '{'
            body = self._parse_message(stop_close=True)
            if self.i >= self.n:
                raise ICUError(f"分支 {raw_key!r} 的正文缺少闭合 '}}'", key_start)
            self.i += 1  # consume branch body closing '}'

            if arg_type == "plural" or arg_type == "selectordinal":
                _mark_hashes(body, name)
            branches.append((key, body, explicit))

            self._skip_ws()
            if self.i >= self.n:
                raise ICUError(
                    f"{{{name}, {arg_type}, …}} 在分支 {raw_key!r} 后未闭合", start
                )
            if self.s[self.i] == ",":
                # Commas between branches are optional in ICU; tolerate them.
                self.i += 1
                self._skip_ws()
                if self.i < self.n and self.s[self.i] == "}":
                    self.i += 1
                    break
                continue
            if self.s[self.i] == "}":
                self.i += 1
                break
            # Otherwise whitespace already separated the next branch key.
            continue

        if not branches:
            raise ICUError(f"{{{name}, {arg_type}, …}} 至少需要一个分支", start)

        if arg_type == "select":
            return Select(name=name, options=[(k, b) for k, b, _ in branches], kind="select")
        return Plural(
            name=name,
            branches=branches,
            kind="plural" if arg_type == "plural" else "selectordinal",
        )


def parse_message(text: str) -> list[Node]:
    """Parse *text* into an AST.  Raises :class:`ICUError` on failure."""
    if not isinstance(text, str):
        raise ICUError("文案必须是字符串")
    return _Parser(text).parse()


def safe_parse(text: str) -> tuple[list[Node] | None, list[dict[str, Any]]]:
    """Parse without raising; returns ``(ast, errors)``."""
    try:
        return parse_message(text), []
    except ICUError as exc:
        return None, [exc.to_dict()]


# --------------------------------------------------------------------- # support
def _mark_hashes(nodes: list[Node], plural_name: str) -> None:
    """Replace literal ``#`` text tokens inside a plural branch with Hash nodes.

    Inner plural branches already had their own ``#`` converted while their
    own style was parsed, so walking all text nodes here is safe.
    """
    for idx, node in enumerate(nodes):
        if isinstance(node, Text) and "#" in node.value:
            pieces: list[Node] = []
            parts = node.value.split("#")
            for j, part in enumerate(parts):
                if part:
                    pieces.append(Text(part))
                if j < len(parts) - 1:
                    pieces.append(Hash(plural_name))
            nodes[idx:idx + 1] = pieces
        elif isinstance(node, Select):
            for _, body in node.options:
                _mark_hashes(body, plural_name)
        elif isinstance(node, Plural):
            for _, body, _ in node.branches:
                _mark_hashes(body, plural_name)


def iter_nodes(nodes: list[Node]):
    for node in nodes:
        yield node
        if isinstance(node, Select):
            for _, body in node.options:
                yield from iter_nodes(body)
        elif isinstance(node, Plural):
            for _, body, _ in node.branches:
                yield from iter_nodes(body)


def iter_selects(nodes: list[Node]) -> list[Select]:
    return [n for n in iter_nodes(nodes) if isinstance(n, Select)]


def iter_plurals(nodes: list[Node]) -> list[Plural]:
    return [n for n in iter_nodes(nodes) if isinstance(n, Plural)]


def placeholder_names(nodes: list[Node]) -> list[str]:
    """Ordered unique ordinary placeholder names (Hash excluded)."""
    seen: set[str] = set()
    out: list[str] = []
    for node in iter_nodes(nodes):
        if isinstance(node, Placeholder) and node.name not in seen:
            seen.add(node.name)
            out.append(node.name)
    return out


def serialize_resolved(nodes: list[Node]) -> str:
    """Canonical template serialization of a flattened/resolved node list."""
    parts: list[str] = []
    for node in nodes:
        if isinstance(node, Text):
            parts.append(node.value)
        elif isinstance(node, Hash):
            parts.append("#")
        elif isinstance(node, Placeholder):
            parts.append("{" + node.name + "}")
        else:  # pragma: no cover - resolved lists are flat
            raise ICUError("内部错误：序列化时遇到未解析的分支节点")
    return "".join(parts)
