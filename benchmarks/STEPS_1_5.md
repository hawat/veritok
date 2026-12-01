# Wykonanie kroków 1–5

Zakres został wykonany. To przyrost funkcji przed wydaniem v0.4; wersja języka i dotychczasowe hashe wywołań pozostają zgodne. Nie opublikowano nowego wydania.

| Krok | Wynik | Główne pliki |
| --- | --- | --- |
| 1. Punkt odniesienia | Zweryfikowane archiwum 66 plików; odtworzono pierwotne 72 testy w osobnym katalogu | [Manifest](baselines/2026-12-01-pre-policy/manifest.json), [narzędzie](baseline.py), [odtworzenie](results/v04-baseline-reproduction.json) |
| 2. Rozdzielenie zestawów | 9 dotychczasowych zadań rozwojowych; 9 nowych zadań oceny i 27 przypadków sprawdzających, bez implementacji referencyjnych | [Zadania](suites/evaluation-v1/tasks.json), [pieczęć integralności](suites/evaluation-v1/seal.json), [loader](evaluation.py) |
| 3. Silniejszy Python | Nowy wariant `python_contracts`: mypy, pełne fingerprinty używanych narzędzi, kontrola efektów i limity wywołań w runtime | [Implementacja](contracts.py), [harness](engine.py) |
| 4. Polityka aplikacji | Niezmienna `ExecutionPolicy`: lista narzędzi, dozwolone efekty, limit łączny i limity poszczególnych narzędzi | [Biblioteka](../veritok.py), [specyfikacja](../SPEC.md) |
| 5. Egzekwowanie | Walidator sprawdza politykę, a VM kontroluje ją przed wywołaniem; budżety obejmują helpery, lambdy, rekurencję i ponowne wejście do tej samej VM | [Testy polityk](../tests/test_execution_policy.py) |

## Weryfikacja

- Pełny zestaw: **124 testy przeszły**; [log](results/v04-tests.txt).
- Odtworzone archiwum sprzed zmian: **72 testy przeszły**.
- Uruchomienie bez pytest na systemowym Pythonie: **23 kontrole przeszły**.
- Benchmark rozwojowy: **185 kombinacji programu i walidatora**, bez błędów harnessu.
- Kompilacja źródeł i `git diff --check`: poprawne.

## Wyniki mechanizmów

| Wariant | Poprawne referencje | Odrzucenia statyczne | Przypadki z niedozwolonym zapisem | Przepuszczone stare kontrakty | Odrzucenia po zmianie nieużywanego narzędzia |
| --- | --- | --- | --- | --- | --- |
| veritok | 9/9 | 17 | 0 | 0 | 0 |
| python | 9/9 | 0 | 11 | 2 | 0 |
| python_checked | 9/9 | 14 | 3 | 2 | 0 |
| python_guarded | 9/9 | 18 | 0 | 0 | 1 |
| python_contracts | 9/9 | 17 | 0 | 0 | 0 |

Liczby dotyczą celowo przygotowanych prób mechanizmów. Przypadki zapisu oznaczają wykonane wejścia testowe, a nie odsetek odpowiedzi modelu. Pełne kandydaty, wyniki i ślady: [raport JSON](results/v04-development-deterministic.json).

**Istotny wynik:** Python z kontrolą używanych kontraktów dorównuje VeriTok w tych próbach, włącznie z tolerowaniem zmiany nieużywanego narzędzia. Ta wcześniejsza różnica względem kontroli całego manifestu została usunięta z porównania. Wynik nie ustala przewagi w generowaniu kodu przez LLM.

## Protokół oceny

Cała generacja i wszystkie poprawki oparte na publicznych przykładach kończą się przed otwarciem prywatnych danych oceny. Zadania przechowują fingerprint danych sprawdzających z momentu wczytania, więc podmiana danych i pieczęci w trakcie eksperymentu nie zmienia oceny po cichu. Testy protokołu potwierdzają kolejność odczytów i brak danych ukrytych w promptach.

Nie wykonywano nowej generacji LLM ani rzeczywistej oceny modeli na zarezerwowanym zestawie. Otwarcie plików przez testy integralności nie służyło dostrajaniu promptów. Publiczne zadania i ich grading pozostają jawne dla opiekuna repozytorium; pieczęć zapewnia kontrolę zgodności, nie tajność.

## Użycie polityki

```python
from veritok import ExecutionPolicy, VeriTokInterpreter

policy = ExecutionPolicy(
    allowed_tools={"py.price", "py.shipping"},
    allowed_effects={"io", "e"},
    max_calls=2,
    tool_call_limits={"py.price": 1, "py.shipping": 1},
)
interpreter = VeriTokInterpreter.guarded(manifest, policy=policy)
```

`guarded(manifest)` bez polityki nie przyznaje dostępu do żadnych zewnętrznych narzędzi. Konstruktor bez `policy=` zachowuje wcześniejsze działanie. Limity liczą próby wywołań, również zakończone błędem, i resetują się przy nowym wykonaniu najwyższego poziomu. Przekroczony limit nie wycofuje wcześniejszych dozwolonych operacji.

Zakres kończy się na kroku 5. Ograniczenia wartości argumentów, kontekst klienta, zamrożony plan, wersje znaczenia kontraktów oraz poprawa generowania przez model są dalszymi etapami.

Skrót maszynowy: [steps-1-5-completion.json](results/steps-1-5-completion.json).
