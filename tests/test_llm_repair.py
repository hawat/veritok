"""Compile-only repair, bounded patches, stable diagnostics and scoped prompts."""
from dataclasses import replace
import hashlib

import pytest
from veritok import (ExecutionContext, ExecutionPolicy, PyBridge, VeriTokInterpreter)
from veritok_llm import (CandidateTracker, GenerationRequest, ModelReply, RepairOutputError,
    SourceEdit, SourcePatch, build_prompt, candidate_fingerprint, generate_plan,
    parse_candidate, repair_messages)

BAD = "f0 (xs:[S]) -> [S] !p\n00: fl xs (x:S -> tr x) : [S] !p\nr 00"
GOOD = BAD.replace("00: fl", "00: mp")
REQUEST = GenerationRequest("Strip whitespace from each string, preserving every element.", "f0 (xs:[S]) -> [S] !p")


def test_filter_diagnostic_has_stable_code_and_actionable_alternatives():
    problem = VeriTokInterpreter.guarded().diagnose(BAD)[0]
    data = problem.to_dict()
    assert data["code"] == "VT_FILTER_PREDICATE" and data["details"]["actual_type"] == "S"
    assert "mp" in data["hint"] and "boolean" in data["hint"]
    assert data["function"] == "f0" and data["line"] == "00"


def test_one_repair_can_produce_a_valid_plan():
    calls = []
    def model(messages):
        calls.append(messages)
        assert "VT_FILTER_PREDICATE" in str(messages) and "mp" in str(messages)
        return ModelReply("```veritok\n" + GOOD + "\n```", 20, 10, 0.1)
    i = VeriTokInterpreter.guarded()
    result = generate_plan(i, REQUEST, model, initial_source=BAD)
    assert result.status == "ready" and len(calls) == 1
    assert result.attempts[0].input_tokens == 20
    assert i.execute_plan(result.plan, [[" a ", ""]]) == ["a", ""]


def test_valid_initial_source_does_not_spend_a_model_call():
    def model(messages):
        raise AssertionError("Already valid")
    result = generate_plan(VeriTokInterpreter.guarded(), REQUEST, model, initial_source=GOOD)
    assert result.status == "ready" and not result.attempts


def test_identical_failed_candidate_stops_after_first_repair():
    calls = []
    def model(messages):
        calls.append(messages)
        return BAD + "\n# a cosmetic change"
    result = generate_plan(VeriTokInterpreter.guarded(), REQUEST, model, initial_source=BAD, max_attempts=5)
    assert result.status == "stalled" and len(calls) == 1


def test_a_b_a_cycle_stops_without_another_request():
    b = BAD.replace("tr x", "lo x")
    replies = iter([b, BAD])
    result = generate_plan(VeriTokInterpreter.guarded(), REQUEST, lambda _: next(replies), initial_source=BAD, max_attempts=5)
    assert result.status == "stalled" and len(result.attempts) == 2


def test_fingerprints_preserve_strings_and_token_boundaries():
    one = 'f0 () -> S !p\n00: "a b" : S !p\nr 00'
    assert candidate_fingerprint(one) != candidate_fingerprint(one.replace('"a b"', '"ab"'))
    assert candidate_fingerprint(one) == candidate_fingerprint("\n" + one + " # comment\n")
    assert candidate_fingerprint("+ x y") != candidate_fingerprint("+ xy")


@pytest.mark.parametrize("ending", ["", "\n", "\r\n", "\r"])
def test_patch_changes_only_the_requested_instruction(ending):
    source = BAD.replace("\n", ending or "\n") + ending
    patch = SourcePatch(hashlib.sha256(source.encode()).hexdigest(),
                        (SourceEdit("f0", "00", "00: mp xs (x:S -> tr x) : [S] !p"),))
    assert patch.apply(source) == source.replace("00: fl", "00: mp")


def test_compact_patch_response_is_bound_to_current_candidate():
    identity = hashlib.sha256(BAD.encode()).hexdigest()[:12]
    source, mode = parse_candidate("```patch\nPATCH " + identity + "\nf0/00: mp xs (x:S -> tr x) : [S] !p\n```", BAD)
    assert mode == "patch" and source == GOOD
    with pytest.raises(RepairOutputError, match="stale"):
        parse_candidate("PATCH 000000000000\nf0/00: mp xs (x:S -> tr x) : [S] !p", BAD)


@pytest.mark.parametrize("edits", [
    (SourceEdit("f9", "00", "00: 1 : I !p"),),
    (SourceEdit("f0", "00", "01: 1 : I !p"),),
    (SourceEdit("f0", "00", "00: 1 : I !p\nr 00"),),
    (SourceEdit("f0", "00", "00: 1 : I !p"), SourceEdit("f0", "00", "00: 2 : I !p")),
])
def test_patch_cannot_insert_renumber_or_target_another_function(edits):
    with pytest.raises(RepairOutputError):
        SourcePatch(hashlib.sha256(BAD.encode()).hexdigest(), edits).apply(BAD)


