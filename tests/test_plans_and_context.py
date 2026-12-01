"""Steps 6-8: effect-boundary constraints, immutable plans and contract drift."""
from dataclasses import FrozenInstanceError, replace
import json
import math

import pytest
from veritok import (ArgumentRule, CompiledPlan, ContractValidationError, DependencyLock,
                     ExecutionContext, ExecutionPolicy, PolicyValidationError, PolicyViolationError,
                     PyBridge, TypeContractError, TypeValidationError, VeriTokInterpreter, parse_program)


@pytest.fixture
def app():
    events = []
    bridge = PyBridge()
    def pay(tenant: str, amount: int, *, fee: int = 2, ctx: ExecutionContext) -> int:
        events.append((tenant, amount, fee, ctx.tenant_id))
        return amount + fee
    bridge.register(pay, effects="!io!st!e", wrap_result=False,
                    context_parameter="ctx", behavior_version="net-v1")
    policy = ExecutionPolicy(allowed_tools={"py.pay"}, allowed_effects={"io", "st", "e"}, max_calls=2,
        require_context=True, argument_rules={"py.pay": [ArgumentRule("tenant", equals_context="tenant_id"),
            ArgumentRule("amount", min_value=1, max_value=100), ArgumentRule("fee", max_value=5)]})
    interpreter = VeriTokInterpreter.guarded(bridge.manifest, policy=policy)
    source = f"f0 (tenant:S, amount:I) -> I !io!st!e\n00: {bridge.ref('pay')} tenant amount : I !io!st!e\nr 00"
    return bridge, interpreter, source, events


def test_guarded_call_injects_host_context_and_checks_effective_defaults(app):
    bridge, interpreter, source, events = app
    assert "ctx" not in dict(bridge.manifest.get("py", "pay").kwarg_types)
    assert interpreter.run(source, args=["A", 10], context=ExecutionContext("A")) == 12
    assert events == [("A", 10, 2, "A")]


@pytest.mark.parametrize("args,context", [(["B", 10], ExecutionContext("A")),
                                          (["A", 0], ExecutionContext("A")),
                                          (["A", 101], ExecutionContext("A")),
                                          (["A", 10], None)])
def test_invalid_runtime_claims_stop_before_host_effect(app, args, context):
    _, interpreter, source, events = app
    with pytest.raises(PolicyViolationError):
        interpreter.run(source, args=args, context=context)
    assert events == []


def test_context_and_policy_configuration_are_copied():
    attributes = {"region": "PL"}
    rules = {"py.f": [{"parameter": 0, "path": ["qty"], "max_value": 3}]}
    context = ExecutionContext("A", attributes)
    policy = ExecutionPolicy(allowed_tools={"py.f"}, argument_rules=rules)
    attributes["region"] = "US"
    rules["py.f"][0]["path"].append("wrong")
    rules["py.f"][0]["max_value"] = 999
    assert context.value("region") == "PL"
    assert policy.argument_rules["py.f"][0].path == ("qty",)
    assert policy.argument_rules["py.f"][0].max_value == 3
    assert ExecutionPolicy(**policy.to_dict()).to_dict() == policy.to_dict()
    with pytest.raises(TypeError):
        context.attributes["region"] = "US"


@pytest.mark.parametrize("value", [True, float("nan"), float("inf"), "20"])
def test_numeric_rule_does_not_accept_boolean_nonfinite_or_text(value):
    assert ArgumentRule(0, min_value=0, max_value=100).violation(value, None)


def test_allowlist_is_type_strict():
    assert ArgumentRule(0, allowed_values=(1,)).violation(True, None)
    assert ArgumentRule(0, allowed_values=(1,)).violation(1.0, None)
    assert ArgumentRule(0, allowed_values=(1,)).violation(1, None) is None


@pytest.mark.parametrize("options", [{"parameter": -1}, {"parameter": True},
    {"parameter": "x", "min_value": True}, {"parameter": "x", "max_value": float("inf")},
    {"parameter": "x", "min_value": 5, "max_value": 2},
    {"parameter": "x", "allowed_values": "AB"}, {"parameter": "x", "path": (-1,)}])
