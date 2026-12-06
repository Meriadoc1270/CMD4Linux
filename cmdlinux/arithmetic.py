"""Integer expressions used by SET /A."""

import ast
import operator
import re

from .syntax import CommandError


def int32(value):
    return ((value + 2**31) % 2**32) - 2**31


def divide(left, right):
    quotient = abs(left) // abs(right)
    return -quotient if (left < 0) != (right < 0) else quotient


OPERATORS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: divide, ast.Mod: lambda a, b: a - divide(a, b) * b,
    ast.LShift: lambda a, b: a << (b & 31), ast.RShift: lambda a, b: a >> (b & 31),
    ast.BitAnd: operator.and_, ast.BitXor: operator.xor, ast.BitOr: operator.or_,
}
UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg, ast.Invert: operator.invert}
ASSIGNMENT = re.compile(r"^([a-zA-Z_]\w*)\s*(<<|>>|[+*/%&|^-])?=(?!=)")
COMPOUND = dict(zip(("+", "-", "*", "/", "%", "<<", ">>", "&", "^", "|"), OPERATORS.values()))


def variable(shell, name):
    value = shell.get_var(name, "0").strip()
    if re.fullmatch(r"[+-]?0[0-7]+", value):
        return int32(int(value, 8))
    try:
        return int32(int(value, 0))
    except ValueError:
        return 0


def evaluate(shell, node):
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return int32(node.value)
    if isinstance(node, ast.Name):
        return variable(shell, node.id)
    if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
        left = evaluate(shell, node.left)
        right = evaluate(shell, node.right)
        return int32(OPERATORS[type(node.op)](left, right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in UNARY:
        return int32(UNARY[type(node.op)](evaluate(shell, node.operand)))
    raise CommandError("Unsupported SET /A expression.")


def calculate(shell, source):
    if not source.strip():
        raise CommandError("SET /A requires an expression.")
    result = 0
    try:
        for expression in source.split(","):
            expression = expression.strip()
            assignment = ASSIGNMENT.match(expression)
            if assignment:
                expression = expression[assignment.end():].strip()
            expression = re.sub(r"\b0([0-7]+)\b", r"0o\1", expression)
            result = evaluate(shell, ast.parse(expression, mode="eval").body)
            if assignment:
                name, operation = assignment.groups()
                if operation:
                    result = int32(COMPOUND[operation](variable(shell, name), result))
                shell.set_var(name, str(result))
    except (SyntaxError, ZeroDivisionError, RecursionError) as error:
        raise CommandError("Invalid SET /A expression: " + str(error)) from None
    return result
