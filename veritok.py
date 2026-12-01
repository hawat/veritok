#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 Piotr Kostrzewa
"""VeriTok — Static Validator, SSA Virtual Machine, and @py.* Bridge.

Single-file Python 3.11+ implementation using only the Python standard library.

Copyright (c) 2026 Piotr Kostrzewa, original author of the VeriTok language.
Released under the MIT License (see LICENSE); this notice must be kept in
copies and derivative works.
"""

from __future__ import annotations

import difflib
import hashlib
import inspect
import json
import math
import re
import sys
import time
import types
from contextvars import ContextVar
from collections.abc import Mapping
from dataclasses import dataclass, field, fields as dataclass_fields
from pathlib import Path
from typing import Any, Callable, Union, get_args, get_origin, get_type_hints

__all__ = [
    # Errors
    "VeriTokError",
    "VeriTokValidationError",
    "VeriTokSyntaxError",
    "LineNumberError",
    "RegisterError",
    "TypeValidationError",
    "EffectViolationError",
    "ManifestError",
    "SignatureHashError",
    "VeriTokRuntimeError",
    "TypeContractError",
    "ResourceLimitError",
    "ExecutionPolicy",
    "ExecutionContext",
    "ArgumentRule",
    "ContractValidationError",
    "DependencyLock",
    "CompiledPlan",
    "PolicyValidationError",
    "PolicyViolationError",
    # Types
    "VeriType",
    "PrimType",
    "ListType",
    "DictType",
    "OptType",
    "ResType",
    "parse_type",
    "is_type_compatible",
    "runtime_type_matches",
    "TYPE_I",
    "TYPE_F",
    "TYPE_S",
    "TYPE_B",
    "TYPE_V",
    "TYPE_OBJ",
    "TYPE_RES",
    # Effects
    "parse_effects",
    "format_effects",
    "VALID_EFFECTS",
    # Values
    "Ok",
    "Err",
    "ResultValue",
    # Manifest and bridge
    "Manifest",
    "ManifestEntry",
    "PyBridge",
    "canonical_signature",
    "compute_signature_hash",
    "python_annotation_to_veritype",
    # Front end
    "parse_program",
    "parse_program_collecting",
    "Program",
    "FunctionDef",
    "Instruction",
    "BIN_OPS",
    "BUILTIN_OPS",
    # Phases
    "StaticValidator",
    "VeriTokVM",
    "VeriTokInterpreter",
    # CLI
    "main",
    "__version__",
]

__version__ = "0.3.0"
"""Language/contract version.

0.2.0 changed two things that invalidate programs and prompts written for 0.1:
SSA line labels must carry a leading zero, and the 4-char API signature hash is
taken over the effect set as well.

0.3.0 adds the builtin opcode library (BUILTIN_OPS), the logical operators
`& | !`, multi-parameter lambdas, exponent/bare-dot float literals and keyword
arguments to `@ns.func` calls. Keyword arguments join the signature hash, so
callables with optional parameters get a new token.
"""


# ============================================================================
# Exceptions
# ============================================================================


class VeriTokError(Exception):
    """Base exception for all VeriTok errors.

    Besides the message, an error can carry the location it was raised at, the
    offending source line and a suggested fix. `render()` turns that into a
    block a human or a model can act on; `to_dict()` turns it into a payload a
    repair loop can branch on without parsing prose.
    """

    def __init__(
        self,
        message: str,
        *,
        function: str | None = None,
        line_label: str | None = None,
        source_line: int | None = None,
        raw: str | None = None,
        span: tuple[int, int] | None = None,
        hint: str | None = None,
        code: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.function = function
        self.line_label = line_label
        self.source_line = source_line
        self.raw = raw
        self.span = span
        self.hint = hint
        codes = {"VeriTokValidationError": "VT_VALIDATION", "VeriTokSyntaxError": "VT_SYNTAX",
                 "LineNumberError": "VT_LINE_NUMBER", "RegisterError": "VT_REGISTER",
                 "TypeValidationError": "VT_TYPE", "EffectViolationError": "VT_EFFECT",
                 "ManifestError": "VT_UNKNOWN_TOOL", "SignatureHashError": "VT_SIGNATURE_HASH",
                 "VeriTokRuntimeError": "VT_RUNTIME", "TypeContractError": "VT_RUNTIME_TYPE",
                 "ResourceLimitError": "VT_RESOURCE_LIMIT", "PolicyValidationError": "VT_POLICY_DENIED",
                 "PolicyViolationError": "VT_POLICY_RUNTIME", "ContractValidationError": "VT_CONTRACT"}
        self.code = code or next((codes[c.__name__] for c in type(self).__mro__ if c.__name__ in codes), "VT_ERROR")
        self.details = dict(details or {})

    def locate(
        self,
        *,
        function: str | None = None,
        instruction: Instruction | None = None,
    ) -> VeriTokError:
        """Attach location info that the raise site did not know about."""
        if function is not None and self.function is None:
            self.function = function
        if instruction is not None and self.line_label is None:
            self.line_label = instruction.line_label
            self.source_line = instruction.source_line
            self.raw = instruction.raw
            self.span = instruction.body_span
        return self

    @property
    def kind(self) -> str:
        return type(self).__name__

    @property
    def phase(self) -> int:
        return 1 if isinstance(self, VeriTokValidationError) else 2

    def to_dict(self) -> dict[str, Any]:
        """Machine-readable payload for a self-repair loop."""
        return {
            "kind": self.kind,
            "code": self.code,
            "details": dict(self.details),
            "phase": self.phase,
            "message": self.message,
            "function": self.function,
            "line": self.line_label,
            "source_line": self.source_line,
            "raw": self.raw,
            "hint": self.hint,
        }

    def render(self) -> str:
        """Message, the offending source line with a caret, and the hint."""
        head = self.message
        parts = [head]
        if self.raw:
            gutter = str(self.source_line) if self.source_line is not None else "?"
            pad = " " * len(gutter)
            parts.append(f"  {gutter} | {self.raw}")
            if self.span is not None:
                start, end = self.span
                start = max(0, start)
                width = max(1, end - start)
                parts.append(f"  {pad} | {' ' * start}{'^' * width}")
        if self.hint:
            parts.append(f"  hint: {self.hint}")
        return "\n".join(parts)


class VeriTokValidationError(VeriTokError):
    """Raised during Phase 1 (static validation) before any execution."""


class VeriTokSyntaxError(VeriTokValidationError):
    """Raised on malformed VeriTok syntax."""


class LineNumberError(VeriTokValidationError):
    """Raised when instruction line numbers are non-sequential or invalid."""


class RegisterError(VeriTokValidationError):
    """Raised when referencing future, undefined, or invalid registers."""


class TypeValidationError(VeriTokValidationError):
    """Raised on static type mismatches."""


class EffectViolationError(VeriTokValidationError):
    """Raised when an instruction or call violates declared side effects."""


class ManifestError(VeriTokValidationError):
    """Raised when an external API call is missing from the manifest."""


class SignatureHashError(ManifestError):
    """Raised when a 4-char API signature hash does not match (hallucination check)."""


class VeriTokRuntimeError(VeriTokError):
    """Raised during Phase 2 (VM execution) for unrecoverable runtime faults."""


class TypeContractError(VeriTokRuntimeError):
    """Raised when a runtime value contradicts the statically declared type.

    This is the dynamic half of the `Obj` escape hatch: `Obj` flows into any slot
    statically, so the VM verifies the declared type of every instruction, call
    argument and entry argument instead.
    """


class ResourceLimitError(VeriTokRuntimeError):
    """Raised when a program exceeds the VM step, time or call-depth budget."""


# ============================================================================
# Types System
# ============================================================================


class VeriType:
    """Base class for VeriTok static types."""

    def __str__(self) -> str:
        raise NotImplementedError

    def __repr__(self) -> str:
        return f"VeriType({self})"


@dataclass(frozen=True)
class PrimType(VeriType):
    name: str  # I, F, S, B, V, Obj, Res, _Wildcard, _Null

    def __str__(self) -> str:
        return self.name


@dataclass(frozen=True)
class ListType(VeriType):
    elem: VeriType

    def __str__(self) -> str:
        return f"[{self.elem}]"


@dataclass(frozen=True)
class DictType(VeriType):
    key: VeriType
    val: VeriType

    def __str__(self) -> str:
        return f"{{{self.key}:{self.val}}}"


@dataclass(frozen=True)
class OptType(VeriType):
    inner: VeriType

    def __str__(self) -> str:
        return f"{self.inner}?"


@dataclass(frozen=True)
class ResType(VeriType):
    """Result type. Bare `Res` is sugar for `Res[Obj]`."""

    payload: VeriType

    def __str__(self) -> str:
        return "Res" if self.payload == TYPE_OBJ else f"Res[{self.payload}]"


TYPE_I = PrimType("I")
TYPE_F = PrimType("F")
TYPE_S = PrimType("S")
TYPE_B = PrimType("B")
TYPE_V = PrimType("V")
TYPE_OBJ = PrimType("Obj")
TYPE_NULL = PrimType("_Null")       # Internal type of `~`
TYPE_WILDCARD = PrimType("_Any")    # Internal wildcard for empty [] / {}

TYPE_RES = ResType(TYPE_OBJ)        # Bare `Res` == `Res[Obj]`
TYPE_RES_ANY = ResType(TYPE_WILDCARD)  # Type of `Err(...)`: fits any `Res[T]`

VALID_PRIM_TYPES = {"I", "F", "S", "B", "V", "Obj"}


def _find_top_level_colon(text: str) -> int:
    """Return index of the single depth-0 ':' in text, or -1."""
    depth = 0
    for idx, ch in enumerate(text):
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth < 0:
                return -1
        elif ch == ":" and depth == 0:
            return idx
    return -1


def parse_type(text: str) -> VeriType:
    """Parse a VeriTok type expression (e.g. 'I', '[S]', '{S:I?}', 'Res')."""
    s = text.strip()
    if not s:
        raise VeriTokSyntaxError("Empty type annotation")

    if s.endswith("?"):
        inner_str = s[:-1].strip()
        if not inner_str:
            raise VeriTokSyntaxError(f"Invalid optional type: '{text}'")
        return OptType(parse_type(inner_str))

    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            raise VeriTokSyntaxError(f"Empty list element type in '{text}'")
        return ListType(parse_type(inner))

    if s.startswith("{") and s.endswith("}"):
        inner = s[1:-1].strip()
        colon_idx = _find_top_level_colon(inner)
        if colon_idx <= 0 or colon_idx == len(inner) - 1:
            raise VeriTokSyntaxError(f"Invalid dict type '{text}'; expected {{K:V}}")
        key_t = parse_type(inner[:colon_idx])
        val_t = parse_type(inner[colon_idx + 1 :])
        return DictType(key_t, val_t)

    if s == "Res":
        return TYPE_RES
    if s.startswith("Res[") and s.endswith("]"):
        payload = s[4:-1].strip()
        if not payload:
            raise VeriTokSyntaxError(f"Empty Res payload type in '{text}'")
        return ResType(parse_type(payload))

    if s in VALID_PRIM_TYPES:
        return PrimType(s)

    raise VeriTokSyntaxError(f"Unknown type '{text}'")


def is_type_compatible(actual: VeriType, expected: VeriType) -> bool:
    """Check whether `actual` can flow into a slot expecting `expected`."""
    if actual == expected:
        return True
    if actual == TYPE_WILDCARD or expected == TYPE_WILDCARD:
        return True
    if expected == TYPE_OBJ or actual == TYPE_OBJ:
        return True

    if isinstance(expected, OptType):
        if actual == TYPE_NULL:
            return True
        if isinstance(actual, OptType):
            return is_type_compatible(actual.inner, expected.inner)
        return is_type_compatible(actual, expected.inner)

    if isinstance(actual, ListType) and isinstance(expected, ListType):
        return is_type_compatible(actual.elem, expected.elem)

    if isinstance(actual, DictType) and isinstance(expected, DictType):
        return is_type_compatible(actual.key, expected.key) and is_type_compatible(
            actual.val, expected.val
        )

    if isinstance(actual, ResType) and isinstance(expected, ResType):
        return is_type_compatible(actual.payload, expected.payload)

    return False


class PolicyValidationError(VeriTokValidationError):
    """The program exceeds permissions granted by its host application."""


class PolicyViolationError(VeriTokRuntimeError):
    """A runtime permission or external-call budget was exceeded."""


class ContractValidationError(VeriTokValidationError):
    """A dependency, snapshot or explicit semantic contract is incompatible."""


def _scalar(value: Any) -> bool:
    return value is None or type(value) in (str, bool, int) or (type(value) is float and math.isfinite(value))


def _json_digest(document: Any) -> str:
    return hashlib.sha256(json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                                     allow_nan=False).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ExecutionContext:
    """Trusted host context; never derived from program-supplied tenant claims."""
    tenant_id: str
    attributes: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.tenant_id, str) or not self.tenant_id.strip():
            raise ValueError("tenant_id must be a nonempty string")
        values = dict(self.attributes)
        if any(not isinstance(k, str) or not k or k == "tenant_id" or not _scalar(v) for k, v in values.items()):
            raise ValueError("Context attributes must have nonreserved string keys and finite scalar values")
        object.__setattr__(self, "attributes", types.MappingProxyType(values))

    def value(self, key: str) -> Any:
        return self.tenant_id if key == "tenant_id" else self.attributes[key]

    def to_dict(self) -> dict[str, Any]:
        return {"tenant_id": self.tenant_id, "attributes": dict(self.attributes)}

    @property
    def fingerprint(self) -> str:
        return _json_digest(self.to_dict())


