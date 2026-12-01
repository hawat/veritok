# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 Piotr Kostrzewa
"""Test suite for VeriTok.

Runs under pytest (`python3 -m pytest`) and standalone without any
dependency at all (`python3 tests/test_veritok.py`), so the zero-dependency
self-check promised by the README survives having a real test layout.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from veritok import *  # noqa: F403  (the public surface is what we test)
from veritok import __version__, _unescape_string


# ---------------------------------------------------------------------------
# Shared fixtures, built once at import time (no pytest dependency needed)
# ---------------------------------------------------------------------------

def custom_discount(price: float, pct: float) -> float:
    if pct < 0 or pct > 100:
        raise ValueError(f"Invalid discount percentage: {pct}")
    return round(price * (1.0 - pct / 100.0), 2)

bridge = PyBridge()
# `effects` is always declared explicitly: it is a trust statement about the
# Python callable, and nothing about a Python object can imply it.
bridge.register(math.sqrt, param_types=["F"], effects="!e")
bridge.register(custom_discount, effects="!e")
bridge.register(json.loads, param_types=["S"], effects="!e")
bridge.register(print, effects="!io!e")

print("=== Generated @py.* Manifest ===")
print(bridge.manifest.describe(digest=True))
print()

interp = VeriTokInterpreter(bridge.manifest)

sqrt_ref = bridge.ref("sqrt")
discount_ref = bridge.ref("custom_discount")
loads_ref = bridge.ref("loads")
print_ref = bridge.ref("print")



def test_valid_program_end_to_end() -> None:
    """poprawny program: @py.*, filtracja, obliczenia"""
    # ------------------------------------------------------------------------
    # TEST 1: Poprawny program w VeriTok (@py.*, filtracja listy, obliczenia)
    # ------------------------------------------------------------------------
    valid_program = f"""
f0 (nums:[I], threshold:I, tax:F) -> Res !e
00: fl nums (x:I -> > x threshold) : [I] !p
01: mp 00 (x:I -> * x 2) : [I] !p
02: gt 01 0 : I !p
03: * 02 1.0 : F !p
04: {sqrt_ref} 03 : Res !e
05: ?ok 04 : F !e
06: * 05 tax : F !p
07: {discount_ref} 06 10.0 : Res !e
08: ?ok 07 : F !e
09: Ok 08 : Res !p
r 09
"""
    # Trace: nums=[-3, 4, 9], threshold=0 -> [4, 9] -> *2 -> [8, 18]
    # gt 0 -> 8 -> *1.0 -> 8.0 -> sqrt(8.0) ≈ 2.828427 -> * 1.23 -> 3.478965 -> 10% discount -> 3.13
    res_ok = interp.run(valid_program, entry="f0", args=[[-3, 4, 9], 0, 1.23])
    expected_val = round(math.sqrt(8.0) * 1.23 * 0.9, 2)
    assert isinstance(res_ok, Ok) and res_ok.value == expected_val, f"Unexpected: {res_ok}"
    print(f"[TEST 1a PASS] Poprawny program wynik: {res_ok}")

    # Test 1b: Wyjątek w @py.* łapany jako Res(Err) i propagowany przez ?ok
    err_program = f"""
f0 (val:F) -> Res !e
00: {sqrt_ref} val : Res !e
01: ?ok 00 : F !e
02: Ok 01 : Res !p
r 02
"""
    res_err = interp.run(err_program, entry="f0", args=[-9.0])
    assert isinstance(res_err, Err) and "ValueError" in res_err.error, f"Expected Err, got {res_err}"
    print(f"[TEST 1b PASS] Wyjątek Pythona złapany jako Res(Err): {res_err}")

    # Test 1c: Słowniki, Optional (?df), warunek (?) oraz @py.loads (json)
    opt_dict_program = f"""
f0 (raw_json:S) -> Res !e
00: {loads_ref} raw_json : Res !e
01: ?ok 00 : {{S:I?}} !e
02: gt 01 "score" : I? !p
03: ?df 02 10 : I !p
04: > 03 5 : B !p
05: ? 04 100 0 : I !p
06: Ok 05 : Res !p
r 06
"""
    res_opt = interp.run(opt_dict_program, entry="f0", args=['{"score": null}'])
    assert res_opt == Ok(100), f"Expected Ok(100), got {res_opt}"
    res_bad_json = interp.run(opt_dict_program, entry="f0", args=["{bad_json"])
    assert isinstance(res_bad_json, Err) and "JSONDecodeError" in res_bad_json.error
    print(f"[TEST 1c PASS] Dict + ?df + ? + json.loads: {res_opt}, błąd JSON -> {res_bad_json}")


def test_hallucinated_api_hash() -> None:
    """halucynacja hasha API odrzucona przed wykonaniem"""
    # ------------------------------------------------------------------------
    # TEST 2: Wykrycie halucynacji (błędny 4-znakowy hash API)
    # ------------------------------------------------------------------------
    hallucinated_program = """