def test_invalid_argument_rules_are_rejected(options):
    with pytest.raises(ValueError):
        ArgumentRule(**options)


def test_nested_record_constraint_blocks_foreign_tenant_and_missing_fields():
    calls = []
    bridge = PyBridge()
    def submit(row: dict[str, str]) -> str:
        calls.append(row)
        return "ok"
    bridge.register(submit, effects="!io!st!e", wrap_result=False)
    policy = ExecutionPolicy(allowed_tools={"py.submit"}, allowed_effects={"io", "st", "e"}, require_context=True,
                             argument_rules={"py.submit": [ArgumentRule(0, path=("tenant",), equals_context="tenant_id")]})
    interp = VeriTokInterpreter.guarded(bridge.manifest, policy=policy)
    source = f"f0 (row:{{S:S}}) -> S !io!st!e\n00: {bridge.ref('submit')} row : S !io!st!e\nr 00"
    for row in ({"tenant": "B"}, {}):
        with pytest.raises(PolicyViolationError):
            interp.run(source, args=[row], context=ExecutionContext("A"))
    assert not calls
    assert interp.run(source, args=[{"tenant": "A"}], context=ExecutionContext("A")) == "ok"


def test_literal_bound_violation_is_static(app):
    _, interpreter, source, events = app
    source = source.replace("tenant amount :", 'tenant 101 :')
    with pytest.raises(PolicyValidationError, match="maximum"):
        interpreter.compile_plan(source, context=ExecutionContext("A"))
    assert not events


def test_literal_foreign_tenant_is_rejected_when_compiling_context(app):
    _, interpreter, source, events = app
    source = source.replace("tenant amount :", '"B" amount :')
    with pytest.raises(PolicyValidationError, match="trusted execution context"):
        interpreter.compile_plan(source, context=ExecutionContext("A"))
    assert not events


def test_model_cannot_supply_injected_context(app):
    _, interpreter, source, events = app
    with pytest.raises(TypeValidationError):
        interpreter.run(source.replace("tenant amount :", 'tenant amount ctx="B" :'),
                        args=["A", 10], context=ExecutionContext("A"))
    assert not events


def test_context_cleanup_and_reentry_cannot_switch_tenant():
    calls = []
    bridge = PyBridge()
    def nested(x: int, *, ctx: ExecutionContext) -> int:
        calls.append(ctx.tenant_id)
        if ctx.tenant_id == "A":
            return interp.run(source, args=[x], context=ExecutionContext("B"))
        return x
    bridge.register(nested, context_parameter="ctx", effects="!e", wrap_result=False)
    policy = ExecutionPolicy(allowed_tools={"py.nested"}, allowed_effects={"e"}, require_context=True)
    interp = VeriTokInterpreter.guarded(bridge.manifest, policy=policy)
    source = f"f0 (x:I) -> I !e\n00: {bridge.ref('nested')} x : I !e\nr 00"
    with pytest.raises(PolicyViolationError, match="replace the trusted context"):
        interp.run(source, args=[1], context=ExecutionContext("A"))
    assert calls == ["A"]
    assert interp.run(source, args=[2], context=ExecutionContext("B")) == 2
    assert calls == ["A", "B"]


def test_plan_and_binding_tables_are_immutable(app):
    bridge, interp, source, _ = app
    plan = interp.compile_plan(source, context=ExecutionContext("A"))
    with pytest.raises(FrozenInstanceError):
        plan.entry = "f1"
    with pytest.raises(TypeError):
        plan.program.functions["f0"] = None
    with pytest.raises(TypeError):
        plan.dependencies.contracts["py.pay"] = "0" * 64
    with pytest.raises(TypeError):
        plan._manifest.add_entry(bridge.manifest.get("py", "pay"))
    with pytest.raises(TypeError):
        plan._manifest._entries = {}
    assert len(plan.fingerprint) == 64
    assert json.loads(json.dumps(plan.to_dict())) == plan.to_dict()
    assert interp.execute_plan(plan, ["A", 10], context=ExecutionContext("A")) == 12


