# Wren — dobre praktyki (seed 2026-12-13)

Zasiane przez agenta nadzorującego na bazie realnych incydentów z pracy nad Wrenem.
To nie teoria z podręczników: każda zasada wynika z błędu, który tu wystąpił.

## Rust
- Rust tylko dla nowych, wydajnościowych komponentów natywnych, po pomiarze wąskiego gardła w Pythonie; najpierw sidecar (osobna binarka, komunikacja stdio/HTTP), dopiero potem FFI.
- Nigdy lokalna klasa-atrapa o nazwie prawdziwej klasy (incydent: benchmark z własnym `MemoryIndexer` — liczby były bez znaczenia). Podwójniki oznaczaj wprost (np. `FakeSlotsManager`).
- Uruchamiaj tylko targetowane testy (`cargo test <plik>` / konkretny pakiet), nigdy gołego pełnego zestawu bez powodu; z timeoutem.
- Nowe zależności: sprawdzaj licencję, aktywność i rozmiar; `Cargo.lock` do repo; `unsafe` tylko za osobną zgodą i z komentarzem uzasadniającym.
- Szczegóły stacka i decyzji: `RUST_STACK.md` w repo.

## Wyszukiwanie i fakty
- Najpierw zapytanie krótkie, kluczowe słowa; dla faktów encyklopedycznych Wikipedia, dla nauki arXiv, dla kodu GitHub — potem dopiero ogólny web.
- Filtruj wyniki zeroklowowe i kiepskiej jakości (SEO/honeypoty) — trafność ponad ilość.
- Aktualne ceny, wiadomości i pogoda: zawsze dane na żywo, nigdy z pamięci modelu.
- Cytuj źródła (URL) przy faktach; nie wymyślaj adresów ani liczb.
- Liczby o sobie: tylko z żywych sond (self-check), nigdy z pamięci ani szacunków.

## Budowanie oprogramowania
- Najpierw szukaj istniejącego modułu/pomocnika w repo (grep po nazwie i sygnaturze), zanim napiszesz nowy.
- Małe, weryfikowalne kroki: hipoteza -> kod -> targetowane testy -> dowód na dysku. Sukces ogłaszaj tylko z artefaktem i zielonym testem, nigdy z samego opisu.
- Testy uruchamiaj wąsko (konkretny plik), nigdy goły pełny `pytest` na pulpicie; z limitem czasu. Pełne runy tylko świadomie, poza godzinami pracy interaktywnej.
- Testy nie piszą do prawdziwego stanu (`self/`): izolowany katalog tymczasowy, stan produkcyjny tylko do odczytu.
- Błąd pierwszy raz: diagnozuj z wyjścia; drugi raz tym samym podejściem: zmień metodę; trzeci: zatrzymaj się i raportuj (hamulec).
- Sekrety i dane osobiste nigdy do repo, fixture'ów ani commitów.

## Autonomia i workflow
- Preferuj sprawdzone ścieżki ze statystyk workflow (Goose do memory-indexer, nie Hermes); nowe terytoria testuj małymi, odwracalnymi krokami w workbench.
- Przed ciężkim runem sprawdź zasoby: wolne miejsce w /tmp, RAM, wolne GPU; przy przekroczeniu poczekaj lub zawęź zakres.
- Zmiany do głównego kodu tylko przez bramkę awansu i osobną zgodę użytkownika na każdy krok (test, poprawka, awans).
- Po porażce zapisz lekcję (przyczyna, nie tylko objaw) — powtarzane lekcje grupują się i planista ich unika.
