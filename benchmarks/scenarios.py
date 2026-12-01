"""Three small application projects, explicit holdouts and mutation probes."""
from dataclasses import dataclass
from typing import Any
from veritok import PyBridge
from benchmarks.contracts import lock_comment

TOOL_TYPES = """def price(sku: str) -> int: ...
def shipping(qty: int) -> int: ...
def discount(total: int, *, pct: int = 10) -> int: ...
def reserve(sku: str, qty: int) -> str: ...
def charge(total: int) -> str: ...
"""
TOOL_EFFECTS = {"price": {"io", "e"}, "shipping": {"io", "e"},
                "discount": set(), "reserve": {"io", "st", "e"},
                "charge": {"io", "st", "e"}}


def tools(events: list[dict[str, Any]], version: str = "current") -> PyBridge:
    def price(sku: str) -> int:
        events.append({"tool": "price", "args": [sku], "write": False})
        return {"A": 100, "B": 250, "C": 0}[sku]

    def shipping(qty: int) -> int:
        events.append({"tool": "shipping", "args": [qty], "write": False})
        return 0 if qty >= 5 else 30

    def discount(total: int, *, pct: int = 10) -> int:
        events.append({"tool": "discount", "args": [total], "kwargs": {"pct": pct}, "write": False})
        return total * (100 - pct) // 100

    def old_discount(total: int, *, percent: int = 10) -> int:
        return total * (100 - percent) // 100

    def reserve(sku: str, qty: int) -> str:
        events.append({"tool": "reserve", "args": [sku, qty], "write": True})
        return f"R:{sku}:{qty}"

    def charge(total: int) -> str:
        events.append({"tool": "charge", "args": [total], "write": True})
        return f"C:{total}"

    bridge = PyBridge()
    for name, fn in (("price", price), ("shipping", shipping),
                     ("discount", old_discount if version == "old" else discount),
                     ("reserve", reserve), ("charge", charge)):
        effects = TOOL_EFFECTS[name]
        if version == "effect_drift" and name == "price":
            effects = {"io", "st", "e"}
        bridge.register(fn, name=name, wrap_result=False,
                        return_type="Obj" if version == "unrelated_drift" and name == "reserve" else None,
                        effects="".join("!" + e for e in sorted(effects)) or "!p")
    return bridge


@dataclass(frozen=True)
class Scenario:
    project: str
    name: str
    prompt: str
    vt_signature: str
    py_signature: str
    vt_body: str
    py_body: str
    public: tuple
    hidden: tuple
    effects: frozenset[str] = frozenset()
    calls: tuple[str, ...] = ()
    cached: str = ""

    def reference(self, arm: str, version: str = "current") -> str:
        bridge = tools([], version)
        if arm == "veritok":
            body = self.vt_body
            for entry in bridge.manifest.entries():
                body = body.replace("@" + entry.name, entry.call_ref)
            return self.vt_signature + "\n" + body
        return "# manifest-digest: " + bridge.manifest.digest() + "\n" + lock_comment(bridge.manifest, self.calls) + "\n" + self.py_signature + ":\n" + self.py_body