def test_patch_is_revalidated_and_does_not_grant_tools():
    identity = hashlib.sha256(BAD.encode()).hexdigest()[:12]
    result = generate_plan(VeriTokInterpreter.guarded(), REQUEST,
        lambda _: f"PATCH {identity}\nf0/00: @py.write#0000 xs : [S] !io!st!e", initial_source=BAD, max_attempts=1, repair_mode="patch")
    assert result.plan is None and result.status == "budget_exhausted"
    assert result.attempts[0].diagnostics[0]["code"] == "VT_TOOL_SCOPE"


def test_large_repairs_send_local_context_and_keep_short_repairs_full():
    i = VeriTokInterpreter.guarded()
    bundle = build_prompt(REQUEST, i.manifest, i.policy)
    messages, mode = repair_messages(bundle, BAD, i.diagnose(BAD))
    assert mode == "full"
    rows = ["f0 (xs:[S]) -> [S] !p", "00: fl xs (x:S -> tr x) : [S] !p"]
    rows += [f"0{n}: 1234567890123456789012345678901234567890 : I !p" for n in range(1, 40)]
    rows += ["r 00"]
    large = "\n".join(rows)
    messages, mode = repair_messages(bundle, large, i.diagnose(large))
    assert mode == "patch" and "Local context" in messages[1]["content"]
    assert "039:" not in messages[1]["content"]
    assert "00: fl xs" in messages[1]["content"]


def test_compile_only_generation_never_executes_a_host_tool():
    events = []
    b = PyBridge()
    def write(x: int) -> int:
        events.append(x)
        return x
    b.register(write, effects="!io!st!e", wrap_result=False)
    p = ExecutionPolicy(allowed_tools={"py.write"}, allowed_effects={"io", "st", "e"})
    i = VeriTokInterpreter.guarded(b.manifest, policy=p)
    request = GenerationRequest("Write and return x.", "f0 (x:I) -> I !io!st!e")
    source = f"f0 (x:I) -> I !io!st!e\n00: {b.ref('write')} x : I !io!st!e\nr 00"
    result = generate_plan(i, request, lambda _: source)
    assert result.status == "ready" and not events
    assert i.execute_plan(result.plan, [3]) == 3 and events == [3]


def test_entry_signature_cannot_be_weakened():
    source = GOOD.replace("xs:[S]", "xs:Obj")
    result = generate_plan(VeriTokInterpreter.guarded(), REQUEST, lambda _: source, max_attempts=1)
    assert result.plan is None and result.attempts[0].diagnostics[0]["code"] == "VT_ENTRY_SIGNATURE"


def test_manifest_is_scoped_without_mutating_the_registry():
    b = PyBridge()
    def read(x: int) -> int:
        return x
    b.register(read, effects="!p", wrap_result=False)
    b.register(read, name="secret", effects="!io!st!e", doc="SENSITIVE UNUSED DESCRIPTION")
    p = ExecutionPolicy(allowed_tools={"py.read"})
    request = GenerationRequest("Return read(x).", "f0 (x:I) -> I !p")
    bundle = build_prompt(request, b.manifest, p)
    assert "@py.read#" in bundle.system and "secret" not in bundle.system
    assert len(b.manifest.entries()) == 2
    with pytest.raises(ValueError):
        build_prompt(replace(request, tools=("py.secret",)), b.manifest, p)


def test_profile_selection_does_not_omit_requested_tools():
    b = PyBridge()
    def f(x: int) -> int:
        return x
    b.register(f, effects="!p", wrap_result=False)
    bundle = build_prompt(GenerationRequest("Call f.", "f0 (x:I) -> I !p"), b.manifest,
                          ExecutionPolicy(allowed_tools={"py.f"}))
    assert bundle.profiles == () and bundle.tool_names == ("py.f",)
    assert bundle.metrics()["utf8_bytes"] > 0


def test_missing_host_context_is_not_a_model_repair_task():
    i = VeriTokInterpreter.guarded(policy=ExecutionPolicy(require_context=True))
    result = generate_plan(i, REQUEST, lambda _: (_ for _ in ()).throw(AssertionError("No request")))
    assert result.status == "host_context_required" and not result.attempts


def test_changed_host_policy_cannot_be_adopted_during_generation():
    i = VeriTokInterpreter.guarded()
    def model(messages):
        i.policy = replace(i.policy, max_calls=99)
        return GOOD
    result = generate_plan(i, REQUEST, model, max_attempts=1)
    assert result.status == "host_changed" and result.plan is None


def test_changed_contract_requires_review_without_execution():
    b = PyBridge()
    def read(x: int) -> int:
        return x
    first = b.register(read, effects="!p", wrap_result=False)
    i = VeriTokInterpreter.guarded(b.manifest, policy=ExecutionPolicy(allowed_tools={"py.read"}))
    request = GenerationRequest("Return read(x).", "f0 (x:I) -> I !p")
    source = f"f0 (x:I) -> I !p\n00: {first.call_ref} x : I !p\nr 00"
    def model(messages):
        b.register(read, effects="!p", wrap_result=False, behavior_version="2")
        return source
    result = generate_plan(i, request, model, max_attempts=1)
    assert result.status == "contract_review_required" and not result.plan