f0 (x:F) -> Res !e
00: @py.sqrt#dead x : Res !e
01: ?ok 00 : F !e
02: Ok 01 : Res !p
r 02
"""
    try:
        interp.run(hallucinated_program, entry="f0", args=[16.0])
        raise AssertionError("Expected SignatureHashError for hallucinated API hash!")
    except SignatureHashError as exc:
        print(f"[TEST 2 PASS] Halucynacja wykryta przed uruchomieniem: {exc}")


def test_effect_violation() -> None:
    """efekt !io w funkcji !p odrzucony"""
    # ------------------------------------------------------------------------
    # TEST 3: Naruszenie efektów (!io wewnątrz funkcji !p)
    # ------------------------------------------------------------------------
    effect_violation_program = f"""
f0 (msg:S) -> V !p
00: {print_ref} msg : Res !io!e
r _
"""
    try:
        interp.run(effect_violation_program, entry="f0", args=["hello"])
        raise AssertionError("Expected EffectViolationError for !io inside !p function!")
    except EffectViolationError as exc:
        print(f"[TEST 3 PASS] Naruszenie efektów odrzucone przed uruchomieniem: {exc}")


def test_static_rejections() -> None:
    """przyszły rejestr, ciągłość linii, ukryty efekt"""
    # Dodatkowa szybka weryfikacja statyczna: przyszły rejestr, ciągłość linii, dzielenie oraz ukryty efekt !io
    future_reg_program = """
f0 (x:I) -> I !p
00: + x 01 : I !p
01: * x 2 : I !p
r 01
"""
    try:
        interp.run(future_reg_program, entry="f0", args=[5])
        raise AssertionError("Expected RegisterError for future register reference!")
    except RegisterError as exc:
        print(f"[EXTRA PASS] Przyszły rejestr odrzucony: {exc}")

    gap_line_program = """
f0 (x:I) -> I !p
00: + x 1 : I !p
02: * 00 2 : I !p
r 02
"""
    try:
        interp.run(gap_line_program, entry="f0", args=[5])
        raise AssertionError("Expected LineNumberError for non-sequential lines!")
    except LineNumberError as exc:
        print(f"[EXTRA PASS] Przeskok numeracji linii odrzucony: {exc}")

    masked_effect_program = f"""
f0 (msg:S) -> V !p
00: {print_ref} msg : Res !p
r _
"""
    try:
        interp.run(masked_effect_program, entry="f0", args=["hello"])
        raise AssertionError("Expected EffectViolationError when instruction hides !io!")
    except EffectViolationError as exc:
        print(f"[EXTRA PASS] Ukryty efekt !io na instrukcji !p odrzucony: {exc}")

    div_program = """
f0 (a:I, b:I) -> F !p
00: / a b : F !p
r 00
"""
    assert interp.run(div_program, entry="f0", args=[5, 2]) == 2.5
    print("[EXTRA PASS] Dzielenie całkowite -> F działa poprawnie (5 / 2 = 2.5)")


def test_string_literals_are_utf8() -> None:
    """literały UTF-8 i escape'y bez uszkodzeń"""
    # ------------------------------------------------------------------------
    # TEST 4: Literały napisowe nie są psute (UTF-8) i obsługują escape'y
    # ------------------------------------------------------------------------
    utf8_program = """
f0 () -> S !p
00: + "zażółć " "gęślą jaźń 🦫" : S !p
r 00
"""
    res_utf8 = interp.run(utf8_program, entry="f0")
    assert res_utf8 == "zażółć gęślą jaźń 🦫", f"String literal corrupted: {res_utf8!r}"
    assert _unescape_string(r'"a\tb\x41\u00e9"') == "a\tbAé"
    assert _unescape_string(r'"\q"') == "\\q", "Unknown escapes must be preserved verbatim"
    try:
        _unescape_string(r'"\xZZ"')
        raise AssertionError("Expected VeriTokSyntaxError for malformed \\x escape!")
    except VeriTokSyntaxError:
        pass
    print(f"[TEST 4 PASS] Literały UTF-8 i escape'y bez uszkodzeń: {res_utf8!r}")


def test_register_vs_literal() -> None:
    """rejestr vs literał rozstrzygalny bez kontekstu"""
    # ------------------------------------------------------------------------
    # TEST 5: Rejestr vs literał jest rozstrzygalny bez kontekstu
    # ------------------------------------------------------------------------
    # Rejestry są zawsze zero-paddowane, więc '010' to rejestr, a '10' to literał.
    wide_program = "f0 (x:I) -> I !p\n"
    wide_program += "00: + x 0 : I !p\n"
    for idx in range(1, 11):
        wide_program += f"0{idx}: + 0{idx - 1} 0 : I !p\n"
    wide_program += "011: + 010 10 : I !p\nr 011\n"
    res_wide = interp.run(wide_program, entry="f0", args=[1])
    assert res_wide == 11, f"Expected register 010 + literal 10 = 11, got {res_wide}"
    print(f"[TEST 5a PASS] '+ 010 10' = rejestr + literał (x=1 -> {res_wide})")

    for bad_label_program in (
        "f0 (x:I) -> I !p\n00: + x 1 : I !p\n10: + 00 1 : I !p\nr 10\n",
        "f0 (x:I) -> I !p\n0: + x 1 : I !p\nr 0\n",
    ):
        try:
            interp.compile_and_validate(bad_label_program)
            raise AssertionError("Expected LineNumberError for a non-padded line label!")
        except LineNumberError as exc:
            last_label_err = exc
    print(f"[TEST 5b PASS] Etykiety bez wiodącego zera odrzucone: {last_label_err}")


