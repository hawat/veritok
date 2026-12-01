"""In-memory steps 6-8 demo: no real payment or external service is contacted."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from veritok import (ArgumentRule, ContractValidationError, ExecutionContext, ExecutionPolicy,
                     PolicyViolationError, PyBridge, VeriTokInterpreter)


def main():
    events = []
    def charge(tenant_id: str, amount: int, *, currency: str = "PLN", ctx: ExecutionContext) -> str:
        events.append({"tenant": ctx.tenant_id, "amount": amount, "currency": currency})
        return f"simulated:{tenant_id}:{amount}:{currency}"
    bridge = PyBridge()
    bridge.register(charge, effects="!io!st!e", wrap_result=False,
                    context_parameter="ctx", behavior_version="gross-cents-v1")
    policy = ExecutionPolicy(allowed_tools={"py.charge"}, allowed_effects={"io", "st", "e"},
        max_calls=1, require_context=True,
        argument_rules={"py.charge": [ArgumentRule("tenant_id", equals_context="tenant_id"),
            ArgumentRule("amount", min_value=1, max_value=10000),
            ArgumentRule("currency", allowed_values=("PLN",))]})
    context = ExecutionContext("tenant-A", {"actor_id": "demo-operator"})
    interpreter = VeriTokInterpreter.guarded(bridge.manifest, policy=policy)
    source = f"f0 (tenant:S, amount:I) -> S !io!st!e\n00: {bridge.ref('charge')} tenant amount : S !io!st!e\nr 00"
    plan = interpreter.compile_plan(source, context=context)
    print("plan:", plan.fingerprint)
    print(interpreter.execute_plan(plan, ["tenant-A", 1200], context=context))
    try:
        interpreter.execute_plan(plan, ["tenant-B", 1200], context=context)
    except PolicyViolationError as exc:
        print("blocked:", exc)
    cached_lock = json.loads(json.dumps(plan.dependencies.to_dict()))
    print("cache lock:", cached_lock)
    old_token = bridge.ref("charge")
    bridge.register(charge, effects="!io!st!e", wrap_result=False,
                    context_parameter="ctx", behavior_version="gross-cents-v2")
    assert bridge.ref("charge") == old_token  # the legacy signature has not changed
    try:
        interpreter.execute_plan(plan, ["tenant-A", 1200], context=context)
    except ContractValidationError as exc:
        print("stale plan blocked:", exc)
    assert len(events) == 1
    print("actual simulated effects:", events)


if __name__ == "__main__":
    main()