@dataclass(frozen=True)
class ArgumentRule:
    """Constraint on a named parameter or source positional argument, optionally at a JSON path."""
    parameter: str | int
    path: tuple[str | int, ...] = ()
    min_value: int | float | None = None
    max_value: int | float | None = None
    allowed_values: tuple[Any, ...] | None = None
    equals_context: str | None = None

    def __post_init__(self) -> None:
        if not ((type(self.parameter) is int and self.parameter >= 0) or
                (isinstance(self.parameter, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", self.parameter))):
            raise ValueError("Rule parameter must be a parameter name or nonnegative positional index")
        path = tuple(self.path)
        if any(not (isinstance(x, str) and bool(x) or type(x) is int and x >= 0) for x in path):
            raise ValueError("Rule paths contain dictionary keys or nonnegative list indexes")
        for bound in (self.min_value, self.max_value):
            if bound is not None and (type(bound) not in (int, float) or not _scalar(bound)):
                raise ValueError("Rule bounds must be finite numbers")
        if self.min_value is not None and self.max_value is not None and self.min_value > self.max_value:
            raise ValueError("Minimum cannot exceed maximum")
        if self.allowed_values is not None:
            if isinstance(self.allowed_values, (str, bytes)):
                raise ValueError("allowed_values must be a sequence of finite scalars")
            values = tuple(self.allowed_values)
            if any(not _scalar(v) for v in values):
                raise ValueError("allowed_values must contain finite scalars")
            object.__setattr__(self, "allowed_values", values)
        if self.equals_context is not None and (not isinstance(self.equals_context, str) or not self.equals_context):
            raise ValueError("equals_context must name a host context field")
        object.__setattr__(self, "path", path)

    def violation(self, value: Any, context: ExecutionContext | None, *, check_context: bool = True) -> str | None:
        for key in self.path:
            if isinstance(key, str) and isinstance(value, dict) and key in value:
                value = value[key]
            elif type(key) is int and isinstance(value, (list, tuple)) and key < len(value):
                value = value[key]
            else:
                return "Required constrained field is missing"
        if self.min_value is not None or self.max_value is not None:
            if type(value) not in (int, float) or not _scalar(value):
                return "Constrained value must be a finite number (not bool)"
            if self.min_value is not None and value < self.min_value:
                return "Constrained value is below the host minimum"
            if self.max_value is not None and value > self.max_value:
                return "Constrained value exceeds the host maximum"
        if self.allowed_values is not None and not any(type(value) is type(v) and value == v for v in self.allowed_values):
            return "Constrained value is outside the host allowlist"
        if self.equals_context is not None and check_context:
            if context is None:
                return "A trusted execution context is required"
            try:
                expected = context.value(self.equals_context)
            except KeyError:
                return "Required host context field is missing"
            if type(value) is not type(expected) or value != expected:
                return "Constrained value does not match the trusted execution context"
        return None

    def to_dict(self) -> dict[str, Any]:
        return {"parameter": self.parameter, "path": list(self.path), "min_value": self.min_value,
                "max_value": self.max_value,
                "allowed_values": list(self.allowed_values) if self.allowed_values is not None else None,
                "equals_context": self.equals_context}


_POLICY_HINT = "Remove the operation or obtain a new policy from the host application; program annotations cannot grant permissions."


@dataclass(frozen=True)
class ExecutionPolicy:
    """Host-owned permissions. Empty defaults grant no external capabilities.

    Call limits count attempted host calls, including failures, across helpers,
    lambdas, recursion and reentrant executions of the same VM. None is unlimited.
    Argument restrictions are checked against bound effective values, including defaults.
    """

    allowed_tools: frozenset[str] = frozenset()
    allowed_effects: frozenset[str] = frozenset()
    max_calls: int | None = None
    tool_call_limits: Mapping[str, int] = field(default_factory=dict)
    argument_rules: Mapping[str, tuple[ArgumentRule, ...]] = field(default_factory=dict)
    require_context: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.allowed_tools, str) or isinstance(self.allowed_effects, str):
            raise TypeError("Permissions must be sets of names, not strings")
        names = frozenset(self.allowed_tools)
        effects = frozenset(self.allowed_effects)
        if any(not isinstance(n, str) or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*", n) is None for n in names):
            raise ValueError("Tool grants must use qualified names such as 'py.price'")
        if not effects <= {"io", "st", "e"}:
            raise ValueError("Unknown policy effect; use io, st and e (pure is the empty set)")
        limits = dict(self.tool_call_limits)
        if not limits.keys() <= names:
            raise ValueError("Per-tool limits must name granted tools")
        for value in [self.max_calls, *limits.values()]:
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError("Call limits must be nonnegative integers or None")
        if any(value is None for value in limits.values()):
            raise ValueError("Per-tool limits must be integers; omit unlimited tools")
        if type(self.require_context) is not bool:
            raise ValueError("require_context must be a boolean")
        rules = {name: tuple(rule if isinstance(rule, ArgumentRule) else ArgumentRule(**rule) for rule in group)
                 for name, group in self.argument_rules.items()}
        if not rules.keys() <= names:
            raise ValueError("Argument rules must name granted tools")
        object.__setattr__(self, "argument_rules", types.MappingProxyType(rules))
        object.__setattr__(self, "allowed_tools", names)
        object.__setattr__(self, "allowed_effects", effects)
        object.__setattr__(self, "tool_call_limits", types.MappingProxyType(limits))

    def tool_violation(self, name: str, effects: frozenset[str]) -> str | None:
        if name not in self.allowed_tools:
            return f"Tool '{name}' is not granted by the execution policy"
        if not effects <= self.allowed_effects:
            return f"Tool '{name}' exceeds caller-granted effects"
        if self.max_calls == 0 or self.tool_call_limits.get(name) == 0:
            return f"Tool '{name}' has a zero call budget"
        return None

    def to_dict(self) -> dict[str, Any]:
        return {"allowed_tools": sorted(self.allowed_tools),
                "allowed_effects": sorted(self.allowed_effects),
                "max_calls": self.max_calls, "tool_call_limits": dict(self.tool_call_limits),
                "argument_rules": {name: [r.to_dict() for r in rules] for name, rules in self.argument_rules.items()},
                "require_context": self.require_context}


_MISSING = object()


def _constant_expression(expr: Any) -> Any:
    if isinstance(expr, LiteralExpr):
        return expr.value
    if isinstance(expr, ListLitExpr):
        values = [_constant_expression(e) for e in expr.elements]
        return values if all(v is not _MISSING for v in values) else _MISSING
    if isinstance(expr, DictLitExpr):
        values = [(_constant_expression(k), _constant_expression(v)) for k, v in expr.pairs]
        if any(k is _MISSING or v is _MISSING for k, v in values):
            return _MISSING
        try:
            return dict(values)
        except TypeError:
            return _MISSING
    return _MISSING


def _snapshot_constrained_value(value: Any, active: set[int] | None = None) -> Any:
    """Isolate supported containers so authorization and invocation see the same data."""
    if type(value) not in (dict, list, tuple):
        return value
    active = set() if active is None else active
    identity = id(value)
    if identity in active:
        raise PolicyViolationError("Constrained arguments must be acyclic data")
    active.add(identity)
    try:
        if type(value) is dict:
            return {k: _snapshot_constrained_value(v, active) for k, v in value.items()}
        copied = [_snapshot_constrained_value(v, active) for v in value]
        return tuple(copied) if type(value) is tuple else copied
    finally:
        active.remove(identity)


def _rule_input(rule: ArgumentRule, entry: ManifestEntry, args: Any, kwargs: Mapping, bound: Mapping | None = None) -> Any:
    if type(rule.parameter) is int:
        return args[rule.parameter] if rule.parameter < len(args) else _MISSING
    if bound is not None:
        return bound.get(rule.parameter, _MISSING)
    if rule.parameter in kwargs:
        return kwargs[rule.parameter]
    if rule.parameter in entry.parameter_names:
        index = entry.parameter_names.index(rule.parameter)
        return args[index] if index < len(args) else _MISSING
    if rule.parameter in entry.parameter_defaults:
        return _thaw_value(entry.parameter_defaults[rule.parameter])
    return _MISSING


def _static_argument_checks(entry: ManifestEntry, expression: ApiCallExpr, policy: ExecutionPolicy,
                            context: ExecutionContext | None = None) -> None:
    for rule in policy.argument_rules.get(entry.fqname, ()):
        if isinstance(rule.parameter, str):
            known = set(entry.parameter_names) | set(dict(entry.kwarg_types))
            if rule.parameter not in known or rule.parameter == entry.context_parameter:
                raise PolicyValidationError(f"Unknown model argument constrained by policy for '{entry.fqname}'", code="VT_POLICY_CONFIG")
        elif not entry.variadic and rule.parameter >= len(entry.param_types):
            raise PolicyValidationError(f"Unknown positional argument constrained by policy for '{entry.fqname}'", code="VT_POLICY_CONFIG")
        value = _rule_input(rule, entry, expression.args, dict(expression.kwargs))
        if value is _MISSING:
            raise PolicyValidationError(f"Constrained argument is missing for '{entry.fqname}'")
        if isinstance(value, Expr):
            value = _constant_expression(value)
        if value is not _MISSING:
            problem = rule.violation(value, context, check_context=context is not None)
            if problem is not None:
                raise PolicyValidationError(f"{entry.fqname}: {problem}", hint=_POLICY_HINT)


@dataclass
class _PolicyCallBudget:
    total: int = 0
    by_tool: dict[str, int] = field(default_factory=dict)


# ============================================================================
# Runtime type contract (the dynamic half of `Obj`)
# ============================================================================


def runtime_type_matches(value: Any, expected: VeriType) -> bool:
    """Check whether a concrete runtime value inhabits `expected`.

    `I` excludes `bool`; `F` also accepts `int` (PEP 484 numeric tower), since a
    Python callable annotated `-> float` may legitimately return an int.
    Every container element is checked, including nested containers.
    """
    if expected == TYPE_OBJ or expected == TYPE_WILDCARD:
        return True

    if isinstance(expected, OptType):
        return value is None or runtime_type_matches(value, expected.inner)

    if isinstance(expected, ResType):
        if isinstance(value, Err):
            return True
        if isinstance(value, Ok):
            return runtime_type_matches(value.value, expected.payload)
        return False

    if isinstance(expected, ListType):
        if not isinstance(value, list):
            return False
        return all(
            runtime_type_matches(item, expected.elem)
            for item in value
        )

    if isinstance(expected, DictType):
        if not isinstance(value, dict):
            return False
        for k, v in value.items():
            if not runtime_type_matches(k, expected.key):
                return False
            if not runtime_type_matches(v, expected.val):
                return False
        return True

    name = expected.name if isinstance(expected, PrimType) else ""
    if name == "I":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "F":
        return isinstance(value, float) or (
            isinstance(value, int) and not isinstance(value, bool)
        )
    if name == "S":
        return isinstance(value, str)
    if name == "B":
        return isinstance(value, bool)
    if name == "V":
        return value is None
    if name == "_Null":
        return value is None
    return True


def describe_value(value: Any, limit: int = 60) -> str:
    """Short, safe repr of a runtime value for error messages."""
    text = repr(value)
    if len(text) > limit:
        text = text[: limit - 3] + "..."
    return f"{type(value).__name__} {text}"


# ============================================================================
# Side Effects System
# ============================================================================


VALID_EFFECTS = {"p", "e", "io", "st"}
EFFECT_ORDER = ("io", "st", "e")


def parse_effects(text: str) -> frozenset[str]:
    """Parse effect string such as '!p', '!e', '!io!e' into canonical effect set.

    '!p' represents the empty set of side effects.
    """
    s = text.strip()
    if not s.startswith("!"):
        raise VeriTokSyntaxError(f"Effect annotation must start with '!': '{text}'")
    parts = [p for p in s.split("!") if p]
    if not parts:
        raise VeriTokSyntaxError(f"Empty effect annotation: '{text}'")
    for p in parts:
        if p not in VALID_EFFECTS:
            raise VeriTokSyntaxError(f"Unknown effect '!{p}' in '{text}'")
    eff_set = set(parts)
    if "p" in eff_set:
        if len(eff_set) > 1:
            raise VeriTokSyntaxError(
                f"Pure effect '!p' cannot be combined with other effects in '{text}'"
            )
        return frozenset()
    return frozenset(eff_set)


def format_effects(effects: frozenset[str]) -> str:
    """Format canonical effect set back to VeriTok notation."""
    if not effects:
        return "!p"
    ordered = [e for e in EFFECT_ORDER if e in effects]
    extras = sorted(e for e in effects if e not in EFFECT_ORDER)
    return "".join(f"!{e}" for e in (*ordered, *extras))


# ============================================================================
# Runtime Result Values (Res: Ok / Err)
# ============================================================================


@dataclass(frozen=True)
class Ok:
    """Success variant of VeriTok Res."""

    value: Any

    def __repr__(self) -> str:
        return f"Ok({self.value!r})"


@dataclass(frozen=True)
class Err:
    """Error variant of VeriTok Res."""

    error: str

    def __repr__(self) -> str:
        return f"Err({self.error!r})"


ResultValue = Union[Ok, Err]


# ============================================================================
# External API Manifest & @py.* Bridge
# ============================================================================


def canonical_signature(
    namespace: str,
    name: str,
    param_types: tuple[VeriType, ...],
    return_type: VeriType,
    effects: frozenset[str],
    variadic: bool = False,
    kwarg_types: tuple[tuple[str, VeriType], ...] = (),
) -> str:
    """Build the canonical signature string that the 4-char hash is taken over.

    The effect set is part of the signature: if a function's trust level changes,
    its call token changes too, so a stale prompt fails loudly instead of running
    under an effect contract that no longer holds. The docstring is NOT part of
    it -- editing prose must not invalidate working programs.
    """
    parts = [str(t) for t in param_types]
    if variadic:
        parts.append("...")
    parts.extend(f"{kw}?={t}" for kw, t in kwarg_types)
    return f"{namespace}.{name}({','.join(parts)})->{return_type}{format_effects(effects)}"


def compute_signature_hash(
    namespace: str,
    name: str,
    param_types: tuple[VeriType, ...],
    return_type: VeriType,
    effects: frozenset[str],
    variadic: bool = False,
    kwarg_types: tuple[tuple[str, VeriType], ...] = (),
) -> str:
    """Compute deterministic 4-hex-char SHA-256 hash of an external API signature."""
    sig = canonical_signature(
        namespace, name, param_types, return_type, effects, variadic, kwarg_types
    )
    return hashlib.sha256(sig.encode("utf-8")).hexdigest()[:4]


@dataclass(frozen=True)
class _FrozenValue:
    kind: str
    items: tuple


@dataclass(frozen=True)
class _OpaqueDefault:
    value: Any = field(repr=False)


def _freeze_value(value: Any) -> Any:
    if _scalar(value):
        return value
    if type(value) in (list, tuple):
        return _FrozenValue("list" if type(value) is list else "tuple", tuple(_freeze_value(v) for v in value))
    if type(value) is dict and all(isinstance(k, str) for k in value):
        return _FrozenValue("dict", tuple((k, _freeze_value(v)) for k, v in value.items()))
    raise ValueError("Defaults must be finite scalars, lists, tuples or dictionaries with string keys")


def _thaw_value(value: Any) -> Any:
    if isinstance(value, _OpaqueDefault):
        return value.value
    if not isinstance(value, _FrozenValue):
        return value
    if value.kind == "dict":
        return {k: _thaw_value(v) for k, v in value.items}
    items = [_thaw_value(v) for v in value.items]
    return tuple(items) if value.kind == "tuple" else items


def _typed_value(value: Any) -> Any:
    if isinstance(value, _OpaqueDefault):
        raise ContractValidationError("Compiled contracts require serializable defaults; wrap this tool with explicit supported parameters")
    if isinstance(value, _FrozenValue):
        return {"type": value.kind, "items": [[k, _typed_value(v)] for k, v in value.items]
                if value.kind == "dict" else [_typed_value(v) for v in value.items]}
    return {"type": type(value).__name__, "value": value}


@dataclass(frozen=True)
class ManifestEntry:
    """Metadata and callable binding for an external API function."""

    namespace: str
    name: str
    param_types: tuple[VeriType, ...]
    return_type: VeriType
    effects: frozenset[str]
    callable_fn: Callable[..., Any]
    sig_hash: str
    kwarg_types: tuple[tuple[str, VeriType], ...] = ()
    variadic: bool = False
    wrap_result: bool = True
    doc: str | None = None
    behavior_version: str = "1"
    context_parameter: str | None = None
    parameter_names: tuple[str, ...] = field(init=False, default=())
    parameter_defaults: Mapping[str, Any] = field(init=False, repr=False, default_factory=dict)
    binding_signature: inspect.Signature | None = field(init=False, repr=False, compare=False, default=None)
    required_keywords: tuple[str, ...] = field(init=False, default=())

    def __post_init__(self) -> None:
        object.__setattr__(self, "param_types", tuple(self.param_types))
        object.__setattr__(self, "kwarg_types", tuple(tuple(pair) for pair in self.kwarg_types))
        object.__setattr__(self, "effects", frozenset(self.effects))
        if not isinstance(self.behavior_version, str) or not self.behavior_version.strip():
            raise ValueError("behavior_version must be an explicit nonempty string")
        try:
            signature = inspect.signature(self.callable_fn)
        except (ValueError, TypeError):
            signature = None
        defaults = {}
        names = []
        required = []
        if self.context_parameter is not None:
            if signature is None or self.context_parameter not in signature.parameters or signature.parameters[self.context_parameter].kind != inspect.Parameter.KEYWORD_ONLY:
                raise ValueError("context_parameter must name an inspectable keyword-only host parameter")
            if self.context_parameter in dict(self.kwarg_types):
                raise ValueError("The injected context parameter must not be model-visible")
        if signature is not None:
            for parameter in signature.parameters.values():
                if parameter.name == self.context_parameter:
                    continue
                if parameter.default is not inspect.Parameter.empty:
                    try:
                        defaults[parameter.name] = _freeze_value(parameter.default)
                    except (ValueError, RecursionError):
                        defaults[parameter.name] = _OpaqueDefault(parameter.default)
                elif parameter.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD):
                    names.append(parameter.name)
                elif parameter.kind == inspect.Parameter.KEYWORD_ONLY:
                    required.append(parameter.name)
            # Keep immutable binding structure without references to live mutable Python defaults.
            signature = signature.replace(parameters=[p.replace(default=inspect.Parameter.empty)
                                                      for p in signature.parameters.values()])
        object.__setattr__(self, "binding_signature", signature)
        object.__setattr__(self, "parameter_names", tuple(names))
        object.__setattr__(self, "parameter_defaults", types.MappingProxyType(defaults))
        object.__setattr__(self, "required_keywords", tuple(required))

    def default_values(self) -> dict[str, Any]:
        return {name: _thaw_value(value) for name, value in self.parameter_defaults.items()}

    def contract_document(self) -> dict[str, Any]:
        return {"schema": 1, "signature": canonical_signature(self.namespace, self.name, self.param_types,
                    self.return_type, self.effects, self.variadic, self.kwarg_types),
                "behavior_version": self.behavior_version, "wrap_result": self.wrap_result,
                "context_parameter": self.context_parameter,
                "parameters": [[p.name, p.kind.name] for p in self.binding_signature.parameters.values()]
                              if self.binding_signature is not None else None,
                "required_keywords": list(self.required_keywords),
                "defaults": {name: _typed_value(value) for name, value in self.parameter_defaults.items()}}

    @property
    def contract_digest(self) -> str:
        return _json_digest(self.contract_document())

    def bind_call(self, args: list[Any], kwargs: dict[str, Any], context: ExecutionContext | None) -> tuple[tuple, dict, dict]:
        if self.context_parameter is not None and self.context_parameter in kwargs:
            raise PolicyViolationError("Program cannot supply the trusted context parameter")
        if (not self.variadic and len(args) != len(self.param_types)) or (self.variadic and len(args) < max(0, len(self.param_types) - 1)):
            raise TypeContractError(f"Invalid argument count for '{self.fqname}'")
        if not kwargs.keys() <= dict(self.kwarg_types).keys():
            raise TypeContractError(f"Unknown model-supplied keyword for '{self.fqname}'")
        for index, value in enumerate(args):
            expected = self.param_types[min(index, len(self.param_types) - 1)] if self.param_types else TYPE_OBJ
            if not runtime_type_matches(value, expected):
                raise TypeContractError(f"Argument {index} of '{self.fqname}' contradicts its declared type")
        for name, value in kwargs.items():
            if not runtime_type_matches(value, dict(self.kwarg_types)[name]):
                raise TypeContractError(f"Keyword '{name}' of '{self.fqname}' contradicts its declared type")
        supplied = dict(kwargs)
        if self.context_parameter is not None:
            if context is None:
                raise PolicyViolationError("Tool requires a trusted execution context")
            supplied[self.context_parameter] = context
        if self.binding_signature is None:
            values = {name: value for name, value in zip(self.parameter_names, args)}
            values.update(supplied)
            return tuple(args), supplied, values
        defaults = self.default_values()
        signature = self.binding_signature.replace(parameters=[
            p.replace(default=defaults[p.name]) if p.name in defaults else p
            for p in self.binding_signature.parameters.values()])
        try:
            bound = signature.bind(*args, **supplied)
        except TypeError as exc:
            raise TypeContractError(f"Cannot bind arguments for '{self.fqname}': {exc}") from exc
        bound.apply_defaults()
        for name, expected in self.kwarg_types:
            if name in bound.arguments and not runtime_type_matches(bound.arguments[name], expected):
                raise TypeContractError(f"Effective keyword '{name}' of '{self.fqname}' contradicts its declared type")
        return bound.args, bound.kwargs, dict(bound.arguments)

    @property
    def fqname(self) -> str:
        return f"{self.namespace}.{self.name}"

    @property
    def call_ref(self) -> str:
        return f"@{self.namespace}.{self.name}#{self.sig_hash}"

    @property
    def signature(self) -> str:
        """Human/LLM-facing signature line, without the docstring."""
        rendered = [str(t) for t in self.param_types]
        if self.variadic:
            rendered.append("...")
        rendered.extend(f"{kw}{'' if kw in self.required_keywords else '?'}={t}" for kw, t in self.kwarg_types)
        params = ", ".join(rendered)
        return (
            f"{self.call_ref} ({params}) -> {self.return_type} "
            f"{format_effects(self.effects)}"
        )


class Manifest:
    """Registry of verified external API signatures."""

    def __init__(self) -> None:
        self._entries: dict[tuple[str, str], ManifestEntry] = {}

    def add_entry(self, entry: ManifestEntry) -> ManifestEntry:
        self._entries[(entry.namespace, entry.name)] = entry
        return entry

    def get(self, namespace: str, name: str) -> ManifestEntry | None:
        return self._entries.get((namespace, name))

    def ref(self, name: str, namespace: str = "py") -> str:
        """Return '@namespace.name#hash' for a registered function."""
        entry = self.get(namespace, name)
        if entry is None:
            raise KeyError(f"External function '{namespace}.{name}' not in manifest")
        return entry.call_ref

    def hash_for(self, name: str, namespace: str = "py") -> str:
        entry = self.get(namespace, name)
        if entry is None:
            raise KeyError(f"External function '{namespace}.{name}' not in manifest")
        return entry.sig_hash

    def entries(self) -> list[ManifestEntry]:
        return list(self._entries.values())

    def describe(self, digest: bool = False, *, names: Any = None, include_docs: bool = True,
                 max_doc_chars: int | None = None) -> str:
        """Render the manifest for injection into an LLM prompt.

        One line per function: signature, then `# <docstring>` when the registered
        callable had one. A model picks the right function far more reliably from
        a one-line description than from bare types.
        """
        if max_doc_chars is not None and (type(max_doc_chars) is not int or max_doc_chars < 0):
            raise ValueError("max_doc_chars must be a nonnegative integer or None")
        selected = None if names is None else frozenset(names)
        if isinstance(names, str):
            raise TypeError("names must be a collection of qualified tool names")
        if selected is not None and not selected <= {e.fqname for e in self._entries.values()}:
            raise KeyError("Unknown tool selected for manifest description")
        lines = []
        for e in self._entries.values():
            if selected is not None and e.fqname not in selected:
                continue
            line = e.signature
            if include_docs and e.doc:
                doc = e.doc if max_doc_chars is None else e.doc.splitlines()[0][:max_doc_chars]
                if doc:
                    line = f"{line}  # {doc}"
            lines.append(line)
        if digest:
            lines.append(f"# manifest-digest: {self.digest()}")
        return "\n".join(lines)

    def canonical(self) -> str:
        """Order-independent canonical rendering, used for the manifest digest."""
        return "\n".join(
            canonical_signature(
                e.namespace,
                e.name,
                e.param_types,
                e.return_type,
                e.effects,
                e.variadic,
                e.kwarg_types,
            )
            for _, e in sorted(self._entries.items())
        )

    def digest(self) -> str:
        """8-char digest of the whole manifest.

        Inject it with the manifest and have the model echo it back: a mismatch
        means the program was written against a different toolset.
        """
        return hashlib.sha256(self.canonical().encode("utf-8")).hexdigest()[:8]


    def dependency_lock(self, names: Any) -> DependencyLock:
        contracts = {}
        for name in sorted(set(names)):
            if not isinstance(name, str) or name.count(".") != 1:
                raise ContractValidationError("Dependencies must use qualified tool names")
            namespace, function = name.split(".")
            entry = self.get(namespace, function)
            if entry is None:
                raise ContractValidationError(f"Missing tool dependency: {name}")
            contracts[name] = entry.contract_digest
        return DependencyLock(contracts, language_version=__version__)


def python_annotation_to_veritype(ann: Any) -> VeriType:
    """Convert a Python type annotation into a VeriTok VeriType."""
    if ann is inspect.Parameter.empty or ann is Any or ann is object:
        return TYPE_OBJ
    if ann is bool:
        return TYPE_B
    if ann is int:
        return TYPE_I
    if ann is float:
        return TYPE_F
    if ann is str:
        return TYPE_S
    if ann is None or ann is type(None):
        return TYPE_V
    if ann is list:
        return ListType(TYPE_OBJ)
    if ann is dict:
        return DictType(TYPE_OBJ, TYPE_OBJ)

    origin = get_origin(ann)
    args = get_args(ann)

    if origin in (list, tuple):
        elem_t = python_annotation_to_veritype(args[0]) if args else TYPE_OBJ
        return ListType(elem_t)

    if origin is dict:
        key_t = python_annotation_to_veritype(args[0]) if len(args) >= 1 else TYPE_OBJ
        val_t = python_annotation_to_veritype(args[1]) if len(args) >= 2 else TYPE_OBJ
        return DictType(key_t, val_t)

    if origin is Union or origin is types.UnionType:
        non_none = [a for a in args if a is not type(None)]
        if len(non_none) == 1 and len(non_none) < len(args):
            return OptType(python_annotation_to_veritype(non_none[0]))
        return TYPE_OBJ

    return TYPE_OBJ


def _first_doc_line(fn: Callable[..., Any], limit: int = 120) -> str | None:
    """First sentence-ish line of a callable's docstring, for the manifest."""
    raw = inspect.getdoc(fn)
    if not raw:
        return None
    for line in raw.splitlines():
        line = line.strip()
        if line:
            return line if len(line) <= limit else line[: limit - 3] + "..."
    return None


class PyBridge:
    """Automatic manifest generator and exception-safe runtime bridge for @py.*."""

    def __init__(self, manifest: Manifest | None = None) -> None:
        self.manifest = manifest if manifest is not None else Manifest()

    def register(
        self,
        fn: Callable[..., Any],
        *,
        name: str | None = None,
        namespace: str = "py",
        effects: str | None = None,
        param_types: list[str | VeriType] | tuple[str | VeriType, ...] | None = None,
        kwarg_types: dict[str, str | VeriType] | None = None,
        return_type: str | VeriType | None = None,
        wrap_result: bool = True,
        doc: str | None = None,
        behavior_version: str = "1",
        context_parameter: str | None = None,
    ) -> ManifestEntry:
        """Inspect a Python callable, compute its 4-char signature hash, and register it.

        `effects` declares the trust level of the callable and SHOULD always be
        passed: effects cannot be inferred from a Python object, so when it is
        omitted the widest set is assumed (`!io!st!e`, or `!io!st` without a Res
        channel). Silence therefore costs permissiveness in the caller, never
        safety -- a function registered without `effects` can only be called from
        a VeriTok function that itself declares `!io!st`.
        """
        func_name = name or getattr(fn, "__name__", None)
        if not func_name or func_name == "<lambda>":
            raise ValueError("Anonymous callables require an explicit 'name'")

        try:
            hints = get_type_hints(fn)
        except Exception:
            hints = {}

        variadic = False
        inferred_params: list[VeriType] = []
        inferred_kwargs: list[tuple[str, VeriType]] = []

        if param_types is not None:
            inferred_params = [
                p if isinstance(p, VeriType) else parse_type(p) for p in param_types
            ]
        else:
            try:
                sig = inspect.signature(fn)
                for p in sig.parameters.values():
                    if p.name == context_parameter:
                        continue
                    if p.kind == inspect.Parameter.VAR_POSITIONAL:
                        variadic = True
                        if not inferred_params:
                            inferred_params.append(TYPE_OBJ)
                        continue
                    if p.kind == inspect.Parameter.VAR_KEYWORD:
                        continue
                    ann = hints.get(p.name, p.annotation)
                    # Optional and keyword-only parameters become named arguments
                    # the VeriTok side may pass (`@py.dumps#xxxx 00 indent=2`)
                    # instead of being silently unreachable.
                    if (
                        p.default is not inspect.Parameter.empty
                        or p.kind == inspect.Parameter.KEYWORD_ONLY
                    ):
                        inferred_kwargs.append(
                            (p.name, python_annotation_to_veritype(ann))
                        )
                        continue
                    inferred_params.append(python_annotation_to_veritype(ann))
            except (ValueError, TypeError):
                variadic = True
                inferred_params = [TYPE_OBJ]

        if kwarg_types is not None:
            inferred_kwargs = [
                (k, v if isinstance(v, VeriType) else parse_type(v))
                for k, v in kwarg_types.items()
            ]

        if return_type is not None:
            ret_t = (
                return_type
                if isinstance(return_type, VeriType)
                else parse_type(return_type)
            )
        elif wrap_result:
            # Res carries the annotated payload type, so `?ok` can be checked
            # statically: `-> float` becomes Res[F], an unannotated C function Res.
            ret_ann = hints.get("return", inspect.Parameter.empty)
            ret_t = ResType(python_annotation_to_veritype(ret_ann))
        else:
            ret_ann = hints.get("return", inspect.Parameter.empty)
            ret_t = python_annotation_to_veritype(ret_ann)

        if effects is not None:
            eff_set = parse_effects(effects)
        else:
            # Effects are unknowable by inspection: assume the worst.
            eff_set = frozenset({"io", "st", "e"} if wrap_result else {"io", "st"})

        param_tuple = tuple(inferred_params)
        kwarg_tuple = tuple(inferred_kwargs)
        sig_hash = compute_signature_hash(
            namespace, func_name, param_tuple, ret_t, eff_set, variadic, kwarg_tuple
        )
        entry = ManifestEntry(
            namespace=namespace,
            name=func_name,
            param_types=param_tuple,
            return_type=ret_t,
            effects=eff_set,
            callable_fn=fn,
            sig_hash=sig_hash,
            kwarg_types=kwarg_tuple,
            variadic=variadic,
            wrap_result=wrap_result,
            doc=doc if doc is not None else _first_doc_line(fn),
            behavior_version=behavior_version,
            context_parameter=context_parameter,
        )
        return self.manifest.add_entry(entry)

    def register_many(
        self,
        items: dict[str, Callable[..., Any]] | list[Callable[..., Any]] | tuple[Callable[..., Any], ...],
        *,
        namespace: str = "py",
        effects: str | None = None,
        wrap_result: bool = True,
    ) -> list[ManifestEntry]:
        """Register multiple Python callables sharing one effect declaration."""
        registered: list[ManifestEntry] = []
        if isinstance(items, dict):
            for k, fn in items.items():
                registered.append(
                    self.register(
                        fn,
                        name=k,
                        namespace=namespace,
                        effects=effects,
                        wrap_result=wrap_result,
                    )
                )
        else:
            for fn in items:
                registered.append(
                    self.register(
                        fn,
                        namespace=namespace,
                        effects=effects,
                        wrap_result=wrap_result,
                    )
                )
        return registered

    def ref(self, name: str, namespace: str = "py") -> str:
        return self.manifest.ref(name, namespace)


# ============================================================================
# AST / IR Nodes
# ============================================================================


@dataclass(frozen=True)
class Expr:
    """Base AST expression node."""


@dataclass(frozen=True)
class LiteralExpr(Expr):
    value: Any
    lit_type: VeriType


@dataclass(frozen=True)
class RegRefExpr(Expr):
    name: str


@dataclass(frozen=True)
class ListLitExpr(Expr):
    elements: tuple[Expr, ...]


@dataclass(frozen=True)
class DictLitExpr(Expr):
    pairs: tuple[tuple[Expr, Expr], ...]


@dataclass(frozen=True)
class OkExpr(Expr):
    inner: Expr


@dataclass(frozen=True)
class ErrExpr(Expr):
    message: Expr


@dataclass(frozen=True)
class BinOpExpr(Expr):
    op: str
    left: Expr
    right: Expr


@dataclass(frozen=True)
class LambdaExpr(Expr):
    params: tuple[ParamDef, ...]
    body: Expr

    @property
    def param(self) -> ParamDef:
        """The sole parameter, for the single-parameter opcodes (mp / fl / srt)."""
        return self.params[0]


@dataclass(frozen=True)
class MapExpr(Expr):
    collection: Expr
    fn: LambdaExpr


@dataclass(frozen=True)
class FilterExpr(Expr):
    collection: Expr
    fn: LambdaExpr


@dataclass(frozen=True)
class GetExpr(Expr):
    collection: Expr
    key: Expr


@dataclass(frozen=True)
class BuiltinExpr(Expr):
    """A fixed, pure library opcode (`ln`, `sm`, `srt`, `jn`, `ts`, ...).

    These are part of the language rather than manifest entries: they need no
    signature hash, because a misspelled opcode is already rejected by the
    parser, and no prompt budget, because they do not have to be injected.
    """

    op: str
    args: tuple[Expr, ...]
    fn: LambdaExpr | None = None


@dataclass(frozen=True)
class CondExpr(Expr):
    cond: Expr
    true_expr: Expr
    false_expr: Expr


@dataclass(frozen=True)
class UnwrapOkExpr(Expr):
    res_expr: Expr


@dataclass(frozen=True)
class DefaultOptExpr(Expr):
    opt_expr: Expr
    default_expr: Expr


@dataclass(frozen=True)
class ApiCallExpr(Expr):
    namespace: str
    func_name: str
    sig_hash: str | None
    args: tuple[Expr, ...]
    kwargs: tuple[tuple[str, Expr], ...] = ()


@dataclass(frozen=True)
class UserCallExpr(Expr):
    func_name: str
    args: tuple[Expr, ...]


@dataclass(frozen=True)
class Instruction:
    line_label: str
    line_index: int
    expr: Expr
    declared_type: VeriType
    declared_effects: frozenset[str]
    source_line: int
    raw: str
    body_span: tuple[int, int] = (0, 0)


@dataclass(frozen=True)
class ParamDef:
    name: str
    param_type: VeriType


@dataclass(frozen=True)
class FunctionDef:
    name: str
    params: tuple[ParamDef, ...]
    return_type: VeriType
    effects: frozenset[str]
    instructions: tuple[Instruction, ...]
    return_reg: str
    source_line: int


@dataclass(frozen=True)
class Program:
    functions: Mapping[str, FunctionDef]


# ============================================================================
# Lexer & Parser
# ============================================================================


_FUNC_HEADER_RE = re.compile(
    r"^(f[A-Za-z0-9_]+)\s*\((.*)\)\s*->\s*(\S+)\s+(![^\s]+)\s*$"
)
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_INT_RE = re.compile(r"^-?[0-9]+$")
# A float needs a decimal point or an exponent; '10' stays an integer literal.
_FLOAT_RE = re.compile(
    r"^-?(?:"
    r"[0-9]+\.[0-9]*(?:[eE][+-]?[0-9]+)?"
    r"|\.[0-9]+(?:[eE][+-]?[0-9]+)?"
    r"|[0-9]+[eE][+-]?[0-9]+"
    r")$"
)
# Registers -- and therefore SSA line labels -- are ALWAYS zero-padded ('00',
# '01', ... '09', '010', '011'). That makes the register/literal distinction
# total and context-free: every unpadded integer is an integer literal.
_ZERO_PADDED_REG_RE = re.compile(r"^0[0-9]+$")
_LINE_LABEL_RE = _ZERO_PADDED_REG_RE
_API_TOKEN_RE = re.compile(r"^@([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_.]*)(?:#(\S+))?$")
# `indent=2`, `sort_keys=T`: a keyword argument to an @ns.func call. A bare `=`
# (the equality operator) is a token of its own, so there is no ambiguity.
_KWARG_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.+)$", re.DOTALL)

BIN_OPS = {"+", "-", "*", "/", "=", "<", ">", "!=", "<=", ">=", "%", "&", "|"}
LOGIC_OPS = {"&", "|"}

# op -> (min positional args, max positional args, lambda: no|opt|req, lambda arity)
BUILTIN_OPS: dict[str, tuple[int, int, str, int]] = {
    "!": (1, 1, "no", 0),       # logical negation
    "ln": (1, 1, "no", 0),      # length of list / dict / string
    "sm": (1, 1, "no", 0),      # sum of a numeric list
    "mn": (1, 1, "no", 0),      # minimum
    "mx": (1, 1, "no", 0),      # maximum
    "srt": (1, 1, "opt", 1),    # sort, optionally by a key lambda
    "rv": (1, 1, "no", 0),      # reverse
    "rd": (2, 2, "req", 2),     # fold: rd col init (acc:A, x:T -> expr)
    "rng": (1, 2, "no", 0),     # [0..n) or [a..b)
    "has": (2, 2, "no", 0),     # membership in list / dict key / substring
    "kz": (1, 1, "no", 0),      # dict keys
    "vz": (1, 1, "no", 0),      # dict values
    "sp": (2, 2, "no", 0),      # split string
    "jn": (2, 2, "no", 0),      # join [S] with a separator
    "up": (1, 1, "no", 0),      # upper case
    "lo": (1, 1, "no", 0),      # lower case
    "tr": (1, 1, "no", 0),      # trim whitespace
    "sub": (3, 3, "no", 0),     # substring by index range
    "ts": (1, 1, "no", 0),      # to string
    "tf": (1, 1, "no", 0),      # to float
    "ti": (1, 1, "no", 0),      # to int (truncates)
}


def split_top_level(text: str, sep: str | None = None) -> list[str]:
    """Split text on whitespace (if sep is None) or a char sep at bracket/quote depth 0."""
    tokens: list[str] = []
    buf: list[str] = []
    paren = bracket = brace = 0
    quote: str | None = None
    escape = False

    def flush() -> None:
        if buf:
            tokens.append("".join(buf))
            buf.clear()

    for ch in text:
        if escape:
            buf.append(ch)
            escape = False
            continue
        if quote is not None:
            buf.append(ch)
            if ch == "\\":
                escape = True
            elif ch == quote:
                quote = None
            continue

        if ch in ('"', "'"):
            quote = ch
            buf.append(ch)
        elif ch == "(":
            paren += 1
            buf.append(ch)
        elif ch == ")":
            paren -= 1
            if paren < 0:
                raise VeriTokSyntaxError(f"Unmatched ')' in '{text}'")
            buf.append(ch)
        elif ch == "[":
            bracket += 1
            buf.append(ch)
        elif ch == "]":
            bracket -= 1
            if bracket < 0:
                raise VeriTokSyntaxError(f"Unmatched ']' in '{text}'")
            buf.append(ch)
        elif ch == "{":
            brace += 1
            buf.append(ch)
        elif ch == "}":
            brace -= 1
            if brace < 0:
                raise VeriTokSyntaxError(f"Unmatched '}}' in '{text}'")
            buf.append(ch)
        elif paren == 0 and bracket == 0 and brace == 0 and (
            (sep is None and ch.isspace()) or (sep is not None and ch == sep)
        ):
            if sep is None:
                flush()
            else:
                tokens.append("".join(buf))
                buf.clear()
        else:
            buf.append(ch)

    if quote is not None:
        raise VeriTokSyntaxError(f"Unterminated string literal in '{text}'")
    if paren != 0 or bracket != 0 or brace != 0:
        raise VeriTokSyntaxError(f"Unclosed bracket/paren/brace in '{text}'")

    if sep is None:
        flush()
    else:
        tokens.append("".join(buf))
    return tokens


def _find_first_and_last_colon_top_level(line: str) -> tuple[int, int]:
    """Locate the line-number ':' and the trailing ': <type> <effects>' delimiter."""
    paren = bracket = brace = 0
    quote: str | None = None
    escape = False
    colons: list[int] = []

    for idx, ch in enumerate(line):
        if escape:
            escape = False
            continue
        if quote is not None:
            if ch == "\\":
                escape = True
            elif ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch == "(":
            paren += 1
        elif ch == ")":
            paren -= 1
        elif ch == "[":
            bracket += 1
        elif ch == "]":
            bracket -= 1
        elif ch == "{":
            brace += 1
        elif ch == "}":
            brace -= 1
        elif ch == ":" and paren == 0 and bracket == 0 and brace == 0:
            colons.append(idx)

    if len(colons) < 2:
        raise VeriTokSyntaxError(
            f"Instruction must match '<line>: <op> <args...> : <type> <effects>': '{line}'"
        )
    return colons[0], colons[-1]


def _find_top_level_arrow(text: str) -> int:
    """Find '->' at bracket/quote depth 0 inside a lambda body."""
    paren = bracket = brace = 0
    quote: str | None = None
    escape = False
    i = 0
    while i < len(text) - 1:
        ch = text[i]
        if escape:
            escape = False
            i += 1
            continue
        if quote is not None:
            if ch == "\\":
                escape = True
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch == "(":
            paren += 1
        elif ch == ")":
            paren -= 1
        elif ch == "[":
            bracket += 1
        elif ch == "]":
            bracket -= 1
        elif ch == "{":
            brace += 1
        elif ch == "}":
            brace -= 1
        elif (
            ch == "-"
            and text[i + 1] == ">"
            and paren == 0
            and bracket == 0
            and brace == 0
        ):
            return i
        i += 1
    return -1


def _strip_comment(line: str) -> str:
    """Strip '#' or '//' comments outside string literals."""
    quote: str | None = None
    escape = False
    i = 0
    while i < len(line):
        ch = line[i]
        if escape:
            escape = False
            i += 1
            continue
        if quote is not None:
            if ch == "\\":
                escape = True
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch == "#":
            # Avoid stripping #<hash> in @ns.func#hash!
            if i == 0 or line[i - 1].isspace():
                return line[:i]
        elif ch == "/" and i + 1 < len(line) and line[i + 1] == "/":
            return line[:i]
        i += 1
    return line


_STRING_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "0": "\0",
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "\\": "\\",
    '"': '"',
    "'": "'",
}
_HEX_ESCAPE_WIDTH = {"x": 2, "u": 4, "U": 8}


