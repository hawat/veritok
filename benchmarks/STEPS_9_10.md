# Kroki 9–10: diagnostyka, naprawy i koszt promptów

## Wykonanie

**9. Diagnostyka i kontrolowane naprawy.** Błędy mają kody i szczegóły maszynowe, zachowując tekst i lokalizację. Diagnostyka `fl` wyjaśnia wymóg B i różnicę względem `mp`. Nowy moduł `veritok_llm` przyjmuje pełny program lub maksymalnie osiem zamian istniejących instrukcji powiązanych z hashem źródła. Cały wynik ponownie przechodzi walidację i kompilację. Powtórzenie kandydata, kosmetyczna zmiana i cykl A→B→A zatrzymują kolejne żądania. Naprawa nie wykonuje narzędzi, nie rozszerza uprawnień, nie aktualizuje po cichu locka i nie pozwala modelowi wymyślać kontekstu aplikacji.

**10. Krótsze prompty.** Model dostaje manifest ograniczony do narzędzi dozwolonych dla zadania oraz potrzebne profile składni. Każda naprawa ma świeży kontekst zawierający zadanie i bieżący program albo lokalne instrukcje, bez narastającej historii. Wymagane argumenty keyword są oznaczane jako wymagane. Warianty porównawcze Pythona również otrzymały krótsze prompty i zatrzymywanie powtórzeń.

API: [veritok_llm.py](../veritok_llm.py), [integracja](../LLM_INTEGRATION.md#recommended-compile-only-generation-and-repair), [uruchamialny przykład](../examples/repair_plan.py). `ready` oznacza poprawność statyczną; poprawność biznesowa wymaga osobnego sprawdzenia.

## Pomiary rozwojowe

| Wariant | Stary prompt, bajty UTF-8 | Nowy prompt, bajty UTF-8 | Redukcja |
|---|---:|---:|---:|
| VeriTok | 26 348 | 15 236 | 42,2% |
| Python z kontraktami | 17 408 | 7 721 | 55,6% |

Sumy obejmują dziewięć zadań rozwojowych. To rozmiar wiadomości, nie liczba tokenów ani cena. [Pełne prompty i pomiary](results/steps-9-10-prompts.json).

Wykonano dwie rzeczywiste próby naprawy tego samego historycznego błędu `normalize_names`, po jednym żądaniu na wariant: lokalny Qwen3.5:latest, seed 7, temperatura 0, kontekst 4096, limit odpowiedzi 192 tokeny. Wersja historyczna użyła 1310 tokenów wejściowych i 116 wyjściowych; nowa 869 i 116 (33,7% mniej na wejściu). Czasy wyniosły odpowiednio 327,2 i 186,0 s, ale kolejność i rozgrzanie modelu nie pozwalają przypisać różnicy samemu promptowi.

**Obie naprawy odrzucono statycznie.** Stara powtórzyła błędne `fl`; nowa poprawiła dwie transformacje na `mp`, lecz błędnie zmieniła również poprawny filtr na mapowanie. Nie wykazano wzrostu skuteczności napraw. Jest to jedna próba rozwojowa ze zmianą promptu i diagnostyki jednocześnie, bez podstaw do wniosków o ogólnej przewadze czy rentowności. [Pełne żądania, odpowiedzi, model i ocena](results/steps-9-10-live.json).

## Weryfikacja

- **212 testów pytest przeszło (39 nowych przypadków); 23 kontrole rdzenia przeszły na systemowym Pythonie bez pytest.** Nowe testy obejmują zakres promptów, format patcha, nieaktualne hashe, lokalne naprawy, cykle, brak wykonania narzędzi, kontekst, locki i błędy dostawcy. Pełny wynik: [log pytest](results/steps-9-10-tests.txt).
- 185 prób deterministycznych: referencje 9/9 dla każdego z pięciu wariantów, zero błędów harnessu. [Wyniki](results/steps-9-10-development-deterministic.json).
- Ponownie przeszło 28/28 kontroli kontekstu i kontraktów. [Wyniki](results/steps-9-10-context-conformance.json).
- Zbudowano wheel i sprawdzono izolowany import obu modułów. Wersja pozostaje 0.3.0; zmiany są niewydanym etapem v0.4.
- Archiwum sprzed zmian zweryfikowano: 88 plików. Historyczne wyniki i pliki zarezerwowanego zestawu oceny zachowują hashe. Nie używano zestawu ewaluacyjnego do strojenia ani nowych wywołań modelu.

[Podsumowanie maszynowe](results/steps-9-10-completion.json). Dodano przykład i pomiar promptów do CI. Kolejny krok 11 to oddzielna ocena na zarezerwowanym zestawie; nie został tutaj uruchomiony.