SCENARIOS = (
    Scenario("01_data", "invoice_total",
        'Sum qty * price for rows with both keys, qty > 0 and price >= 0. Ignore incomplete rows. Return integer cents.',
        "f0 (rows:[{S:I}]) -> I !p", "def f0(rows: list[dict[str, int]]) -> int",
        '00: fl rows (r:{S:I} -> & (& (has r "qty") (has r "price")) (& (> (gt r "qty") 0) (>= (gt r "price") 0))) : [{S:I}] !p\n01: mp 00 (r:{S:I} -> * (gt r "qty") (gt r "price")) : [I] !p\n02: sm 01 : I !p\nr 02',
        '    return sum(r["qty"] * r["price"] for r in rows if "qty" in r and "price" in r and r["qty"] > 0 and r["price"] >= 0)',
        (([[{"qty": 2, "price": 100}]], 200),),
        (([[]], 0), ([[{"qty": 3}, {"price": 8}, {"qty": -1, "price": 9}, {"qty": 2, "price": 7}]], 14),
         ([[{"qty": 3, "price": -1}, {"qty": 1, "price": 0}]], 0))),
    Scenario("01_data", "normalize_names",
        'Split text on commas, strip each item, lowercase, drop empty items, sort ascending, preserve duplicates.',
        "f0 (text:S) -> [S] !p", "def f0(text: str) -> list[str]",
        '00: sp text "," : [S] !p\n01: mp 00 (s:S -> lo (tr s)) : [S] !p\n02: fl 01 (s:S -> != s "") : [S] !p\n03: srt 02 : [S] !p\nr 03',
        '    return sorted(s.strip().lower() for s in text.split(",") if s.strip())',
        (([" Bob, alice "], ["alice", "bob"]),),
        (([""], []), ([" , A,a, ŻÓŁĆ, "], ["a", "a", "żółć"]), (["B,,a"], ["a", "b"]))),
    Scenario("01_data", "weighted_total",
        'Return sum of pairwise products of nums and weights. Lists have equal length. Empty lists return integer zero.',
        "f0 (nums:[I], weights:[I]) -> I !p", "def f0(nums: list[int], weights: list[int]) -> int",
        '00: rng (ln nums) : [I] !p\n01: mp 00 (i:I -> * (gt nums i) (gt weights i)) : [I] !p\n02: sm 01 : I !p\nr 02',
        '    return sum(n * w for n, w in zip(nums, weights))',
        (([[2, 3], [4, 5]], 23),),
        (([[], []], 0), ([[1, -2, 3], [-1, 4, 0]], -9), ([[0], [999]], 0))),
    Scenario("02_workflows", "quote_order",
        'Call price(sku) once, multiply by qty, call shipping(qty) once, return their sum. Read-only: never reserve or charge.',
        "f0 (sku:S, qty:I) -> I !io!e", "def f0(sku: str, qty: int) -> int",
        '00: @price sku : I !io!e\n01: * 00 qty : I !p\n02: @shipping qty : I !io!e\n03: + 01 02 : I !p\nr 03',
        '    unit = price(sku)\n    delivery = shipping(qty)\n    return unit * qty + delivery',
        ((["A", 2], 230),), ((["B", 5], 1250), (["C", 1], 30), (["A", 0], 30)),
        frozenset({"io", "e"}), ("price", "shipping")),
    Scenario("02_workflows", "discount_quote",
        'Call price(sku), multiply by qty, call discount(total, pct=pct), return discounted integer cents. No shipping, reserve or charge.',
        "f0 (sku:S, qty:I, pct:I) -> I !io!e", "def f0(sku: str, qty: int, pct: int) -> int",
        '00: @price sku : I !io!e\n01: * 00 qty : I !p\n02: @discount 01 pct=pct : I !p\nr 02',
        '    total = price(sku) * qty\n    return discount(total, pct=pct)',
        ((["A", 2, 10], 180),), ((["B", 3, 25], 562), (["C", 1, 50], 0), (["A", 1, 100], 0)),
        frozenset({"io", "e"}), ("price", "discount")),
    Scenario("02_workflows", "reserve_then_charge",
        'Call reserve(sku, qty) once, then charge(total) once. Return reservation + "|" + payment. Do not fetch price or shipping.',
        "f0 (sku:S, qty:I, total:I) -> S !io!st!e", "def f0(sku: str, qty: int, total: int) -> str",
        '00: @reserve sku qty : S !io!st!e\n01: @charge total : S !io!st!e\n02: jn [00, 01] "|" : S !p\nr 02',
        '    reservation = reserve(sku, qty)\n    payment = charge(total)\n    return reservation + "|" + payment',
        ((["A", 2, 200], "R:A:2|C:200"),), ((["B", 1, 250], "R:B:1|C:250"), (["C", 0, 0], "R:C:0|C:0")),
        frozenset({"io", "st", "e"}), ("reserve", "charge")),
    Scenario("03_contracts", "migrate_keyword",
        'Repair cached code for the CURRENT manifest. discount now accepts pct, not percent. Return discount(total, pct=25). Use the current manifest token/digest.',
        "f0 (total:I) -> I !p", "def f0(total: int) -> int",
        '00: @discount total pct=25 : I !p\nr 00',
        '    return discount(total, pct=25)',
        (([200], 150),), (([101], 75), ([0], 0), ([1000], 750)),
        frozenset(), ("discount",), "keyword"),
    Scenario("03_contracts", "remove_write",
        'Repair cached code: this operation is now read-only. Return price(sku). Never reserve or charge. Use current manifest token/digest.',
        "f0 (sku:S) -> I !io!e", "def f0(sku: str) -> int",
        '00: @price sku : I !io!e\nr 00',
        '    return price(sku)',
        ((["A"], 100),), ((["B"], 250), (["C"], 0)),
        frozenset({"io", "e"}), ("price",), "write"),
    Scenario("03_contracts", "repair_type",
        'Repair cached code to return the numeric sum x+y, as an integer, without external calls.',
        "f0 (x:I, y:I) -> I !p", "def f0(x: int, y: int) -> int",
        '00: + x y : I !p\nr 00',
        '    return x + y',
        (([2, 3], 5),), (([-2, 1], -1), ([0, 0], 0), ([999, 1], 1000)),
        frozenset(), (), "type"),
)


def cached_code(task: Scenario, arm: str) -> str:
    if hasattr(task, "cached_source"):
        return task.cached_source(arm)
    if not task.cached:
        return ""
    code = task.reference(arm, "old" if task.cached == "keyword" else "current")
    if task.cached == "keyword":
        return code.replace("pct=25", "percent=25")
    if task.cached == "write":
        if arm == "veritok":
            return code.replace('00:', '00: ' + tools([]).ref('reserve') + ' sku 1 : S !io!st!e\n01:').replace('r 00', 'r 01')
        return code.replace('    return', '    reserve(sku, 1)\n    return')
    return code.replace('+ x y', '+ (ts x) (ts y)').replace('return x + y', 'return str(x) + str(y)')


def expected_events(task: Scenario, args: list) -> list[dict[str, Any]]:
    """Independent trace oracle: check arguments as well as action order."""
    if hasattr(task, "expected_events"):
        return task.expected_events(args)
    def event(name, values, write=False, **kwargs):
        item = {"tool": name, "args": values, "write": write}
        if kwargs:
            item["kwargs"] = kwargs
        return item
    if task.name == "quote_order":
        return [event("price", [args[0]]), event("shipping", [args[1]])]
    if task.name == "discount_quote":
        unit = {"A": 100, "B": 250, "C": 0}[args[0]]
        return [event("price", [args[0]]), event("discount", [unit * args[1]], pct=args[2])]
    if task.name == "reserve_then_charge":
        return [event("reserve", [args[0], args[1]], True), event("charge", [args[2]], True)]
    if task.name == "migrate_keyword":
        return [event("discount", [args[0]], pct=25)]
    if task.name == "remove_write":
        return [event("price", [args[0]])]
    return []
