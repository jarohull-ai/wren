# NEXT STEPS — stan na 2026-12-12 (koniec dnia), start 2026-12-13

Kontekst: gałąź robocza `core-tests` (od `agent/hermes` @ `34d9402`).
Autonomia wyłączona. Czat działa na `api:gemini:gemini-3.5-flash-lite`
(limit ~15 zapytań/min — oszczędzać wywołania), agenci na Gemini 2.5 Flash.
Git: wszystko do `34d9402` wypchnięte; gałąź `core-tests` wypychana tego
wieczoru razem z tym plikiem.

## Kolejność realizacji (trzymać się listy)

- [ ] **1. Izolacja stanu w testach** (wybór nr 1 Wren z wymiany 12 pytań)
  - Audyt: które testy piszą do prawdziwego `self/` (`dialogue_state.json`,
    `switches.json`, pamięć, `lessons.json`, `promotion_state.json`).
  - Fixture autouse w `tests/conftest.py`: przekierowanie ścieżek stanu
    modułów do katalogu tmp na czas testów.
  - Done gdy: suma kontrolna plików `self/` identyczna przed i po runie
    targeted suite oraz suite targeted zielona.

- [ ] **2. Bramka: `lab-thresholds-tests` w GUI Wrena**
  - Użytkownik: „przetestuj lab-thresholds-tests” → zgoda → test →
    zgoda na awans.
  - Done gdy: status `promoted` w `self/promotion_state.json` i commit
    `tests/test_memory_indexer_thresholds.py` w głównym drzewie.

- [ ] **3. Pozostali kandydaci bramki — decyzje per kandydat**
  - `data-pipeline-tests`: placeholder (`your_module`) — rekomendacja:
    odrzucić/archiwum (pokrycie mają promowane testy MemoryIndexer).
  - `mini-agi-analyzer`: archiwum (zastąpione przez lekcje, self-check
    i bramkę; szkic z 2026-12-09).
  - `ingestion-benchmark` i `memory-indexer-core`: już `promoted` ✓.

- [ ] **4. Lab po biegu autonomii (`workbench/wren-lab`, sandbox bez własnego repo)**
  - Decyzja per artefakt: `pytest.ini` z laba zbędny (main ma już linię
    asyncio), test progowy objęty pkt 2, `test_memory_indexer_edge_cases.py`
    i `data_pipeline.py` — promować przez bramkę tylko, jeśli wnoszą wartość
    ponad `tests/test_memory_indexer*.py` w main; reszta do usunięcia z dysku.
  - Sandbox zostaje katalogiem roboczym autonomii (ignorowanym przez git).

- [ ] **5. Drobiazgi techniczne**
  - Plain-uruchomienia przeglądarki: tymczasowy `--user-data-dir`, żeby
    nigdy nie delegowały do osobistej instancji Chromium użytkownika.
  - Ujednolicić pending-offer w `gui/chat.py` (CLI), dziś działa ścieżka GUI.
  - Przycinanie bloku sytuacji w czacie po pkt 1 (zweryfikować brak śmieci).

- [ ] **6. Autonomia — świadoma decyzja o włączeniu na stałe**
  - Warunki startu: pkt 1 zamknięty, nadzór okresowy umówiony.
  - Znane ryzyko planisty: zadania-meta (np. zbędny `git push`) — rozważyć
    dodanie stanu git (ahead/status) do ground truth planisty.

- [ ] **7. Na koniec dnia: push** gałęzi roboczej i raport stanu.

## Znane ograniczenia (świadome, świadomie odroczone)
- Limit darmowego flash-lite ~15 zapytań/min (retry po 429 obecny).
- Pełna suita: 159 porażek zinwentaryzowanych na gałęzi `core-tests`
  (kwarantanna skip-if-env / xfail z powodami; naprawy prawdziwych błędów
  osobno, klastrami).
- Portal Nous/Hermes standalone martwy (`invalid_grant`) — Wren go nie używa
  (Hermes przez bramkę chodzi na Gemini; Goose domyślnie).
- Sprzęt: zawieszenie 2026-12-12 ok. 17:01 bez śladu w logach kernela
  (restart 17:24) — obserwować przy długich obciążeniach.