def _tight_span(line: str, start: int, end: int) -> tuple[int, int]:
    """Narrow a span to the non-whitespace text it covers, for caret rendering."""
    chunk = line[start:end]
    lead = len(chunk) - len(chunk.lstrip())
    trail = len(chunk) - len(chunk.rstrip())
    return (start + lead, max(start + lead + 1, end - trail))


def _unescape_string(token: str) -> str:
    """Decode escape sequences in a string literal.

    Works directly on text, so non-ASCII characters pass through untouched.
    Unknown escapes are preserved verbatim (as CPython does); a malformed
    \\x / \\u / \\U escape is a syntax error.
    """
    inner = token[1:-1]
    if "\\" not in inner:
        return inner

    out: list[str] = []
    i = 0
    n = len(inner)
    while i < n:
        ch = inner[i]
        if ch != "\\" or i + 1 >= n:
            out.append(ch)
            i += 1
            continue

        nxt = inner[i + 1]
        simple = _STRING_ESCAPES.get(nxt)
        if simple is not None:
            out.append(simple)
            i += 2
            continue

        width = _HEX_ESCAPE_WIDTH.get(nxt)
        if width is not None:
            digits = inner[i + 2 : i + 2 + width]
            if len(digits) != width or any(
                c not in "0123456789abcdefABCDEF" for c in digits
            ):
                raise VeriTokSyntaxError(
                    f"Malformed '\\{nxt}' escape in string literal {token}; "
                    f"expected {width} hex digit(s)"
                )
            try:
                out.append(chr(int(digits, 16)))
            except ValueError as exc:
                raise VeriTokSyntaxError(
                    f"Invalid code point in '\\{nxt}{digits}' in string literal {token}"
                ) from exc
            i += 2 + width
            continue

        # Unknown escape: keep both characters, like CPython does.
        out.append(ch)
        out.append(nxt)
        i += 2
    return "".join(out)


