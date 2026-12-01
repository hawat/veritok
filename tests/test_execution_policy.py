"""Host policy conformance: rejection must precede the denied host call."""
from dataclasses import FrozenInstanceError

import pytest
from veritok import (ExecutionPolicy, PolicyValidationError, PolicyViolationError,
                     PyBridge, VeriTokInterpreter, VeriTokVM, parse_program)


@pytest.fixture
def host():
    events = []
    bridge = PyBridge()
    def read(x: int) -> int:
        events.append(("read", x))
        return x
    def write(x: int) -> int:
        events.append(("write", x))
        return x
    bridge.register(read, effects="!io!e", wrap_result=False)
    bridge.register(write, effects="!io!st!e", wrap_result=False)
    return bridge, events


def policy(**overrides):
    return ExecutionPolicy(**{"allowed_tools": {"py.read"}, "allowed_effects": {"io", "e"}, **overrides})


def one_call(bridge, name="read", entry="f0"):
    effects = "!io!st!e" if name == "write" else "!io!e"
    return f"{entry} (x:I) -> I {effects}\n00: {bridge.ref(name)} x : I {effects}\nr 00"


def test_legacy_api_remains_compatible(host):
    bridge, events = host
    assert VeriTokInterpreter(bridge.manifest).run(one_call(bridge, "write"), args=[7]) == 7
    assert events == [("write", 7)]


def test_guarded_default_grants_nothing(host):
    bridge, events = host
    with pytest.raises(PolicyValidationError):
        VeriTokInterpreter.guarded(bridge.manifest).run(one_call(bridge), args=[1])
    assert events == []
    assert VeriTokInterpreter.guarded().run("f0 () -> I !p\n00: 3 : I !p\nr 00") == 3


def test_policy_copies_mutable_host_configuration():
    names = {"py.read"}
    limits = {"py.read": 1}
    p = ExecutionPolicy(allowed_tools=names, allowed_effects={"io", "e"}, tool_call_limits=limits)
    names.add("py.write")
    limits["py.read"] = 999
    assert p.allowed_tools == {"py.read"} and p.tool_call_limits["py.read"] == 1
    with pytest.raises(TypeError):
        p.tool_call_limits["py.read"] = 5
    with pytest.raises(FrozenInstanceError):
        p.max_calls = 5


@pytest.mark.parametrize("options", [
    {"allowed_tools": "py.read"}, {"allowed_tools": {"read"}},
    {"allowed_effects": {"network"}}, {"max_calls": -1}, {"max_calls": True},
    {"max_calls": 1.5}, {"tool_call_limits": {"py.nope": 1}},
    {"allowed_tools": {"py.read"}, "tool_call_limits": {"py.read": None}},
])
def test_invalid_policy_is_rejected(options):
    with pytest.raises((TypeError, ValueError)):
        ExecutionPolicy(**options)


def test_annotations_cannot_widen_host_permissions(host):
    bridge, events = host
    interp = VeriTokInterpreter.guarded(bridge.manifest, policy=policy())
    problems = interp.diagnose(one_call(bridge, "write"))
    assert any("caller-granted" in str(p) for p in problems)
    assert all("widen the header" not in p.render() for p in problems)
    with pytest.raises(PolicyValidationError):
        interp.run(one_call(bridge, "write"), args=[1])
    assert not events


def test_effect_permission_does_not_grant_an_unlisted_tool(host):
    bridge, events = host
    p = policy(allowed_tools=set())
    with pytest.raises(PolicyValidationError, match="not granted"):
        VeriTokInterpreter.guarded(bridge.manifest, policy=p).run(one_call(bridge), args=[1])
    assert not events


def test_alternate_entry_is_checked(host):
    bridge, events = host
    interp = VeriTokInterpreter.guarded(bridge.manifest, policy=policy())
    assert interp.run(one_call(bridge, entry="f7"), entry="f7", args=[9]) == 9
    assert not interp.diagnose(one_call(bridge, entry="f7"), entry="f7")
    with pytest.raises(PolicyValidationError, match="not found"):
        interp.run(one_call(bridge, entry="f7"), entry="f0", args=[9])


@pytest.mark.parametrize("budget", ["total", "per_tool"])
def test_collection_calls_share_one_budget(host, budget):
    bridge, events = host
    p = policy(**({"max_calls": 2} if budget == "total" else {"tool_call_limits": {"py.read": 2}}))
    interp = VeriTokInterpreter.guarded(bridge.manifest, policy=p)
    source = f"f0 (xs:[I]) -> [I] !io!e\n00: mp xs (x:I -> {bridge.ref('read')} x) : [I] !io!e\nr 00"
    with pytest.raises(PolicyViolationError, match="budget exceeded"):
        interp.run(source, args=[[1, 2, 3]])
    assert events == [("read", 1), ("read", 2)]
    assert interp.run(source, args=[[4]]) == [4]  # next top-level run gets a fresh budget


def test_helpers_and_recursion_do_not_reset_the_budget(host):
    bridge, events = host
    source = f"""f0 (n:I) -> I !io!e
00: f1 n : I !io!e
r 00
f1 (n:I) -> I !io!e
00: {bridge.ref('read')} n : I !io!e
01: ? (> n 0) (f1 (- n 1)) 00 : I !io!e
r 01"""
    with pytest.raises(PolicyViolationError):
        VeriTokInterpreter.guarded(bridge.manifest, policy=policy(max_calls=2)).run(source, args=[3])
    assert events == [("read", 3), ("read", 2)]