def test_phase2_raises_only_veritok_errors() -> None:
    """faza 2 nie przepuszcza wyjątków Pythona"""
    # ------------------------------------------------------------------------
    # TEST 6: Faza 2 zgłasza wyłącznie VeriTokError (żadnych wyjątków Pythona)
    # ------------------------------------------------------------------------
    obj_leak_program = f"""
f0 (s:S) -> Res !e
00: {loads_ref} s : Res !e
01: ?ok 00 : I !e
02: + 01 1 : I !p
03: Ok 02 : Res !p
r 03
"""
    try:
        interp.run(obj_leak_program, entry="f0", args=['"a string, not an int"'])
        raise AssertionError("Expected VeriTokRuntimeError for Obj type confusion!")
    except VeriTokRuntimeError as exc:
        print(f"[TEST 6 PASS] Błąd typu z Obj jako VeriTokRuntimeError: {exc}")


def test_err_never_enters_non_res_slot() -> None:
    """Err nie wpada do slotu innego niż Res"""
    # ------------------------------------------------------------------------
    # TEST 7: Err nigdy nie wpada do slotu, który nie jest Res
    # ------------------------------------------------------------------------
    def raises_always(x: float) -> float:
        raise ValueError("always fails")

    raw_bridge = PyBridge()
    raw_bridge.register(raises_always, wrap_result=False, effects="!e")
    raw_bridge.register(
        raises_always, name="raises_res", wrap_result=False, return_type="Res", effects="!e"
    )
    raw_interp = VeriTokInterpreter(raw_bridge.manifest)

    unwrapped_program = f"""
f0 (x:F) -> F !e
00: {raw_bridge.ref("raises_always")} x : F !e
01: + 00 1.0 : F !e
r 01
"""
    try:
        raw_interp.run(unwrapped_program, entry="f0", args=[1.0])
        raise AssertionError("Expected VeriTokRuntimeError, not an Err in an 'F' slot!")
    except VeriTokRuntimeError as exc:
        print(f"[TEST 7a PASS] Wyjątek bez kanału Res zgłoszony, nie przemycony: {exc}")

    res_channel_program = f"""
f0 (x:F) -> Res !e
00: {raw_bridge.ref("raises_res")} x : Res !e
01: ?ok 00 : F !e
02: Ok 01 : Res !p
r 02
"""
    res_channel = raw_interp.run(res_channel_program, entry="f0", args=[1.0])
    assert isinstance(res_channel, Err) and "ValueError" in res_channel.error
    print(f"[TEST 7b PASS] Wyjątek z kanałem Res nadal daje Err: {res_channel}")


def test_res_payload_typing() -> None:
    """Res[T]: ?ok sprawdzany statycznie"""
    # ------------------------------------------------------------------------
    # TEST 8: Res[T] -- ?ok jest sprawdzane statycznie, nie dopiero w runtime
    # ------------------------------------------------------------------------
    # custom_discount jest adnotowany '-> float', więc manifest ma Res[F].
    assert bridge.manifest.get("py", "custom_discount").return_type == ResType(TYPE_F)

    typed_res_program = f"""
f0 (price:F) -> Res[F] !e
00: {discount_ref} price 25.0 : Res[F] !e
01: ?ok 00 : F !e
02: Ok 01 : Res[F] !p
r 02
"""
    res_typed = interp.run(typed_res_program, entry="f0", args=[200.0])
    assert res_typed == Ok(150.0), f"Expected Ok(150.0), got {res_typed}"
    print(f"[TEST 8a PASS] Res[F] przechodzi przez ?ok z zachowaniem typu: {res_typed}")

    wrong_payload_program = f"""
f0 (price:F) -> Res !e
00: {discount_ref} price 25.0 : Res[F] !e
01: ?ok 00 : S !e
02: Ok 01 : Res !p
r 02
"""
    try:
        interp.compile_and_validate(wrong_payload_program)
        raise AssertionError("Expected TypeValidationError for '?ok' of Res[F] as 'S'!")
    except TypeValidationError as exc:
        print(f"[TEST 8b PASS] Zły typ payloadu wykryty w fazie 1: {exc}")