@dataclass(frozen=True)
class ErrorExpr(Expr):
    """Placeholder for an instruction that failed to parse in collect mode.

    It keeps the SSA sequence intact so that later lines can still be checked
    against this register's declared type instead of cascading into a wall of
    'undefined register' errors. It never reaches the VM: `diagnose()` refuses
    to execute a program that produced any error.
    """


class _Parser:
    def __init__(self, collect: bool = False) -> None:
        self.param_names: set[str] = set()
        self.function_names: set[str] = set()
        self.collect = collect
        self.errors: list[VeriTokValidationError] = []

    def parse_program(self, source: str) -> Program:
        raw_lines = source.splitlines()
        cleaned_lines: list[tuple[int, str]] = []
        for idx, raw in enumerate(raw_lines, start=1):
            stripped = _strip_comment(raw).strip()
            if stripped:
                cleaned_lines.append((idx, stripped))

        if not cleaned_lines:
            raise VeriTokSyntaxError("Empty VeriTok program")

        # Pre-collect function names so forward/mutual calls parse cleanly.
        for _, line in cleaned_lines:
            m = _FUNC_HEADER_RE.match(line)
            if m:
                self.function_names.add(m.group(1))

        functions: dict[str, FunctionDef] = {}
        i = 0
        while i < len(cleaned_lines):
            src_line, line = cleaned_lines[i]
            m = _FUNC_HEADER_RE.match(line)
            if not m:
                raise VeriTokSyntaxError(
                    f"Line {src_line}: expected function header 'f<id> (...) -> <type> <effects>', got '{line}'"
                )
            func_name, raw_params, raw_ret, raw_eff = m.groups()
            if func_name in functions:
                raise VeriTokSyntaxError(
                    f"Line {src_line}: duplicate function definition '{func_name}'"
                )
            params = self._parse_params(raw_params, src_line)
            ret_type = parse_type(raw_ret)
            effects = parse_effects(raw_eff)

            self.param_names = {p.name for p in params}
            instructions: list[Instruction] = []
            return_reg: str | None = None
            i += 1

            while i < len(cleaned_lines):
                inst_src_line, inst_line = cleaned_lines[i]
                if _FUNC_HEADER_RE.match(inst_line):
                    break
                if inst_line.startswith("r ") or inst_line == "r":
                    parts = inst_line.split()
                    if len(parts) != 2:
                        raise VeriTokSyntaxError(
                            f"Line {inst_src_line}: return statement must be 'r <register>', got '{inst_line}'"
                        )
                    return_reg = parts[1]
                    i += 1
                    # Ensure no stray instructions follow `r` before next function.
                    if i < len(cleaned_lines) and not _FUNC_HEADER_RE.match(
                        cleaned_lines[i][1]
                    ):
                        raise VeriTokSyntaxError(
                            f"Line {cleaned_lines[i][0]}: unexpected statement after 'r {return_reg}'"
                        )
                    break

                try:
                    instr = self._parse_instruction(inst_line, inst_src_line)
                except VeriTokValidationError as exc:
                    if not self.collect:
                        raise
                    if exc.raw is None:
                        exc.raw = inst_line
                        exc.span = (0, len(inst_line))
                    if exc.source_line is None:
                        exc.source_line = inst_src_line
                    if exc.line_label is None:
                        label = inst_line.split(":", 1)[0].strip()
                        if _LINE_LABEL_RE.match(label):
                            exc.line_label = label
                    exc.locate(function=func_name)
                    self.errors.append(exc)
                    instr = self._error_instruction(inst_line, inst_src_line)
                if instr is not None:
                    instructions.append(instr)
                i += 1

            if return_reg is None:
                raise VeriTokSyntaxError(
                    f"Function '{func_name}' (line {src_line}) is missing a return statement 'r <reg>'"
                )

            functions[func_name] = FunctionDef(
                name=func_name,
                params=params,
                return_type=ret_type,
                effects=effects,
                instructions=tuple(instructions),
                return_reg=return_reg,
                source_line=src_line,
            )

        return Program(functions=functions)

    def _parse_params(self, raw_params: str, src_line: int) -> tuple[ParamDef, ...]:
        s = raw_params.strip()
        if not s:
            return ()
        chunks = split_top_level(s, sep=",")
        seen: set[str] = set()
        result: list[ParamDef] = []
        for chunk in chunks:
            chunk = chunk.strip()
            colon_idx = _find_top_level_colon(chunk)
            if colon_idx <= 0:
                raise VeriTokSyntaxError(
                    f"Line {src_line}: invalid parameter '{chunk}', expected '<name>:<type>'"
                )
            p_name = chunk[:colon_idx].strip()
            p_type_str = chunk[colon_idx + 1 :].strip()
            if not _IDENT_RE.match(p_name) or p_name in {"T", "F"}:
                raise VeriTokSyntaxError(
                    f"Line {src_line}: invalid parameter name '{p_name}'"
                )
            if p_name in seen:
                raise VeriTokSyntaxError(
                    f"Line {src_line}: duplicate parameter '{p_name}'"
                )
            seen.add(p_name)
            result.append(ParamDef(name=p_name, param_type=parse_type(p_type_str)))
        return tuple(result)

    def _error_instruction(self, line: str, src_line: int) -> Instruction | None:
        """Best-effort placeholder for a line that did not parse.

        Needs at least a well-formed label, otherwise the line has no place in
        the SSA sequence and is dropped.
        """
        label = line.split(":", 1)[0].strip()
        if not _LINE_LABEL_RE.match(label):
            return None
        declared_type: VeriType = TYPE_OBJ
        declared_effects = frozenset({"io", "st", "e"})
        try:
            first_colon, last_colon = _find_first_and_last_colon_top_level(line)
            tokens = split_top_level(line[last_colon + 1 :].strip())
            if len(tokens) == 2:
                declared_type = parse_type(tokens[0])
                declared_effects = parse_effects(tokens[1])
            span = (first_colon + 1, last_colon)
        except VeriTokError:
            span = (0, len(line))
        return Instruction(
            line_label=label,
            line_index=int(label),
            expr=ErrorExpr(),
            declared_type=declared_type,
            declared_effects=declared_effects,
            source_line=src_line,
            raw=line,
            body_span=span,
        )

    def _parse_instruction(self, line: str, src_line: int) -> Instruction:
        first_colon, last_colon = _find_first_and_last_colon_top_level(line)
        line_label = line[:first_colon].strip()
        body = line[first_colon + 1 : last_colon].strip()
        type_eff = line[last_colon + 1 :].strip()

        if not _LINE_LABEL_RE.match(line_label):
            raise LineNumberError(
                f"Line {src_line}: invalid SSA line number '{line_label}'. Line labels "
                f"must be zero-padded ('00', '01', ... '09', '010', '011'), so that a "
                f"register reference can never be confused with an integer literal",
                source_line=src_line,
                raw=line,
                hint=f"write this label as '0{line_label.lstrip('0') or '0'}'",
            )
        line_index = int(line_label)

        te_tokens = split_top_level(type_eff)
        if len(te_tokens) != 2:
            raise VeriTokSyntaxError(
                f"Line {src_line}: expected ': <type> <effects>', got ': {type_eff}'"
            )
        decl_type = parse_type(te_tokens[0])
        decl_eff = parse_effects(te_tokens[1])
        expr = self._parse_expr(body, src_line)

        return Instruction(
            line_label=line_label,
            line_index=line_index,
            expr=expr,
            declared_type=decl_type,
            declared_effects=decl_eff,
            source_line=src_line,
            raw=line,
            body_span=_tight_span(line, first_colon + 1, last_colon),
        )

    def _parse_expr(self, text: str, src_line: int) -> Expr:
        s = text.strip()
        if not s:
            raise VeriTokSyntaxError(f"Line {src_line}: empty expression")

        # Parenthesized expression or lambda (x:T -> expr)
        if s.startswith("(") and s.endswith(")") and len(split_top_level(s)) == 1:
            inner = s[1:-1].strip()
            arrow_idx = _find_top_level_arrow(inner)
            if arrow_idx != -1:
                return self._parse_lambda(inner, arrow_idx, src_line)
            return self._parse_expr(inner, src_line)

        tokens = split_top_level(s)
        if not tokens:
            raise VeriTokSyntaxError(f"Line {src_line}: empty expression")

        if len(tokens) == 1:
            return self._parse_single_token_expr(tokens[0], src_line)

        op = tokens[0]
        if op in BIN_OPS:
            if len(tokens) != 3:
                raise VeriTokSyntaxError(
                    f"Line {src_line}: binary operator '{op}' requires 2 arguments, got {len(tokens) - 1}"
                )
            return BinOpExpr(
                op=op,
                left=self._parse_expr(tokens[1], src_line),
                right=self._parse_expr(tokens[2], src_line),
            )

        if op == "mp":
            if len(tokens) != 3:
                raise VeriTokSyntaxError(
                    f"Line {src_line}: 'mp' requires <collection> <lambda>"
                )
            col = self._parse_expr(tokens[1], src_line)
            lam = self._parse_expr(tokens[2], src_line)
            if not isinstance(lam, LambdaExpr):
                raise VeriTokSyntaxError(
                    f"Line {src_line}: second argument to 'mp' must be a lambda (x:T -> expr)"
                )
            return MapExpr(collection=col, fn=lam)

        if op == "fl":
            if len(tokens) != 3:
                raise VeriTokSyntaxError(
                    f"Line {src_line}: 'fl' requires <collection> <lambda>"
                )
            col = self._parse_expr(tokens[1], src_line)
            lam = self._parse_expr(tokens[2], src_line)
            if not isinstance(lam, LambdaExpr):
                raise VeriTokSyntaxError(
                    f"Line {src_line}: second argument to 'fl' must be a lambda (x:T -> expr)"
                )
            return FilterExpr(collection=col, fn=lam)

        if op == "gt":
            if len(tokens) != 3:
                raise VeriTokSyntaxError(
                    f"Line {src_line}: 'gt' requires <collection> <key/index>"
                )
            return GetExpr(
                collection=self._parse_expr(tokens[1], src_line),
                key=self._parse_expr(tokens[2], src_line),
            )

        if op == "?":
            if len(tokens) != 4:
                raise VeriTokSyntaxError(
                    f"Line {src_line}: '?' requires <cond> <true_val> <false_val>"
                )
            return CondExpr(
                cond=self._parse_expr(tokens[1], src_line),
                true_expr=self._parse_expr(tokens[2], src_line),
                false_expr=self._parse_expr(tokens[3], src_line),
            )

        if op == "?ok":
            if len(tokens) != 2:
                raise VeriTokSyntaxError(f"Line {src_line}: '?ok' requires 1 argument")
            return UnwrapOkExpr(res_expr=self._parse_expr(tokens[1], src_line))

        if op == "?df":
            if len(tokens) != 3:
                raise VeriTokSyntaxError(
                    f"Line {src_line}: '?df' requires <opt_val> <default_val>"
                )
            return DefaultOptExpr(
                opt_expr=self._parse_expr(tokens[1], src_line),
                default_expr=self._parse_expr(tokens[2], src_line),
            )

        if op in ("Ok", "ok"):
            if len(tokens) != 2:
                raise VeriTokSyntaxError(f"Line {src_line}: 'Ok' requires 1 argument")
            return OkExpr(inner=self._parse_expr(tokens[1], src_line))

        if op in ("Err", "err"):
            if len(tokens) != 2:
                raise VeriTokSyntaxError(f"Line {src_line}: 'Err' requires 1 argument")
            return ErrExpr(message=self._parse_expr(tokens[1], src_line))

        if op in BUILTIN_OPS:
            return self._parse_builtin(op, tokens[1:], src_line)

        if op.startswith("@"):
            return self._parse_api_call(op, tokens[1:], src_line)

        if op in self.function_names or (op.startswith("f") and _IDENT_RE.match(op)):
            for tok in tokens[1:]:
                if _KWARG_RE.match(tok):
                    raise VeriTokSyntaxError(
                        f"Line {src_line}: VeriTok functions take positional arguments "
                        f"only; '{tok}' is a keyword argument, which only '@ns.func' "
                        f"calls accept"
                    )
            args = tuple(self._parse_expr(a, src_line) for a in tokens[1:])
            return UserCallExpr(func_name=op, args=args)

        known = sorted(
            {*BIN_OPS, *BUILTIN_OPS, "mp", "fl", "gt", "?", "?ok", "?df", "Ok", "Err"}
        )
        close = difflib.get_close_matches(op, known, n=3, cutoff=0.5)
        raise VeriTokSyntaxError(
            f"Line {src_line}: unknown opcode or form '{op}'",
            source_line=src_line,
            hint=(
                f"did you mean {' or '.join(repr(c) for c in close)}?"
                if close
                else "external functions must be called as '@ns.func#hash'"
            ),
        )

    def _parse_lambda(self, inner: str, arrow_idx: int, src_line: int) -> LambdaExpr:
        param_part = inner[:arrow_idx].strip()
        body_part = inner[arrow_idx + 2 :].strip()
        if not param_part:
            raise VeriTokSyntaxError(
                f"Line {src_line}: lambda needs at least one parameter 'x:Type'"
            )

        params: list[ParamDef] = []
        seen: set[str] = set()
        for chunk in split_top_level(param_part, sep=","):
            chunk = chunk.strip()
            colon_idx = _find_top_level_colon(chunk)
            if colon_idx <= 0:
                raise VeriTokSyntaxError(
                    f"Line {src_line}: invalid lambda parameter '{chunk}', expected 'x:Type'"
                )
            p_name = chunk[:colon_idx].strip()
            p_type_str = chunk[colon_idx + 1 :].strip()
            if not _IDENT_RE.match(p_name) or p_name in {"T", "F"}:
                raise VeriTokSyntaxError(
                    f"Line {src_line}: invalid lambda parameter name '{p_name}'"
                )
            if p_name in seen:
                raise VeriTokSyntaxError(
                    f"Line {src_line}: duplicate lambda parameter '{p_name}'"
                )
            seen.add(p_name)
            params.append(ParamDef(name=p_name, param_type=parse_type(p_type_str)))

        body_expr = self._parse_expr(body_part, src_line)
        return LambdaExpr(params=tuple(params), body=body_expr)

    def _parse_builtin(
        self, op: str, arg_tokens: list[str], src_line: int
    ) -> BuiltinExpr:
        min_args, max_args, lam_mode, lam_arity = BUILTIN_OPS[op]
        parsed = [self._parse_expr(t, src_line) for t in arg_tokens]

        lam: LambdaExpr | None = None
        if parsed and isinstance(parsed[-1], LambdaExpr):
            lam = parsed.pop()

        if lam is not None and lam_mode == "no":
            raise VeriTokSyntaxError(
                f"Line {src_line}: '{op}' does not take a lambda"
            )
        if lam is None and lam_mode == "req":
            raise VeriTokSyntaxError(
                f"Line {src_line}: '{op}' requires a lambda with {lam_arity} parameter(s)"
            )
        if lam is not None and len(lam.params) != lam_arity:
            raise VeriTokSyntaxError(
                f"Line {src_line}: '{op}' expects a lambda with {lam_arity} "
                f"parameter(s), got {len(lam.params)}"
            )
        if not min_args <= len(parsed) <= max_args:
            expected = (
                str(min_args) if min_args == max_args else f"{min_args}-{max_args}"
            )
            raise VeriTokSyntaxError(
                f"Line {src_line}: '{op}' takes {expected} argument(s), got {len(parsed)}"
            )
        return BuiltinExpr(op=op, args=tuple(parsed), fn=lam)

    def _parse_api_call(self, op: str, arg_tokens: list[str], src_line: int) -> ApiCallExpr:
        m = _API_TOKEN_RE.match(op)
        if not m:
            raise VeriTokSyntaxError(
                f"Line {src_line}: malformed external API call '{op}', expected '@ns.func#<4char>'"
            )
        ns, func_name, sig_hash = m.groups()
        args: list[Expr] = []
        kwargs: list[tuple[str, Expr]] = []
        seen: set[str] = set()
        for tok in arg_tokens:
            kw_match = _KWARG_RE.match(tok)
            if kw_match is None:
                if kwargs:
                    raise VeriTokSyntaxError(
                        f"Line {src_line}: positional argument '{tok}' cannot follow a "
                        f"keyword argument in '{op}'"
                    )
                args.append(self._parse_expr(tok, src_line))
                continue
            kw_name, kw_value = kw_match.group(1), kw_match.group(2)
            if kw_name in seen:
                raise VeriTokSyntaxError(
                    f"Line {src_line}: duplicate keyword argument '{kw_name}' in '{op}'"
                )
            seen.add(kw_name)
            kwargs.append((kw_name, self._parse_expr(kw_value, src_line)))
        return ApiCallExpr(
            namespace=ns,
            func_name=func_name,
            sig_hash=sig_hash,
            args=tuple(args),
            kwargs=tuple(kwargs),
        )

    def _parse_single_token_expr(self, tok: str, src_line: int) -> Expr:
        if tok.startswith("@"):
            return self._parse_api_call(tok, [], src_line)

        if tok.startswith("(") and tok.endswith(")"):
            return self._parse_expr(tok, src_line)

        if tok.startswith("Ok(") and tok.endswith(")"):
            return OkExpr(inner=self._parse_expr(tok[3:-1], src_line))

        if tok.startswith("Err(") and tok.endswith(")"):
            return ErrExpr(message=self._parse_expr(tok[4:-1], src_line))

        if (tok.startswith('"') and tok.endswith('"')) or (
            tok.startswith("'") and tok.endswith("'")
        ):
            return LiteralExpr(_unescape_string(tok), TYPE_S)

        if tok == "T":
            return LiteralExpr(True, TYPE_B)
        if tok == "F":
            return LiteralExpr(False, TYPE_B)
        if tok == "~":
            return LiteralExpr(None, TYPE_NULL)
        if tok == "_":
            return LiteralExpr(None, TYPE_V)

        if tok.startswith("[") and tok.endswith("]"):
            inner = tok[1:-1].strip()
            if not inner:
                return ListLitExpr(())
            items = split_top_level(inner, sep=",")
            return ListLitExpr(tuple(self._parse_expr(x, src_line) for x in items))

        if tok.startswith("{") and tok.endswith("}"):
            inner = tok[1:-1].strip()
            if not inner:
                return DictLitExpr(())
            raw_pairs = split_top_level(inner, sep=",")
            pairs: list[tuple[Expr, Expr]] = []
            for p in raw_pairs:
                cidx = _find_top_level_colon(p)
                if cidx <= 0:
                    raise VeriTokSyntaxError(
                        f"Line {src_line}: invalid dict literal entry '{p}'"
                    )
                k = self._parse_expr(p[:cidx], src_line)
                v = self._parse_expr(p[cidx + 1 :], src_line)
                pairs.append((k, v))
            return DictLitExpr(tuple(pairs))

        if _FLOAT_RE.match(tok):
            return LiteralExpr(float(tok), TYPE_F)

        # Register vs integer literal disambiguation (total, context-free):
        # 1. Zero-padded numbers (00, 01, 09, 010, ...) are ALWAYS registers.
        # 2. Every other integer (0, 1, 2, 10, 42, -5) is ALWAYS an integer literal.
        if _ZERO_PADDED_REG_RE.match(tok):
            return RegRefExpr(tok)

        if _INT_RE.match(tok):
            return LiteralExpr(int(tok), TYPE_I)

        if _IDENT_RE.match(tok):
            if tok in self.function_names and tok not in self.param_names:
                return UserCallExpr(func_name=tok, args=())
            return RegRefExpr(tok)

        raise VeriTokSyntaxError(f"Line {src_line}: unrecognized token '{tok}'")


