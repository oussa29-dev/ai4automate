"""Feature model loading, configuration validation and presence conditions.

The feature model is written in UVL (Sundermann et al., SPLC 2021) and loaded
with flamapy. Validity of a configuration is decided by a SAT solver
(flamapy's PySAT backend), following the propositional semantics of feature
models (Batory, SPLC 2005; Benavides et al., Inf. Syst. 2010). On top of the
SAT verdict we compute human-readable diagnostics (which tree rule or which
cross-tree constraint is broken), because "invalid" alone is not useful to
the person configuring a domain.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from flamapy.core.models.ast import ASTOperation, Node
from flamapy.metamodels.configuration_metamodel.models import Configuration
from flamapy.metamodels.fm_metamodel.models import Feature
from flamapy.metamodels.fm_metamodel.models import FeatureModel as FlamaFeatureModel
from flamapy.metamodels.fm_metamodel.transformations import UVLReader
from flamapy.metamodels.pysat_metamodel.operations import (
    PySATConfigurationsNumber,
    PySATDeadFeatures,
    PySATSatisfiable,
    PySATSatisfiableConfiguration,
)
from flamapy.metamodels.pysat_metamodel.transformations import FmToPysat


@dataclass
class ValidationResult:
    valid: bool
    features: list[str]  # the completed selection (ancestors added)
    errors: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return self.valid


class FeatureModel:
    def __init__(self, fm: FlamaFeatureModel, source: str = "<memory>") -> None:
        self._fm = fm
        self.source = source
        self._sat = FmToPysat(fm).transform()
        self._features: dict[str, Feature] = {f.name: f for f in fm.get_features()}

    @classmethod
    def load(cls, path: str | Path) -> "FeatureModel":
        return cls(UVLReader(str(path)).transform(), source=str(path))

    # ---- model-level analysis ------------------------------------------------
    @property
    def root(self) -> str:
        return self._fm.root.name

    @property
    def feature_names(self) -> list[str]:
        return list(self._features)

    def is_void(self) -> bool:
        return not PySATSatisfiable().execute(self._sat).get_result()

    def dead_features(self) -> list[str]:
        dead = PySATDeadFeatures().execute(self._sat).get_result()
        return sorted(getattr(f, "name", str(f)) for f in dead)

    def count_configurations(self) -> int:
        return PySATConfigurationsNumber().execute(self._sat).get_result()

    def attributes(self, feature: str) -> dict[str, Any]:
        return {a.name: a.default_value for a in self._features[feature].get_attributes()}

    def constraints(self) -> list[str]:
        return [to_text(c.ast.root) for c in self._fm.get_constraints()]

    # ---- configurations ------------------------------------------------------
    def complete(self, selection: Iterable[str]) -> list[str]:
        """Adds the root and every ancestor of the selected features."""
        chosen = {self.root}
        for name in selection:
            feature = self._features.get(name)
            while feature is not None:
                chosen.add(feature.name)
                feature = feature.get_parent()
        return [name for name in self._features if name in chosen]

    def validate(self, selection: Iterable[str]) -> ValidationResult:
        selection = list(selection)
        unknown = [name for name in selection if name not in self._features]
        if unknown:
            return ValidationResult(False, selection, [f"unknown feature '{n}'" for n in unknown])

        features = self.complete(selection)
        chosen = set(features)
        op = PySATSatisfiableConfiguration()
        op.set_configuration(Configuration({name: name in chosen for name in self._features}))
        valid = op.execute(self._sat).get_result()

        errors = [] if valid else self._diagnose(chosen)
        if not valid and not errors:  # should not happen; keep the SAT verdict authoritative
            errors = ["configuration is not satisfiable"]
        return ValidationResult(valid, features, errors)

    def _diagnose(self, chosen: set[str]) -> list[str]:
        errors = []
        for rel in self._fm.get_relations():
            if rel.parent.name not in chosen:
                continue
            picked = [c.name for c in rel.children if c.name in chosen]
            names = ", ".join(c.name for c in rel.children)
            if rel.is_mandatory() and not picked:
                errors.append(f"'{rel.children[0].name}' is mandatory under '{rel.parent.name}'")
            elif rel.is_alternative() and len(picked) != 1:
                errors.append(f"select exactly one of [{names}] under '{rel.parent.name}' "
                              f"(selected: {picked or 'none'})")
            elif rel.is_or() and not picked:
                errors.append(f"select at least one of [{names}] under '{rel.parent.name}'")
        for constraint in self._fm.get_constraints():
            if not evaluate(constraint.ast.root, chosen):
                errors.append(f"constraint violated: {to_text(constraint.ast.root)}")
        return errors

    # ---- presence conditions -------------------------------------------------
    def check_expression(self, expression: str) -> list[str]:
        """Names used in a presence condition that are not features."""
        node = parse_expression(expression)
        return sorted({n for n in _feature_names(node) if n not in self._features})


# ---------------------------------------------------------------------------
# Propositional expressions: shared evaluator for cross-tree constraints
# (parsed by flamapy) and presence conditions (parsed below).
# ---------------------------------------------------------------------------

def evaluate(node: Node, chosen: set[str]) -> bool:
    op = node.data
    if not isinstance(op, ASTOperation):
        return str(op) in chosen
    if op is ASTOperation.NOT:
        return not evaluate(node.left, chosen)
    left, right = evaluate(node.left, chosen), evaluate(node.right, chosen)
    if op is ASTOperation.AND:
        return left and right
    if op is ASTOperation.OR:
        return left or right
    if op is ASTOperation.XOR:
        return left != right
    if op in (ASTOperation.IMPLIES, ASTOperation.REQUIRES):
        return (not left) or right
    if op is ASTOperation.EXCLUDES:
        return not (left and right)
    if op is ASTOperation.EQUIVALENCE:
        return left == right
    raise ValueError(f"unsupported operator in boolean expression: {op}")


_SYMBOLS = {
    ASTOperation.AND: "&",
    ASTOperation.OR: "|",
    ASTOperation.IMPLIES: "=>",
    ASTOperation.REQUIRES: "=>",
    ASTOperation.EQUIVALENCE: "<=>",
    ASTOperation.XOR: "xor",
    ASTOperation.EXCLUDES: "excludes",
}


def to_text(node: Node, top: bool = True) -> str:
    op = node.data
    if not isinstance(op, ASTOperation):
        return str(op)
    if op is ASTOperation.NOT:
        return "!" + to_text(node.left, top=False)
    text = f"{to_text(node.left, False)} {_SYMBOLS[op]} {to_text(node.right, False)}"
    return text if top else f"({text})"


def _feature_names(node: Node) -> Iterable[str]:
    if not isinstance(node.data, ASTOperation):
        yield str(node.data)
        return
    for child in (node.left, node.right):
        if child is not None:
            yield from _feature_names(child)


_TOKEN = re.compile(r"\s*(<=>|=>|[!&|()]|[A-Za-z_][\w]*)")
_BINARY = [  # lowest precedence first, as in UVL
    ("<=>", ASTOperation.EQUIVALENCE),
    ("=>", ASTOperation.IMPLIES),
    ("|", ASTOperation.OR),
    ("&", ASTOperation.AND),
]


def parse_expression(text: str) -> Node:
    """Parses a UVL-style boolean expression: names, !, &, |, =>, <=>, ()."""
    tokens: list[str] = []
    pos = 0
    text = text.strip()
    while pos < len(text):
        match = _TOKEN.match(text, pos)
        if not match:
            raise ValueError(f"cannot parse expression '{text}' at '{text[pos:]}'")
        tokens.append(match.group(1))
        pos = match.end()

    def parse(level: int, i: int) -> tuple[Node, int]:
        if level == len(_BINARY):
            return unary(i)
        symbol, op = _BINARY[level]
        left, i = parse(level + 1, i)
        while i < len(tokens) and tokens[i] == symbol:
            right, i = parse(level + 1 if op is not ASTOperation.IMPLIES else level, i + 1)
            left = Node(op, left, right)
            if op is ASTOperation.IMPLIES:  # right-associative
                break
        return left, i

    def unary(i: int) -> tuple[Node, int]:
        if i >= len(tokens):
            raise ValueError(f"unexpected end of expression '{text}'")
        token = tokens[i]
        if token == "!":
            operand, i = unary(i + 1)
            return Node(ASTOperation.NOT, operand), i
        if token == "(":
            node, i = parse(0, i + 1)
            if i >= len(tokens) or tokens[i] != ")":
                raise ValueError(f"missing ')' in expression '{text}'")
            return node, i + 1
        if token in {")", "&", "|", "=>", "<=>"}:
            raise ValueError(f"unexpected '{token}' in expression '{text}'")
        return Node(token), i + 1

    node, end = parse(0, 0)
    if end != len(tokens):
        raise ValueError(f"unexpected '{tokens[end]}' in expression '{text}'")
    return node


def holds(expression: str | None, chosen: set[str]) -> bool:
    """True when a presence condition holds (no condition means always present)."""
    return expression is None or evaluate(parse_expression(expression), chosen)
