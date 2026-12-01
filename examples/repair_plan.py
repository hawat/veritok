"""Deterministic compile-only repair demo; no provider or external tool calls."""
import hashlib
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from veritok import VeriTokInterpreter
from veritok_llm import GenerationRequest, generate_plan

source = "f0 (xs:[S]) -> [S] !p\n00: fl xs (x:S -> tr x) : [S] !p\nr 00"
request = GenerationRequest("Strip whitespace from every string.", "f0 (xs:[S]) -> [S] !p", tools=())
def deterministic_adapter(messages):
    assert "VT_FILTER_PREDICATE" in str(messages)
    identity = hashlib.sha256(source.encode()).hexdigest()[:12]
    return "```patch\nPATCH " + identity + "\nf0/00: mp xs (x:S -> tr x) : [S] !p\n```"

compiler = VeriTokInterpreter.guarded()
result = generate_plan(compiler, request, deterministic_adapter, initial_source=source)
assert result.status == "ready" and result.attempts[0].response_mode == "patch"
# Explicit host execution after generation; the repair controller never executes it.
assert compiler.execute_plan(result.plan, [[" a ", ""]]) == ["a", ""]
print("One source-bound patch compiled; explicit pure execution passed.")
