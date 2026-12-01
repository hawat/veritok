# VeriTok (v0.3)

**VeriTok** to deterministyczny, statycznie typowany i kontrolowany pod kątem efektów ubocznych język pośredni w formacie **SSA (Static Single Assignment)**, zaprojektowany specjalnie z myślą o generowaniu kodu przez modele LLM oraz bezpiecznym uruchamianiu w środowisku Python.

---

## Kluczowe cechy

- **Biblioteka wbudowana zamiast wstrzykiwania stdliba:** operatory logiczne `& | !` oraz 21 czystych opkodów (`ln`, `sm`, `mn`, `mx`, `srt`, `rv`, `rd`, `rng`, `has`, `kz`, `vz`, `sp`, `jn`, `up`, `lo`, `tr`, `sub`, `ts`, `tf`, `ti`) — bez hashy do przepisywania i bez kosztu tokenów w prompcie.
- **Argumenty nazwane do `@py.*`:** parametry Pythona z wartością domyślną i `KEYWORD_ONLY` są osiągalne (`@py.dumps#xxxx 00 indent=2 sort_keys=T`), a literówka w nazwie to błąd fazy 1 z listą dozwolonych nazw.
- **Składnia przyjazna tokenom (SSA):** Płaska struktura linia po linii bez wcięć i nawiasów klamrowych. Wynik linii `00` trafia do niemutowalnego rejestru `00`, linii `01` do `01` itd. Etykiety zawsze mają wiodące zero (`00`..`09`, dalej `010`, `011`), więc token `010` to zawsze rejestr, a `10` to zawsze literał — bez żadnej zależności od kontekstu.
- **Walidacja przed wykonaniem (Faza 1 — `StaticValidator`):**
  - Weryfikuje ciągłość numeracji linii (`00`, `01`, `02`, ...).
  - Blokuje odwołania do przyszłych lub nieistniejących rejestrów.
  - Sprawdza typy wszystkich wyrażeń, lambd i wartości zwracanych.
  - Typuje ścieżkę błędu: `Res[T]` przenosi typ payloadu przez `?ok`, więc pomyłka na obsłudze błędu jest błędem fazy 1, nie zagadką w runtime.
  - Egzekwuje kontrakty efektów ubocznych (`!p`, `!e`, `!io`, `!st`) — funkcja `!p` nie może wywołać instrukcji `!io`, `!e` ani `!st`.
  - **Wykrywanie halucynacji API:** każde wywołanie `@<namespace>.<func>#<4_char_hash>` jest weryfikowane względem manifestu i skrótu SHA-256 sygnatury.
- **Bezpieczna maszyna wirtualna i bridge `@py.*` (Faza 2 — `VeriTokVM`, `PyBridge`):**
  - Automatyczny generator manifestu dla funkcji Pythona (`math`, `json`, własnych funkcji), z docstringiem i digestem całego manifestu do wstrzyknięcia w prompt.
  - Wyjątki rzucone wewnątrz wywołań `@py.*` są przechwytywane i zwracane jako `Err(...)` wszędzie, gdzie miejsce wywołania ma kanał `Res`, co w połączeniu z `?ok` zapewnia bezpieczną propagację błędów.
  - **Kontrakt typów w runtime:** deklarowany typ każdej instrukcji i każdego argumentu jest weryfikowany przy wykonaniu, więc `Obj` z nieadnotowanej funkcji Pythona wywala się w `TypeContractError` na linii, która skłamała.
  - **Budżety wykonania:** `max_steps` (domyślnie 5 mln), `max_seconds`, `max_call_depth` — bez nich rekurencja rozgałęziona w `?` potrafi palić CPU bez końca w granicach limitu głębokości.
  - **Efekty deklarowane jawnie:** `register(..., effects="!e")` to deklaracja zaufania do funkcji Pythona; jej brak oznacza założenie najszerszego zbioru `!io!st!e`, nigdy czystości.
- **Diagnostyka pod pętlę samonaprawy:** `interp.diagnose(src)` zwraca **wszystkie** błędy fazy 1 w jednym przebiegu (SSA z obowiązkowym typem na każdej linii sprawia, że jedna zła linia nie psuje reszty), a każdy błąd niesie `render()` z daszkiem i podpowiedzią oraz `to_dict()` dla kodu.
- **Zero zewnętrznych zależności:** Pojedynczy plik [`veritok.py`](./veritok.py) dla Pythona 3.11+ (wyłącznie biblioteka standardowa); pytest tylko dla testów, i też opcjonalnie.

---

## Zawartość katalogu

