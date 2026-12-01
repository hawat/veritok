"""Provider-independent prompt/repair helpers. Candidates are compiled, never executed."""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from veritok import (CompiledPlan, ContractValidationError, DependencyLock, ExecutionContext,
    ExecutionPolicy, Expr, RegRefExpr, VeriTokError, VeriTokInterpreter, __version__,
    _expression_nodes, _reachable_program, _strip_comment, parse_program, parse_program_collecting)


BASE = """You write VeriTok. Return only one ```veritok program, no prose.
Use the exact requested function signature. Every instruction is: 00: prefix-expression : Type Effects
Registers: 00,01,...09,010,011; unpadded integers are literals. Never read a future register.
End each function with r REGISTER (r _ for void). Types: I int,F float,S string,B bool T/F,V void _,[T],{K:V},T? none ~,Res[T] Ok/Err,Obj dynamic.
Effects: !p pure,!e error,!io IO,!st state; required <= instruction <= function <= host policy. Never widen host permissions.
Arithmetic + - * / %; comparisons = != < > <= >=; logic & | ! needs B. Top-level / with : I floors, otherwise divides to F. No implicit I-to-F: tf converts; ti truncates; ts renders text.
? condition yes no is lazy; ?df optional fallback is lazy. & and | short-circuit; other expressions/lines are eager. Recursive calls must be inside a lazy ? branch.
External calls: copy exact @namespace.name#hash from MANIFEST; keywords are name=value. Copy the declared return/effects; do not assume Res wrapping. Hidden host context is not a program argument.
"""
PROFILES = {
    "collections": """Collections: mp xs (x:I -> expression) TRANSFORMS elements; fl xs (x:I -> boolean) KEEPS original elements. fl predicates MUST return B; tr/lo/up return S and belong in mp.
ln length; sm sum; mn/mx nonempty min/max; srt xs or srt xs (x:I -> key); rv reverse; rng n or rng a b; gt xs index; rd xs init (acc:I,x:I -> expression). No zip: pair lists using rng + gt.
Example (filter then transform):
f0 (xs:[I]) -> [I] !p
00: fl xs (x:I -> > x 0) : [I] !p
01: mp 00 (x:I -> * x 2) : [I] !p
r 01
""",
    "strings": 'Strings: tr s strips; lo/up s changes case; sp s sep splits; jn strings sep joins; sub s start end slices (end exclusive). Use mp to transform a list of strings.\n',
    "records": 'Records: has d key tests membership; kz/vz d returns keys/values; gt d key reads. Missing gt yields ~ only when its OWN instruction declares T?; then use ?df on that register.\n',
    "results": 'Results: Ok value and Err message construct Res[T]. ?ok result unwraps Ok or returns Err from the function; it needs !e and a Res return type.\n',
}


@dataclass(frozen=True)
class GenerationRequest:
    task: str
    signature: str
    tools: tuple[str, ...] | None = None
    profiles: tuple[str, ...] | None = None
    public_examples: tuple = ()

    def __post_init__(self):
        if not isinstance(self.task, str) or not self.task.strip() or not isinstance(self.signature, str) or "\n" in self.signature:
            raise ValueError("A task and one exact function header are required")
        program = parse_program(self.signature + "\nr _")
        if len(program.functions) != 1:
            raise ValueError("Exactly one entry signature is required")
        if isinstance(self.tools, str) or isinstance(self.profiles, str):
            raise TypeError("tools and profiles are collections, not strings")
        if self.tools is not None:
            object.__setattr__(self, "tools", tuple(sorted(set(self.tools))))
        if self.profiles is not None:
            if not set(self.profiles) <= PROFILES.keys():
                raise ValueError("Unknown prompt profile")
            object.__setattr__(self, "profiles", tuple(sorted(set(self.profiles))))
        object.__setattr__(self, "public_examples", tuple(self.public_examples))

    @property
    def entry(self):
        return next(iter(parse_program(self.signature + "\nr _").functions))


