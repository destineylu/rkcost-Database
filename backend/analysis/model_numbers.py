"""Checks that the numbers a model writes come from the evidence or from arithmetic it shows.

The model may reason freely over full data, but a price or amount it states must be one the
program can find: a source price, a statistic, a program result, a stated quantity, or the
result of a calculation the model wrote out and the program recomputed.
"""
import ast
import operator
import re
from decimal import Decimal, InvalidOperation

NUMBER = re.compile(r'\d+(?:\.\d+)?')
OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def as_decimal(text):
    try:
        return Decimal(str(text).replace(',', '')).normalize()
    except (InvalidOperation, ValueError):
        return None


def allowed_set(values):
    """Normalized decimals, so 325, 325.0 and 325.00 are the same number."""
    output = set()
    for value in values:
        number = as_decimal(value)
        if number is not None:
            output.add(number)
    return output


def evaluate(expression):
    """Value of + - × ÷ arithmetic on plain numbers; None for anything else."""
    # Notes such as "（低端）" go; arithmetic brackets such as "(18.00 + 57.33)" stay.
    text = re.sub(r'（[^）]*）|\([^()]*[^\d.\s+\-*/×÷()][^()]*\)|元|/㎡|㎡|m²|套|个', '', str(expression))
    text = text.replace('×', '*').replace('÷', '/').replace('，', '').replace(',', '').strip()
    if not text or len(text) > 200 or not re.fullmatch(r'[\d.\s+\-*/()]+', text):
        return None

    def walk(node):
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return Decimal(str(node.value))
        if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
            left, right = walk(node.left), walk(node.right)
            if left is None or right is None or (isinstance(node.op, ast.Div) and right == 0):
                return None
            return OPERATORS[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            inner = walk(node.operand)
            return -inner if inner is not None else None
        return None
    try:
        return walk(ast.parse(text, mode='eval'))
    except (SyntaxError, ValueError, ArithmeticError):
        return None


def check_calculations(calculations, allowed):
    """Each written calculation recomputed; the inputs must be known numbers."""
    output, results = [], set()
    for raw in calculations if isinstance(calculations, list) else []:
        if not isinstance(raw, dict):
            continue
        expression, stated = str(raw.get('expression') or '')[:200], str(raw.get('result') or '')[:80]
        # Results arrive as "1301.00 元（拆除吊顶）"; the first number is the claim.
        found = NUMBER.search(stated.replace(',', ''))
        value, claimed = evaluate(expression), as_decimal(found[0]) if found else None
        if value is None and re.search(r'[A-Za-z一-龥]', re.sub(r'元|㎡|套|个', '', expression)) and claimed is None:
            # "Q × 26.02" with the quantity still open is a method, not a figure.
            output.append({'expression': expression, 'result': stated, 'ok': None, 'note': '算法，工程量确认后计算'})
            continue
        inputs = {as_decimal(n) for n in NUMBER.findall(expression)}
        known_inputs = all(n in allowed or n in results for n in inputs)
        right = value is not None and claimed is not None and abs(value - claimed) <= max(Decimal('0.01'), abs(value) * Decimal('0.0005'))
        output.append({'expression': expression, 'result': stated, 'ok': bool(right and known_inputs),
                       'note': '' if right and known_inputs else ('计算结果不符' if not right else '算式用了证据外的数字')})
        if right and known_inputs:
            results.add(claimed)
    return output, results


def unverified(text, allowed):
    """Numbers in a text that the program cannot trace."""
    return [n for n in dict.fromkeys(NUMBER.findall(str(text or ''))) if as_decimal(n) not in allowed]