| Plik | Przeznaczenie |
| --- | --- |
| [`veritok.py`](./veritok.py) | Kompletny parser, walidator statyczny, maszyna wirtualna, bridge `@py.*` i CLI. Jeden plik, wyłącznie biblioteka standardowa. |
| [`tests/test_veritok.py`](./tests/test_veritok.py) | Zestaw testów: 22 przypadki pod pytest albo bez żadnych zależności. |
| [`pyproject.toml`](./pyproject.toml) | Metadane paczki, punkt wejścia `veritok` i konfiguracja pytest. |
| [`examples/`](./examples) | Trzy działające programy `.vt` + fabryka manifestu dla CLI. |
| [`CHANGELOG.md`](./CHANGELOG.md) | Historia wersji, ze wskazaniem zmian łamiących zgodność. |
| [`LICENSE`](./LICENSE) | MIT. |
| — | Uwaga o zgodności: w 0.2 etykiety linii wymagają wiodącego zera (`010`, nie `10`), a 4-znakowy hash sygnatury obejmuje zbiór efektów; w 0.3 do hasha weszły też argumenty nazwane, więc funkcje z parametrami domyślnymi mają nowy token. |
| [`SPEC.md`](./SPEC.md) | Pełna specyfikacja techniczna VeriTok v0.3 (gramatyka EBNF, typy, efekty, opkody, manifest SHA-256, semantyka VM, wyjątki). |
| [`LLM_INTEGRATION.md`](./LLM_INTEGRATION.md) | Gotowe prompty systemowe (kompaktowy i rozszerzony few-shot), wstrzykiwanie manifestu, pętla *Generate → Validate → Self-Repair* i integracja z dowolnym LLM. |

---

## Szybki start

Sprawdzenie i uruchomienie pliku `.vt` z linii poleceń:

```bash
python3 veritok.py check program.vt
```

```bash
python3 veritok.py run program.vt --args '[[5, 12, 10], 0]'
```

`check` wypisuje **wszystkie** problemy fazy 1 naraz — z linią źródłową, daszkiem pod wyrażeniem i podpowiedzią — i kończy się kodem 1, jeśli cokolwiek znalazł (`--json` daje payload do maszynowego przetwarzania). Funkcje `@py.*` są dostępne tylko wtedy, gdy wskażesz fabrykę manifestu; domyślnie manifest jest **pusty**, więc program wołający cokolwiek zewnętrznego zostaje odrzucony:

```bash
python3 veritok.py run fetch.vt --manifest mytools:build_bridge --args '["http://x"]'
```

Uruchomienie testów (pytest jest opcjonalny):

```bash
python3 tests/test_veritok.py
```

```bash
python3 -m pytest
```

Minimalny przykład użycia w Pythonie:

```python
import math
from veritok import PyBridge, VeriTokInterpreter, Ok, Err

# 1. Rejestracja funkcji Pythona i wygenerowanie manifestu z 4-znakowymi hashami
bridge = PyBridge()
bridge.register(math.sqrt, param_types=["F"], effects="!e")
print(bridge.manifest.describe())
# np. @py.sqrt#422a (F) -> Res !e  # Return the square root of x.

# 2. Kod VeriTok (może zostać wygenerowany przez LLM na podstawie manifestu)
sqrt_ref = bridge.ref("sqrt")  # "@py.sqrt#422a"
source = f"""
f0 (nums:[I], threshold:I) -> Res !e
00: fl nums (x:I -> & (> x threshold) (< x 100)) : [I] !p
01: mx 00 : I !p
02: tf 01 : F !p
03: {sqrt_ref} 02 : Res !e
04: ?ok 03 : F !e
05: Ok 04 : Res !p
r 05
"""

# 3. Walidacja statyczna (Faza 1) + wykonanie w VM (Faza 2)
interp = VeriTokInterpreter(bridge.manifest)
result = interp.run(source, entry="f0", args=[[-3, 16, 25], 0])
print(result)  # Ok(5.0)  -- max(16, 25) = 25, sqrt(25.0) = 5.0
```

---

## Architektura wykonania

```
Źródło VeriTok (.vt / str)
        │
        ▼
  parse_program()          ──▶ AST (Program / FunctionDef / Instruction)
        │
        ▼
  StaticValidator          ──▶ [Faza 1] Ciągłość linii, rejestry SSA, typy,
  (z Manifestem)               propagacja efektów, 4-znakowy hash API
        │ (błąd = VeriTokValidationError przed wykonaniem)
        ▼
  VeriTokVM                ──▶ [Faza 2] Wykonanie SSA + bridge @py.*
                               (wyjątki Pythona -> Res(Err), kontrakt typów
                                w runtime, budżet kroków/czasu/głębokości)
```

---

## Licencja

[MIT](./LICENSE) — Copyright (c) 2026 Piotr Kostrzewa, pierwotny twórca języka VeriTok.

Wolno używać, kopiować, modyfikować, scalać, publikować, rozpowszechniać, sublicencjonować i sprzedawać, także w zamkniętych produktach, pod jednym warunkiem: **nota o autorstwie i treść licencji muszą zostać zachowane w każdej kopii i w każdej istotnej części dzieła pochodnego.**