def test_runtime_type_contract() -> None:
    """kontrakt typów w runtime (dynamiczna połowa Obj)"""
    # ------------------------------------------------------------------------
    # TEST 9: kontrakt typów w runtime (dynamiczna połowa `Obj`)
    # ------------------------------------------------------------------------
    obj_lie_program = f"""
f0 (raw:S) -> Res !e
00: {loads_ref} raw : Res !e
01: ?ok 00 : I !e
02: Ok 01 : Res !p
r 02
"""
    try:
        interp.run(obj_lie_program, entry="f0", args=['"a string, not an int"'])
        raise AssertionError("Expected TypeContractError for a lying Obj!")
    except TypeContractError as exc:
        print(f"[TEST 9a PASS] Obj niezgodny z deklaracją linii: {exc}")

    try:
        interp.run(
            "f0 (nums:[I]) -> I !p\n00: gt nums 0 : I !p\nr 00\n",
            entry="f0",
            args=["definitely not a list"],
        )
        raise AssertionError("Expected TypeContractError for a bad entry argument!")
    except TypeContractError as exc:
        print(f"[TEST 9b PASS] Argument wejściowy sprawdzony przed wykonaniem: {exc}")

    def lying_bridge_fn(x: int) -> int:
        return "not an int"  # type: ignore[return-value]

    liar_bridge = PyBridge()
    liar_bridge.register(lying_bridge_fn, wrap_result=False, return_type="I", effects="!p")
    liar_interp = VeriTokInterpreter(liar_bridge.manifest)
    try:
        liar_interp.run(
            f'f0 (x:I) -> I !p\n00: {liar_bridge.ref("lying_bridge_fn")} x : I !p\nr 00\n',
            entry="f0",
            args=[1],
        )
        raise AssertionError("Expected TypeContractError for a lying bridge return!")
    except TypeContractError as exc:
        print(f"[TEST 9c PASS] Wartość zwrócona z bridge'a skonfrontowana z manifestem: {exc}")


def test_effects_are_never_inferred_as_pure() -> None:
    """brak jawnych effects = najszerszy zbiór"""
    # ------------------------------------------------------------------------
    # TEST 10: brak jawnych efektów = najszerszy zbiór, nie czystość
    # ------------------------------------------------------------------------
    def looks_harmless(path: str) -> bool:
        return True

    eff_bridge = PyBridge()
    implicit = eff_bridge.register(looks_harmless)
    explicit = eff_bridge.register(looks_harmless, name="declared_pure", effects="!p")
    assert implicit.effects == frozenset({"io", "st", "e"}), implicit.effects
    assert explicit.effects == frozenset()
    eff_interp = VeriTokInterpreter(eff_bridge.manifest)
    try:
        eff_interp.compile_and_validate(
            f'f0 (p:S) -> Res !e\n00: {eff_bridge.ref("looks_harmless")} p : Res !e\nr 00\n'
        )
        raise AssertionError("Expected EffectViolationError for implicitly-widened effects!")
    except EffectViolationError as exc:
        print(f"[TEST 10 PASS] Rejestracja bez 'effects' nie udaje czystej: {exc}")


def test_hash_covers_effects_and_digest() -> None:
    """hash obejmuje efekty, manifest ma digest"""
    # ------------------------------------------------------------------------
    # TEST 11: hash sygnatury obejmuje efekty; manifest ma własny digest
    # ------------------------------------------------------------------------
    def looks_harmless(path: str) -> bool:
        return True

    eff_bridge = PyBridge()
    implicit = eff_bridge.register(looks_harmless)
    explicit = eff_bridge.register(looks_harmless, name="declared_pure", effects="!p")
    assert implicit.sig_hash != explicit.sig_hash, "Effects must change the call token"
    narrow = PyBridge()
    narrow.register(looks_harmless, effects="!p")
    wide = PyBridge()
    wide.register(looks_harmless, effects="!io!st!e")
    assert narrow.manifest.digest() != wide.manifest.digest()
    assert bridge.manifest.digest() == bridge.manifest.digest()
    print(
        f"[TEST 11 PASS] Zmiana efektów zmienia token (#{explicit.sig_hash} vs "
        f"#{implicit.sig_hash}) i digest manifestu"
    )


def test_execution_budgets() -> None:
    """budżet kroków i głębokości domyka sandbox"""
    # ------------------------------------------------------------------------
    # TEST 12: budżet kroków domyka sandbox (rekurencja w leniwej gałęzi ?)
    # ------------------------------------------------------------------------
    # Instrukcje wykonują się zachłannie, więc wywołanie rekurencyjne musi stać
    # w gałęzi '?' -- inaczej warunek bazowy nigdy go nie zatrzyma.
    fanout_program = """
f0 (n:I) -> I !p
00: < n 2 : B !p
01: - n 1 : I !p
02: - n 2 : I !p
03: ? 00 n (+ (f0 01) (f0 02)) : I !p
r 03
"""
    small_vm = VeriTokInterpreter(max_steps=50_000)
    assert small_vm.run(fanout_program, entry="f0", args=[10]) == 55
    try:
        small_vm.run(fanout_program, entry="f0", args=[40])
        raise AssertionError("Expected ResourceLimitError for unbounded fan-out!")
    except ResourceLimitError as exc:
        print(f"[TEST 12a PASS] Budżet kroków przerwał eksplozję wywołań: {exc}")

    deep_recursion = """
f0 (n:I) -> I !p
00: < n 1 : B !p
01: - n 1 : I !p
02: ? 00 0 (+ n (f0 01)) : I !p
r 02
"""
    assert VeriTokInterpreter().run(deep_recursion, entry="f0", args=[10]) == 55
    try:
        VeriTokInterpreter().run(deep_recursion, entry="f0", args=[500])
        raise AssertionError("Expected ResourceLimitError for call depth!")
    except ResourceLimitError as exc:
        print(f"[TEST 12b PASS] Limit głębokości wywołań: {exc}")