def parse_program(source: str) -> Program:
    """Parse VeriTok source text into a Program AST (raises on the first error)."""
    return _Parser().parse_program(source)


def parse_program_collecting(
    source: str,
) -> tuple[Program | None, list[VeriTokValidationError]]:
    """Parse, recovering per instruction so that several errors can be reported.

    Structural problems (a malformed function header, a missing `r`) stay fatal:
    recovering from those would mean inventing a program that was not written.
    """
    parser = _Parser(collect=True)
    try:
        program = parser.parse_program(source)
    except VeriTokValidationError as exc:
        return None, [*parser.errors, exc]
    return program, parser.errors


# ============================================================================
# Phase 1: Static Validator
# ============================================================================


@dataclass
class _Scope:
    types: dict[str, VeriType]


class StaticValidator:
    """Pre-execution static analyzer for SSA integrity, types, effects, and API hashes."""

    def __init__(self, manifest: Manifest, *, policy: ExecutionPolicy | None = None) -> None:
        if policy is not None and not isinstance(policy, ExecutionPolicy):
            raise TypeError("policy must be an ExecutionPolicy or None")
        self.manifest = manifest
        self.policy = policy

    def _entry_policy_problem(self, program: Program, entry: str) -> PolicyValidationError | None:
        if self.policy is None:
            return None
        function = program.functions.get(entry)
        if function is None:
            return PolicyValidationError(f"Entry function '{entry}' not found", function=entry)
        if not function.effects <= self.policy.allowed_effects:
            return PolicyValidationError("Entry function exceeds caller-granted effects", function=entry, hint=_POLICY_HINT)
        return None

    def validate(self, program: Program, *, entry: str = "f0") -> None:
        """Validate, raising on the first problem found."""
        if not program.functions:
            raise VeriTokValidationError("Program contains no functions")

        problem = self._entry_policy_problem(program, entry)
        if problem is not None:
            raise problem
        for func in program.functions.values():
            self._validate_function(func, program)

    def collect(self, program: Program, *, entry: str = "f0") -> list[VeriTokValidationError]:
        """Validate every instruction and return all problems found.

        SSA plus a mandatory declared type on every line makes this cheap and
        exact: a later line depends only on the *declared* type of the registers
        it reads, so one bad line does not poison the rest. One round trip of an
        LLM repair loop can therefore fix everything at once.
        """
        if not program.functions:
            return [VeriTokValidationError("Program contains no functions")]

        problem = self._entry_policy_problem(program, entry)
        errors: list[VeriTokValidationError] = [problem] if problem is not None else []
        for func in program.functions.values():
            self._validate_function(func, program, errors=errors)
        return errors

    def _validate_function(
        self,
        func: FunctionDef,
        program: Program,
        errors: list[VeriTokValidationError] | None = None,
    ) -> None:
        def record(exc: VeriTokValidationError) -> None:
            """Raise in strict mode, accumulate in collect mode."""
            exc.locate(function=func.name)
            if errors is None:
                raise exc
            errors.append(exc)

        # 1. Line number continuity (must start at 00 and increment by 1)
        expected_idx = 0
        for instr in func.instructions:
            if instr.line_index != expected_idx:
                record(
                    LineNumberError(
                        f"Function '{func.name}' line {instr.source_line}: expected line "
                        f"number '0{expected_idx}', got '{instr.line_label}'",
                        line_label=instr.line_label,
                        source_line=instr.source_line,
                        raw=instr.raw,
                        hint=f"renumber the instructions from '00' without gaps",
                    )
                )
                # Resync, so one gap reports one error instead of one per line.
                expected_idx = instr.line_index
            expected_idx += 1

        # Build future-label set for clear diagnostics on forward references
        all_future_labels = {instr.line_label for instr in func.instructions}

        scope = _Scope(types={p.name: p.param_type for p in func.params})

        # 2. Validate instructions sequentially
        for instr in func.instructions:
            if isinstance(instr.expr, ErrorExpr):
                # The parse error was already reported; trust the declared type so
                # that the rest of the function can still be checked.
                scope.types[instr.line_label] = instr.declared_type
                all_future_labels.discard(instr.line_label)
                continue
            try:
                self._check_instruction(
                    instr,
                    scope=scope,
                    func=func,
                    program=program,
                    all_future_labels=all_future_labels,
                )
            except VeriTokValidationError as exc:
                record(exc.locate(function=func.name, instruction=instr))

            scope.types[instr.line_label] = instr.declared_type
            all_future_labels.discard(instr.line_label)

        # 3. Validate return register
        ret_reg = func.return_reg
        if ret_reg == "_":
            if not is_type_compatible(TYPE_V, func.return_type):
                record(
                    TypeValidationError(
                        f"Function '{func.name}': returning '_' (void) does not match "
                        f"return type '{func.return_type}'",
                        source_line=func.source_line,
                    )
                )
            return

        if ret_reg not in scope.types:
            record(
                RegisterError(
                    f"Function '{func.name}': return references undefined register "
                    f"'{ret_reg}'",
                    source_line=func.source_line,
                    hint="'r' must name a register defined above it, or '_' for void",
                )
            )
            return

        ret_val_type = scope.types[ret_reg]
        if not is_type_compatible(ret_val_type, func.return_type):
            record(
                TypeValidationError(
                    f"Function '{func.name}': return register '{ret_reg}' has type "
                    f"'{ret_val_type}', expected '{func.return_type}'",
                    source_line=func.source_line,
                )
            )

    def _check_instruction(
        self,
        instr: Instruction,
        *,
        scope: _Scope,
        func: FunctionDef,
        program: Program,
        all_future_labels: set[str],
    ) -> None:
        """Type- and effect-check one instruction. Raises on the first problem."""
        inferred_t, req_eff = self._check_expr(
            instr.expr,
            scope=scope,
            func=func,
            program=program,
            src_line=instr.source_line,
            future_labels=all_future_labels,
            hint_type=instr.declared_type,
        )

        # Declared type must be able to hold the inferred one
        if not is_type_compatible(inferred_t, instr.declared_type):
            hint = None
            if inferred_t == TYPE_I and instr.declared_type == TYPE_F:
                hint = "convert it with 'tf', or declare the line ': I'"
            elif inferred_t == TYPE_F and instr.declared_type == TYPE_I:
                hint = "use 'ti' to truncate, or declare the line ': F'"
            elif isinstance(inferred_t, ResType):
                hint = "unwrap it first with '?ok' (needs '!e' and a 'Res' return type)"
            elif isinstance(inferred_t, OptType):
                hint = "supply a fallback with '?df <reg> <default>'"
            raise TypeValidationError(
                f"Function '{func.name}' line {instr.line_label} "
                f"(src {instr.source_line}): expression has type '{inferred_t}', "
                f"incompatible with declared '{instr.declared_type}'",
                hint=hint, code="VT_RESULT_TYPE",
                details={"actual_type": str(inferred_t), "declared_type": str(instr.declared_type)},
            )

        # Effect propagation: required <= declared(instruction) <= effects(function)
        if req_eff - instr.declared_effects:
            raise EffectViolationError(
                f"Function '{func.name}' line {instr.line_label} "
                f"(src {instr.source_line}): operation requires effect(s) "
                f"{format_effects(req_eff)}, but instruction only declares "
                f"{format_effects(instr.declared_effects)}",
                hint=(
                    f"annotate this line "
                    f"'{format_effects(req_eff | instr.declared_effects)}' and make sure "
                    f"'{func.name}' declares at least that"
                ),
            )

        if instr.declared_effects - func.effects:
            raise EffectViolationError(
                f"Function '{func.name}' line {instr.line_label} "
                f"(src {instr.source_line}): instruction effect "
                f"{format_effects(instr.declared_effects)} violates function effect "
                f"contract {format_effects(func.effects)}",
                hint=(
                    "Keep declarations within the existing host policy or remove the operation; annotations cannot grant permissions." if self.policy is not None else
                    f"widen the header of '{func.name}' to "
                    f"'{format_effects(func.effects | instr.declared_effects)}', or drop "
                    f"the effectful operation"
                ),
            )

    def _require_lambda_arity(
        self,
        lam: LambdaExpr,
        arity: int,
        op_name: str,
        func: FunctionDef,
        src_line: int,
    ) -> None:
        if len(lam.params) != arity:
            raise TypeValidationError(
                f"Function '{func.name}' (src {src_line}): '{op_name}' expects a lambda "
                f"with {arity} parameter(s), got {len(lam.params)}"
            )

    def _check_expr(
        self,
        expr: Expr,
        *,
        scope: _Scope,
        func: FunctionDef,
        program: Program,
        src_line: int,
        future_labels: set[str],
        hint_type: VeriType | None = None,
    ) -> tuple[VeriType, frozenset[str]]:
        if isinstance(expr, LiteralExpr):
            return expr.lit_type, frozenset()

        if isinstance(expr, RegRefExpr):
            if expr.name not in scope.types:
                if expr.name in future_labels:
                    raise RegisterError(
                        f"Function '{func.name}' (src {src_line}): register '{expr.name}' "
                        f"referenced before definition (future SSA register)"
                    )
                raise RegisterError(
                    f"Function '{func.name}' (src {src_line}): undefined register '{expr.name}'"
                )
            return scope.types[expr.name], frozenset()

        if isinstance(expr, ListLitExpr):
            if not expr.elements:
                return ListType(TYPE_WILDCARD), frozenset()
            effs: set[str] = set()
            elem_type: VeriType | None = None
            for el in expr.elements:
                t, e = self._check_expr(
                    el,
                    scope=scope,
                    func=func,
                    program=program,
                    src_line=src_line,
                    future_labels=future_labels,
                )
                effs.update(e)
                if elem_type is None:
                    elem_type = t
                elif not is_type_compatible(t, elem_type):
                    if is_type_compatible(elem_type, t):
                        elem_type = t
                    else:
                        elem_type = TYPE_OBJ
            return ListType(elem_type or TYPE_OBJ), frozenset(effs)

        if isinstance(expr, DictLitExpr):
            if not expr.pairs:
                return DictType(TYPE_WILDCARD, TYPE_WILDCARD), frozenset()
            effs = set()
            k_type: VeriType | None = None
            v_type: VeriType | None = None
            for k_expr, v_expr in expr.pairs:
                kt, ke = self._check_expr(
                    k_expr,
                    scope=scope,
                    func=func,
                    program=program,
                    src_line=src_line,
                    future_labels=future_labels,
                )
                vt, ve = self._check_expr(
                    v_expr,
                    scope=scope,
                    func=func,
                    program=program,
                    src_line=src_line,
                    future_labels=future_labels,
                )
                effs.update(ke)
                effs.update(ve)
                k_type = kt if k_type is None else (k_type if is_type_compatible(kt, k_type) else TYPE_OBJ)
                v_type = vt if v_type is None else (v_type if is_type_compatible(vt, v_type) else TYPE_OBJ)
            return DictType(k_type or TYPE_OBJ, v_type or TYPE_OBJ), frozenset(effs)

        if isinstance(expr, OkExpr):
            inner_t, eff = self._check_expr(
                expr.inner,
                scope=scope,
                func=func,
                program=program,
                src_line=src_line,
                future_labels=future_labels,
            )
            return ResType(inner_t), eff

        if isinstance(expr, ErrExpr):
            msg_t, eff = self._check_expr(
                expr.message,
                scope=scope,
                func=func,
                program=program,
                src_line=src_line,
                future_labels=future_labels,
            )
            if not is_type_compatible(msg_t, TYPE_S):
                raise TypeValidationError(
                    f"Function '{func.name}' (src {src_line}): Err message must be 'S', got '{msg_t}'"
                )
            return TYPE_RES_ANY, eff

        if isinstance(expr, BinOpExpr):
            return self._check_binop(
                expr, scope, func, program, src_line, future_labels, hint_type
            )

        if isinstance(expr, (MapExpr, FilterExpr)):
            col_t, col_eff = self._check_expr(
                expr.collection,
                scope=scope,
                func=func,
                program=program,
                src_line=src_line,
                future_labels=future_labels,
            )
            if col_t == TYPE_OBJ:
                elem_t: VeriType = TYPE_OBJ
            elif isinstance(col_t, ListType):
                elem_t = col_t.elem
            else:
                op_name = "mp" if isinstance(expr, MapExpr) else "fl"
                raise TypeValidationError(
                    f"Function '{func.name}' (src {src_line}): '{op_name}' requires list [T], got '{col_t}'"
                )

            lam = expr.fn
            op_name = "mp" if isinstance(expr, MapExpr) else "fl"
            self._require_lambda_arity(lam, 1, op_name, func, src_line)
            if not is_type_compatible(elem_t, lam.param.param_type):
                raise TypeValidationError(
                    f"Function '{func.name}' (src {src_line}): lambda param type "
                    f"'{lam.param.param_type}' incompatible with collection element "
                    f"type '{elem_t}'"
                )
            lam_scope = _Scope(
                types={**scope.types, lam.param.name: lam.param.param_type}
            )
            body_t, body_eff = self._check_expr(
                lam.body,
                scope=lam_scope,
                func=func,
                program=program,
                src_line=src_line,
                future_labels=future_labels,
            )
            combined_eff = col_eff | body_eff
            if isinstance(expr, FilterExpr):
                if not is_type_compatible(body_t, TYPE_B):
                    raise TypeValidationError(
                        f"Function '{func.name}' (src {src_line}): 'fl' predicate must return 'B', got '{body_t}'",
                        code="VT_FILTER_PREDICATE",
                        hint="If the lambda transforms each element, use 'mp' with the same lambda. If it selects elements, keep 'fl' and return a boolean comparison. Do not silently coerce the result to bool.",
                        details={"operator": "fl", "expected_type": "B", "actual_type": str(body_t),
                                 "alternatives": ["mp for transformation", "fl with a boolean predicate"]},
                    )
                return ListType(elem_t), combined_eff
            return ListType(body_t), combined_eff

        if isinstance(expr, BuiltinExpr):
            return self._check_builtin(
                expr,
                scope=scope,
                func=func,
                program=program,
                src_line=src_line,
                future_labels=future_labels,
            )

        if isinstance(expr, GetExpr):
            col_t, col_eff = self._check_expr(
                expr.collection,
                scope=scope,
                func=func,
                program=program,
                src_line=src_line,
                future_labels=future_labels,
            )
            key_t, key_eff = self._check_expr(
                expr.key,
                scope=scope,
                func=func,
                program=program,
                src_line=src_line,
                future_labels=future_labels,
            )
            eff = col_eff | key_eff
            if col_t == TYPE_OBJ:
                return TYPE_OBJ, eff
            if isinstance(col_t, ListType):
                if not is_type_compatible(key_t, TYPE_I):
                    raise TypeValidationError(
                        f"Function '{func.name}' (src {src_line}): list index in 'gt' must be 'I', got '{key_t}'"
                    )
                # Returning TYPE_OBJ or OptType/elem_t: allow direct elem_t or OptType(elem_t)
                return col_t.elem, eff
            if isinstance(col_t, DictType):
                if not is_type_compatible(key_t, col_t.key):
                    raise TypeValidationError(
                        f"Function '{func.name}' (src {src_line}): dict key in 'gt' has type '{key_t}', expected '{col_t.key}'"
                    )
                return col_t.val, eff
            raise TypeValidationError(
                f"Function '{func.name}' (src {src_line}): 'gt' requires list or dict, got '{col_t}'"
            )

        if isinstance(expr, CondExpr):
            c_t, c_e = self._check_expr(
                expr.cond,
                scope=scope,
                func=func,
                program=program,
                src_line=src_line,
                future_labels=future_labels,
            )
            if not is_type_compatible(c_t, TYPE_B):
                raise TypeValidationError(
                    f"Function '{func.name}' (src {src_line}): '?' condition must be 'B', got '{c_t}'"
                )
            t_t, t_e = self._check_expr(
                expr.true_expr,
                scope=scope,
                func=func,
                program=program,
                src_line=src_line,
                future_labels=future_labels,
            )
            f_t, f_e = self._check_expr(
                expr.false_expr,
                scope=scope,
                func=func,
                program=program,
                src_line=src_line,
                future_labels=future_labels,
            )
            if is_type_compatible(t_t, f_t):
                res_t = f_t
            elif is_type_compatible(f_t, t_t):
                res_t = t_t
            else:
                raise TypeValidationError(
                    f"Function '{func.name}' (src {src_line}): '?' branch types '{t_t}' and '{f_t}' are incompatible"
                )
            return res_t, (c_e | t_e | f_e)

        if isinstance(expr, UnwrapOkExpr):
            r_t, r_e = self._check_expr(
                expr.res_expr,
                scope=scope,
                func=func,
                program=program,
                src_line=src_line,
                future_labels=future_labels,
            )
            if not is_type_compatible(r_t, TYPE_RES):
                raise TypeValidationError(
                    f"Function '{func.name}' (src {src_line}): '?ok' requires 'Res', got '{r_t}'"
                )
            if not is_type_compatible(TYPE_RES_ANY, func.return_type):
                raise TypeValidationError(
                    f"Function '{func.name}' (src {src_line}): '?ok' can short-circuit with Err, "
                    f"so function return type must be 'Res' (got '{func.return_type}')",
                    source_line=src_line,
                    hint=(
                        f"change the header to '-> Res !e' and wrap the final value in 'Ok'"
                    ),
                )
            # Res[T] unwraps to T; bare Res (== Res[Obj]) still unwraps to Obj and is
            # then verified against the declared type at runtime.
            payload_t = r_t.payload if isinstance(r_t, ResType) else TYPE_OBJ
            return payload_t, (r_e | frozenset({"e"}))

        if isinstance(expr, DefaultOptExpr):
            o_t, o_e = self._check_expr(
                expr.opt_expr,
                scope=scope,
                func=func,
                program=program,
                src_line=src_line,
                future_labels=future_labels,
            )
            d_t, d_e = self._check_expr(
                expr.default_expr,
                scope=scope,
                func=func,
                program=program,
                src_line=src_line,
                future_labels=future_labels,
            )
            if o_t == TYPE_OBJ:
                return d_t, (o_e | d_e)
            if isinstance(o_t, OptType):
                if not is_type_compatible(d_t, o_t.inner):
                    raise TypeValidationError(
                        f"Function '{func.name}' (src {src_line}): '?df' default type '{d_t}' "
                        f"incompatible with '{o_t.inner}'"
                    )
                return o_t.inner, (o_e | d_e)
            if o_t == TYPE_NULL:
                return d_t, (o_e | d_e)
            raise TypeValidationError(
                f"Function '{func.name}' (src {src_line}): '?df' requires Optional 'T?', got '{o_t}'"
            )

        if isinstance(expr, ApiCallExpr):
            entry = self.manifest.get(expr.namespace, expr.func_name)
            if entry is None:
                offered = [e.fqname for e in self.manifest.entries()
                           if self.policy is None or self.policy.tool_violation(e.fqname, e.effects) is None]
                close = difflib.get_close_matches(
                    f"{expr.namespace}.{expr.func_name}", offered, n=3, cutoff=0.4
                )
                raise ManifestError(
                    f"Function '{func.name}' (src {src_line}): unknown external API "
                    f"'@{expr.namespace}.{expr.func_name}'",
                    source_line=src_line,
                    hint=(
                        f"did you mean {' or '.join('@' + c for c in close)}?"
                        if close
                        else (
                            "the manifest grants: "
                            + (", ".join(offered) if offered else "(nothing)")
                        )
                    ),
                )
            if self.policy is not None:
                problem = self.policy.tool_violation(entry.fqname, entry.effects)
                if problem is not None:
                    raise PolicyValidationError(problem, function=func.name, source_line=src_line, hint=_POLICY_HINT)
                _static_argument_checks(entry, expr, self.policy)
            if expr.sig_hash is None or len(expr.sig_hash) != 4:
                raise SignatureHashError(
                    f"Function '{func.name}' (src {src_line}): missing or invalid 4-char signature hash "
                    f"on '@{expr.namespace}.{expr.func_name}'; expected '#{entry.sig_hash}'"
                )
            if expr.sig_hash.lower() != entry.sig_hash.lower():
                raise SignatureHashError(
                    f"Function '{func.name}' (src {src_line}): signature hash mismatch (possible hallucination) "
                    f"for '@{expr.namespace}.{expr.func_name}': got '#{expr.sig_hash}', expected '#{entry.sig_hash}'",
                    source_line=src_line,
                    hint=f"copy the token from the manifest verbatim: {entry.call_ref}",
                    details={"expected_ref": entry.call_ref, "actual_hash": expr.sig_hash},
                )

            if entry.variadic:
                min_args = max(0, len(entry.param_types) - 1)
                if len(expr.args) < min_args:
                    raise TypeValidationError(
                        f"Function '{func.name}' (src {src_line}): '{entry.call_ref}' expects at least {min_args} arg(s)"
                    )
            elif len(expr.args) != len(entry.param_types):
                raise TypeValidationError(
                    f"Function '{func.name}' (src {src_line}): '{entry.call_ref}' expects {len(entry.param_types)} arg(s), got {len(expr.args)}"
                )

            arg_effs: set[str] = set(entry.effects)
            for idx, arg in enumerate(expr.args):
                at, ae = self._check_expr(
                    arg,
                    scope=scope,
                    func=func,
                    program=program,
                    src_line=src_line,
                    future_labels=future_labels,
                )
                arg_effs.update(ae)
                expected_p = (
                    entry.param_types[idx]
                    if idx < len(entry.param_types)
                    else entry.param_types[-1]
                )
                if not is_type_compatible(at, expected_p):
                    raise TypeValidationError(
                        f"Function '{func.name}' (src {src_line}): arg {idx} of '{entry.call_ref}' "
                        f"has type '{at}', expected '{expected_p}'"
                    )

            allowed_kwargs = dict(entry.kwarg_types)
            for kw_name, kw_expr in expr.kwargs:
                if kw_name not in allowed_kwargs:
                    known = ", ".join(allowed_kwargs) or "(none)"
                    raise TypeValidationError(
                        f"Function '{func.name}' (src {src_line}): "
                        f"'{entry.call_ref}' has no keyword argument '{kw_name}'; "
                        f"accepted: {known}"
                    )
                kt, ke = self._check_expr(
                    kw_expr,
                    scope=scope,
                    func=func,
                    program=program,
                    src_line=src_line,
                    future_labels=future_labels,
                )
                arg_effs.update(ke)
                if not is_type_compatible(kt, allowed_kwargs[kw_name]):
                    raise TypeValidationError(
                        f"Function '{func.name}' (src {src_line}): keyword argument "
                        f"'{kw_name}' of '{entry.call_ref}' has type '{kt}', expected "
                        f"'{allowed_kwargs[kw_name]}'"
                    )
            if entry.binding_signature is not None:
                signature = entry.binding_signature.replace(parameters=[
                    p.replace(default=None) if p.name in entry.parameter_defaults else p
                    for p in entry.binding_signature.parameters.values()])
                shape_kwargs = {name: None for name, _ in expr.kwargs}
                if entry.context_parameter is not None:
                    shape_kwargs[entry.context_parameter] = None
                try:
                    signature.bind(*([None] * len(expr.args)), **shape_kwargs)
                except TypeError as exc:
                    raise TypeValidationError(f"'{entry.fqname}' call contradicts its host binding: {exc}",
                        code="VT_CALL_BINDING", details={"required_keywords": list(entry.required_keywords)},
                        hint="Pass every required model-visible keyword by name; copy the call shape from the manifest.") from exc
            return entry.return_type, frozenset(arg_effs)

        if isinstance(expr, UserCallExpr):
            callee = program.functions.get(expr.func_name)
            if callee is None:
                raise VeriTokValidationError(
                    f"Function '{func.name}' (src {src_line}): call to undefined function '{expr.func_name}'"
                )
            if len(expr.args) != len(callee.params):
                raise TypeValidationError(
                    f"Function '{func.name}' (src {src_line}): '{callee.name}' expects {len(callee.params)} arg(s), got {len(expr.args)}"
                )
            effs: set[str] = set(callee.effects)
            for idx, (arg, param) in enumerate(zip(expr.args, callee.params)):
                at, ae = self._check_expr(
                    arg,
                    scope=scope,
                    func=func,
                    program=program,
                    src_line=src_line,
                    future_labels=future_labels,
                )
                effs.update(ae)
                if not is_type_compatible(at, param.param_type):
                    raise TypeValidationError(
                        f"Function '{func.name}' (src {src_line}): arg {idx} of '{callee.name}' "
                        f"has type '{at}', expected '{param.param_type}'"
                    )
            return callee.return_type, frozenset(effs)

        raise VeriTokValidationError(f"Unsupported AST node: {expr!r}")

    def _check_builtin(
        self,
        expr: BuiltinExpr,
        *,
        scope: _Scope,
        func: FunctionDef,
        program: Program,
        src_line: int,
        future_labels: set[str],
    ) -> tuple[VeriType, frozenset[str]]:
        op = expr.op
        effs: set[str] = set()
        arg_types: list[VeriType] = []
        for arg in expr.args:
            t, e = self._check_expr(
                arg,
                scope=scope,
                func=func,
                program=program,
                src_line=src_line,
                future_labels=future_labels,
            )
            arg_types.append(t)
            effs.update(e)

        def fail(msg: str) -> None:
            raise TypeValidationError(
                f"Function '{func.name}' (src {src_line}): '{op}' {msg}"
            )

        def want(idx: int, expected: VeriType) -> None:
            if not is_type_compatible(arg_types[idx], expected):
                fail(f"argument {idx} must be '{expected}', got '{arg_types[idx]}'")

        def elem_of(idx: int) -> VeriType:
            t = arg_types[idx]
            if t == TYPE_OBJ:
                return TYPE_OBJ
            if isinstance(t, ListType):
                return t.elem
            fail(f"argument {idx} must be a list '[T]', got '{t}'")
            raise AssertionError("unreachable")

        def orderable(t: VeriType, what: str) -> None:
            if t not in (TYPE_I, TYPE_F, TYPE_S, TYPE_OBJ, TYPE_WILDCARD):
                fail(f"cannot order {what} of type '{t}'")

        def check_body(lam: LambdaExpr, bindings: tuple[ParamDef, ...]) -> VeriType:
            lam_scope = _Scope(
                types={**scope.types, **{p.name: p.param_type for p in bindings}}
            )
            body_t, body_eff = self._check_expr(
                lam.body,
                scope=lam_scope,
                func=func,
                program=program,
                src_line=src_line,
                future_labels=future_labels,
            )
            effs.update(body_eff)
            return body_t

        first = arg_types[0]

        # --- logic ----------------------------------------------------------
        if op == "!":
            want(0, TYPE_B)
            return TYPE_B, frozenset(effs)

        # --- conversions ----------------------------------------------------
        if op == "ts":
            return TYPE_S, frozenset(effs)
        if op in ("tf", "ti"):
            if first not in (TYPE_I, TYPE_F, TYPE_B, TYPE_OBJ):
                fail(f"requires a numeric or boolean value, got '{first}'")
            return (TYPE_F if op == "tf" else TYPE_I), frozenset(effs)

        # --- strings --------------------------------------------------------
        if op in ("up", "lo", "tr"):
            want(0, TYPE_S)
            return TYPE_S, frozenset(effs)
        if op == "sp":
            want(0, TYPE_S)
            want(1, TYPE_S)
            return ListType(TYPE_S), frozenset(effs)
        if op == "jn":
            if first != TYPE_OBJ:
                if not isinstance(first, ListType) or not is_type_compatible(
                    first.elem, TYPE_S
                ):
                    fail(f"argument 0 must be '[S]', got '{first}'")
            want(1, TYPE_S)
            return TYPE_S, frozenset(effs)
        if op == "sub":
            want(0, TYPE_S)
            want(1, TYPE_I)
            want(2, TYPE_I)
            return TYPE_S, frozenset(effs)

        # --- size and membership --------------------------------------------
        if op == "ln":
            if not (
                first == TYPE_OBJ
                or first == TYPE_S
                or isinstance(first, (ListType, DictType))
            ):
                fail(f"requires a list, dict or string, got '{first}'")
            return TYPE_I, frozenset(effs)
        if op == "has":
            if isinstance(first, DictType):
                want(1, first.key)
            elif isinstance(first, ListType):
                if not is_type_compatible(arg_types[1], first.elem):
                    fail(
                        f"cannot look for '{arg_types[1]}' in a list of '{first.elem}'"
                    )
            elif first == TYPE_S:
                want(1, TYPE_S)
            elif first != TYPE_OBJ:
                fail(f"requires a list, dict or string, got '{first}'")
            return TYPE_B, frozenset(effs)

        # --- dict views -----------------------------------------------------
        if op in ("kz", "vz"):
            if first == TYPE_OBJ:
                return ListType(TYPE_OBJ), frozenset(effs)
            if not isinstance(first, DictType):
                fail(f"requires a dict '{{K:V}}', got '{first}'")
            return (
                ListType(first.key if op == "kz" else first.val),
                frozenset(effs),
            )

        # --- numeric aggregates ---------------------------------------------
        if op == "sm":
            elem = elem_of(0)
            if elem == TYPE_I:
                return TYPE_I, frozenset(effs)
            if elem == TYPE_F:
                return TYPE_F, frozenset(effs)
            if elem in (TYPE_OBJ, TYPE_WILDCARD):
                return TYPE_OBJ, frozenset(effs)
            fail(f"requires a numeric list, got '[{elem}]'")
        if op in ("mn", "mx"):
            elem = elem_of(0)
            orderable(elem, "elements")
            return elem, frozenset(effs)

        # --- list shaping ---------------------------------------------------
        if op == "rv":
            return ListType(elem_of(0)), frozenset(effs)
        if op == "rng":
            for idx in range(len(arg_types)):
                want(idx, TYPE_I)
            return ListType(TYPE_I), frozenset(effs)
        if op == "srt":
            elem = elem_of(0)
            if expr.fn is None:
                orderable(elem, "elements")
            else:
                key_param = expr.fn.param
                if not is_type_compatible(elem, key_param.param_type):
                    fail(
                        f"key lambda takes '{key_param.param_type}' but the list holds "
                        f"'{elem}'"
                    )
                orderable(check_body(expr.fn, (key_param,)), "sort keys")
            return ListType(elem), frozenset(effs)
        if op == "rd":
            elem = elem_of(0)
            lam = expr.fn
            if lam is None:
                fail("requires a lambda")
                raise AssertionError("unreachable")
            acc_param, item_param = lam.params
            if not is_type_compatible(arg_types[1], acc_param.param_type):
                fail(
                    f"initial accumulator has type '{arg_types[1]}', but the lambda "
                    f"declares '{acc_param.param_type}'"
                )
            if not is_type_compatible(elem, item_param.param_type):
                fail(
                    f"lambda item parameter is '{item_param.param_type}' but the list "
                    f"holds '{elem}'"
                )
            body_t = check_body(lam, (acc_param, item_param))
            if not is_type_compatible(body_t, acc_param.param_type):
                fail(
                    f"lambda returns '{body_t}', which cannot become the next "
                    f"accumulator of type '{acc_param.param_type}'"
                )
            return acc_param.param_type, frozenset(effs)

        raise VeriTokValidationError(f"Unsupported builtin opcode '{op}'")

    def _check_binop(
        self,
        expr: BinOpExpr,
        scope: _Scope,
        func: FunctionDef,
        program: Program,
        src_line: int,
        future_labels: set[str],
        hint_type: VeriType | None = None,
    ) -> tuple[VeriType, frozenset[str]]:
        lt, le = self._check_expr(
            expr.left,
            scope=scope,
            func=func,
            program=program,
            src_line=src_line,
            future_labels=future_labels,
        )
        rt, re_ = self._check_expr(
            expr.right,
            scope=scope,
            func=func,
            program=program,
            src_line=src_line,
            future_labels=future_labels,
        )
        eff = le | re_
        op = expr.op

        if op in LOGIC_OPS:
            if not is_type_compatible(lt, TYPE_B) or not is_type_compatible(rt, TYPE_B):
                raise TypeValidationError(
                    f"Function '{func.name}' (src {src_line}): operator '{op}' requires "
                    f"'B' operands, got '{lt}' and '{rt}'"
                )
            return TYPE_B, eff

        if op in {"=", "!="}:
            if not (is_type_compatible(lt, rt) or is_type_compatible(rt, lt) or {lt, rt} == {TYPE_I, TYPE_F}):
                raise TypeValidationError(
                    f"Function '{func.name}' (src {src_line}): cannot compare '{lt}' and '{rt}' with '{op}'"
                )
            return TYPE_B, eff

        if op in {"<", ">", "<=", ">="}:
            numeric = {TYPE_I, TYPE_F, TYPE_OBJ}
            if (lt in numeric and rt in numeric) or (lt in {TYPE_S, TYPE_OBJ} and rt in {TYPE_S, TYPE_OBJ}):
                return TYPE_B, eff
            raise TypeValidationError(
                f"Function '{func.name}' (src {src_line}): cannot order-compare '{lt}' and '{rt}' with '{op}'"
            )

        if op == "+":
            if lt == TYPE_S and rt == TYPE_S:
                return TYPE_S, eff
            if isinstance(lt, ListType) and isinstance(rt, ListType) and is_type_compatible(lt, rt):
                return lt, eff

        if op in {"+", "-", "*", "/", "%"}:
            if lt == TYPE_OBJ or rt == TYPE_OBJ:
                return (TYPE_F if op == "/" else TYPE_OBJ), eff
            if lt == TYPE_I and rt == TYPE_I:
                if op == "/":
                    return (TYPE_I if hint_type == TYPE_I else TYPE_F), eff
                return TYPE_I, eff
            if lt in {TYPE_I, TYPE_F} and rt in {TYPE_I, TYPE_F}:
                return TYPE_F, eff
            raise TypeValidationError(
                f"Function '{func.name}' (src {src_line}): operator '{op}' unsupported for '{lt}' and '{rt}'"
            )

        raise VeriTokValidationError(f"Unsupported binary operator '{op}'")


