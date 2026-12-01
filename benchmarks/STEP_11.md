# Krok 11: końcowa ocena v0.4 i decyzja biznesowa

**W tej ocenie VeriTok przegrywa z oboma wariantami Pythona: 3/9 poprawnie rozwiązanych zadań wobec 7/9. Nie ma podstaw do wdrażania go jako ogólnego zamiennika generowanego Pythona.** Mechanizmy kontroli kontraktów nadal mają zastosowanie, ale ta próba nie wykazała, że wymagają osobnego języka.

## Protokół i integralność

Uruchomiono wszystkie 9 zarezerwowanych zadań `evaluation-v1`, 27 ukrytych przypadków na wariant, trzy warianty i jeden przebieg deterministycznego modelu. Qwen3.5:latest (digest zapisany w raporcie), temperatura 0, seed 7, kontekst 4096, limit odpowiedzi 512 tokenów, maksymalnie dwie generacje. Prompty compact i naprawy auto pozostały zamrożone. Pierwsze odpowiedzi Pythona były współdzielone, dalsze naprawy niezależne. Wszystkie generacje zakończono przed oceną ukrytych przypadków. Nie wybierano kandydata na podstawie ukrytych wyników.

Przed uruchomieniem zamrożono i następnie zweryfikowano archiwum 100 plików: `baselines/2026-12-01-pre-evaluation`. Hashe kodu używanego do generowania, wcześniejszych wyników i zestawu oceny pozostały zgodne. Po uruchomieniu dodano wyłącznie analizator wyników i dokumentację; nie poprawiano implementacji ani promptów.

[Protokół](results/step-11-protocol.json) · [pełne żądania, odpowiedzi i oceny](results/step-11-evaluation-v1.json) · [podsumowanie maszynowe](results/step-11-completion.json)

## Wyniki

| Wariant | Poprawne za pierwszym razem | Poprawne w budżecie | Logiczne generacje | Tokeny wejście + wyjście | Tokeny / poprawne zadanie | Czas generacji / poprawne zadanie |
|---|---:|---:|---:|---:|---:|---:|
| veritok | 3/9 | 3/9 | 15 | 8735 + 1172 | 3302 | 734.1 s |
| python_checked | 7/9 | 7/9 | 11 | 3083 + 730 | 545 | 143.4 s |
| python_contracts | 3/9 | 7/9 | 15 | 4664 + 1286 | 850 | 236.1 s |

Po usunięciu współdzielonych generacji: **32 rzeczywiste wywołania**, 14002 tokenów wejściowych i 2612 wyjściowych. Cały przebieg trwał 69.2 min. Nie było błędów dostawcy, błędów harnessu ani odpowiedzi uciętych limitem tokenów. Wszystkie ślady wykonanych przypadków były dostępne.

Koszt na poprawne zadanie obejmuje także generacje dla zadań zakończonych porażką; jest sumą logicznych tokenów/czasów wariantu podzieloną przez liczbę jego sukcesów. Współdzielone pierwsze generacje są liczone w każdym wariancie jako koszt hipotetycznego osobnego użycia, a w rzeczywistym koszcie eksperymentu tylko raz. Czasy zależą od lokalnego sprzętu, kolejności i cache; nie stanowią prognozy ceny API ani wydajności produkcyjnej.

| Projekt | VeriTok | Python + mypy | Python + mypy + kontrakty |
|---|---:|---:|---:|
| 01_data | 0/3 | 1/3 | 1/3 |
| 02_workflows | 0/3 | 3/3 | 3/3 |
| 03_contracts | 3/3 | 3/3 | 3/3 |

| Zadanie | VeriTok | Python + mypy | Python + kontrakty |
|---|---|---|---|
| clamped_sum | static_rejection | OK | OK |
| compare_prices | static_rejection | OK | OK |
| discount_delivery | static_rejection | OK | OK |
| initials_join | static_rejection | wrong_answer | wrong_answer |
| migrate_discount_input | OK | OK | OK |
| positive_net | static_rejection | static_rejection | static_rejection |
| remove_reservation | OK | OK | OK |
| repair_shipping_type | OK | OK | OK |
| reservation_label | no_code | OK | OK |