def test_manifest_carries_docstrings() -> None:
    """manifest niesie opisy funkcji"""
    # ------------------------------------------------------------------------
    # TEST 13: manifest niesie opisy funkcji dla modelu
    # ------------------------------------------------------------------------
    described = bridge.manifest.describe()
    assert "# Return the square root of x." in described, described
    assert "manifest-digest" not in described
    assert "manifest-digest" in bridge.manifest.describe(digest=True)
    print("[TEST 13 PASS] describe() podaje docstringi, digest tylko na życzenie")


def test_logical_operators() -> None:
    """operatory & | ! ze skracaniem"""
    # ------------------------------------------------------------------------
    # TEST 14: operatory logiczne & | ! (koniec z zagnieżdżaniem '?')
    # ------------------------------------------------------------------------
    logic_program = """
f0 (nums:[I], lo:I, hi:I) -> [I] !p
00: fl nums (x:I -> & (> x lo) (< x hi)) : [I] !p
01: fl nums (x:I -> ! (> x lo)) : [I] !p
02: + 00 01 : [I] !p
r 02
"""
    res_logic = interp.run(logic_program, entry="f0", args=[[-5, 3, 50, 7], 0, 10])
    assert res_logic == [3, 7, -5], res_logic
    assert interp.run(
        'f0 (s:S) -> B !p\n00: | (= s "a") (= s "b") : B !p\nr 00\n',
        entry="f0",
        args=["b"],
    ) is True
    print(f"[TEST 14 PASS] & | ! działają w lambdach i warunkach: {res_logic}")

    try:
        interp.compile_and_validate('f0 (x:I) -> B !p\n00: & x 1 : B !p\nr 00\n')
        raise AssertionError("Expected TypeValidationError for '&' on 'I' operands!")
    except TypeValidationError as exc:
        print(f"[TEST 14b PASS] '&' wymaga 'B': {exc}")

    # Skracanie wyliczania jest gwarancją semantyczną, nie optymalizacją: bez niego
    # straż `& (has ...) (... (gt ...))` wywala się na brakującym kluczu.
    guard_program = """
f0 (rows:[{S:I}]) -> [{S:I}] !p
00: fl rows (r:{S:I} -> & (has r "qty") (> (gt r "qty") 0)) : [{S:I}] !p
r 00
"""
    guard_rows = [{"qty": 3}, {"other": 1}, {"qty": 0}, {"qty": 5}]
    assert interp.run(guard_program, entry="f0", args=[guard_rows]) == [
        {"qty": 3},
        {"qty": 5},
    ]
    or_program = """
f0 (rows:[{S:I}]) -> [{S:I}] !p
00: fl rows (r:{S:I} -> | (! (has r "qty")) (> (gt r "qty") 0)) : [{S:I}] !p
r 00
"""
    assert interp.run(or_program, entry="f0", args=[guard_rows]) == [
        {"qty": 3},
        {"other": 1},
        {"qty": 5},
    ]
    print("[TEST 14c PASS] '&' i '|' skracają wyliczanie (idiom straży działa)")