@dataclass(frozen=True)
class PromptBundle:
    system: str
    user: str
    tool_names: tuple[str, ...]
    profiles: tuple[str, ...]

    def messages(self):
        return [{"role": "system", "content": self.system}, {"role": "user", "content": self.user}]

    def metrics(self):
        return {"characters": len(self.system) + len(self.user),
                "utf8_bytes": len((self.system + self.user).encode("utf-8")),
                "tools": len(self.tool_names), "profiles": list(self.profiles)}


def build_prompt(request: GenerationRequest, manifest, policy: ExecutionPolicy) -> PromptBundle:
    entries = {entry.fqname: entry for entry in manifest.entries()}
    entry_effects = parse_program(request.signature + "\nr _").functions[request.entry].effects
    defaults = [name for name in policy.allowed_tools if name in entries
                and policy.tool_violation(name, entries[name].effects) is None
                and entries[name].effects <= entry_effects]
    names = tuple(sorted(defaults if request.tools is None else request.tools))
    if not set(names) <= policy.allowed_tools:
        raise ValueError("Prompt selection cannot grant tools outside host policy")
    entries = {entry.fqname: entry for entry in manifest.entries()}
    if not set(names) <= entries.keys():
        raise ValueError("Selected prompt tool is absent from manifest")
    if any(policy.tool_violation(name, entries[name].effects) or not entries[name].effects <= entry_effects for name in names):
        raise ValueError("Selected prompt tool is not permitted by host effects/budget")
    if request.profiles is None:
        profiles = set()
        if "[" in request.signature or "{" in request.signature: profiles.add("collections")
        if "S" in request.signature: profiles.add("strings")
        if "{" in request.signature: profiles.add("records")
        if "Res" in request.signature or any(str(entries[n].return_type).startswith("Res") for n in names): profiles.add("results")
        if "Obj" in request.signature: profiles.update(PROFILES)
    else:
        profiles = set(request.profiles)
    system = BASE + "".join(PROFILES[p] for p in PROFILES if p in profiles)
    system += "MANIFEST (only these tools):\n" + (manifest.describe(names=names, max_doc_chars=80) or "(empty; no external calls)")
    user = "Task: " + request.task + "\nRequired signature: " + request.signature
    if request.public_examples:
        user += "\nPublic examples: " + json.dumps(request.public_examples, ensure_ascii=False)
    return PromptBundle(system, user, names, tuple(sorted(profiles)))