# ============================================================================
# Phase 2: Virtual Machine (Runtime)
# ============================================================================


class _EarlyReturnErr(Exception):
    """Internal control-flow signal raised by ?ok when unwrapping Err(...)."""

    def __init__(self, err: Err) -> None:
        self.err = err


class VeriTokVM:
    """SSA Runtime Virtual Machine for validated VeriTok programs."""

    DEFAULT_MAX_STEPS = 5_000_000

    def __init__(
        self,
        manifest: Manifest,
        max_call_depth: int = 64,
        *,
        max_steps: int | None = DEFAULT_MAX_STEPS,
        max_seconds: float | None = None,
        check_types: bool = True,
        policy: ExecutionPolicy | None = None,
    ) -> None:
        if policy is not None and not isinstance(policy, ExecutionPolicy):
            raise TypeError("policy must be an ExecutionPolicy or None")
        self.policy = policy
        self._trusted_context: ContextVar[ExecutionContext | None] = ContextVar("veritok_trusted_context", default=None)
        self._execution_depth: ContextVar[int] = ContextVar("veritok_execution_depth", default=0)
        self._policy_context: ContextVar[_PolicyCallBudget | None] = ContextVar("veritok_call_budget", default=None)
        self.manifest = manifest
        self.max_call_depth = max_call_depth
        self.max_steps = max_steps
        self.max_seconds = max_seconds
        self.check_types = check_types
        self._steps = 0
        self._deadline: float | None = None

    def _tick(self) -> None:
        """Charge one evaluation step against the budget.

        VeriTok has no loops, but `mp`/`fl` over large collections and recursive
        calls inlined in `?` branches can still fan out without bound inside the
        call-depth limit. A step budget is what makes "run untrusted generated
        code" finite rather than merely shallow.
        """
        self._steps += 1
        if self.max_steps is not None and self._steps > self.max_steps:
            raise ResourceLimitError(
                f"Step budget exceeded ({self.max_steps} evaluation steps); "
                f"raise VeriTokVM(max_steps=...) if this program is legitimately large"
            )
        if self._deadline is not None:
            if time.monotonic() > self._deadline:
                raise ResourceLimitError(
                    f"Time budget exceeded ({self.max_seconds}s)"
                )

    def _charge(self, steps: int) -> None:
        """Charge several steps at once, for opcodes that produce many values."""
        self._steps += max(0, steps)
        if self.max_steps is not None and self._steps > self.max_steps:
            raise ResourceLimitError(
                f"Step budget exceeded ({self.max_steps} evaluation steps); "
                f"raise VeriTokVM(max_steps=...) if this program is legitimately large"
            )

    def _check_value(self, value: Any, expected: VeriType, where: str) -> None:
        if not self.check_types:
            return
        if not runtime_type_matches(value, expected):
            raise TypeContractError(
                f"{where}: declared '{expected}' but the value is "
                f"{describe_value(value)}"
            )

    def execute_program(
        self,
        program: Program,
        entry: str = "f0",
        args: list[Any] | None = None,
        *,
        context: ExecutionContext | None = None,
    ) -> Any:
        if context is not None and not isinstance(context, ExecutionContext):
            raise TypeError("context must be an ExecutionContext or None")
        if entry not in program.functions:
            raise VeriTokRuntimeError(f"Entry function '{entry}' not found in program")
        depth = self._execution_depth.get()
        inherited = self._trusted_context.get()
        if depth and context is not None and (inherited is None or context.fingerprint != inherited.fingerprint):
            raise PolicyViolationError("A reentrant execution cannot replace the trusted context")
        effective_context = inherited if depth and context is None else context
        if self.policy is not None:
            if not program.functions[entry].effects <= self.policy.allowed_effects:
                raise PolicyViolationError("Entry function exceeds caller-granted effects", hint=_POLICY_HINT)
            if self.policy.require_context and effective_context is None:
                raise PolicyViolationError("Policy requires a trusted execution context")
        token = None
        if self.policy is not None and self._policy_context.get() is None:
            token = self._policy_context.set(_PolicyCallBudget())
        context_token = self._trusted_context.set(effective_context)
        depth_token = self._execution_depth.set(depth + 1)
        try:
            if depth == 0:
                self._steps = 0
                self._deadline = time.monotonic() + self.max_seconds if self.max_seconds is not None else None
            return self._call_function(program, program.functions[entry], args or [], depth=0)
        except (VeriTokError, _EarlyReturnErr):
            raise
        except RecursionError as exc:
            raise VeriTokRuntimeError(f"Recursion limit exceeded while executing '{entry}'") from exc
        except Exception as exc:
            raise VeriTokRuntimeError(f"Unhandled runtime fault in '{entry}': {type(exc).__name__}: {exc}") from exc
        finally:
            self._execution_depth.reset(depth_token)
            self._trusted_context.reset(context_token)
            if token is not None:
                self._policy_context.reset(token)

    def _authorize_call(self, entry: ManifestEntry, *, consume: bool = False) -> None:
        if self.policy is None:
            return
        problem = self.policy.tool_violation(entry.fqname, entry.effects)
        if problem is not None:
            raise PolicyViolationError(problem, hint=_POLICY_HINT)
        budget = self._policy_context.get()
        if budget is None:
            raise PolicyViolationError("External calls require an active policy execution context")
        used = budget.by_tool.get(entry.fqname, 0)
        if self.policy.max_calls is not None and budget.total >= self.policy.max_calls:
            raise PolicyViolationError("Total external-call budget exceeded", hint="Reduce tool calls; only the host can change the budget.")
        limit = self.policy.tool_call_limits.get(entry.fqname)
        if limit is not None and used >= limit:
            raise PolicyViolationError(f"External-call budget exceeded for '{entry.fqname}'", hint="Reduce tool calls; only the host can change the budget.")
        if consume:
            budget.total += 1
            budget.by_tool[entry.fqname] = used + 1

    def _call_function(
        self,
        program: Program,
        func: FunctionDef,
        args: list[Any],
        depth: int,
    ) -> Any:
        if depth > self.max_call_depth:
            raise ResourceLimitError(
                f"Max call depth ({self.max_call_depth}) exceeded calling '{func.name}'"
            )
        if len(args) != len(func.params):
            raise VeriTokRuntimeError(
                f"Function '{func.name}' expects {len(func.params)} arg(s), got {len(args)}"
            )

        for param, val in zip(func.params, args):
            self._check_value(
                val, param.param_type, f"Argument '{param.name}' of '{func.name}'"
            )

        env: dict[str, Any] = {
            param.name: val for param, val in zip(func.params, args)
        }

        try:
            for instr in func.instructions:
                val = self._eval_expr(instr.expr, env, program, instr.declared_type, depth)
                self._check_value(
                    val,
                    instr.declared_type,
                    f"Function '{func.name}' line {instr.line_label}",
                )
                env[instr.line_label] = val
        except _EarlyReturnErr as early:
            return early.err

        if func.return_reg == "_":
            return None
        return env[func.return_reg]

    def _eval_expr(
        self,
        expr: Expr,
        env: dict[str, Any],
        program: Program,
        hint_type: VeriType | None,
        depth: int,
    ) -> Any:
        self._tick()

        if isinstance(expr, LiteralExpr):
            return expr.value

        if isinstance(expr, RegRefExpr):
            return env[expr.name]

        if isinstance(expr, ListLitExpr):
            return [
                self._eval_expr(el, env, program, None, depth) for el in expr.elements
            ]

        if isinstance(expr, DictLitExpr):
            return {
                self._eval_expr(k, env, program, None, depth): self._eval_expr(
                    v, env, program, None, depth
                )
                for k, v in expr.pairs
            }

        if isinstance(expr, OkExpr):
            return Ok(self._eval_expr(expr.inner, env, program, None, depth))

        if isinstance(expr, ErrExpr):
            return Err(str(self._eval_expr(expr.message, env, program, None, depth)))

        if isinstance(expr, BinOpExpr):
            if expr.op in LOGIC_OPS:
                # `&` and `|` short-circuit, so the guard idiom works:
                #   & (has r "qty") (> (gt r "qty") 0)
                # The validator still requires the union of both sides' effects,
                # which stays sound: declared effects are an upper bound.
                left = bool(self._eval_expr(expr.left, env, program, None, depth))
                if expr.op == "&":
                    if not left:
                        return False
                else:
                    if left:
                        return True
                return bool(self._eval_expr(expr.right, env, program, None, depth))
            lv = self._eval_expr(expr.left, env, program, None, depth)
            rv = self._eval_expr(expr.right, env, program, None, depth)
            return self._eval_binop(expr.op, lv, rv, hint_type)

        if isinstance(expr, MapExpr):
            col = self._eval_expr(expr.collection, env, program, None, depth)
            if not isinstance(col, list):
                raise VeriTokRuntimeError(f"'mp' expected list, got {type(col).__name__}")
            lam = expr.fn
            out = []
            for item in col:
                local_env = {**env, lam.param.name: item}
                out.append(self._eval_expr(lam.body, local_env, program, None, depth))
            return out

        if isinstance(expr, FilterExpr):
            col = self._eval_expr(expr.collection, env, program, None, depth)
            if not isinstance(col, list):
                raise VeriTokRuntimeError(f"'fl' expected list, got {type(col).__name__}")
            lam = expr.fn
            out = []
            for item in col:
                local_env = {**env, lam.param.name: item}
                keep = self._eval_expr(lam.body, local_env, program, None, depth)
                if keep:
                    out.append(item)
            return out

        if isinstance(expr, ErrorExpr):
            raise VeriTokRuntimeError(
                "Refusing to execute an instruction that failed to parse; "
                "call diagnose() and fix the reported errors first"
            )

        if isinstance(expr, BuiltinExpr):
            return self._eval_builtin(expr, env, program, depth)

        if isinstance(expr, GetExpr):
            col = self._eval_expr(expr.collection, env, program, None, depth)
            key = self._eval_expr(expr.key, env, program, None, depth)
            allow_none = isinstance(hint_type, OptType)
            if isinstance(col, list):
                if not isinstance(key, int) or isinstance(key, bool):
                    raise VeriTokRuntimeError(f"List index must be int, got {type(key).__name__}")
                if 0 <= key < len(col) or (-len(col) <= key < 0):
                    return col[key]
                if allow_none:
                    return None
                raise VeriTokRuntimeError(f"List index {key} out of range (len={len(col)})")
            if isinstance(col, dict):
                if key in col:
                    return col[key]
                if allow_none:
                    return None
                raise VeriTokRuntimeError(f"Key {key!r} not found in dict")
            raise VeriTokRuntimeError(f"'gt' unsupported on {type(col).__name__}")

        if isinstance(expr, CondExpr):
            cond = self._eval_expr(expr.cond, env, program, None, depth)
            branch = expr.true_expr if cond else expr.false_expr
            return self._eval_expr(branch, env, program, hint_type, depth)

        if isinstance(expr, UnwrapOkExpr):
            val = self._eval_expr(expr.res_expr, env, program, None, depth)
            if isinstance(val, Err):
                raise _EarlyReturnErr(val)
            if isinstance(val, Ok):
                return val.value
            raise VeriTokRuntimeError(f"'?ok' expected Ok/Err, got {val!r}")

        if isinstance(expr, DefaultOptExpr):
            val = self._eval_expr(expr.opt_expr, env, program, None, depth)
            if val is None:
                return self._eval_expr(expr.default_expr, env, program, hint_type, depth)
            return val

        if isinstance(expr, ApiCallExpr):
            entry = self.manifest.get(expr.namespace, expr.func_name)
            if entry is None:
                raise VeriTokRuntimeError(f"Missing external API '{expr.namespace}.{expr.func_name}'")
            self._authorize_call(entry)
            eval_args = [
                self._eval_expr(a, env, program, None, depth) for a in expr.args
            ]
            eval_kwargs = {
                name: self._eval_expr(value, env, program, None, depth)
                for name, value in expr.kwargs
            }
            if self.policy is not None:
                for rule in self.policy.argument_rules.get(entry.fqname, ()):
                    parameter = rule.parameter
                    if type(parameter) is int and parameter < len(eval_args):
                        eval_args[parameter] = _snapshot_constrained_value(eval_args[parameter])
                    elif isinstance(parameter, str):
                        if parameter in eval_kwargs:
                            eval_kwargs[parameter] = _snapshot_constrained_value(eval_kwargs[parameter])
                        elif parameter in entry.parameter_names:
                            index = entry.parameter_names.index(parameter)
                            if index < len(eval_args):
                                eval_args[index] = _snapshot_constrained_value(eval_args[index])
            call_args, call_kwargs = tuple(eval_args), eval_kwargs
            if self.policy is not None or entry.context_parameter is not None:
                call_args, call_kwargs, bound = entry.bind_call(eval_args, eval_kwargs, self._trusted_context.get())
                if self.policy is not None:
                    for rule in self.policy.argument_rules.get(entry.fqname, ()):
                        value = _rule_input(rule, entry, eval_args, eval_kwargs, bound)
                        problem = "Constrained argument is missing" if value is _MISSING else rule.violation(value, self._trusted_context.get())
                        if problem is not None:
                            raise PolicyViolationError(f"{entry.fqname}: {problem}", hint=_POLICY_HINT)
            self._authorize_call(entry, consume=True)
            try:
                res = entry.callable_fn(*call_args, **call_kwargs)
            except Exception as exc:
                if isinstance(exc, PolicyViolationError):
                    raise
                # An exception may only be reported as Err(...) when the call site
                # actually has a Res channel. Otherwise returning Err would inject a
                # Res value into a slot statically typed as I / F / S / ...
                if entry.wrap_result or isinstance(entry.return_type, ResType):
                    return Err(f"{type(exc).__name__}: {exc}")
                raise VeriTokRuntimeError(
                    f"'{entry.call_ref}' raised {type(exc).__name__}: {exc}; it is "
                    f"declared '{entry.return_type}' with wrap_result=False, so the "
                    f"error has no Res channel to be returned through"
                ) from exc
            self._tick()
            if entry.wrap_result:
                if isinstance(res, (Ok, Err)):
                    return res
                return Ok(res)
            return res

        if isinstance(expr, UserCallExpr):
            callee = program.functions[expr.func_name]
            eval_args = [
                self._eval_expr(a, env, program, None, depth) for a in expr.args
            ]
            return self._call_function(program, callee, eval_args, depth + 1)

        raise VeriTokRuntimeError(f"Unsupported expression at runtime: {expr!r}")

    def _eval_builtin(
        self,
        expr: BuiltinExpr,
        env: dict[str, Any],
        program: Program,
        depth: int,
    ) -> Any:
        op = expr.op
        vals = [self._eval_expr(a, env, program, None, depth) for a in expr.args]
        first = vals[0]

        def lam_call(lam: LambdaExpr, *args: Any) -> Any:
            local = {**env}
            for param, value in zip(lam.params, args):
                local[param.name] = value
            return self._eval_expr(lam.body, local, program, None, depth)

        def need_list(value: Any) -> list[Any]:
            if not isinstance(value, list):
                raise VeriTokRuntimeError(
                    f"'{op}' expected a list, got {type(value).__name__}"
                )
            return value

        def need_nonempty(value: list[Any]) -> list[Any]:
            if not value:
                raise VeriTokRuntimeError(f"'{op}' is undefined for an empty list")
            return value

        if op == "!":
            return not first

        if op == "ts":
            return first if isinstance(first, str) else str(first)
        if op == "tf":
            return float(first)
        if op == "ti":
            return int(first)

        if op == "up":
            return str(first).upper()
        if op == "lo":
            return str(first).lower()
        if op == "tr":
            return str(first).strip()
        if op == "sp":
            if vals[1] == "":
                raise VeriTokRuntimeError("'sp' separator must not be empty")
            return str(first).split(vals[1])
        if op == "jn":
            items = need_list(first)
            for item in items:
                if not isinstance(item, str):
                    raise VeriTokRuntimeError(
                        f"'jn' needs a list of strings, found {describe_value(item)}"
                    )
            return str(vals[1]).join(items)
        if op == "sub":
            return str(first)[vals[1] : vals[2]]

        if op == "ln":
            if isinstance(first, (list, dict, str)):
                return len(first)
            raise VeriTokRuntimeError(
                f"'ln' expected a list, dict or string, got {type(first).__name__}"
            )
        if op == "has":
            if isinstance(first, (list, dict, str)):
                try:
                    return vals[1] in first
                except TypeError as exc:
                    raise VeriTokRuntimeError(
                        f"'has' cannot look for {describe_value(vals[1])} in "
                        f"{type(first).__name__}"
                    ) from exc
            raise VeriTokRuntimeError(
                f"'has' expected a list, dict or string, got {type(first).__name__}"
            )

        if op in ("kz", "vz"):
            if not isinstance(first, dict):
                raise VeriTokRuntimeError(
                    f"'{op}' expected a dict, got {type(first).__name__}"
                )
            return list(first.keys() if op == "kz" else first.values())

        if op == "sm":
            return sum(need_list(first))
        if op == "mn":
            return min(need_nonempty(need_list(first)))
        if op == "mx":
            return max(need_nonempty(need_list(first)))
        if op == "rv":
            return list(reversed(need_list(first)))

        if op == "rng":
            start, stop = (0, first) if len(vals) == 1 else (first, vals[1])
            length = max(0, stop - start)
            # Charged against the step budget, so `rng 100000000` cannot quietly
            # allocate its way out of the sandbox.
            self._charge(length)
            return list(range(start, stop))

        if op == "srt":
            items = need_list(first)
            if expr.fn is None:
                return sorted(items)
            return sorted(items, key=lambda item: lam_call(expr.fn, item))

        if op == "rd":
            acc = vals[1]
            for item in need_list(first):
                acc = lam_call(expr.fn, acc, item)
            return acc

        raise VeriTokRuntimeError(f"Unsupported builtin opcode '{op}'")

    def _eval_binop(
        self, op: str, lv: Any, rv: Any, hint_type: VeriType | None
    ) -> Any:
        try:
            return self._apply_binop(op, lv, rv, hint_type)
        except VeriTokError:
            raise
        except Exception as exc:
            raise VeriTokRuntimeError(
                f"Operator '{op}' failed on {type(lv).__name__} and "
                f"{type(rv).__name__}: {type(exc).__name__}: {exc}"
            ) from exc

    def _apply_binop(
        self, op: str, lv: Any, rv: Any, hint_type: VeriType | None
    ) -> Any:
        # Reached only if something bypasses the short-circuiting path above.
        if op == "&":
            return bool(lv) and bool(rv)
        if op == "|":
            return bool(lv) or bool(rv)
        if op == "+":
            return lv + rv
        if op == "-":
            return lv - rv
        if op == "*":
            return lv * rv
        if op == "/":
            if rv == 0:
                raise VeriTokRuntimeError("Division by zero")
            if hint_type == TYPE_I and isinstance(lv, int) and isinstance(rv, int):
                return lv // rv
            return lv / rv
        if op == "%":
            if rv == 0:
                raise VeriTokRuntimeError("Modulo by zero")
            return lv % rv
        if op == "=":
            return lv == rv
        if op == "!=":
            return lv != rv
        if op == "<":
            return lv < rv
        if op == ">":
            return lv > rv
        if op == "<=":
            return lv <= rv
        if op == ">=":
            return lv >= rv
        raise VeriTokRuntimeError(f"Unknown binary operator '{op}'")


