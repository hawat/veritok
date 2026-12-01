# Integracja VeriTok (v0.3) z dowolnym modelem LLM

Ten przewodnik zawiera gotowe prompty, wzorzec wstrzykiwania manifestu API oraz pętlę samonaprawy (*Generate → Validate → Self-Repair*), dzięki którym można szybko dodać obsługę języka **VeriTok** w dowolnym modelu LLM (lokalnym lub chmurowym: OpenAI, Anthropic, Gemini, Llama, Qwen, DeepSeek itp.).

---

## 1. Dlaczego VeriTok dobrze działa z LLM?

1. **Jednoznaczna forma SSA bez wcięć:** Każda linia jest samodzielna i zaczyna się od sekwencyjnego numeru (`00:`, `01:`, ...), co eliminuje błędy parowania nawiasów klamrowych i wcięć.
2. **Wbudowana ochrona przed halucynacjami API:** Model **musi** przepisać dokładny token `@namespace.func#xxxx` z dostarczonego manifestu. Każda zmyślona funkcja lub przekręcony hash zostaje natychmiast zatrzymana przez `StaticValidator` (`SignatureHashError` / `ManifestError`) zanim wykona się jakikolwiek kod.
3. **Kontrakt efektów i typów jako deterministyczny feedback:** Jeśli model pomyli typ lub wywoła `!io` w funkcji `!p`, walidator zwraca dokładny numer linii i przyczynę (`VeriTokValidationError`), co pozwala LLM naprawić kod w 1 iteracji bez uruchamiania niebezpiecznego kodu.
4. **Wszystkie błędy w jednym przebiegu:** `interp.diagnose(code)` zwraca całą listę problemów (`render()` z daszkiem i podpowiedzią, `to_dict()` dla kodu), więc jedna iteracja naprawia wszystko zamiast odkrywać błędy po jednym.

---

## 2. Gotowy System Prompt dla LLM

### Wariant A: Kompaktowy (niski koszt tokenów)

Do wklejenia w `system` prompt wraz z wyjściem z `bridge.manifest.describe()`:

```text
You write programs exclusively in VeriTok v0.3 (flat SSA IR, no indentation, no braces).

FORMAT:
f<id> (<param>:<Type>, ...) -> <ReturnType> <Effects>
00: <opcode> <args...> : <Type> <Effects>
01: <opcode> <args...> : <Type> <Effects>
r <register>

RULES:
1. Line numbers MUST start at 00 and increment by 1 (00, 01, 02...). Output of line 00 is register 00. Labels ALWAYS keep a leading zero: after 09 comes 010, then 011 (never 10).
2. NEVER reference future or undefined registers. Zero-padded tokens (00, 01, 010, ...) are ALWAYS registers; unpadded numbers (0, 1, 2, 10, 42) are ALWAYS int literals.
3. Every instruction MUST end with `: <Type> <Effects>`. Function MUST end with `r <reg>` (or `r _` for void `V`).
4. TYPES: I (int), F (float), S (str), B (bool: T/F), V (void: _), [T] (list), {K:V} (dict), Obj (any), T? (optional, ~=None), Res (Ok(v)/Err(msg)), Res[T] (result carrying a T). Copy the exact result type from the MANIFEST: `?ok` of a `Res[F]` yields `F`.
5. EFFECTS: !p (pure), !e (error), !io (I/O), !st (state), combinable like !io!e. A !p function CANNOT contain !e, !io, or !st instructions.
6. OPCODES (prefix notation):
   - Math: + - * / % (e.g. `* 01 1.23 : F !p`)
   - Compare/logic: = != < > <= >= & | and `! b` (negation). `&`/`|` need B operands: `& (> x 0) (< x 10)`.
   - Collections: `mp col (x:T -> expr)`, `fl col (x:T -> bool_expr)`, `gt col key_or_idx` (use `: T?` to return ~ if missing)
   - Library (all pure): `ln` length, `sm` sum, `mn`/`mx` min/max, `srt col [(x:T -> key)]`, `rv` reverse, `rd col init (acc:A, x:T -> expr)` fold, `rng n` / `rng a b`, `has col key`, `kz`/`vz` dict keys/values, `sp s sep` split, `jn parts sep` join, `up`/`lo`/`tr`, `sub s from to`, `ts` to-string, `tf` to-float, `ti` to-int
   - Control: `? cond true_val false_val`, `?df opt_val default_val`, `?ok res_reg` (unwraps Ok or early-returns Err; requires `!e` and function return type `Res`)
   - Result constructors: `Ok val`, `Err msg`
   - External APIs: ONLY call APIs listed in the MANIFEST below using exact `@ns.name#hash`! Named arguments shown as `name?=Type` are passed as `name=value` with no spaces.
   - There is no `zip` and no loop: pair two lists with `rng` + `gt`, and use `rd` to accumulate.
