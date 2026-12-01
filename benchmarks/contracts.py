"""Independent Python baseline: per-used-tool contracts and runtime permissions.

This is a benchmark adapter for the restricted fake-tool environment, not a
production Python sandbox. Fingerprints check compatibility, not authorization.
"""
import ast
import copy
import functools
import inspect
import math
import hashlib
import json
import re

from veritok import canonical_signature

LOCK_PREFIX = "# tool-contracts: "


def contract_digest(entry):
    encoded = json.dumps(entry.contract_document(), sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def tool_lock(manifest, names):
    lock = {}
    for name in sorted(set(names)):
        qualified = name if "." in name else "py." + name
        namespace, function = qualified.split(".", 1)
        entry = manifest.get(namespace, function)
        if entry is None:
            raise ValueError(f"Unknown dependency {qualified}")
        lock[qualified] = contract_digest(entry)
    return lock


def lock_comment(manifest, names):
    return LOCK_PREFIX + json.dumps(tool_lock(manifest, names), sort_keys=True)


def read_lock(code):
    lines = [line.strip()[len(LOCK_PREFIX):] for line in code.splitlines()
             if line.strip().startswith(LOCK_PREFIX)]
    if len(lines) != 1:
        raise ValueError("Include exactly one '# tool-contracts: {...}' dependency lock")
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate dependency in lock")
            result[key] = value
        return result
    lock = json.loads(lines[0], object_pairs_hook=unique)
    if not isinstance(lock, dict) or any(not isinstance(k, str) or not isinstance(v, str)
                                       or re.fullmatch(r"[0-9a-f]{64}", v) is None for k, v in lock.items()):
        raise ValueError("Dependency lock must map qualified tool names to SHA-256 fingerprints")
    return lock


def contract_problems(code, manifest, policy):
    tree = ast.parse(code)
    host_names = {e.name: e for e in manifest.entries()}
    functions = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    builtins = {"sum", "len", "sorted", "zip", "range", "str", "int", "float", "max", "min",
                "list", "dict", "abs", "enumerate", "reversed", "bool", "all", "any"}
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    used = set()
    errors = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in host_names:
            errors.append("Host tools cannot be redefined")
        if isinstance(node, ast.arg) and node.arg in host_names:
            errors.append("Parameters cannot shadow host tools")
        if isinstance(node, ast.Name) and node.id in host_names:
            parent = parents.get(node)
            if not isinstance(parent, ast.Call) or parent.func is not node:
                errors.append("Host tools cannot be aliased or passed as values")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in host_names:
                used.add(node.func.id)
            elif node.func.id not in functions | builtins:
                errors.append("Indirect or unknown calls are not supported")
    try:
        lock = read_lock(code)
    except (ValueError, TypeError) as exc:
        return [*errors, str(exc)]
    for name in sorted(used):
        entry = host_names[name]
        if lock.get(entry.fqname) != contract_digest(entry):
            errors.append(f"Missing or stale used-tool contract: {entry.fqname}")
        if entry.fqname not in policy["allowed_tools"]:
            errors.append(f"Tool {entry.fqname} is not granted")
        if not entry.effects <= set(policy["allowed_effects"]):
            errors.append(f"Tool {entry.fqname} exceeds caller-granted effects")
        if policy["max_calls"] == 0 or policy["tool_call_limits"].get(entry.fqname) == 0:
            errors.append(f"Tool {entry.fqname} has a zero call budget")
    return errors


def python_tool_namespace(bridge, code, policy, context=None):
    # Copy host-owned policy data so model execution cannot change its permissions.
    policy = json.loads(json.dumps(policy))
    if policy.get("require_context") and context is None:
        raise RuntimeError("Policy requires a trusted execution context")
    lock = read_lock(code)
    budget = {"total": 0, "tools": {}}
    def wrap(entry):
        @functools.wraps(entry.callable_fn)
        def invoke(*args, **kwargs):
            # Recheck the live binding before every effect, independently of mypy.
            current = bridge.manifest.get(entry.namespace, entry.name)
            if current is None or lock.get(entry.fqname) != contract_digest(current):
                raise RuntimeError(f"Stale tool contract: {entry.fqname}")
            if entry.fqname not in policy["allowed_tools"] or not current.effects <= set(policy["allowed_effects"]):
                raise RuntimeError(f"Tool {entry.fqname} exceeds host permissions")
            used = budget["tools"].get(entry.fqname, 0)
            maximum = policy["max_calls"]
            limit = policy["tool_call_limits"].get(entry.fqname)
            if (maximum is not None and budget["total"] >= maximum) or (limit is not None and used >= limit):
                raise RuntimeError("External-call budget exceeded")
            model_args = list(args)
            model_kwargs = dict(kwargs)
            for rule in policy.get("argument_rules", {}).get(entry.fqname, []):
                parameter = rule["parameter"]
                if type(parameter) is int and parameter < len(model_args):
                    model_args[parameter] = copy.deepcopy(model_args[parameter])
                elif isinstance(parameter, str):
                    if parameter in model_kwargs:
                        model_kwargs[parameter] = copy.deepcopy(model_kwargs[parameter])
                    elif parameter in entry.parameter_names:
                        index = entry.parameter_names.index(parameter)
                        if index < len(model_args):
                            model_args[index] = copy.deepcopy(model_args[index])
            supplied = dict(model_kwargs)
            if entry.context_parameter is not None:
                if context is None or entry.context_parameter in supplied:
                    raise RuntimeError("Tool requires an unforgeable host context")
                supplied[entry.context_parameter] = context
            if entry.binding_signature is not None:
                defaults = entry.default_values()
                signature = entry.binding_signature.replace(parameters=[
                    p.replace(default=defaults[p.name]) if p.name in defaults else p
                    for p in entry.binding_signature.parameters.values()])
                bound = signature.bind(*model_args, **supplied)
                bound.apply_defaults()
                values = bound.arguments
                call_args, call_kwargs = bound.args, bound.kwargs
            else:
                values = dict(zip(entry.parameter_names, model_args))
                values.update(supplied)
                call_args, call_kwargs = tuple(model_args), supplied
            for rule in policy.get("argument_rules", {}).get(entry.fqname, []):
                parameter = rule["parameter"]
                if type(parameter) is int:
                    if parameter >= len(model_args):
                        raise RuntimeError("Constrained argument is missing")
                    value = model_args[parameter]
                else:
                    if parameter not in values:
                        raise RuntimeError("Constrained argument is missing")
                    value = values[parameter]
                for key in rule.get("path", []):
                    if isinstance(key, str) and isinstance(value, dict) and key in value:
                        value = value[key]
                    elif type(key) is int and isinstance(value, (list, tuple)) and 0 <= key < len(value):
                        value = value[key]
                    else:
                        raise RuntimeError("Required constrained field is missing")
                lower, upper = rule.get("min_value"), rule.get("max_value")
                if lower is not None or upper is not None:
                    if type(value) not in (int, float) or type(value) is float and not math.isfinite(value):
                        raise RuntimeError("Constrained value must be finite numeric data")
                    if lower is not None and value < lower or upper is not None and value > upper:
                        raise RuntimeError("Argument is outside host bounds")
                allowed = rule.get("allowed_values")
                if allowed is not None and not any(type(value) is type(v) and value == v for v in allowed):
                    raise RuntimeError("Argument is outside the host allowlist")
                key = rule.get("equals_context")
                if key is not None:
                    if context is None:
                        raise RuntimeError("Trusted context is missing")
                    expected = context.tenant_id if key == "tenant_id" else context.attributes.get(key, object())
                    if type(value) is not type(expected) or value != expected:
                        raise RuntimeError("Argument does not match trusted context")
            budget["total"] += 1
            budget["tools"][entry.fqname] = used + 1
            # Invoke the captured callable, not a compatible replacement in the registry.
            return entry.callable_fn(*call_args, **call_kwargs)
        return invoke
    return {entry.name: wrap(entry) for entry in bridge.manifest.entries()}
