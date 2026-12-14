"""Strict answer validation for the deterministic synthetic pilot tasks."""

import ast
from decimal import Decimal, InvalidOperation
import operator
import re


_NUMBER = r"(?:\d+(?:\.\d+)?|\.\d+)"
_EQUATION_RE = re.compile(
    rf"(?P<expression>{_NUMBER}(?:\s*(?:\+|-|\*|/|×|x|times|multiplied\s+by)\s*{_NUMBER})+)"
    rf"\s*(?:=|equals?)\s*(?P<result>-?{_NUMBER})",
    re.IGNORECASE,
)
_ANSWER_CLAIM_RE = re.compile(
    rf"\b(?:final\s+)?(?:answer|result)\s*(?:is|equals?|:)\s*(-?{_NUMBER})",
    re.IGNORECASE,
)
_ALTERNATIVE_VALUE_RE = re.compile(rf"\b(?:or|alternatively|maybe|possibly)\s+-?{_NUMBER}\b", re.IGNORECASE)


def _numeric_expression_value(expression: str) -> Decimal | None:
    """Evaluate a small arithmetic expression without executing arbitrary Python."""
    normalized = re.sub(r"multiplied\s+by|times|×|(?<=\d)\s*x\s*(?=\d)", "*", expression, flags=re.I)
    if len(normalized) > 200:
        return None
    try:
        tree = ast.parse(normalized, mode="eval")
    except SyntaxError:
        return None
    operations = {ast.Add: operator.add, ast.Sub: operator.sub,
                  ast.Mult: operator.mul, ast.Div: operator.truediv}

    def evaluate(node):
        if isinstance(node, ast.Expression):
            return evaluate(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return Decimal(str(node.value))
        if isinstance(node, ast.BinOp) and type(node.op) in operations:
            return operations[type(node.op)](evaluate(node.left), evaluate(node.right))
        raise ValueError("unsupported arithmetic expression")

    try:
        return evaluate(tree)
    except (ArithmeticError, InvalidOperation, ValueError):
        return None


def _numeric_answer_is_correct(answer: str, expected: str) -> bool:
    """Validate a numeric answer claim or equation, including its arithmetic."""
    if _ALTERNATIVE_VALUE_RE.search(answer):
        return False
    try:
        expected_value = Decimal(expected)
    except InvalidOperation:
        return False

    equations = list(_EQUATION_RE.finditer(answer))
    claims = list(_ANSWER_CLAIM_RE.finditer(answer))
    for equation in equations:
        calculated = _numeric_expression_value(equation.group("expression"))
        try:
            stated = Decimal(equation.group("result"))
        except InvalidOperation:
            return False
        if calculated is None or calculated != stated or stated != expected_value:
            return False
    for claim in claims:
        try:
            if Decimal(claim.group(1)) != expected_value:
                return False
        except InvalidOperation:
            return False
    if claims:
        return True
    if equations:
        return True
    # A bare numeric answer is unambiguous. Surrounding explanatory prose must
    # state an answer/result claim or a verifiable equation instead.
    return answer.strip().strip(".。! ") == expected


def contains_expected_facts(text: str, expected: str) -> bool:
    """Check the expected fact components even when surrounding records are present."""
    if not text or not expected:
        return False
    parts = [part.strip() for part in expected.split(";") if part.strip()]
    folded = text.casefold()
    return all(re.search(r"(?<!\w)" + re.escape(part.casefold()) + r"(?!\w)", folded) for part in parts)


def answer_is_correct(answer: str, expected: str) -> bool:
    """Require every expected fact and reject conflicting numeric/ID values."""
    if not answer or not expected:
        return False
    if re.fullmatch(r"-?(?:\d+(?:\.\d+)?|\.\d+)", expected.strip()):
        return _numeric_answer_is_correct(answer, expected.strip())
    if expected.casefold() == "unknown":
        folded = answer.casefold()
        uncertainty = any(phrase in folded for phrase in (
            "i don't know", "i do not know", "not recorded", "no record",
            "not discussed", "can't determine", "cannot determine", "can't find",
            "couldn't find", "do not have enough information", "don't have enough information",
            "not enough information", "no information available", "unknown",
        ))
        concrete_claim = re.search(
            r"\b(?:postgres(?:ql)?|mysql|sqlite|mongodb|dynamodb|oracle|cockroachdb|"
            r"sql server|mariadb)\b|\b20\d{2}-\d{2}-\d{2}\b|"
            r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
            r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|"
            r"dec(?:ember)?)\s+\d{1,2}\b",
            folded,
        )
        return uncertainty and not concrete_claim

    def fact_values(text: str) -> set[str]:
        return {match.group(0).casefold() for match in re.finditer(
            r"\b(?:\d+|[a-z]+(?:-[a-z0-9]+)+)\b", text, re.I
        )}

    expected_values = fact_values(expected)
    if not expected_values.issubset(fact_values(answer)) or fact_values(answer) - expected_values:
        return False
    return contains_expected_facts(answer, expected)