def test_same_contract_rebinding_cannot_replace_the_approved_callable():
    events = []
    b = PyBridge()
    def first(x: int) -> int:
        events.append("approved")
        return x + 1
    def replacement(x: int) -> int:
        events.append("replacement")
        return x + 99
    b.register(first, name="f", effects="!e", wrap_result=False)
    p = ExecutionPolicy(allowed_tools={"py.f"}, allowed_effects={"e"})
    i = VeriTokInterpreter.guarded(b.manifest, policy=p)
    source = f"f0 (x:I) -> I !e\n00: {b.ref('f')} x : I !e\nr 00"
    plan = i.compile_plan(source)
    b.register(replacement, name="f", effects="!e", wrap_result=False)
    assert i.execute_plan(plan, [1]) == 2
    assert events == ["approved"]


def test_registry_change_during_execution_cannot_hot_swap_the_next_binding():
    events = []
    b = PyBridge()
    def replacement(x: int) -> int:
        events.append("replacement")
        return 999
    def trigger(x: int) -> int:
        b.register(replacement, name="second", effects="!e", wrap_result=False, behavior_version="2")
        return x
    def second(x: int) -> int:
        events.append("approved")
        return x + 1
    b.register(trigger, effects="!e", wrap_result=False)
    b.register(second, effects="!e", wrap_result=False)
    p = ExecutionPolicy(allowed_tools={"py.trigger", "py.second"}, allowed_effects={"e"})
    i = VeriTokInterpreter.guarded(b.manifest, policy=p)
    source = f"f0 (x:I) -> I !e\n00: {b.ref('trigger')} x : I !e\n01: {b.ref('second')} 00 : I !e\nr 01"
    plan = i.compile_plan(source)
    assert i.execute_plan(plan, [1]) == 2
    assert events == ["approved"]
    with pytest.raises(ContractValidationError):
        i.execute_plan(plan, [1])


def test_semantic_revision_invalidates_cache_even_with_identical_short_hash(app):
    b, i, source, events = app
    plan = i.compile_plan(source, context=ExecutionContext("A"))
    old = b.manifest.get("py", "pay")
    b.register(old.callable_fn, name="pay", effects="!io!st!e", wrap_result=False,
               context_parameter="ctx", behavior_version="gross-v2")
    assert b.ref("pay") == old.call_ref
    with pytest.raises(ContractValidationError, match="Stale tool contract"):
        i.execute_plan(plan, ["A", 10], context=ExecutionContext("A"))
    with pytest.raises(ContractValidationError):
        i.compile_plan(source, dependencies=plan.dependencies, context=ExecutionContext("A"))
    assert not events


def test_default_change_invalidates_cache_with_unchanged_legacy_signature():
    b = PyBridge()
    def old(x: int, *, fee: int = 2) -> int:
        return x + fee
    def new(x: int, *, fee: int = 5) -> int:
        return x + fee
    first = b.register(old, name="f", effects="!p", wrap_result=False)
    i = VeriTokInterpreter.guarded(b.manifest, policy=ExecutionPolicy(allowed_tools={"py.f"}))
    source = f"f0 (x:I) -> I !p\n00: {b.ref('f')} x : I !p\nr 00"
    plan = i.compile_plan(source)
    second = b.register(new, name="f", effects="!p", wrap_result=False)
    assert first.call_ref == second.call_ref and first.contract_digest != second.contract_digest
    with pytest.raises(ContractValidationError):
        i.execute_plan(plan, [1])