def test_collection_library() -> None:
    """biblioteka kolekcji bez manifestu"""
    # ------------------------------------------------------------------------
    # TEST 15: biblioteka kolekcji bez wstrzykiwania manifestu
    # ------------------------------------------------------------------------
    collections_program = """
f0 (nums:[I], cfg:{S:I}) -> S !p
00: ln nums : I !p
01: sm nums : I !p
02: mn nums : I !p
03: mx nums : I !p
04: srt nums : [I] !p
05: rv 04 : [I] !p
06: rd nums 0 (acc:I, x:I -> + acc x) : I !p
07: rng 00 : [I] !p
08: has nums 3 : B !p
09: kz cfg : [S] !p
010: vz cfg : [I] !p
011: mp 07 (i:I -> * (gt nums i) 2) : [I] !p
012: jn (mp [00, 01, 02, 03, 06] (v:I -> ts v)) "," : S !p
013: jn (srt 09) "+" : S !p
014: + 012 (+ "|" 013) : S !p
r 014
"""
    res_coll = interp.run(
        collections_program, entry="f0", args=[[4, -2, 3], {"b": 2, "a": 1}]
    )
    assert res_coll == "3,5,-2,4,5|a+b", res_coll
    assert interp.run(
        "f0 (w:[S]) -> [S] !p\n00: srt w (s:S -> ln s) : [S] !p\nr 00\n",
        entry="f0",
        args=[["ccc", "a", "bb"]],
    ) == ["a", "bb", "ccc"]
    print(f"[TEST 15a PASS] ln/sm/mn/mx/srt/rv/rd/rng/has/kz/vz/jn: {res_coll}")

    # Brak typu krotkowego, więc zamiast 'zip' indeksujemy przez rng + gt.
    zip_program = """
f0 (a:[I], b:[I]) -> [I] !p
00: ln a : I !p
01: rng 00 : [I] !p
02: mp 01 (i:I -> + (gt a i) (gt b i)) : [I] !p
r 02
"""
    assert interp.run(zip_program, entry="f0", args=[[1, 2, 3], [10, 20, 30]]) == [
        11,
        22,
        33,
    ]
    print("[TEST 15b PASS] wzorzec 'zip' przez rng + gt")

    try:
        interp.compile_and_validate(
            'f0 (n:[I]) -> S !p\n00: jn n "," : S !p\nr 00\n'
        )
        raise AssertionError("Expected TypeValidationError for jn of '[I]'!")
    except TypeValidationError as exc:
        print(f"[TEST 15c PASS] 'jn' wymaga [S]: {exc}")

    try:
        interp.compile_and_validate(
            "f0 (n:[I]) -> I !p\n00: rd n 0 (acc:I, x:I -> ts x) : I !p\nr 00\n"
        )
        raise AssertionError("Expected TypeValidationError for a fold that changes type!")
    except TypeValidationError as exc:
        print(f"[TEST 15d PASS] 'rd' pilnuje typu akumulatora: {exc}")

    try:
        interp.run("f0 (n:[I]) -> I !p\n00: mn n : I !p\nr 00\n", entry="f0", args=[[]])
        raise AssertionError("Expected VeriTokRuntimeError for mn of an empty list!")
    except VeriTokRuntimeError as exc:
        print(f"[TEST 15e PASS] 'mn' pustej listy: {exc}")

    small_budget = VeriTokInterpreter(max_steps=10_000)
    try:
        small_budget.run("f0 () -> [I] !p\n00: rng 100000000 : [I] !p\nr 00\n", entry="f0")
        raise AssertionError("Expected ResourceLimitError for a huge rng!")
    except ResourceLimitError as exc:
        print(f"[TEST 15f PASS] 'rng' liczy się do budżetu kroków: {exc}")


def test_string_and_conversion_library() -> None:
    """stringi, konwersje, literały F"""
    # ------------------------------------------------------------------------
    # TEST 16: stringi, konwersje i literały zmiennoprzecinkowe
    # ------------------------------------------------------------------------
    strings_program = """
f0 (raw:S) -> S !p
00: sp raw "," : [S] !p
01: mp 00 (part:S -> tr part) : [S] !p
02: fl 01 (part:S -> ! (= part "")) : [S] !p
03: mp 02 (part:S -> up part) : [S] !p
04: jn 03 "-" : S !p
05: ln 04 : I !p
06: + 04 (+ " (" (+ (ts 05) ")")) : S !p
r 06
"""
    res_str = interp.run(strings_program, entry="f0", args=["ab , , cd ,ef"])
    assert res_str == "AB-CD-EF (8)", res_str
    print(f"[TEST 16a PASS] sp/tr/up/jn/ts: {res_str}")

    convert_program = """
f0 (n:I, f:F) -> F !p
00: tf n : F !p
01: / 00 2.0 : F !p
02: ti f : I !p
03: tf 02 : F !p
04: + 01 03 : F !p
05: + 04 1e3 : F !p
06: + 05 .5 : F !p
07: * 06 -1.5e-2 : F !p
r 07
"""
    res_conv = interp.run(convert_program, entry="f0", args=[7, 3.9])
    assert abs(res_conv - (((3.5 + 3.0) + 1000.0 + 0.5) * -0.015)) < 1e-9, res_conv
    assert interp.run("f0 () -> I !p\n00: + 10 5 : I !p\nr 00\n", entry="f0") == 15
    assert interp.run("f0 () -> S !p\n00: sub \"abcdef\" 1 4 : S !p\nr 00\n", entry="f0") == "bcd"
    print(f"[TEST 16b PASS] tf/ti/sub + literały 1e3, .5, -1.5e-2: {res_conv:.4f}")


