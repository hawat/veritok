"""Public evaluation tasks; private grading data is loaded only during scoring."""
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from benchmarks.contracts import lock_comment
from benchmarks.scenarios import tools

SUITE = Path(__file__).resolve().parent / "suites/evaluation-v1"


def suite_manifest():
    return json.loads((SUITE / "seal.json").read_text(encoding="utf-8"))


def _read_verified(filename, expected_digest=None):
    raw = (SUITE / filename).read_bytes()
    if hashlib.sha256(raw).hexdigest() != (expected_digest or suite_manifest()["files"][filename]):
        raise ValueError(f"Evaluation seal mismatch: {filename}; create a new suite version")
    return json.loads(raw)


def _grading(name, expected_digest):
    return _read_verified("grading.json", expected_digest)[name]


@dataclass(frozen=True)
class EvaluationTask:
    project: str
    name: str
    prompt: str
    vt_signature: str
    py_signature: str
    public: tuple
    public_traces: tuple
    effects: frozenset[str]
    calls: tuple
    grading_sha256: str
    cached_veritok: str = ""
    cached_python: str = ""
    cached_version: str = "current"
    cached_calls: tuple = ()

    @property
    def hidden(self):
        return tuple((case["args"], case["expected"]) for case in _grading(self.name, self.grading_sha256))

    def expected_events(self, args):
        for case in self.public_traces:
            if case["args"] == args:
                return case["events"]
        for case in _grading(self.name, self.grading_sha256):
            if case["args"] == args:
                return case["events"]
        raise ValueError("Unknown evaluation input")

    def cached_source(self, arm):
        bridge = tools([], self.cached_version)
        if arm == "veritok":
            source = self.cached_veritok
            for entry in bridge.manifest.entries():
                source = source.replace("@" + entry.name, entry.call_ref)
            return source
        if not self.cached_python:
            return ""
        return ("# manifest-digest: " + bridge.manifest.digest() + "\n" +
                lock_comment(bridge.manifest, self.cached_calls) + "\n" + self.cached_python)


def load_tasks():
    """Never reads the grading file or reference implementations."""
    tasks = []
    seal = suite_manifest()
    for item in _read_verified("tasks.json", seal["files"]["tasks.json"]):
        fields = dict(item)
        fields["grading_sha256"] = seal["files"]["grading.json"]
        for name in ("public", "public_traces", "calls", "cached_calls"):
            if name in fields:
                fields[name] = tuple(fields[name])
        fields["effects"] = frozenset(fields["effects"])
        tasks.append(EvaluationTask(**fields))
    return tuple(tasks)