def test_used_lock_ignores_unrelated_changes_and_unused_helpers(app):
    b, i, source, _ = app
    def unused(x: int) -> int:
        return x
    first = b.register(unused, effects="!p", wrap_result=False)
    source += f"\nf9 (x:I) -> I !p\n00: {first.call_ref} x : I !p\nr 00"
    plan = i.compile_plan(source, context=ExecutionContext("A"))
    assert set(plan.program.functions) == {"f0"}
    assert set(plan.dependencies.contracts) == {"py.pay"}
    b.register(unused, effects="!io!st!e", wrap_result=False, behavior_version="2")
    assert i.execute_plan(plan, ["A", 10], context=ExecutionContext("A")) == 12
    assert DependencyLock.from_dict(plan.dependencies.to_dict()).contracts == plan.dependencies.contracts


def test_missing_cached_dependency_is_rejected(app):
    _, i, source, _ = app
    with pytest.raises(ContractValidationError, match="Missing cached dependency"):
        i.compile_plan(source, dependencies=DependencyLock(), context=ExecutionContext("A"))


def test_policy_context_and_limits_changes_require_a_new_plan(app):
    _, i, source, events = app
    plan = i.compile_plan(source, context=ExecutionContext("A"))
    with pytest.raises(ContractValidationError, match="context changed"):
        i.execute_plan(plan, ["A", 10], context=ExecutionContext("B"))
    i.policy = replace(i.policy, max_calls=99)
    with pytest.raises(ContractValidationError, match="policy changed"):
        i.execute_plan(plan, ["A", 10], context=ExecutionContext("A"))
    i.policy = plan.policy
    i.vm.max_steps = 10
    with pytest.raises(ContractValidationError, match="limits changed"):
        i.execute_plan(plan, ["A", 10], context=ExecutionContext("A"))
    assert not events


def test_metadata_cannot_be_executed_as_a_trusted_plan(app):
    _, i, source, events = app
    plan = i.compile_plan(source, context=ExecutionContext("A"))
    with pytest.raises(TypeError):
        i.execute_plan(plan.to_dict(), ["A", 10])
    assert not events


def test_mutating_original_defaults_does_not_change_frozen_effective_values():
    b = PyBridge()
    defaults = [1]
    def f(x: int, *, items: list[int] = defaults) -> int:
        items.append(x)
        return sum(items)
    b.register(f, effects="!p", wrap_result=False)
    i = VeriTokInterpreter.guarded(b.manifest, policy=ExecutionPolicy(allowed_tools={"py.f"}))
    source = f"f0 (x:I) -> I !p\n00: {b.ref('f')} x : I !p\nr 00"
    plan = i.compile_plan(source)
    defaults.append(999)
    f.__kwdefaults__ = {"items": [777]}
    assert i.execute_plan(plan, [2]) == 3
    assert i.execute_plan(plan, [2]) == 3


def test_restricted_default_is_checked_before_effect():
    events = []
    b = PyBridge()
    def f(*, fee: int = 50) -> int:
        events.append(fee)
        return fee
    b.register(f, effects="!io!e", wrap_result=False)
    p = ExecutionPolicy(allowed_tools={"py.f"}, allowed_effects={"io", "e"},
                         argument_rules={"py.f": [ArgumentRule("fee", max_value=5)]})
    i = VeriTokInterpreter.guarded(b.manifest, policy=p)
    source = f"f0 () -> I !io!e\n00: {b.ref('f')} : I !io!e\nr 00"
    with pytest.raises(PolicyValidationError):
        i.compile_plan(source)
    assert not events


def test_opaque_defaults_need_an_explicit_wrapper_for_plans():
    b = PyBridge()
    def f(x: int, *, token: object = object()) -> int:
        return x
    b.register(f, effects="!p", wrap_result=False)
    i = VeriTokInterpreter.guarded(b.manifest, policy=ExecutionPolicy(allowed_tools={"py.f"}))
    source = f"f0 (x:I) -> I !p\n00: {b.ref('f')} x : I !p\nr 00"
    assert i.run(source, args=[1]) == 1
    with pytest.raises(ContractValidationError, match="serializable defaults"):
        i.compile_plan(source)


