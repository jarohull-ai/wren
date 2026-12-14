# Reasoner MVP: kontrakt `/reason`

## Zakres

`/reason` jest ręcznym, odczytowym punktem wejścia do deterministycznego
silnika Reasoner. Nie uruchamia planera, Hermesa, akcji ani Autonomous Loop.
Nie zapisuje zmian roboczych; zapis historii czatu jest wyłącznie standardowym
śladem wiadomości Wren.

## Wejście

Format:

```text
/reason <atom>
```

Atom musi być poprawną, nawiasowaną listą S-expression, na przykład:
`(fan "on")`.

## Przetwarzanie

1. Wren przycina wejście.
2. Waliduje składnię atomu.
3. `ReasonerClient` uruchamia lokalny `reasoner_plugin`.
4. Plugin odczytuje `self/reasoner/knowledge.snapshot`.
5. Reasoner wykonuje zapytanie deterministycznie.

LLM nie uczestniczy w tym wywołaniu i nie zmienia faktów, reguł ani wyniku.

## Odpowiedź poprawna

Odpowiedź ma status `OK`, unikalny `msg_id`, pole `body` oraz flagę `ok`.
Przykładowo dla `(fan "on")`:

```text
{"body": "true", "msg_id": "<id>", "ok": true, "status": "OK"}
```

Wynik `false` jest poprawną odpowiedzią, gdy atom nie wynika z bazy wiedzy.

## Błąd wejścia lub wykonania

Dla niepoprawnego atomu Wren zwraca `status: ERROR` i opis błędu. Przykład:

```text
{"error": "nieprawidłowy atom: atom must be a parenthesized list", "status": "ERROR"}
```

Błąd nie uruchamia akcji i nie blokuje zwykłego czatu Wren.

## Granice MVP

- Reasoner jest symbolicznym silnikiem reguł, nie LLM-em.
- Wnioskowanie jest deterministyczne dla tego samego snapshotu i zapytania.
- `/reason` nie podejmuje decyzji za Wren.
- `reasoning_mode` może pozostać `ADVISORY`, ale `autonomous_loop` pozostaje
  wyłączony (`false`) w wersji MVP.
- Pełna integracja z autonomiczną pętlą nie jest częścią tego kontraktu.

## Konfiguracja testów

Testy mogą wskazywać plugin przez zmienną:

```text
WREN_REASONER_PLUGIN=/home/jaro/lisp-reasoner/target/debug/reasoner_plugin
```

Aktualny zakres testów Reasonera i integracji: `25 passed`.

## Odświeżenie faktów plikowych

`/reason-refresh` jawnie odczytuje tylko allowlistę plików runtime i atomowo
scala fakty oznaczone źródłem `runtime-stat` z istniejącym snapshotem. Nie
usuwa faktów ani reguł spoza tej allowlisty i nie uruchamia żadnej akcji.

## Dowód `/prove`

`/prove <atom>` działa ręcznie i zwraca pełny ślad dowodu. Status `OK` oznacza
znalezioną konkluzję, `UNKNOWN` oznacza brak wystarczających podstaw, a `ERROR`
oznacza błąd wejścia lub wykonania. Żaden z tych wyników nie uruchamia akcji.