def test_named_arguments() -> None:
    """argumenty nazwane do @py.*"""
    # ------------------------------------------------------------------------
    # TEST 17: argumenty nazwane do @py.* (parametry domyślne są osiągalne)
    # ------------------------------------------------------------------------
    def fetch_stub(url: str, timeout: float = 5.0, *, retries: int = 0) -> str:
        """Fetch a URL (stub)."""
        return f"{url}|t={timeout}|r={retries}"

    kw_bridge = PyBridge()
    kw_entry = kw_bridge.register(fetch_stub, effects="!io!e")
    kw_bridge.register(
        json.dumps,
        param_types=["Obj"],
        kwarg_types={"indent": "I", "sort_keys": "B"},
        effects="!e",
    )
    assert kw_entry.kwarg_types == (("timeout", TYPE_F), ("retries", TYPE_I))
    assert "timeout?=F" in kw_entry.signature, kw_entry.signature
    kw_interp = VeriTokInterpreter(kw_bridge.manifest)

    kw_program = f"""
f0 (u:S, n:I) -> Res !io!e
00: {kw_bridge.ref("fetch_stub")} u timeout=1.5 retries=(+ n 1) : Res !io!e
r 00
"""
    res_kw = kw_interp.run(kw_program, entry="f0", args=["http://x", 2])
    assert res_kw == Ok("http://x|t=1.5|r=3"), res_kw

    dumps_program = f"""
f0 (d:Obj) -> Res !e
00: {kw_bridge.ref("dumps")} d sort_keys=T : Res !e
r 00
"""
    assert kw_interp.run(dumps_program, entry="f0", args=[{"b": 1, "a": 2}]) == Ok(
        '{"a": 2, "b": 1}'
    )
    print(f"[TEST 17a PASS] Argumenty nazwane: {res_kw}")

    try:
        kw_interp.compile_and_validate(
            f'f0 (u:S) -> Res !io!e\n00: {kw_bridge.ref("fetch_stub")} u timeuot=1.0 : Res !io!e\nr 00\n'
        )
        raise AssertionError("Expected TypeValidationError for a misspelled keyword!")
    except TypeValidationError as exc:
        print(f"[TEST 17b PASS] Literówka w nazwie argumentu wykryta w fazie 1: {exc}")

    plain_bridge = PyBridge()
    plain = plain_bridge.register(fetch_stub, kwarg_types={}, effects="!io!e")
    assert plain.sig_hash != kw_entry.sig_hash, "kwargs must be part of the hash"
    print(
        f"[TEST 17c PASS] Zestaw argumentów nazwanych wchodzi do hasha "
        f"(#{kw_entry.sig_hash} vs #{plain.sig_hash})"
    )


def test_diagnose_reports_every_problem_at_once() -> None:
    """jeden przebieg zwraca wszystkie błędy fazy 1"""
    broken = f"""f0 (nums:[I], x:F) -> I !p
00: fl nums (y:I -> > y 0) : [I] !p
01: zzz 00 : I !p
03: {sqrt_ref[:-4]}dead x : Res !e
04: gt 00 0 : F !p
05: + 04 "text" : I !p
r 99
"""
    errors = interp.diagnose(broken)
    kinds = [e.kind for e in errors]
    assert kinds == [
        "VeriTokSyntaxError",    # 01: unknown opcode
        "LineNumberError",       # 02 missing
        "SignatureHashError",    # hallucinated hash
        "TypeValidationError",   # gt -> I declared F
        "TypeValidationError",   # + F "text"
        "RegisterError",         # r 99
    ], kinds

    # The strict path still stops at the first problem.
    try:
        interp.compile_and_validate(broken)
        raise AssertionError("compile_and_validate must raise on a broken program")
    except VeriTokSyntaxError:
        pass

    assert interp.diagnose("f0 (x:I) -> I !p\n00: + x 1 : I !p\nr 00\n") == []
    print(f"[TEST 18 PASS] diagnose() zwrócił {len(errors)} błędów w jednym przebiegu")


def test_errors_carry_location_hint_and_payload() -> None:
    """błąd niesie linię źródłową, daszek, podpowiedź i payload dla maszyny"""
    errors = interp.diagnose(
        "f0 (nums:[I]) -> F !p\n00: ln nums : I !p\n01: + 00 1 : F !p\nr 01\n"
    )
    assert len(errors) == 1, [e.message for e in errors]
    err = errors[0]
    assert err.kind == "TypeValidationError"
    assert err.phase == 1
    assert err.function == "f0"
    assert err.line_label == "01"
    assert err.source_line == 3
    assert err.raw == "01: + 00 1 : F !p"
    assert err.hint and "tf" in err.hint

    rendered = err.render()
    assert err.raw in rendered and "^" in rendered and "hint:" in rendered
    payload = err.to_dict()
    assert payload["kind"] == "TypeValidationError"
    assert payload["line"] == "01"
    assert json.loads(json.dumps(payload))["hint"] == err.hint

    # A phase-2 error carries the same shape.
    try:
        interp.run("f0 (a:I, b:I) -> F !p\n00: / a b : F !p\nr 00\n", entry="f0", args=[1, 0])
        raise AssertionError("expected a division-by-zero runtime error")
    except VeriTokRuntimeError as exc:
        assert exc.phase == 2 and exc.to_dict()["kind"] == "VeriTokRuntimeError"
    print(f"[TEST 19 PASS] Błąd niesie lokalizację, daszek i payload:\n{rendered}")


