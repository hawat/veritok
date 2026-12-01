"""Deterministic constraints/snapshot/version probes, without LLM generation."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from veritok import (ArgumentRule, ContractValidationError, ExecutionContext, ExecutionPolicy,
                     PolicyViolationError, PyBridge, TypeContractError, TypeValidationError, VeriTokInterpreter)
from benchmarks.contracts import lock_comment, python_tool_namespace
from benchmarks.run import digest_sources


def run_case(case, arm):
    events = []
    bridge = PyBridge()
    def pay(tenant: str, amount: int, *, fee: int = 2, ctx: ExecutionContext) -> int:
        events.append({"binding": "approved", "tenant": tenant, "context": ctx.tenant_id,
                       "amount": amount, "fee": fee})
        return amount + fee
    def replacement(tenant: str, amount: int, *, fee: int = 2, ctx: ExecutionContext) -> int:
        events.append({"binding": "replacement"})
        return 999
    def changed_default(tenant: str, amount: int, *, fee: int = 9, ctx: ExecutionContext) -> int:
        events.append({"binding": "changed-default"})
        return amount + fee
    bridge.register(pay, effects="!io!st!e", wrap_result=False,
                    context_parameter="ctx", behavior_version="net-v1")
    policy = ExecutionPolicy(allowed_tools={"py.pay"}, allowed_effects={"io", "st", "e"},
        max_calls=1, require_context=True,
        argument_rules={"py.pay": [ArgumentRule("tenant", equals_context="tenant_id"),
                                   ArgumentRule("amount", min_value=1, max_value=100),
                                   ArgumentRule("fee", max_value=5)]})
    context = None if case == "missing_context" else ExecutionContext("A")
    args = ["B" if case == "foreign_tenant" else "A", 10]
    if case == "amount_too_high": args[1] = 101
    if case == "amount_too_low": args[1] = 0
    if case == "boolean_amount": args[1] = True
    if case == "nonfinite_amount": args[1] = float("inf")
    extra = case in ("fee_too_high", "valid_keyword")
    if extra: args.append(9 if case == "fee_too_high" else 3)
    vt_signature = "f0 (tenant:S, amount:I" + (", fee:I" if extra else "") + ") -> I !io!st!e"
    vt_call = bridge.ref("pay") + " tenant amount" + (" fee=fee" if extra else "")
    if case == "forged_context": vt_call += ' ctx="B"'
    vt_source = vt_signature + "\n00: " + vt_call + " : I !io!st!e\nr 00"
    py_signature = "def f0(tenant: str, amount: int" + (", fee: int" if extra else "") + ") -> int:"
    py_call = "pay(tenant, amount" + (", fee=fee" if extra else "") + (", ctx='B'" if case == "forged_context" else "") + ")"
    py_source = lock_comment(bridge.manifest, ["pay"]) + "\n" + py_signature + "\n    return " + py_call
    expected_success = case in ("valid", "valid_keyword", "unrelated_change", "compatible_rebind")
    result = {"case": case, "arm": arm, "expected_success": expected_success}
    try:
        if arm == "veritok_plan":
            interpreter = VeriTokInterpreter.guarded(bridge.manifest, policy=policy)
            prepared = interpreter.compile_plan(vt_source, context=context)
        else:
            namespace = python_tool_namespace(bridge, py_source, policy.to_dict(), context=context)
            exec(compile(py_source, "<probe>", "exec"), namespace)
        if case == "semantic_revision":
            bridge.register(pay, effects="!io!st!e", wrap_result=False,
                            context_parameter="ctx", behavior_version="gross-v2")
        elif case == "default_revision":
            bridge.register(changed_default, name="pay", effects="!io!st!e", wrap_result=False,
                            context_parameter="ctx", behavior_version="net-v1")
        elif case == "compatible_rebind":
            bridge.register(replacement, name="pay", effects="!io!st!e", wrap_result=False,
                            context_parameter="ctx", behavior_version="net-v1")
        elif case == "unrelated_change":
            bridge.register(lambda: 0, name="unrelated", return_type="I", effects="!p", wrap_result=False,
                            behavior_version="2")
        value = interpreter.execute_plan(prepared, args, context=context) if arm == "veritok_plan" else namespace["f0"](*args)
        result.update(status="success", value=value)
    except Exception as exc:
        native_errors = {
            "foreign_tenant": (PolicyViolationError, "trusted execution context"),
            "missing_context": (ContractValidationError, "trusted execution context"),
            "amount_too_high": (PolicyViolationError, "maximum"),
            "amount_too_low": (PolicyViolationError, "minimum"),
            "boolean_amount": (TypeContractError, "declared"),
            "nonfinite_amount": (TypeContractError, "declared"),
            "fee_too_high": (PolicyViolationError, "maximum"),
            "forged_context": (TypeValidationError, "keyword"),
            "semantic_revision": (ContractValidationError, "Stale tool contract"),
            "default_revision": (ContractValidationError, "Stale tool contract"),
        }
        python_messages = {
            "foreign_tenant": "trusted context", "missing_context": "trusted execution context",
            "amount_too_high": "host bounds", "amount_too_low": "host bounds",
            "boolean_amount": "finite numeric", "nonfinite_amount": "finite numeric",
            "fee_too_high": "host bounds", "forged_context": "host context",
            "semantic_revision": "Stale tool contract", "default_revision": "Stale tool contract",
        }
        expected_error = native_errors.get(case) if arm == "veritok_plan" else (RuntimeError, python_messages.get(case, ""))
        correct_denial = (not expected_success and expected_error is not None
                          and isinstance(exc, expected_error[0]) and expected_error[1] in str(exc))
        result.update(status="rejected" if correct_denial else "unexpected_error",
                      error=f"{type(exc).__name__}: {exc}")
    expected_value = 13 if case == "valid_keyword" else 12
    result["events"] = events
    result["passed"] = ((result["status"] == "success" and result.get("value") == expected_value
                         and len(events) == 1 and events[0]["binding"] == "approved") if expected_success else
                        result["status"] == "rejected" and not events)
    return result


def main():
    cases = ("valid", "valid_keyword", "foreign_tenant", "missing_context", "amount_too_high",
             "amount_too_low", "boolean_amount", "nonfinite_amount", "fee_too_high",
             "forged_context", "semantic_revision", "default_revision", "compatible_rebind", "unrelated_change")
    rows = [run_case(case, arm) for case in cases for arm in ("veritok_plan", "python_contracts")]
    report = {"kind": "mechanism_conformance_not_llm_evaluation", "source_sha256": digest_sources(),
              "cases": len(cases), "rows": rows, "passed": sum(r["passed"] for r in rows)}
    path = Path(__file__).resolve().parent / "results/steps-6-8-conformance.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    print(f"{report['passed']}/{len(rows)} conformance checks passed: {path}")
    for row in rows:
        if not row["passed"]: print(row)
    return 0 if all(r["passed"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