def candidate_fingerprint(source: str) -> str:
    """Ignore comments/formatting outside strings, without merging adjacent tokens."""
    tokens = []
    pattern = r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[^\s"\'()\[\]{}:,]+|[()\[\]{}:,]'
    for line in source.splitlines():
        tokens.extend(re.findall(pattern, _strip_comment(line)))
    return hashlib.sha256(json.dumps(tokens, ensure_ascii=False).encode("utf-8")).hexdigest()


class CandidateTracker:
    def __init__(self):
        self.seen = set()

    def observe(self, source: str) -> bool:
        fingerprint = candidate_fingerprint(source)
        fresh = fingerprint not in self.seen
        self.seen.add(fingerprint)
        return fresh


class RepairOutputError(ValueError):
    def __init__(self, message, code="VT_OUTPUT_FORMAT"):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class SourceEdit:
    function: str
    line: str
    replacement: str


@dataclass(frozen=True)
class SourcePatch:
    source_hash: str
    edits: tuple[SourceEdit, ...]

    def __post_init__(self):
        object.__setattr__(self, "edits", tuple(self.edits))

    def apply(self, source: str) -> str:
        if self.source_hash != hashlib.sha256(source.encode("utf-8")).hexdigest():
            raise RepairOutputError("Patch belongs to a different candidate", "VT_PATCH_STALE")
        if not self.edits or len(self.edits) > 8:
            raise RepairOutputError("Patch must replace between one and eight existing instructions", "VT_PATCH_FORMAT")
        program, _ = parse_program_collecting(source)
        if program is None:
            raise RepairOutputError("Structural parse failure requires a full program", "VT_PATCH_STRUCTURE")
        positions = {(f.name, i.line_label): i.source_line - 1 for f in program.functions.values() for i in f.instructions}
        lines = source.splitlines(keepends=True)
        edited = set()
        for edit in self.edits:
            key = (edit.function, edit.line)
            if key not in positions or key in edited:
                raise RepairOutputError("Patch names a missing or duplicate instruction", "VT_PATCH_TARGET")
            if not isinstance(edit.replacement, str) or "\n" in edit.replacement or "\r" in edit.replacement or not re.match(r"^" + re.escape(edit.line) + r":\s*\S", edit.replacement):
                raise RepairOutputError("Patch must preserve the instruction label and contain one line", "VT_PATCH_FORMAT")
            original = lines[positions[key]]
            ending = "\r\n" if original.endswith("\r\n") else "\n" if original.endswith("\n") else "\r" if original.endswith("\r") else ""
            lines[positions[key]] = edit.replacement + ending
            edited.add(key)
        return "".join(lines)


def parse_candidate(reply: str, previous_source: str = "") -> tuple[str, str]:
    if not isinstance(reply, str):
        raise RepairOutputError("Model response must be text")
    if len(re.findall(r"```(?:patch|veritok-patch)\s*\n", reply)) > 1 or len(re.findall(r"```veritok\s*\n", reply)) > 1:
        raise RepairOutputError("Return exactly one candidate, not multiple alternatives")
    patch = re.search(r"```(?:patch|veritok-patch)\s*\n(.*?)```", reply, re.S)
    body = patch.group(1).strip() if patch else reply.strip()
    if body.startswith("PATCH "):
        if re.search(r"```veritok\s*\n", reply):
            raise RepairOutputError("Return a patch or a full program, not both", "VT_PATCH_FORMAT")
        lines = body.splitlines()
        source_hash = hashlib.sha256(previous_source.encode("utf-8")).hexdigest()
        given = lines[0].removeprefix("PATCH ").strip()
        if len(given) not in (12, 64) or given != source_hash[:len(given)]:
            raise RepairOutputError("Patch candidate ID is stale", "VT_PATCH_STALE")
        edits = []
        for line in lines[1:]:
            if not line.strip(): continue
            match = re.fullmatch(r"(f[A-Za-z0-9_]+)/(0[0-9]+):\s*(.+)", line.strip())
            if not match:
                raise RepairOutputError("Use function/label: replacement-expression : Type Effects", "VT_PATCH_FORMAT")
            function, label, expression = match.groups()
            edits.append(SourceEdit(function, label, label + ": " + expression))
        return SourcePatch(source_hash, tuple(edits)).apply(previous_source), "patch"
    block = re.search(r"```(?:veritok)?\s*\n(.*?)```", reply, re.S)
    source = block.group(1).strip() if block else reply.strip()
    if not re.match(r"^f[A-Za-z0-9_]+\s*\(", source):
        raise RepairOutputError("Return one veritok code block or a candidate-bound patch")
    return source, "full"


def compact_diagnostics(problems, limit=8):
    diagnostics = []
    for problem in problems[:limit]:
        data = problem.to_dict() if isinstance(problem, VeriTokError) else dict(problem)
        selected = {k: data[k] for k in ("code", "kind", "function", "line", "source_line", "message", "hint", "details") if data.get(k) is not None}
        for key in ("message", "hint"):
            if key in selected: selected[key] = str(selected[key])[:1500]
        if selected.get("code") == "VT_FILTER_PREDICATE":
            selected["message"] = "Filter predicate returns " + str(data.get("details", {}).get("actual_type", "non-B")) + "; expected B."
            selected["hint"] = "Use mp for transformation, or make fl return a boolean comparison."
            selected["details"] = {key: value for key, value in data.get("details", {}).items()
                                   if key in ("operator", "expected_type", "actual_type")}
        if selected.get("kind") == "ManifestError":
            selected["hint"] = "Use only exact tool tokens from the supplied manifest."
        diagnostics.append(selected)
    if len(problems) > limit:
        diagnostics.append({"code": "VT_MORE_DIAGNOSTICS", "message": f"{len(problems)-limit} additional diagnostics remain; validation always checks the whole candidate."})
    return diagnostics


def repair_messages(bundle: PromptBundle, source: str, problems, *, mode="auto"):
    if mode not in ("auto", "full", "patch"):
        raise ValueError("Unknown repair mode")
    diagnostics = compact_diagnostics(problems)
    program, _ = parse_program_collecting(source)
    targets = {(d.get("function"), d.get("line")) for d in diagnostics if d.get("function") and d.get("line")}
    positions = {(f.name, i.line_label): (f, i) for f in program.functions.values() for i in f.instructions} if program else {}
    patchable = (bool(targets) and targets <= positions.keys() and len(targets) <= 8
                 and all(d.get("function") and d.get("line") for d in diagnostics if d.get("code") != "VT_MORE_DIAGNOSTICS")
                 and not any(d.get("code") in ("VT_LINE_NUMBER", "VT_ENTRY_SIGNATURE") for d in diagnostics))
    patch_mode = patchable and (mode == "patch" or mode == "auto" and len(source.encode("utf-8")) >= 1200)
    if patch_mode:
        context = []
        for name, label in sorted(targets):
            function, instruction = positions[(name, label)]
            references = {n.name for n in _expression_nodes(instruction.expr) if isinstance(n, RegRefExpr)}
            registers = {i.line_label: str(i.declared_type) for i in function.instructions
                         if i.line_index < instruction.line_index and i.line_label in references}
            context.append({"function": name, "line": label,
                            "header": source.splitlines()[function.source_line-1].strip(),
                            "register_types": registers, "instruction": instruction.raw})
        candidate_id = hashlib.sha256(source.encode("utf-8")).hexdigest()[:12]
        instruction = ("Repair only the listed instructions. Return ```patch with first line PATCH " + candidate_id +
            " and then function/label: expression : Type Effects, one replacement per line. Preserve labels. "
            "For a necessary structural change return a complete ```veritok program instead.\nLocal context: " + json.dumps(context, ensure_ascii=False))
    else:
        instruction = "Return the complete corrected ```veritok program.\nCurrent candidate:\n" + source
    feedback = "\nDiagnostics:\n" + json.dumps(diagnostics, ensure_ascii=False, separators=(",", ":"))
    return [{"role": "system", "content": bundle.system},
            {"role": "user", "content": bundle.user + "\n" + instruction + feedback}], "patch" if patch_mode else "full"


@dataclass(frozen=True)
class ModelReply:
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    seconds: float | None = None


@dataclass(frozen=True)
class GenerationAttempt:
    messages: tuple[dict, ...]
    reply: str
    source: str
    response_mode: str
    diagnostics: tuple[dict, ...]
    input_tokens: int | None = None
    output_tokens: int | None = None
    seconds: float | None = None

    def to_dict(self):
        return {"messages": list(self.messages), "reply": self.reply, "source": self.source,
                "response_mode": self.response_mode, "diagnostics": list(self.diagnostics),
                "input_tokens": self.input_tokens, "output_tokens": self.output_tokens, "seconds": self.seconds}


@dataclass(frozen=True)
class GenerationResult:
    status: str
    source: str
    plan: CompiledPlan | None = field(repr=False)
    attempts: tuple[GenerationAttempt, ...] = ()
    reason: str = ""

    def to_dict(self):
        return {"status": self.status, "source": self.source, "plan": self.plan.to_dict() if self.plan else None,
                "attempts": [a.to_dict() for a in self.attempts], "reason": self.reason}


def generate_plan(interpreter: VeriTokInterpreter, request: GenerationRequest, call_model: Callable, *,
                  context: ExecutionContext | None = None, dependencies: DependencyLock | None = None,
                  initial_source: str = "", max_attempts: int = 3, repair_mode: str = "auto") -> GenerationResult:
    """Generate/repair a plan without invoking any program tool or widening policy."""
    if type(max_attempts) is not int or max_attempts < 1:
        raise ValueError("max_attempts must be a positive model-call budget")
    if repair_mode not in ("auto", "patch", "full"):
        raise ValueError("Unknown repair mode")
    policy = interpreter.policy if interpreter.policy is not None else ExecutionPolicy()
    requested_entry = parse_program(request.signature + "\nr _").functions[request.entry]
    if not requested_entry.effects <= policy.allowed_effects:
        return GenerationResult("host_changed", initial_source, None, reason="Requested signature exceeds host policy")
    bundle = build_prompt(request, interpreter.manifest, policy)
    lock = dependencies if dependencies is not None else interpreter.manifest.dependency_lock(bundle.tool_names)
    if policy.require_context and context is None:
        return GenerationResult("host_context_required", initial_source, None, reason="Supply trusted host context; the model cannot create it")
    if not interpreter.vm.check_types:
        return GenerationResult("host_changed", initial_source, None, reason="Plan generation requires runtime type checks")
    expected = parse_program(request.signature + "\nr _").functions[request.entry]
    host_configuration = (json.dumps(policy.to_dict(), sort_keys=True), interpreter.vm.max_steps,
                          interpreter.vm.max_seconds, interpreter.vm.max_call_depth, interpreter.vm.check_types)
    def compile_candidate(source):
        current_policy = interpreter.policy if interpreter.policy is not None else ExecutionPolicy()
        current = (json.dumps(current_policy.to_dict(), sort_keys=True), interpreter.vm.max_steps,
                   interpreter.vm.max_seconds, interpreter.vm.max_call_depth, interpreter.vm.check_types)
        if current != host_configuration:
            return None, [{"code": "VT_HOST_CHANGED", "message": "Host configuration changed; start a new generation session."}]
        parsed, _ = parse_program_collecting(source)
        if parsed is not None:
            actual = parsed.functions.get(request.entry)
            if actual is not None and (actual.params, actual.return_type, actual.effects) != (expected.params, expected.return_type, expected.effects):
                return None, [{"code": "VT_ENTRY_SIGNATURE", "message": "Use the exact requested entry signature", "hint": request.signature}]
            try:
                _, used = _reachable_program(parsed, request.entry)
            except VeriTokError:
                used = set()
            if not used <= set(bundle.tool_names):
                return None, [{"code": "VT_TOOL_SCOPE", "message": "Candidate uses tools outside the supplied task manifest."}]
            # Cached source is never silently upgraded to a different semantic contract.
            if dependencies is not None:
                try:
                    lock.validate(interpreter.manifest, used)
                except VeriTokError as exc:
                    return None, [exc.to_dict()]
        problems = interpreter.diagnose(source, entry=request.entry)
        if problems:
            return None, [p.to_dict() for p in problems]
        try:
            return interpreter.compile_plan(source, entry=request.entry, context=context, dependencies=lock), []
        except VeriTokError as exc:
            return None, [exc.to_dict()]
    tracker = CandidateTracker()
    source = initial_source
    attempts = []
    diagnostics = []
    if source:
        tracker.observe(source)
        plan, diagnostics = compile_candidate(source)
        if plan is not None:
            return GenerationResult("ready", source, plan)
    seen_bad_outputs = set()
    for _ in range(max_attempts):
        if any(d.get("code") in ("VT_CONTRACT_STALE", "VT_CONTRACT_MISSING", "VT_LANGUAGE_STALE") for d in diagnostics):
            return GenerationResult("contract_review_required", source, None, tuple(attempts), "Saved dependency lock cannot be silently upgraded")
        if any(d.get("code") in ("VT_CONTEXT_REQUIRED", "VT_CONTEXT_FIELD") for d in diagnostics):
            return GenerationResult("host_context_required", source, None, tuple(attempts), "Supply the required host context; do not ask the model to invent it")
        if any(d.get("code") in ("VT_HOST_CHANGED", "VT_POLICY_CONFIG") for d in diagnostics):
            return GenerationResult("host_changed", source, None, tuple(attempts))
        messages, mode = repair_messages(bundle, source, diagnostics, mode=repair_mode) if source or diagnostics else (bundle.messages(), "full")
        sent_messages = tuple(dict(m) for m in messages)
        started = time.perf_counter()
        try:
            response = call_model([dict(m) for m in sent_messages])
            reply = response if isinstance(response, ModelReply) else ModelReply(response)
            if not isinstance(reply.text, str):
                raise TypeError("Model callback must return text or ModelReply")
        except Exception as exc:
            error = {"code": "MODEL_REQUEST_FAILED", "message": f"{type(exc).__name__}: {exc}"}
            attempts.append(GenerationAttempt(sent_messages, "", source, "provider_error", (error,),
                                             seconds=time.perf_counter()-started))
            return GenerationResult("model_error", source, None, tuple(attempts), error["message"])
        try:
            candidate, response_mode = parse_candidate(reply.text, source)
        except RepairOutputError as exc:
            diagnostics = [{"code": exc.code, "message": str(exc)}]
            attempts.append(GenerationAttempt(sent_messages, reply.text, source, "invalid", tuple(diagnostics),
                                             reply.input_tokens, reply.output_tokens, reply.seconds if reply.seconds is not None else time.perf_counter()-started))
            if reply.text.strip() in seen_bad_outputs:
                return GenerationResult("stalled", source, None, tuple(attempts), "Repeated invalid response")
            seen_bad_outputs.add(reply.text.strip())
            continue
        if not tracker.observe(candidate):
            diagnostics = [{"code": "VT_REPEATED_CANDIDATE", "message": "The model returned an unchanged candidate or a previous failed candidate."}]
            attempts.append(GenerationAttempt(sent_messages, reply.text, candidate, response_mode, tuple(diagnostics),
                                             reply.input_tokens, reply.output_tokens, reply.seconds if reply.seconds is not None else time.perf_counter()-started))
            return GenerationResult("stalled", candidate, None, tuple(attempts), "No candidate progress")
        source = candidate
        plan, diagnostics = compile_candidate(source)
        attempts.append(GenerationAttempt(sent_messages, reply.text, source, response_mode, tuple(diagnostics),
                                         reply.input_tokens, reply.output_tokens, reply.seconds if reply.seconds is not None else time.perf_counter()-started))
        if plan is not None:
            return GenerationResult("ready", source, plan, tuple(attempts))
    if any(d.get("code") in ("VT_CONTRACT_STALE", "VT_CONTRACT_MISSING", "VT_LANGUAGE_STALE") for d in diagnostics):
        return GenerationResult("contract_review_required", source, None, tuple(attempts), "Saved dependency lock cannot be silently upgraded")
    if any(d.get("code") in ("VT_CONTEXT_REQUIRED", "VT_CONTEXT_FIELD") for d in diagnostics):
        return GenerationResult("host_context_required", source, None, tuple(attempts), "Supply the required host context; do not ask the model to invent it")
    if any(d.get("code") in ("VT_HOST_CHANGED", "VT_POLICY_CONFIG") for d in diagnostics):
        return GenerationResult("host_changed", source, None, tuple(attempts))
    return GenerationResult("budget_exhausted", source, None, tuple(attempts))
