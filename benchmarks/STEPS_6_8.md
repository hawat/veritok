# Wykonanie kroków 6–8

**Zakres wykonany:** ograniczenia argumentów i zaufany kontekst klienta, zamrożony plan wykonania oraz wersjonowanie znaczenia kontraktów i zależności programu. Zmiany pozostają w sekcji Unreleased; nie opublikowano wydania.

| Krok | Implementacja | Potwierdzenie |
| --- | --- | --- |
| 6. Argumenty i klient | `ArgumentRule`: granice, listy dopuszczalnych wartości, ścieżki danych i zgodność z kontekstem. `ExecutionContext` pochodzi z aplikacji i może być wstrzykiwany do ukrytego parametru adaptera | Obcy klient, zła kwota, brak kontekstu i podrobiony parametr blokują wywołanie. Kontrolowane kontenery są izolowane przed sprawdzeniem i przekazaniem |
| 7. Zamrożony plan | `compile_plan()` tworzy `CompiledPlan` z osiągalnym IR, powiązaniami funkcji, polityką, kontekstem, limitami i pełnymi zależnościami | Podmiana rejestru nie podmienia zaakceptowanej funkcji. Plan związany z klientem wymaga jawnego bieżącego kontekstu przy wykonaniu |
| 8. Wersje kontraktów | `behavior_version`, typowane kopie wartości domyślnych i pełne fingerprinty. `DependencyLock` przypina także wersję języka | Zmiana wersji zachowania lub defaultu unieważnia stary plan i cache mimo identycznego krótkiego hasha; zmiana nieużywanego narzędzia pozostawia zależności ważnymi |

Implementacja: [veritok.py](../veritok.py). Specyfikacja: [SPEC.md](../SPEC.md). Nowe testy: [test_plans_and_context.py](../tests/test_plans_and_context.py).

## Weryfikacja

- **173 testy przeszły**, w tym 49 nowych przypadków: [log](results/steps-6-8-tests.txt).
- **23 kontrole** przeszły bez pytest na systemowym Pythonie.
- **185 prób** dotychczasowych mechanizmów: poprawne referencje 9/9 dla każdego wariantu, brak błędów harnessu.
- **28/28 nowych prób zgodności**: po 14 dla VeriTok i niezależnie zabezpieczonego Pythona. Harness wymaga oczekiwanej klasy i przyczyny odmowy; przypadkowy błąd kodu nie jest zaliczany jako poprawna blokada.
- Przykład `python3 examples/guarded_plan.py` wykonał jedną dozwoloną symulację i zablokował pozostałe próby; nie kontaktuje się z usługą płatniczą.
- Kompilacja źródeł, `git diff --check` i weryfikacja archiwum sprzed zmian: poprawne.
- Zarezerwowany zestaw oceny oraz historyczne pliki wyników pozostały niezmienione. Nie wykonywano nowych wywołań LLM.

Wyniki: [nowe próby](results/steps-6-8-conformance.json), [benchmark rozwojowy](results/steps-6-8-development-deterministic.json), [podsumowanie JSON](results/steps-6-8-completion.json).

## Przykład użycia

Kompletny adapter, polityka i źródło znajdują się w [examples/guarded_plan.py](../examples/guarded_plan.py). Przepływ aplikacji:

```python
context = ExecutionContext("tenant-A", {"actor_id": "operator-7"})
plan = interpreter.compile_plan(source, context=context)
result = interpreter.execute_plan(plan, ["tenant-A", 1200], context=context)
```

Plan zapisuje konkretny kontekst. Podanie innego kontekstu albo pominięcie bieżącego kontekstu dla planu klienta kończy się odmową przed wykonaniem. Wstrzyknięty kontekst jest niewidoczny w schemacie argumentów modelu. Adapter musi używać go do faktycznego ograniczenia dostępu do danych — biblioteka nie odgaduje właściciela dowolnego identyfikatora zasobu.

## Cache źródeł i zgodność

```python
cached = {"source": source, "dependencies": plan.dependencies.to_dict()}
saved_lock = DependencyLock.from_dict(cached["dependencies"])
restored_plan = interpreter.compile_plan(
    cached["source"], dependencies=saved_lock, context=context,
)
```

Przekazanie starego locka wymusza sprawdzenie pełnego używanego kontraktu i wersji języka. Pominięcie locka oznacza świadome kompilowanie świeżego kandydata według bieżących kontraktów; sama składnia programu nie pozwala rozpoznać dawnego znaczenia API. Krótkie hashe v0.3 i poprzednie API pozostają zgodne.

`execute_plan()` sprawdza aktualne zależności, politykę, wersję języka i limity przed rozpoczęciem. Następnie korzysta z uchwyconych powiązań. Zmiana rejestru w trakcie nie przełącza wykonywanych funkcji; nowa niezgodna wersja zablokuje kolejne wykonanie. Nie jest to mechanizm natychmiastowego cofania uprawnień operacji już trwającej.

Właściciel adaptera musi podnosić `behavior_version` przy zmianie znaczenia. Snapshot nie zamraża globali funkcji, closure, stanu obiektów ani danych usług zewnętrznych. Plany wymagają sygnatur możliwych do inspekcji i wspieranych serializowalnych defaultów; dla innych adapterów potrzebny jest jawny wrapper. Metadata i fingerprint nie są podpisem zatwierdzenia ani wykonywalnym planem.

Nie dodawano rollbacku, protokołu transakcji ani idempotencji. Wcześniejsze dozwolone operacje mogą poprzedzać późniejszą odmowę argumentu, błąd lub przekroczenie limitu. Te mechanizmy należą do dalszych etapów.

## Interpretacja porównania

Zabezpieczony Python również przeszedł nowe 14 przypadków. Testy potwierdzają działanie zaimplementowanych kontroli i brak regresji; nie wykazują przewagi jakości generowania ani rentowności VeriTok. Kolejnym etapem są diagnostyka, koszt promptów i dopiero potem ocena v0.4 na zarezerwowanym zestawie.