@dataclass(frozen=True)
class DependencyLock:
    """Full compatibility fingerprints, not permissions or an approval signature."""
    contracts: Mapping[str, str] = field(default_factory=dict)
    schema: int = 1
    language_version: str = __version__

    def __post_init__(self) -> None:
        if not isinstance(self.language_version, str) or not self.language_version.strip():
            raise ContractValidationError("Invalid cached language version")
        if type(self.schema) is not int or self.schema != 1:
            raise ContractValidationError("Unsupported dependency-lock schema")
        contracts = dict(self.contracts)
        for name, value in contracts.items():
            if not isinstance(name, str) or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*", name) is None:
                raise ContractValidationError("Invalid qualified dependency name")
            if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
                raise ContractValidationError("Dependencies require full SHA-256 fingerprints")
        object.__setattr__(self, "contracts", types.MappingProxyType(contracts))

    def to_dict(self) -> dict[str, Any]:
        return {"schema": self.schema, "language_version": self.language_version, "contracts": dict(self.contracts)}

    @classmethod
    def from_dict(cls, value: Mapping) -> DependencyLock:
        if set(value) != {"schema", "language_version", "contracts"}:
            raise ContractValidationError("Invalid dependency-lock document")
        return cls(value["contracts"], value["schema"], value["language_version"])

    def validate(self, manifest: Manifest, used: Any = None) -> None:
        if self.language_version != __version__:
            raise ContractValidationError("Cached language version changed; review and compile a fresh candidate", code="VT_LANGUAGE_STALE")
        names = self.contracts if used is None else used
        for name in sorted(names):
            if name not in self.contracts:
                raise ContractValidationError(f"Missing cached dependency: {name}", code="VT_CONTRACT_MISSING", details={"tool": name})
            namespace, function = name.split(".")
            entry = manifest.get(namespace, function)
            if entry is None or entry.contract_digest != self.contracts[name]:
                raise ContractValidationError(f"Stale tool contract: {name}", code="VT_CONTRACT_STALE", details={"tool": name})