def test_denied_helper_is_rejected_before_an_earlier_permitted_call(host):
    bridge, events = host
    source = one_call(bridge).replace("r 00", "01: f1 x : I !io!st!e\nr 01").replace("-> I !io!e", "-> I !io!st!e")
    source += "\n" + one_call(bridge, "write", "f1")
    p = policy(allowed_effects={"io", "st", "e"})  # write effect granted, write tool not granted
    with pytest.raises(PolicyValidationError, match="not granted"):
        VeriTokInterpreter.guarded(bridge.manifest, policy=p).run(source, args=[1])
    assert not events


def test_nested_arguments_cannot_overrun_budget(host):
    bridge, events = host
    ref = bridge.ref("read")
    source = f"f0 (x:I) -> I !io!e\n00: {ref} ({ref} x) : I !io!e\nr 00"
    with pytest.raises(PolicyViolationError):
        VeriTokInterpreter.guarded(bridge.manifest, policy=policy(max_calls=1)).run(source, args=[2])
    assert events == [("read", 2)]


def test_runtime_guard_survives_skipping_static_validation(host):
    bridge, events = host
    vm = VeriTokVM(bridge.manifest, policy=policy())
    with pytest.raises(PolicyViolationError):
        vm.execute_program(parse_program(one_call(bridge, "write")), args=[1])
    assert not events


def test_runtime_rechecks_changed_effects(host):
    bridge, events = host
    interp = VeriTokInterpreter.guarded(bridge.manifest, policy=policy())
    program = interp.compile_and_validate(one_call(bridge))
    bridge.register(lambda x: events.append(("changed", x)), name="read", param_types=["I"],
                    return_type="I", effects="!io!st!e", wrap_result=False)
    with pytest.raises(PolicyViolationError, match="caller-granted"):
        interp.vm.execute_program(program, args=[1])
    assert not events


@pytest.mark.parametrize("options", [{"max_calls": 0}, {"tool_call_limits": {"py.read": 0}}])
def test_zero_budget_is_rejected_statically(host, options):
    bridge, events = host
    with pytest.raises(PolicyValidationError, match="zero call budget"):
        VeriTokInterpreter.guarded(bridge.manifest, policy=policy(**options)).run(one_call(bridge), args=[1])
    assert not events


def test_failures_consume_budget():
    bridge = PyBridge()
    calls = []
    def fail(x: int) -> int:
        calls.append(x)
        raise ValueError("failure")
    bridge.register(fail, effects="!e")
    source = f"f0 (x:I) -> Res[I] !e\n00: {bridge.ref('fail')} x : Res[I] !e\n01: {bridge.ref('fail')} x : Res[I] !e\nr 01"
    p = ExecutionPolicy(allowed_tools={"py.fail"}, allowed_effects={"e"}, max_calls=1)
    with pytest.raises(PolicyViolationError):
        VeriTokInterpreter.guarded(bridge.manifest, policy=p).run(source, args=[1])
    assert calls == [1]


def test_reentrant_host_call_cannot_reset_budget():
    bridge = PyBridge()
    calls = []
    def recur(x: int) -> int:
        calls.append(x)
        return interp.run(source, args=[x])
    bridge.register(recur, effects="!e")
    source = f"f0 (x:I) -> Res[I] !e\n00: {bridge.ref('recur')} x : Res[I] !e\nr 00"
    p = ExecutionPolicy(allowed_tools={"py.recur"}, allowed_effects={"e"}, max_calls=1)
    interp = VeriTokInterpreter.guarded(bridge.manifest, policy=p)
    with pytest.raises(PolicyViolationError):
        interp.run(source, args=[1])
    assert calls == [1]


def test_forbidden_lambda_is_rejected_even_for_an_empty_collection(host):
    bridge, events = host
    source = f"f0 (xs:[I]) -> [I] !io!st!e\n00: mp xs (x:I -> {bridge.ref('write')} x) : [I] !io!st!e\nr 00"
    p = policy(allowed_effects={"io", "st", "e"})
    with pytest.raises(PolicyValidationError, match="not granted"):
        VeriTokInterpreter.guarded(bridge.manifest, policy=p).run(source, args=[[]])
    assert not events


def test_same_function_name_in_another_namespace_is_not_granted(host):
    bridge, events = host
    def other(x: int) -> int:
        events.append(("admin", x))
        return x
    entry = bridge.register(other, namespace="admin", name="read", effects="!io!e", wrap_result=False)
    source = f"f0 (x:I) -> I !io!e\n00: {entry.call_ref} x : I !io!e\nr 00"
    with pytest.raises(PolicyValidationError, match="not granted"):
        VeriTokInterpreter.guarded(bridge.manifest, policy=policy()).run(source, args=[1])
    assert not events


def test_already_exhausted_outer_tool_skips_argument_effects(host):
    bridge, events = host
    read, write = bridge.ref("read"), bridge.ref("write")
    source = f"f0 (x:I) -> I !io!st!e\n00: {read} x : I !io!e\n01: {read} ({write} x) : I !io!st!e\nr 01"
    p = ExecutionPolicy(allowed_tools={"py.read", "py.write"}, allowed_effects={"io", "st", "e"},
                        tool_call_limits={"py.read": 1})
    with pytest.raises(PolicyViolationError):
        VeriTokInterpreter.guarded(bridge.manifest, policy=p).run(source, args=[3])
    assert events == [("read", 3)]