7. Output ONLY raw VeriTok code inside a ```veritok code block, with no extra prose.

MANIFEST:
{{MANIFEST}}
```

### Wariant B: Rozszerzony z przykładami (Few-Shot — zalecany dla mniejszych modeli)

Dodaj poniższą sekcję bezpośrednio pod `MANIFEST:` w wariancie A, jeśli korzystasz z mniejszych modeli (np. 7B–14B):

```text
EXAMPLES:

Example 1 (pure list filter + map + arithmetic):
```veritok
f0 (nums:[I]) -> F !p
00: fl nums (x:I -> > x 0) : [I] !p
01: mp 00 (x:I -> * x 2) : [I] !p
02: gt 01 0 : I !p
03: * 02 1.5 : F !p
r 03
```

Example 2 (external @py.* call + ?ok error propagation):
```veritok
f0 (x:F) -> Res !e
00: @py.sqrt#422a x : Res !e
01: ?ok 00 : F !e
02: + 01 1.0 : F !p
03: Ok 02 : Res !p
r 03
```

Example 3 (optional dict access + ?df + conditional ?):
```veritok
f0 (cfg:{S:I?}) -> I !p
00: gt cfg "retries" : I? !p
01: ?df 00 3 : I !p
02: > 01 0 : B !p
03: ? 02 01 1 : I !p
r 03
```

Example 4 (builtin library: guard with short-circuiting `&`, fold, strings — no manifest needed):
```veritok
f0 (rows:[{S:I}], label:S) -> S !p
00: fl rows (r:{S:I} -> & (has r "qty") (> (gt r "qty") 0)) : [{S:I}] !p
01: mp 00 (r:{S:I} -> gt r "qty") : [I] !p
02: rd 01 0 (acc:I, q:I -> + acc q) : I !p
03: ln 00 : I !p
04: jn [(up label), (ts 03), (ts 02)] ":" : S !p
r 04
```
```

> **Uwaga dotycząca przykładu 2:** Zastąp `#422a` aktualnym identyfikatorem zwróconym przez `bridge.manifest.describe()`. Hash obejmuje zbiór efektów, więc `py.sqrt(F)->Res!e` daje `422a`, ale ta sama funkcja zarejestrowana z innymi efektami ma inny token — nigdy nie przepisuj hasha z innego promptu.

---

## 3. Najczęstsze błędy LLM i jak je eliminować

