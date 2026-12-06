"""Tokenization and command boundaries for CMD syntax."""

from dataclasses import dataclass
from typing import List, Sequence, Tuple


class CommandError(Exception):
    """An error that should be reported at the command prompt."""


class IncompleteCommand(CommandError):
    """A command that can be completed on another input line."""

    def __init__(self, message, *, continued=False):
        super().__init__(message)
        self.continued = continued


@dataclass(frozen=True)
class Token:
    kind: str
    raw: str
    value: str
    gap: str = ""


def tokenize(line: str) -> List[Token]:
    tokens = []
    gap = raw = value = ""
    quoted = False

    def flush_word():
        nonlocal gap, raw, value
        if raw:
            tokens.append(Token("word", raw, value, gap))
            gap = raw = value = ""

    i = 0
    while i < len(line):
        char = line[i]
        next_char = line[i + 1:i + 2]
        if char == "^" and not quoted:
            if not next_char:
                raise IncompleteCommand("Expected a character after ^.", continued=True)
            raw += "^" + next_char
            value += next_char
            i += 2
            continue
        if char == '"':
            quoted = not quoted
            raw += char
        elif not quoted and char in " \t\r":
            flush_word()
            gap += char
        elif not quoted and char in "<>":
            fd = raw if raw in ("0", "1", "2") else ""
            if fd:
                raw = value = ""
            flush_word()
            operator = char
            if char == ">" and next_char == ">":
                operator = ">>"
                i += 1
            target = ""
            if line[i + 1:i + 2] == "&":
                target = line[i + 2:i + 3]
                if target not in ("0", "1", "2"):
                    raise CommandError("Expected a stream number after >& or <&.")
                i += 2
            fd = fd or ("0" if char == "<" else "1")
            tokens.append(Token("redirect", fd + operator, target, gap))
            gap = ""
        elif not quoted and char in "&|()\n":
            if char == "(" and raw.lstrip("@").lower() == "echo":
                raw += char
                value += char
            else:
                flush_word()
                operator = "&" if char == "\n" else char
                if char in "&|" and next_char == char:
                    operator += char
                    i += 1
                tokens.append(Token(operator, operator, operator, gap))
                gap = ""
        else:
            raw += char
            value += char
        i += 1
    flush_word()
    return tokens


def render(tokens: Sequence[Token]) -> str:
    def spelling(token):
        if token.kind == "redirect":
            return token.raw + ("&" + token.value if token.value else "")
        return token.raw

    return "".join(
        (token.gap if index else "") + spelling(token)
        for index, token in enumerate(tokens)
    )


def split_at_top(
    tokens: Sequence[Token], operators: Tuple[str, ...]
) -> List[Tuple[str, Sequence[Token]]]:
    parts = []
    depth = start = 0
    previous = ""
    for index, token in enumerate(tokens):
        if token.kind == "(":
            depth += 1
        elif token.kind == ")":
            depth -= 1
            if depth < 0:
                raise CommandError("Unexpected ).")
        elif depth == 0 and token.kind in operators:
            parts.append((previous, tokens[start:index]))
            previous = token.kind
            start = index + 1
    if depth:
        raise IncompleteCommand("Expected a closing ).")
    parts.append((previous, tokens[start:]))
    return parts


def group_end(tokens: Sequence[Token], start: int = 0) -> int:
    depth = 0
    for index in range(start, len(tokens)):
        if tokens[index].kind == "(":
            depth += 1
        elif tokens[index].kind == ")":
            depth -= 1
            if depth == 0:
                return index
    raise IncompleteCommand("Expected a closing ).")