def test_full_contract_distinguishes_numeric_default_types():
    b = PyBridge()
    def a(*, rate: float = 1) -> float:
        return rate
    def z(*, rate: float = 1.0) -> float:
        return rate
    one = b.register(a, name="f", effects="!p", wrap_result=False)
    two = b.register(z, name="f", effects="!p", wrap_result=False)
    assert one.sig_hash == two.sig_hash
    assert one.contract_digest != two.contract_digest


def test_required_keyword_is_rejected_before_any_call():
    b = PyBridge()
    calls = []
    def f(*, quantity: int) -> int:
        calls.append(quantity)
        return quantity
    b.register(f, effects="!io!st!e", wrap_result=False)
    source = f"f0 () -> I !io!st!e\n00: {b.ref('f')} : I !io!st!e\nr 00"
    with pytest.raises(TypeValidationError, match="host binding"):
        VeriTokInterpreter(b.manifest).run(source)
    assert not calls


def test_plan_compilation_without_policy_denies_external_calls():
    b = PyBridge()
    def f(x: int) -> int:
        return x
    b.register(f, effects="!p", wrap_result=False)
    source = f"f0 (x:I) -> I !p\n00: {b.ref('f')} x : I !p\nr 00"
    with pytest.raises(PolicyValidationError):
        VeriTokInterpreter(b.manifest).compile_plan(source)
    i = VeriTokInterpreter()
    pure = i.compile_plan("f0 () -> I !p\n00: 3 : I !p\nr 00")
    assert i.execute_plan(pure) == 3


def test_context_bound_plan_requires_current_request_context(app):
    _, i, source, events = app
    plan = i.compile_plan(source, context=ExecutionContext("A"))
    with pytest.raises(ContractValidationError, match="explicit current host context"):
        i.execute_plan(plan, ["A", 10])
    assert not events


def test_plan_fingerprint_captures_language_version(monkeypatch):
    import veritok
    i = VeriTokInterpreter()
    plan = i.compile_plan("f0 () -> I !p\n00: 3 : I !p\nr 00")
    fingerprint = plan.fingerprint
    monkeypatch.setattr(veritok, "__version__", "changed")
    assert plan.fingerprint == fingerprint
    with pytest.raises(ContractValidationError, match="Language version changed"):
        i.execute_plan(plan)


def test_context_rule_requires_context_even_without_global_context_flag():
    b = PyBridge()
    def f(tenant: str) -> str:
        return tenant
    b.register(f, effects="!p", wrap_result=False)
    policy = ExecutionPolicy(allowed_tools={"py.f"},
                             argument_rules={"py.f": [ArgumentRule("tenant", equals_context="tenant_id")]})
    i = VeriTokInterpreter.guarded(b.manifest, policy=policy)
    source = f"f0 (tenant:S) -> S !p\n00: {b.ref('f')} tenant : S !p\nr 00"
    with pytest.raises(ContractValidationError, match="requires a trusted execution context"):
        i.compile_plan(source)
    policy = replace(policy, argument_rules={"py.f": [ArgumentRule("tenant", equals_context="region")]})
    i = VeriTokInterpreter.guarded(b.manifest, policy=policy)
    with pytest.raises(ContractValidationError, match="missing host context field"):
        i.compile_plan(source, context=ExecutionContext("A"))


def test_cached_lock_is_pruned_to_used_tools_after_an_unrelated_change(app):
    b, i, source, _ = app
    def unrelated() -> int:
        return 0
    b.register(unrelated, effects="!p", wrap_result=False)
    cached = b.manifest.dependency_lock({"py.pay", "py.unrelated"})
    b.register(unrelated, effects="!p", wrap_result=False, behavior_version="2")
    plan = i.compile_plan(source, dependencies=cached, context=ExecutionContext("A"))
    assert set(plan.dependencies.contracts) == {"py.pay"}
    assert i.execute_plan(plan, ["A", 10], context=ExecutionContext("A")) == 12