## Przyczyny i granice wyniku

VeriTok zaliczył wszystkie trzy zadania migracyjne za pierwszym razem: zmianę wejścia rabatu, usunięcie rezerwacji i naprawę typu dostawy. Python z mypy również zaliczył te trzy zadania za pierwszym razem. Python z kontraktami potrzebował jednej naprawy dla usunięcia rezerwacji. To sygnał, że naprawianie istniejącego kodu jest lepszym kierunkiem dla VeriTok niż generowanie od zera, ale nie dowód przewagi nad typowanym Pythonem.

Pozostałe sześć zadań VeriTok zakończyło się pięcioma odrzuceniami statycznymi i jednym brakiem odczytanego kodu. Model wymyślał składnię `let`, wywołania z nawiasami i przecinkami, mieszał operatory infiksowe z prefiksowymi oraz nie potrafił naprawić zagnieżdżonych warunków. W `initials_join` pierwsza odpowiedź użyła nagłówka ogrodzenia `veritok program`, którego parser protokołu nie akceptuje; w `reservation_label` brakowało zamykającego ogrodzenia. To również koszt integracji formatu odpowiedzi, a nie wyłącznie ograniczenie semantyki języka. Wyniki pozostawiono bez ponownego parsowania lub dodatkowej próby po obejrzeniu oceny. Żadna naprawa nie zwiększyła liczby sukcesów VeriTok.

Oba warianty Pythona przegrały `positive_net` na kontroli statycznej i `initials_join` przez błędny wynik, powtórzony podczas naprawy. Wariant z kontrolą kontraktów poprawił cztery zadania w drugiej generacji; dodatkowa kontrola podniosła początkowy koszt, ale nie obniżyła końcowego wyniku względem mypy.

Nie zaobserwowano niedozwolonych zapisów w wykonanych przypadkach dla żadnego wariantu. Operacje były symulowane, a odrzucone programy nie dochodziły do wykonania. Wynik nie dowodzi bezpieczeństwa ogólnego ani przewagi VeriTok w zapobieganiu szkodom. Wcześniejsze testy mechanizmów pokazały, że niezależnie zabezpieczony Python potrafi egzekwować podobne ograniczenia.

## Decyzja biznesowa

1. **Nie inwestować teraz w szeroką adopcję osobnego języka ani obietnicę tańszego generowania.** W tej konfiguracji VeriTok osiąga mniej poprawnych wyników i zużywa około 3,9 razy więcej tokenów na sukces niż Python z kontrolą kontraktów. Proponowany próg 95% poprawności i przewaga kosztowa nie zostały potwierdzone; dziewięć zadań nie zastępuje walidacji na danych klientów.
2. **Priorytet: biblioteka kontraktów, uprawnień, kontekstu i planów dla istniejących integracji.** To użyteczne mechanizmy niezależne od składni VeriTok. Ich produktowy sens trzeba potwierdzić konkretnym problemem klienta i porównać koszt utrzymania z zabezpieczonym Pythonem.
3. **Ewentualny dalszy eksperyment z VeriTok ograniczyć do migracji i napraw istniejących planów.** Powinien mieć z góry ustalony próg przewagi, zadania klienta i więcej niż jedną rodzinę modeli. Nie rozwijać kolejnych funkcji języka bez takiego sygnału.
4. **Zestaw evaluation-v1 jest teraz ujawniony jako wynik oceny.** Można analizować jego błędy jako materiał rozwojowy, ale po dostrojeniu na nich nowa ocena wymaga nowego zestawu evaluation-v2. W tym kroku nie wykonano takiego dostrajania.

Ograniczenie: to mała, jednorazowa ocena jednego lokalnego modelu. Wynik uzasadnia wstrzymanie tezy o obecnej przewadze rozwiązania, ale nie dowodzi, że każdy model lub każde zadanie będzie miało identyczny rezultat.
