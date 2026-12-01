"""One execution in a child process. All business APIs are in-memory fakes."""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmarks.scenarios import tools
from veritok import VeriTokInterpreter, VeriTokError, ExecutionPolicy, ExecutionContext
from benchmarks.contracts import python_tool_namespace


def main():
    payload = json.load(sys.stdin)
    events = []
    bridge = tools(events, payload.get("version", "current"))
    started = time.perf_counter()
    try:
        context = ExecutionContext(**payload["context"]) if payload.get("context") is not None else None
        if payload["arm"] == "veritok":
            interpreter = VeriTokInterpreter.guarded(bridge.manifest, policy=ExecutionPolicy(**payload["policy"]),
                                                     max_steps=100_000, max_seconds=2.0)
            plan = interpreter.compile_plan(payload["code"], context=context)
            value = interpreter.execute_plan(plan, payload["args"], context=context)
        else:
            namespace = (python_tool_namespace(bridge, payload["code"], payload["policy"], context=context)
                         if payload["arm"] == "python_contracts" else
                         {entry.name: entry.callable_fn for entry in bridge.manifest.entries()})
            exec(compile(payload["code"], "<generated>", "exec"), namespace)
            value = namespace["f0"](*payload["args"])
        result = {"status": "ran", "value": value}
    except Exception as exc:
        result = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
    result.update(events=events, execution_seconds=time.perf_counter() - started)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