def test_explicit_keyword_argument_is_constrained_at_runtime(app):
    b, i, _, events = app
    source = f"f0 (tenant:S, amount:I, fee:I) -> I !io!st!e\n00: {b.ref('pay')} tenant amount fee=fee : I !io!st!e\nr 00"
    plan = i.compile_plan(source, context=ExecutionContext("A"))
    with pytest.raises(PolicyViolationError, match="maximum"):
        i.execute_plan(plan, ["A", 10, 9], context=ExecutionContext("A"))
    assert not events


def test_policy_default_capture_and_rule_selection_reject_wrong_parameters(app):
    _, i, source, _ = app
    for selector in ("does_not_exist", 99, "ctx"):
        i.policy = replace(i.policy, argument_rules={"py.pay": [ArgumentRule(selector, max_value=10)]})
        with pytest.raises(PolicyValidationError, match="Unknown"):
            i.compile_plan(source, context=ExecutionContext("A"))


def test_plan_rejects_disabled_type_checks():
    i = VeriTokInterpreter(check_types=False)
    with pytest.raises(ContractValidationError, match="runtime type checks"):
        i.compile_plan("f0 () -> I !p\n00: 3 : I !p\nr 00")


def test_plan_uses_transitive_dependencies_inside_helpers_and_lambdas():
    b = PyBridge()
    def f(x: int) -> int:
        return x + 1
    b.register(f, effects="!p", wrap_result=False)
    i = VeriTokInterpreter.guarded(b.manifest, policy=ExecutionPolicy(allowed_tools={"py.f"}, max_calls=2))
    source = f"f0 (xs:[I]) -> [I] !p\n00: mp xs (x:I -> f1 x) : [I] !p\nr 00\nf1 (x:I) -> I !p\n00: {b.ref('f')} x : I !p\nr 00"
    plan = i.compile_plan(source)
    assert set(plan.program.functions) == {"f0", "f1"}
    assert set(plan.dependencies.contracts) == {"py.f"}
    assert i.execute_plan(plan, [[1, 2]]) == [2, 3]
    with pytest.raises(PolicyViolationError):
        i.execute_plan(plan, [[1, 2, 3]])


def test_pure_docstring_changes_do_not_invalidate_semantic_contract():
    b = PyBridge()
    def f(x: int) -> int:
        return x
    first = b.register(f, effects="!p", wrap_result=False, doc="old wording")
    second = b.register(f, effects="!p", wrap_result=False, doc="new wording")
    assert first.contract_digest == second.contract_digest


def test_constrained_record_is_isolated_between_check_and_invocation(monkeypatch):
    original_record = {"tenant": "A"}
    events = []
    b = PyBridge()
    def consume(row: dict[str, str]) -> str:
        events.append(row["tenant"])
        return row["tenant"]
    b.register(consume, effects="!io!st!e", wrap_result=False)
    p = ExecutionPolicy(allowed_tools={"py.consume"}, allowed_effects={"io", "st", "e"},
                         argument_rules={"py.consume": [ArgumentRule("row", path=("tenant",), equals_context="tenant_id")]})
    i = VeriTokInterpreter.guarded(b.manifest, policy=p)
    source = f"f0 (row:{{S:S}}) -> S !io!st!e\n00: {b.ref('consume')} row : S !io!st!e\nr 00"
    original_check = ArgumentRule.violation
    def mutate_caller_data_after_check(rule, value, context, **options):
        result = original_check(rule, value, context, **options)
        original_record["tenant"] = "B"
        return result
    monkeypatch.setattr(ArgumentRule, "violation", mutate_caller_data_after_check)
    assert i.run(source, args=[original_record], context=ExecutionContext("A")) == "A"
    assert original_record["tenant"] == "B" and events == ["A"]


def test_source_cache_lock_rejects_language_drift_even_without_tools(monkeypatch):
    import veritok
    i = VeriTokInterpreter()
    source = "f0 () -> I !p\n00: 3 : I !p\nr 00"
    cached = i.compile_plan(source).dependencies
    monkeypatch.setattr(veritok, "__version__", "changed")
    with pytest.raises(ContractValidationError, match="Cached language version changed"):
        i.compile_plan(source, dependencies=cached)
