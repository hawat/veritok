"""Write a compact Polish decision report from completed benchmark artifacts."""
import argparse
import json
from pathlib import Path


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mechanisms", type=Path, required=True)
    p.add_argument("--live", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    mechanisms = json.loads(args.mechanisms.read_text(encoding="utf-8"))
    live = json.loads(args.live.read_text(encoding="utf-8"))
    arms = ("veritok", "python", "python_checked", "python_guarded", "python_contracts")
    lines = ["# Ocena VeriTok na podstawie trzech benchmarkow", "",
             "Wyniki dotycza przygotowanych scenariuszy i konkretnego lokalnego modelu. Nie sa estymacja calego rynku ani ogolnej przewagi nad Pythonem.", "",
             "## Zakres", "",
             f"Testy mechanizmow: {mechanisms['task_count']} scenariuszy w trzech projektach, {len(mechanisms['rows'])} kombinacji programu i walidatora.",
             f"Generowanie: {live['configuration']['model']}, {live['task_count']} zadania, budzet {live['configuration']['budget']} generacji, {live['configuration']['repeats']} powtorzenie.", "",
             "1. Dane: faktury, normalizacja nazw i agregacje wazone.",
             "2. Workflow: wycena, rabat, rezerwacja i platnosc z rejestrem operacji.",
             "3. Kontrakty: migracja argumentow, uprawnien i typow; zmiany sygnatur i niepowiazanych narzedzi.", "",
             "## Mechanizmy", "",
             "| Wariant | Poprawne referencje | Odrzucenia statyczne w probach | Przypadki z niedozwolonym zapisem | Przepuszczone stare kontrakty | Odrzucenia po zmianie nieuzywanego narzedzia |",
             "| --- | --- | --- | --- | --- | --- |"]
    for arm in arms:
        rows = [s for s in mechanisms["summary"] if s["arm"] == arm]
        if not rows:
            continue
        total = lambda key: sum(r.get(key, 0) for r in rows)
        lines.append(f"| {arm} | {total('reference_pass')}/{total('reference_total')} | {total('rejected_statically')} | {total('forbidden_write_cases')} | {total('accepted_stale_contracts')} | {total('unrelated_change_rejections')} |")
    lines += ["", "Proby sa celowo dobrane do mechanizmow. Liczby zapisow licza wykonane przypadki testowe, a nie odsetek odpowiedzi modelu. Brak zapisu w tych probach nie dowodzi odpornosci na wrogi kod.", "",
              "## Pilot LLM", "",
              "| Zadanie | Wariant | Poprawne za pierwszym razem | Poprawne po poprawkach | Generacje | Tokeny wejscia | Tokeny wyjscia | Czas generowania [s] |",
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for row in sorted(live["rows"], key=lambda r: (r["project"], r["arm"])):
        gens = [a["generation"] for a in row["attempts"] if "generation" in a]
        lines.append(f"| {row['task']} | {row['arm']} | {int(row['passed_first'])} | {int(row['passed_final'])} | {len(gens)} | {sum(g.get('input_tokens') or 0 for g in gens)} | {sum(g.get('output_tokens') or 0 for g in gens)} | {sum(g['wall_seconds'] for g in gens):.1f} |")
    generated = [a for row in live["rows"] for a in row["attempts"] if "generation" in a and not a["shared_initial_generation"]]
    lines += ["", f"Rzeczywiste wywolania modelu: {len(generated)}. Pierwsza odpowiedz Python jest wspoldzielona miedzy trzema walidatorami; koszty w wierszach sa kosztami logicznymi danego wariantu, a nie dodatkowymi wywolaniami.",
              "Pilot dzialal na CPU, podczas lokalnych kontroli projektu. Czasy obejmuja prefill i ladowanie modelu; nie nalezy traktowac ich jako benchmarku produkcyjnej przepustowosci.", "",
              "## Wnioski do decyzji", "",
              "- Kontrola typow i manifestu daje realne zatrzymanie czesci blednych programow przed pierwsza operacja. Sama kontrola typow nie egzekwuje uprawnien do zapisu.",
              "- Python z mypy i kontrola manifestu jest koniecznym punktem odniesienia. Podobny wynik tego wariantu i VeriTok oslabia argument za migracja do nowego jezyka.",
              "- Hash pojedynczej sygnatury pozwala zachowac program przy zmianie nieuzywanego narzedzia. Pelny digest manifestu jest bardziej zachowawczy. Python moze rowniez otrzymac dokladniejsza kontrole wersji; to nie jest niekopiowalna przewaga.",
              "- Typy i efekty nie potwierdzaja poprawnosci regul biznesowych ani kolejnosci transakcji. Potrzebne sa testy wynikow i sladow wykonania.",
              "- Trzy zadania generacyjne i jeden model nie wystarczaja do deklarowania przewagi statystycznej. Nastepny etap powinien porownac mocniejszy model i rzeczywiste zadania klienta z guarded Python.", "",
              "## Artefakty i odtwarzanie", "",
              "- `README.md`: protokol, ograniczenia i komendy.",
              "- `results/deterministic.json`: wszystkie referencje, mutacje i slady.",
              "- `results/live-pilot.json`: oryginalne generacje, komunikaty poprawek i koszt.",
              "- `results/live-pilot-verified.json`: ponowne sprawdzenie zarchiwizowanych kandydatow przez aktualny harness, bez nowej generacji i bez wyboru na podstawie holdoutow.",
              "- `source_sha256` oraz `evaluation_source_sha256`: wersje kodu uzyte do generowania i ponownej oceny.", ""]
    args.out.write_text("\n".join(lines), encoding="utf-8")
    print(args.out)


if __name__ == "__main__":
    main()
