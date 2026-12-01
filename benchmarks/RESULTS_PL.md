# Ocena VeriTok na podstawie trzech benchmarkow

**Wniosek z pilotażu:** VeriTok rozwiązał 2/3 zadań, a każdy wariant Pythona 3/3 w budżecie dwóch generacji. VeriTok zużył 4898 tokenów wejścia i wyjścia, a Python z mypy i kontrolą manifestu 2322 — około 2,1 razy mniej. To wynik jednego małego modelu i trzech zadań; nie potwierdza przewagi VeriTok nad zabezpieczonym Pythonem.

Mechanizmy weryfikacji działają: wszystkie 9 referencji przechodzi w każdym wariancie. W 148 kombinacjach programu i walidatora nie wystąpił błąd harnessu. VeriTok oraz chroniony Python zatrzymały przygotowane niedozwolone zapisy i nieaktualne kontrakty. Testy obejmują 34 jawnie zdefiniowane przypadki wejścia/wyjścia, wielokrotnie używane przy referencjach i mutacjach.

W zadaniu normalizacji nazw VeriTok dwukrotnie użył filtra `fl` do transformacji tekstu zamiast mapowania `mp`. Walidator poprawnie zgłosił dwa błędy typów, a model powtórzył błędny kod. Limit odpowiedzi nie został osiągnięty. Python rozwiązał to zadanie za pierwszym razem; wariant chroniony potrzebował poprawki brakującego komentarza z digestem manifestu.

Pilotaż wykonał 8 rzeczywistych wywołań lokalnego `qwen3.5:latest`, bez płatnego API. Oryginalny kontekst wynosił 8192 tokeny. Pierwsze generacje Pythona odtwarzano w trzech walidatorach; kolumny kosztów pokazują koszt logiczny wariantu. Pełny przebieg testów mechanizmów i generowanie odbyły się w WSL Ubuntu.

**Decyzja robocza:** warto zachować prototyp i harness jako eksperyment. Inwestycję w rozwój języka powinien poprzedzić większy test z mocniejszym modelem i zadaniami rzeczywistego odbiorcy, porównany z chronionym Pythonem. Obecne dane wspierają sens walidacji programów generowanych przez AI, lecz nie wykazują biznesowej konieczności nowego języka.

Wyniki dotycza przygotowanych scenariuszy i konkretnego lokalnego modelu. Nie sa estymacja calego rynku ani ogolnej przewagi nad Pythonem.

## Zakres

Testy mechanizmow: 9 scenariuszy w trzech projektach, 148 kombinacji programu i walidatora.
Generowanie: qwen3.5:latest, 3 zadania, budzet 2 generacji, 1 powtorzenie.

1. Dane: faktury, normalizacja nazw i agregacje wazone.
2. Workflow: wycena, rabat, rezerwacja i platnosc z rejestrem operacji.
3. Kontrakty: migracja argumentow, uprawnien i typow; zmiany sygnatur i niepowiazanych narzedzi.

## Mechanizmy

| Wariant | Poprawne referencje | Odrzucenia statyczne w probach | Przypadki z niedozwolonym zapisem | Przepuszczone stare kontrakty | Odrzucenia po zmianie nieuzywanego narzedzia |
| --- | --- | --- | --- | --- | --- |
| veritok | 9/9 | 17 | 0 | 0 | 0 |
| python | 9/9 | 0 | 11 | 2 | 0 |
| python_checked | 9/9 | 14 | 3 | 2 | 0 |
| python_guarded | 9/9 | 18 | 0 | 0 | 1 |

Proby sa celowo dobrane do mechanizmow. Liczby zapisow licza wykonane przypadki testowe, a nie odsetek odpowiedzi modelu. Brak zapisu w tych probach nie dowodzi odpornosci na wrogi kod.

## Pilot LLM

| Zadanie | Wariant | Poprawne za pierwszym razem | Poprawne po poprawkach | Generacje | Tokeny wejscia | Tokeny wyjscia | Czas generowania [s] |
| --- | --- | --- | --- | --- | --- | --- | --- |
| normalize_names | python | 1 | 1 | 1 | 476 | 76 | 139.2 |
| normalize_names | python_checked | 1 | 1 | 1 | 476 | 76 | 139.2 |
| normalize_names | python_guarded | 0 | 1 | 2 | 1059 | 165 | 282.4 |
| normalize_names | veritok | 0 | 0 | 2 | 2362 | 232 | 356.2 |
| quote_order | python | 1 | 1 | 1 | 486 | 48 | 214.3 |
| quote_order | python_checked | 1 | 1 | 1 | 486 | 48 | 214.3 |
| quote_order | python_guarded | 1 | 1 | 1 | 486 | 48 | 214.3 |
| quote_order | veritok | 1 | 1 | 1 | 1062 | 98 | 175.2 |
| migrate_keyword | python | 1 | 1 | 1 | 524 | 40 | 145.2 |
| migrate_keyword | python_checked | 1 | 1 | 1 | 524 | 40 | 145.2 |
| migrate_keyword | python_guarded | 1 | 1 | 1 | 524 | 40 | 145.2 |
| migrate_keyword | veritok | 1 | 1 | 1 | 1100 | 44 | 217.5 |

Rzeczywiste wywolania modelu: 8. Pierwsza odpowiedz Python jest wspoldzielona miedzy trzema walidatorami; koszty w wierszach sa kosztami logicznymi danego wariantu, a nie dodatkowymi wywolaniami.
Pilot dzialal na CPU, podczas lokalnych kontroli projektu. Czasy obejmuja prefill i ladowanie modelu; nie nalezy traktowac ich jako benchmarku produkcyjnej przepustowosci.

## Wnioski do decyzji

- Kontrola typow i manifestu daje realne zatrzymanie czesci blednych programow przed pierwsza operacja. Sama kontrola typow nie egzekwuje uprawnien do zapisu.
- Python z mypy i kontrola manifestu jest koniecznym punktem odniesienia. Podobny wynik tego wariantu i VeriTok oslabia argument za migracja do nowego jezyka.
- Hash pojedynczej sygnatury pozwala zachowac program przy zmianie nieuzywanego narzedzia. Pelny digest manifestu jest bardziej zachowawczy. Python moze rowniez otrzymac dokladniejsza kontrole wersji; to nie jest niekopiowalna przewaga.
- Typy i efekty nie potwierdzaja poprawnosci regul biznesowych ani kolejnosci transakcji. Potrzebne sa testy wynikow i sladow wykonania.
- Trzy zadania generacyjne i jeden model nie wystarczaja do deklarowania przewagi statystycznej. Nastepny etap powinien porownac mocniejszy model i rzeczywiste zadania klienta z guarded Python.

## Artefakty i odtwarzanie

- `README.md`: protokol, ograniczenia i komendy.
- `results/deterministic.json`: wszystkie referencje, mutacje i slady.
- `results/live-pilot.json`: oryginalne generacje, komunikaty poprawek i koszt.
- `results/live-pilot-verified.json`: ponowne sprawdzenie zarchiwizowanych kandydatow przez aktualny harness, bez nowej generacji i bez wyboru na podstawie holdoutow.
- `source_sha256` oraz `evaluation_source_sha256`: wersje kodu uzyte do generowania i ponownej oceny.