class _FrozenManifest(Manifest):
    """Read-only table of captured bindings; does not freeze host globals or services."""
    def __init__(self, entries: Any) -> None:
        object.__setattr__(self, "_entries", types.MappingProxyType({(e.namespace, e.name): e for e in entries}))
        object.__setattr__(self, "_sealed", True)

    def __setattr__(self, name: str, value: Any) -> None:
        raise TypeError("Compiled manifest bindings are immutable")

    def add_entry(self, entry: ManifestEntry) -> ManifestEntry:
        raise TypeError("Compiled manifest bindings are immutable")


def _expression_nodes(value: Any):
    if isinstance(value, Expr):
        yield value
        for description in dataclass_fields(value):
            yield from _expression_nodes(getattr(value, description.name))
    elif isinstance(value, tuple):
        for item in value:
            yield from _expression_nodes(item)


def _reachable_program(program: Program, entry: str) -> tuple[Program, set[str]]:
    pending = [entry]
    functions = {}
    tools = set()
    while pending:
        name = pending.pop()
        if name in functions:
            continue
        if name not in program.functions:
            raise ContractValidationError(f"Unknown reachable function: {name}")
        function = program.functions[name]
        functions[name] = function
        for instruction in function.instructions:
            for node in _expression_nodes(instruction.expr):
                if isinstance(node, UserCallExpr):
                    pending.append(node.func_name)
                elif isinstance(node, ApiCallExpr):
                    tools.add(node.namespace + "." + node.func_name)
    return Program(types.MappingProxyType(functions)), tools


@dataclass(frozen=True)
class CompiledPlan:
    """Host-created immutable executable snapshot; metadata alone is not executable."""
    program: Program
    entry: str
    policy: ExecutionPolicy
    context: ExecutionContext | None
    dependencies: DependencyLock
    source_hash: str
    _manifest: _FrozenManifest = field(repr=False)
    max_steps: int | None = VeriTokVM.DEFAULT_MAX_STEPS
    max_seconds: float | None = None
    max_call_depth: int = 64
    language_version: str = __version__

    def __post_init__(self) -> None:
        if not isinstance(self.policy, ExecutionPolicy) or not isinstance(self.dependencies, DependencyLock):
            raise ContractValidationError("Plans require a host policy and dependency lock")
        if self.context is not None and not isinstance(self.context, ExecutionContext):
            raise ContractValidationError("Plans require a trusted ExecutionContext")
        if not isinstance(self._manifest, _FrozenManifest):
            raise ContractValidationError("Plans require frozen host bindings")
        if not isinstance(self.source_hash, str) or re.fullmatch(r"[0-9a-f]{64}", self.source_hash) is None:
            raise ContractValidationError("Invalid plan source fingerprint")
        for limit in (self.max_steps, self.max_call_depth):
            if limit is not None and (type(limit) is not int or limit < 0):
                raise ContractValidationError("Invalid integer resource limit")
        if self.max_call_depth is None or (self.max_seconds is not None and
                (type(self.max_seconds) not in (int, float) or not _scalar(self.max_seconds) or self.max_seconds < 0)):
            raise ContractValidationError("Invalid plan resource limits")
        frozen, used = _reachable_program(self.program, self.entry)
        object.__setattr__(self, "program", frozen)
        StaticValidator(self._manifest, policy=self.policy).validate(frozen, entry=self.entry)
        self.dependencies.validate(self._manifest, used)
        if set(self.dependencies.contracts) != used:
            raise ContractValidationError("A plan lock must describe exactly its used dependencies")
        if self.policy.require_context and self.context is None:
            raise ContractValidationError("Plan policy requires a trusted execution context", code="VT_CONTEXT_REQUIRED")
        for name in used:
            namespace, function = name.split(".")
            binding = self._manifest.get(namespace, function)
            if binding.binding_signature is None:
                raise ContractValidationError(f"Plan tool needs an inspectable signature: {name}; register a Python wrapper")
            if binding.context_parameter is not None and self.context is None:
                raise ContractValidationError(f"Plan tool requires a trusted execution context: {name}", code="VT_CONTEXT_REQUIRED")
            for rule in self.policy.argument_rules.get(name, ()):
                if rule.equals_context is not None:
                    if self.context is None:
                        raise ContractValidationError(f"Argument rule requires a trusted execution context: {name}", code="VT_CONTEXT_REQUIRED")
                    try:
                        self.context.value(rule.equals_context)
                    except KeyError as exc:
                        raise ContractValidationError(f"Argument rule requires a missing host context field: {name}", code="VT_CONTEXT_FIELD") from exc
        for function in frozen.functions.values():
            for instruction in function.instructions:
                for node in _expression_nodes(instruction.expr):
                    if isinstance(node, ApiCallExpr):
                        binding = self._manifest.get(node.namespace, node.func_name)
                        _static_argument_checks(binding, node, self.policy, self.context)

    def check_compatibility(self, manifest: Manifest) -> None:
        self.dependencies.validate(manifest)

    def to_dict(self) -> dict[str, Any]:
        return {"plan_schema": 1, "language_version": self.language_version, "entry": self.entry,
                "source_hash": self.source_hash, "dependencies": self.dependencies.to_dict(),
                "policy": self.policy.to_dict(), "context": self.context.to_dict() if self.context else None,
                "resources": {"max_steps": self.max_steps, "max_seconds": self.max_seconds,
                              "max_call_depth": self.max_call_depth}}

    @property
    def fingerprint(self) -> str:
        return _json_digest(self.to_dict())


# ============================================================================
# High-Level Interpreter Facade
# ============================================================================


class VeriTokInterpreter:
    """Combines parsing, Phase 1 static validation, and Phase 2 VM execution."""

    def __init__(
        self,
        manifest: Manifest | None = None,
        *,
        max_call_depth: int = 64,
        max_steps: int | None = VeriTokVM.DEFAULT_MAX_STEPS,
        max_seconds: float | None = None,
        check_types: bool = True,
        policy: ExecutionPolicy | None = None,
    ) -> None:
        self.manifest = manifest if manifest is not None else Manifest()
        self.policy = policy
        self.validator = StaticValidator(self.manifest, policy=policy)
        self.vm = VeriTokVM(
            self.manifest,
            max_call_depth=max_call_depth,
            max_steps=max_steps,
            max_seconds=max_seconds,
            check_types=check_types,
            policy=policy,
        )

    @classmethod
    def guarded(cls, manifest: Manifest | None = None, *, policy: ExecutionPolicy | None = None, **limits: Any) -> VeriTokInterpreter:
        """Policy-controlled API: omitted policy grants no external capabilities."""
        return cls(manifest, policy=policy if policy is not None else ExecutionPolicy(), **limits)

    def compile_and_validate(self, source: str, *, entry: str = "f0") -> Program:
        """Parse and validate, raising on the first problem (the hot path)."""
        program = parse_program(source)
        self.validator.validate(program, entry=entry)
        return program

    def diagnose(self, source: str, *, entry: str = "f0") -> list[VeriTokValidationError]:
        """Return every phase-1 problem in one pass, best-effort.

        This is what a self-repair loop should call: one round trip can then fix
        all of them, instead of one error per LLM call. Syntax errors are
        recovered per instruction; a malformed function header is still fatal and
        comes back alone.
        """
        program, errors = parse_program_collecting(source)
        if program is None:
            return errors
        return [*errors, *self.validator.collect(program, entry=entry)]

    def compile_plan(self, source: str, *, entry: str = "f0",
                     context: ExecutionContext | None = None,
                     dependencies: DependencyLock | None = None) -> CompiledPlan:
        """Compile a fresh candidate, or validate cached source against its saved full lock."""
        if not self.vm.check_types:
            raise ContractValidationError("Compiled plans require runtime type checks")
        if dependencies is not None and not isinstance(dependencies, DependencyLock):
            raise TypeError("dependencies must be a DependencyLock")
        policy = self.policy if self.policy is not None else ExecutionPolicy()
        # Capture first, then validate the exact bindings that will be executed.
        captured = _FrozenManifest(self.manifest.entries())
        program, used = _reachable_program(parse_program(source), entry)
        StaticValidator(captured, policy=policy).validate(program, entry=entry)
        if dependencies is not None:
            dependencies.validate(captured, used)
        lock = captured.dependency_lock(used)
        bindings = [e for e in captured.entries() if e.fqname in used]
        return CompiledPlan(program=program, entry=entry, policy=policy, context=context,
                            dependencies=lock, source_hash=hashlib.sha256(source.encode("utf-8")).hexdigest(),
                            _manifest=_FrozenManifest(bindings), language_version=__version__, max_steps=self.vm.max_steps,
                            max_seconds=self.vm.max_seconds, max_call_depth=self.vm.max_call_depth)

    def execute_plan(self, plan: CompiledPlan, args: list[Any] | None = None, *,
                     context: ExecutionContext | None = None) -> Any:
        """Validate current dependency/policy compatibility, then execute only frozen bindings."""
        if not isinstance(plan, CompiledPlan):
            raise TypeError("Only host-created CompiledPlan objects can be executed")
        if plan.language_version != __version__:
            raise ContractValidationError("Language version changed; compile a new plan")
        if plan.context is not None and context is None:
            raise ContractValidationError("A context-bound plan requires an explicit current host context")
        current_policy = self.policy if self.policy is not None else ExecutionPolicy()
        if _json_digest(current_policy.to_dict()) != _json_digest(plan.policy.to_dict()):
            raise ContractValidationError("Host policy changed; compile a new plan")
        if context is not None and (not isinstance(context, ExecutionContext) or plan.context is None or
                                    context.fingerprint != plan.context.fingerprint):
            raise ContractValidationError("Execution context changed; compile a new plan")
        if (self.vm.max_steps, self.vm.max_seconds, self.vm.max_call_depth) != (plan.max_steps, plan.max_seconds, plan.max_call_depth) or not self.vm.check_types:
            raise ContractValidationError("Execution limits changed; compile a new plan")
        plan.check_compatibility(self.manifest)
        vm = VeriTokVM(plan._manifest, policy=plan.policy, max_steps=plan.max_steps,
                       max_seconds=plan.max_seconds, max_call_depth=plan.max_call_depth)
        return vm.execute_program(plan.program, entry=plan.entry, args=args, context=plan.context)

    def run(
        self,
        source: str,
        entry: str = "f0",
        args: list[Any] | None = None,
        *,
        context: ExecutionContext | None = None,
    ) -> Any:
        program = self.compile_and_validate(source, entry=entry)
        return self.vm.execute_program(program, entry=entry, args=args, context=context)


# ============================================================================
# Tests
# ============================================================================


# ============================================================================
# Command-line interface
# ============================================================================


_CLI_USAGE = """usage: veritok.py [check|run|manifest] <file.vt> [options]

  check <file.vt>        report every phase-1 problem (exit 1 if any)
  run <file.vt>          validate, then execute
  manifest               print the manifest a --manifest factory produces

options:
  --entry NAME           entry function (default: f0)
  --args JSON            JSON list of arguments, e.g. '[[1,2,3], 0]'
  --manifest MOD:FACTORY import MOD and call FACTORY() for a Manifest/PyBridge
  --json                 machine-readable output
  --max-steps N          step budget (0 disables it)
  --max-seconds S        wall-clock budget
  --no-type-checks       skip the runtime type contract
  --digest               include the manifest digest in 'manifest' output

With no arguments at all, nothing is executed and this help is printed.
"""


def _load_manifest(spec: str | None) -> Manifest:
    """Resolve `module:factory` into a Manifest.

    The factory is ordinary Python that the caller chose to point at, so it is
    imported and called as given; the default is an EMPTY manifest, which means
    a program that calls any `@ns.func` is rejected rather than quietly granted
    access to the host.
    """
    if not spec:
        return Manifest()
    if ":" not in spec:
        raise SystemExit(f"--manifest expects 'module:factory', got '{spec}'")
    mod_name, factory_name = spec.rsplit(":", 1)
    import importlib

    module = importlib.import_module(mod_name)
    factory = getattr(module, factory_name, None)
    if factory is None:
        raise SystemExit(f"'{mod_name}' has no attribute '{factory_name}'")
    produced = factory() if callable(factory) else factory
    candidate = getattr(produced, "manifest", produced)
    if not (hasattr(candidate, "get") and hasattr(candidate, "entries")):
        raise SystemExit(
            f"'{spec}' produced {type(produced).__name__}, expected Manifest or PyBridge"
        )
    return candidate


def _cli_parse_args(argv: list[str]) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "command": None,
        "path": None,
        "entry": "f0",
        "args": [],
        "manifest": None,
        "json": False,
        "max_steps": VeriTokVM.DEFAULT_MAX_STEPS,
        "max_seconds": None,
        "check_types": True,
        "digest": False,
    }
    rest: list[str] = []
    i = 0
    while i < len(argv):
        token = argv[i]
        if token in ("-h", "--help"):
            print(_CLI_USAGE, end="")
            raise SystemExit(0)
        if token == "--json":
            opts["json"] = True
        elif token == "--digest":
            opts["digest"] = True
        elif token == "--no-type-checks":
            opts["check_types"] = False
        elif token in ("--entry", "--args", "--manifest", "--max-steps", "--max-seconds"):
            if i + 1 >= len(argv):
                raise SystemExit(f"{token} needs a value")
            value = argv[i + 1]
            i += 1
            if token == "--entry":
                opts["entry"] = value
            elif token == "--manifest":
                opts["manifest"] = value
            elif token == "--max-steps":
                steps = int(value)
                opts["max_steps"] = None if steps <= 0 else steps
            elif token == "--max-seconds":
                opts["max_seconds"] = float(value)
            else:
                import json as _json

                parsed = _json.loads(value)
                if not isinstance(parsed, list):
                    raise SystemExit("--args must be a JSON list")
                opts["args"] = parsed
        elif token.startswith("-"):
            raise SystemExit(f"unknown option '{token}'")
        else:
            rest.append(token)
        i += 1

    if rest:
        opts["command"] = rest[0]
    if len(rest) > 1:
        opts["path"] = rest[1]
    if len(rest) > 2:
        raise SystemExit(f"unexpected argument '{rest[2]}'")
    return opts


def main(argv: list[str] | None = None) -> int:
    """Entry point for `python3 veritok.py ...`. Returns the process exit code."""
    import json as _json

    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print(_CLI_USAGE, end="")
        return 0

    opts = _cli_parse_args(argv)
    command = opts["command"]
    if command not in ("check", "run", "manifest"):
        print(f"unknown command '{command}'\n\n{_CLI_USAGE}", end="", file=sys.stderr)
        return 2

    manifest = _load_manifest(opts["manifest"])

    if command == "manifest":
        print(manifest.describe(digest=opts["digest"]))
        return 0

    if not opts["path"]:
        print(f"{command} needs a file\n\n{_CLI_USAGE}", end="", file=sys.stderr)
        return 2
    try:
        source = Path(opts["path"]).read_text(encoding="utf-8")
    except OSError as exc:
        print(f"cannot read '{opts['path']}': {exc}", file=sys.stderr)
        return 2

    interp = VeriTokInterpreter(
        manifest,
        max_steps=opts["max_steps"],
        max_seconds=opts["max_seconds"],
        check_types=opts["check_types"],
    )

    errors = interp.diagnose(source)
    if errors:
        if opts["json"]:
            print(_json.dumps([e.to_dict() for e in errors], indent=2, ensure_ascii=False))
        else:
            for err in errors:
                print(err.render(), file=sys.stderr)
                print(file=sys.stderr)
            noun = "problem" if len(errors) == 1 else "problems"
            print(f"{len(errors)} {noun} found in {opts['path']}", file=sys.stderr)
        return 1

    if command == "check":
        if opts["json"]:
            print(_json.dumps({"ok": True, "errors": []}))
        else:
            print(f"{opts['path']}: ok")
        return 0

    try:
        result = interp.run(source, entry=opts["entry"], args=opts["args"])
    except VeriTokError as exc:
        if opts["json"]:
            print(_json.dumps({"ok": False, "error": exc.to_dict()}, ensure_ascii=False))
        else:
            print(exc.render(), file=sys.stderr)
        return 1

    if opts["json"]:
        if isinstance(result, Ok):
            payload: dict[str, Any] = {"ok": True, "result": {"Ok": result.value}}
        elif isinstance(result, Err):
            payload = {"ok": True, "result": {"Err": result.error}}
        else:
            payload = {"ok": True, "result": result}
        try:
            print(_json.dumps(payload, ensure_ascii=False))
        except TypeError:
            print(_json.dumps({"ok": True, "result": repr(result)}, ensure_ascii=False))
    else:
        print(repr(result))
    return 0


if __name__ == "__main__":
    # Run main() from the canonically-named module. Executing this file as a
    # script creates a '__main__' copy of every class; a --manifest factory that
    # does `from veritok import PyBridge` would then be handed a *different*
    # PyBridge/ResType than the one this process validates with. Importing the
    # module by name first makes both sides share one set of classes.
    try:
        import veritok as _veritok
    except ImportError:
        raise SystemExit(main())
    raise SystemExit(_veritok.main())