| Błąd popełniany przez LLM | Jak wykrywa go `veritok.py` | Wskazówka do promptu / naprawy |
| --- | --- | --- |
| Brak `: <Typ> <Efekty>` na końcu linii | `VeriTokSyntaxError` | Przypomnij: każda instrukcja musi kończyć się `: Type !eff`. |
| Wymyślony hash lub nazwa API (halucynacja) | `SignatureHashError` / `ManifestError` | Wstrzyknij `bridge.manifest.describe()` i wskaż dokładny string `@py.foo#xxxx`. |
| Pomylenie rejestru `01` z literałem `1` | `RegisterError` | Zawsze pisz rejestry z wiodącym zerem (`00`, `01`, `010`), a stałe bez niego (`1`, `2`, `10`). |
| Etykieta linii bez wiodącego zera (`10:` zamiast `010:`) | `LineNumberError` | Po `09` następuje `010`, nie `10` — inaczej token `10` byłby jednocześnie etykietą i literałem. |
| Brak `* val 1.0` przy przejściu z `I` na `F` | `TypeValidationError` | `I` nie konwertuje się automatycznie na `F`; użyj `* reg 1.0 : F !p` lub `/ a b : F !p`. |
| Użycie `?ok` w funkcji zwracającej `F` zamiast `Res` | `TypeValidationError` | `?ok` może zwrócić `Err`, więc nagłówek funkcji musi mieć `-> Res !e`. |
| Wywołanie `@py.*` (`!e` / `!io`) wewnątrz funkcji `!p` | `EffectViolationError` | Zaktualizuj efekty funkcji (np. na `!e` lub `!io!e`) albo usuń instrukcję z efektem. |
| Przeskok numeru linii po edycji kodu | `LineNumberError` | Przenumeruj instrukcje od `00` bez przerw. |
| Zadeklarowanie `: I` na wyniku `?ok` z bare `Res`, który w runtime jest czymś innym | `TypeContractError` (faza 2) | Zaadnotuj funkcję Pythona (`-> int` → `Res[I]`), żeby błąd wyszedł już w fazie 1. |
| Rekurencja z warunkiem bazowym w osobnej linii | `ResourceLimitError` | Wstaw wywołanie do gałęzi `?`: `? 00 0 (+ n (f0 01))`. |
| Przepisanie hasha z innego promptu / starszego manifestu | `SignatureHashError` | Hash zależy też od efektów — używaj tylko tokenów z aktualnego `describe()`. |

---

## 4. Pętla *Generate → Validate → Self-Repair* (kod referencyjny)

Poniższy szablon Pythona jest całkowicie niezależny od dostawcy LLM — wystarczy podstawić własną funkcję `call_llm(messages) -> str`:

```python
import json
import math
import re
from typing import Callable

from veritok import (
    PyBridge,
    VeriTokError,
    VeriTokInterpreter,
    VeriTokValidationError,
    Ok,
    Err,
)


def extract_veritok_code(text: str) -> str:
    """Wyciąga kod VeriTok z bloku markdown ```veritok ... ``` lub zwraca surowy tekst."""
    m = re.search(r"```(?:veritok)?\s*\n(.*?)```", text, flags=re.DOTALL)
    return m.group(1).strip() if m else text.strip()


def build_system_prompt(bridge: PyBridge) -> str:
    # digest=True dokleja '# manifest-digest: ...'; każ modelowi odesłać go w
    # komentarzu, żeby wyłapać program napisany pod inny zestaw narzędzi.
    manifest_text = bridge.manifest.describe(digest=True) or "(empty manifest)"
    return f"""You write programs exclusively in VeriTok v0.3 (flat SSA IR, no indentation, no braces).
FORMAT:
f<id> (<param>:<Type>, ...) -> <ReturnType> <Effects>
00: <opcode> <args...> : <Type> <Effects>
r <register>

RULES:
- Sequential line numbers starting at 00 (00, 01, 02... 09, 010, 011 — always a leading zero). Zero-padded tokens (00, 01, 010) are ALWAYS registers; unpadded numbers (0, 1, 10) are ALWAYS int literals.
- Instructions run eagerly, top to bottom. Only `?` branches and the `?df` default are lazy, so a recursive call MUST sit inside a `?` branch: `02: ? 00 0 (+ n (f0 01)) : I !p`.
- Every instruction ends with `: <Type> <Effects>`. Effects: !p, !e, !io, !st (combinable e.g. !io!e).
- Types: I, F, S, B (T/F), V (_), [T], {{K:V}}, Obj, T? (~=None), Res (Ok/Err).
- Opcodes: + - * / % = != < > <= >= & | ! / mp / fl / gt / ? / ?ok / ?df / Ok / Err / @ns.func#hash[ name=value]
- Library: ln sm mn mx srt rv rd rng has kz vz sp jn up lo tr sub ts tf ti (all pure, no hash needed)
- Use ONLY exact @ns.func#hash signatures from MANIFEST. Output ONLY a ```veritok code block.