def test_stale_saved_lock_is_not_silently_refreshed():
    b = PyBridge()
    def read(x: int) -> int:
        return x
    first = b.register(read, effects="!p", wrap_result=False)
    i = VeriTokInterpreter.guarded(b.manifest, policy=ExecutionPolicy(allowed_tools={"py.read"}))
    request = GenerationRequest("Return read(x).", "f0 (x:I) -> I !p")
    source = f"f0 (x:I) -> I !p\n00: {first.call_ref} x : I !p\nr 00"
    lock = b.manifest.dependency_lock({"py.read"})
    b.register(read, effects="!p", wrap_result=False, behavior_version="2")
    result = generate_plan(i, request, lambda _: (_ for _ in ()).throw(AssertionError("No request")),
                           initial_source=source, dependencies=lock)
    assert result.status == "contract_review_required" and not result.attempts


def test_model_errors_are_distinct_from_program_errors():
    def model(messages):
        raise OSError("offline")
    result = generate_plan(VeriTokInterpreter.guarded(), REQUEST, model)
    assert result.status == "model_error" and "offline" in result.reason


def test_repeated_noncode_output_stops_within_budget():
    result = generate_plan(VeriTokInterpreter.guarded(), REQUEST, lambda _: "I cannot return code", max_attempts=5)
    assert result.status == "stalled" and len(result.attempts) == 2


def test_manifest_and_binding_diagnostics_show_required_keywords():
    b = PyBridge()
    def f(*, quantity: int) -> int:
        return quantity
    b.register(f, effects="!p", wrap_result=False)
    assert "quantity=I" in b.manifest.describe() and "quantity?=" not in b.manifest.describe()
    p = ExecutionPolicy(allowed_tools={"py.f"})
    i = VeriTokInterpreter.guarded(b.manifest, policy=p)
    source = f"f0 () -> I !p\n00: {b.ref('f')} : I !p\nr 00"
    diagnostic = i.diagnose(source)[0].to_dict()
    assert diagnostic["code"] == "VT_CALL_BINDING"
    assert diagnostic["details"]["required_keywords"] == ["quantity"]


def test_multiple_candidate_alternatives_are_not_silently_selected():
    with pytest.raises(RepairOutputError):
        parse_candidate("```veritok\n" + BAD + "\n```\n```veritok\n" + GOOD + "\n```")
    assert parse_candidate("```\n" + GOOD + "\n```")[0] == GOOD


def test_provider_error_is_audited_as_a_request():
    def model(messages):
        raise TimeoutError("provider timeout")
    result = generate_plan(VeriTokInterpreter.guarded(), REQUEST, model)
    assert result.status == "model_error" and len(result.attempts) == 1
    assert result.attempts[0].response_mode == "provider_error"
    assert result.attempts[0].messages and result.attempts[0].input_tokens is None


def test_adapter_mutation_does_not_change_the_recorded_request():
    def model(messages):
        messages[0]["content"] = "mutated by adapter"
        messages.append({"role": "assistant", "content": "injected history"})
        return GOOD
    result = generate_plan(VeriTokInterpreter.guarded(), REQUEST, model)
    assert result.status == "ready"
    assert len(result.attempts[0].messages) == 2
    assert "mutated by adapter" not in result.attempts[0].messages[0]["content"]


def test_structural_renumbering_never_requests_instruction_only_patches():
    i = VeriTokInterpreter.guarded()
    bundle = build_prompt(REQUEST, i.manifest, i.policy)
    rows = ["f0 (xs:[S]) -> [S] !p", "00: mp xs (x:S -> tr x) : [S] !p"]
    rows += [f"0{n}: 1234567890123456789012345678901234567890 : I !p" for n in range(2, 40)]
    rows += ["r 00"]
    large = "\n".join(rows)
    assert i.diagnose(large)
    _, mode = repair_messages(bundle, large, i.diagnose(large), mode="patch")
    assert mode == "full"


def test_pure_task_does_not_receive_effectful_tools_from_a_broad_host_policy():
    b = PyBridge()
    def write(x: int) -> int:
        return x
    b.register(write, effects="!io!st!e", wrap_result=False)
    p = ExecutionPolicy(allowed_tools={"py.write"}, allowed_effects={"io", "st", "e"})
    bundle = build_prompt(REQUEST, b.manifest, p)
    assert bundle.tool_names == () and "@py.write" not in bundle.system


def test_model_is_not_asked_to_fix_missing_tool_context():
    b = PyBridge()
    def f(x: int, *, ctx: ExecutionContext) -> int:
        return x
    b.register(f, effects="!p", wrap_result=False, context_parameter="ctx")
    i = VeriTokInterpreter.guarded(b.manifest, policy=ExecutionPolicy(allowed_tools={"py.f"}))
    request = GenerationRequest("Call f(x).", "f0 (x:I) -> I !p")
    source = f"f0 (x:I) -> I !p\n00: {b.ref('f')} x : I !p\nr 00"
    result = generate_plan(i, request, lambda _: (_ for _ in ()).throw(AssertionError("No request")), initial_source=source)
    assert result.status == "host_context_required" and not result.attempts