def test_signature_hash_is_a_stable_contract() -> None:
    """hash sygnatury jest zamrożony: zmiana formatu musi być decyzją, nie wypadkiem"""
    # These tokens appear in README, SPEC and the system prompts. If this test
    # fails, every cached prompt in the wild just became invalid -- bump the
    # version and update the docs deliberately.
    assert canonical_signature("py", "sqrt", (TYPE_F,), TYPE_RES, frozenset({"e"})) == (
        "py.sqrt(F)->Res!e"
    )
    assert compute_signature_hash(
        "py", "sqrt", (TYPE_F,), TYPE_RES, frozenset({"e"})
    ) == "422a"
    assert compute_signature_hash(
        "py", "print", (TYPE_OBJ,), TYPE_RES, frozenset({"io", "e"}), True
    ) == "5ea6"
    assert compute_signature_hash(
        "py",
        "dumps",
        (TYPE_OBJ,),
        TYPE_RES,
        frozenset({"e"}),
        False,
        (("indent", TYPE_I), ("sort_keys", TYPE_B)),
    ) == "a797"
    print("[TEST 20 PASS] Złote hashe: @py.sqrt#422a, @py.print#5ea6, @py.dumps#a797")


def test_cli() -> None:
    """CLI: check / run / manifest, kody wyjścia i tryb --json"""
    import veritok

    tmp = Path(__file__).resolve().parent / "_cli_tmp"
    tmp.mkdir(exist_ok=True)
    good = tmp / "good.vt"
    good.write_text(
        "// average of in-range values\n"
        "f0 (nums:[I], lo:I) -> I !p\n"
        "00: fl nums (x:I -> & (> x lo) (< x 1000)) : [I] !p\n"
        "01: sm 00 : I !p\n"
        "02: ln 00 : I !p\n"
        "03: mx [02, 1] : I !p\n"
        "04: / 01 03 : I !p\n"
        "r 04\n",
        encoding="utf-8",
    )
    bad = tmp / "bad.vt"
    bad.write_text(
        "f0 (nums:[I]) -> I !p\n00: zzz nums : I !p\nr 99\n", encoding="utf-8"
    )
    try:
        assert veritok.main(["check", str(good)]) == 0
        assert veritok.main(["run", str(good), "--args", "[[5, 12, 10], 0]"]) == 0
        assert veritok.main(["check", str(bad)]) == 1
        assert veritok.main(["check", str(bad), "--json"]) == 1
        assert veritok.main(["run", str(good), "--args", '["not a list", 0]']) == 1
        assert veritok.main(["nonsense"]) == 2
        assert veritok.main(["run", str(tmp / "missing.vt")]) == 2
        assert veritok.main([]) == 0
        assert veritok.main(["manifest"]) == 0
    finally:
        for path in (good, bad):
            path.unlink(missing_ok=True)
        tmp.rmdir()
    print("[TEST 21 PASS] CLI: check/run/manifest, kody wyjścia 0/1/2")


def test_examples_are_valid_and_produce_documented_output() -> None:
    """każdy przykład z examples/ waliduje się i daje wynik z własnego komentarza"""
    from examples.tools import bridge as example_bridge

    root = Path(__file__).resolve().parent.parent
    examples = sorted((root / "examples").glob("*.vt"))
    assert len(examples) == 3, [p.name for p in examples]

    example_interp = VeriTokInterpreter(example_bridge().manifest)
    expected = {
        "01_filter_and_stats.vt": (
            [[4, -2, 91, 7, 2000], 0],
            "kept=3 sum=102 max=91 avg=34",
        ),
        "02_error_propagation.vt": ([16.0], Ok(5.0)),
        "03_records_and_fold.vt": (
            [[{"qty": 3}, {"note": 0}, {"qty": 0}, {"qty": 5}], "orders"],
            "ORDERS: 2 rows, 8 units",
        ),
    }
    for path in examples:
        source = path.read_text(encoding="utf-8")
        problems = example_interp.diagnose(source)
        assert not problems, [p.message for p in problems]
        args, want = expected[path.name]
        got = example_interp.run(source, entry="f0", args=args)
        assert got == want, (path.name, got, want)

    # The failing branch of the error-propagation example, also as documented.
    sqrt_example = (root / "examples" / "02_error_propagation.vt").read_text(
        encoding="utf-8"
    )
    failed = example_interp.run(sqrt_example, entry="f0", args=[-9.0])
    assert isinstance(failed, Err) and "ValueError" in failed.error
    print(f"[TEST 22 PASS] {len(examples)} przykłady walidują się i dają opisany wynik")


# ---------------------------------------------------------------------------
# Standalone runner: `python3 tests/test_veritok.py` (no pytest required)
# ---------------------------------------------------------------------------


def run_all() -> int:
    """Run every test_* function in definition order. Returns an exit code."""
    cases = [
        (name, obj)
        for name, obj in list(globals().items())
        if name.startswith("test_") and callable(obj)
    ]
    failed = 0
    for name, case in cases:
        try:
            case()
        except Exception as exc:  # noqa: BLE001  (a test runner reports anything)
            failed += 1
            print(f"[FAIL] {name}: {type(exc).__name__}: {exc}")
        else:
            print(f"[PASS] {name}")
    total = len(cases)
    if failed:
        print(f"\n{failed} of {total} VeriTok checks FAILED")
        return 1
    print(f"\nAll {total} VeriTok v{__version__} checks passed successfully!")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_all())