MANIFEST:
{manifest_text}
"""


def run_with_llm_repair(
    user_task: str,
    call_llm: Callable[[list[dict[str, str]]], str],
    bridge: PyBridge,
    *,
    entry: str = "f0",
    args: list | None = None,
    max_retries: int = 3,
):
    # Budżety domykają sandbox: bez nich rekurencja rozgałęziona w '?' potrafi
    # palić CPU bez końca, nie przekraczając limitu głębokości wywołań.
    interp = VeriTokInterpreter(bridge.manifest, max_steps=2_000_000, max_seconds=5.0)
    messages = [
        {"role": "system", "content": build_system_prompt(bridge)},
        {"role": "user", "content": user_task},
    ]

    last_error: Exception | None = None
    for attempt in range(1, max_retries + 1):
        raw_reply = call_llm(messages)
        code = extract_veritok_code(raw_reply)
        messages.append({"role": "assistant", "content": raw_reply})

        # Faza 1: zbierz WSZYSTKIE błędy naraz, żeby model naprawił je w jednej
        # iteracji zamiast w jednej na błąd. render() dokłada linię źródłową,
        # daszek i podpowiedź; to_dict() jest do rozgałęziania w kodzie.
        problems = interp.diagnose(code)
        if problems:
            last_error = problems[0]
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"VeriTok static validation found {len(problems)} problem(s):\n\n"
                        + "\n\n".join(p.render() for p in problems)
                        + "\n\nFix ALL of them and return ONLY the corrected "
                        "```veritok block."
                    ),
                }
            )
            continue

        try:
            # Faza 2: bezpieczne uruchomienie w VM
            program = interp.compile_and_validate(code)
            return {
                "status": "ok",
                "attempts": attempt,
                "code": code,
                "result": interp.vm.execute_program(program, entry=entry, args=args or []),
            }
        except VeriTokError as exc:
            # Faza 1 i faza 2 zgłaszają wyłącznie VeriTokError, więc jedna gałąź
            # obsługuje oba rodzaje feedbacku; awaria hosta przeleci wyżej.
            last_error = exc
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"VeriTok execution failed with {exc.kind}:\n{exc.render()}\n"
                        "Fix the VeriTok program and return ONLY the corrected ```veritok block."
                    ),
                }
            )

    return {
        "status": "failed",
        "attempts": max_retries,
        "error": f"{type(last_error).__name__}: {last_error}",
    }
```

---

## 5. Integracja z Tool Calling / Function Calling (np. agenci AI)

Jeśli chcesz użyć VeriTok jako **bezpiecznego sandboxa obliczeniowego** dla agenta LLM (zamiast dawać agentowi `exec()` w Pythonie):

1. Zarejestruj w `PyBridge` wyłącznie dozwolone narzędzia biznesowe / standardowe (np. `math.sqrt`, `json.loads`, zapytania read-only) i **każdemu podaj jawnie `effects`** — to jedyne miejsce, w którym deklarujesz poziom zaufania; pominięcie `effects` zakłada najszerszy zbiór `!io!st!e`.
2. Wystaw agentowi jedno narzędzie `run_veritok(code: str, entry: str, args_json: str)` z opisem zawierającym `bridge.manifest.describe()`.
3. Wewnątrz handlera narzędzia wywołuj `VeriTokInterpreter(bridge.manifest).run(code, entry=entry, args=json.loads(args_json))`.
4. Zwracaj agentowi wynik `Ok(...)` / `Err(...)` albo komunikat `VeriTokError` — agent automatycznie poprawi kod w kolejnym kroku tool-calla, a żadna nieautoryzowana funkcja Pythona ani zmyślony hash API nie zostaną nigdy wykonane.
5. Ustaw budżety (`max_steps`, `max_seconds`) i zostaw `check_types=True`. Model zagrożeń to **pomyłki i halucynacje modelu**, nie kod adwersarialny: granicą bezpieczeństwa jest zbiór zarejestrowanych funkcji, a nie sam język.
