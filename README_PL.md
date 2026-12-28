# PoS Agent Memory

**Wydanie LAB 0.3.5. Biblioteka Pythona, która zapisuje, gdzie agent AI skończył, czeka na podpisany grant operatora przed działaniem i po restarcie zwraca zapisany wynik zamiast powtarzać zakończoną operację — w granicach opisanych w sekcji [Status i ograniczenia](#status-i-ograniczenia).**

PoS Agent Memory to mała biblioteka Pythona, która łączy trwałą pamięć operacyjną (SQLite, stan podpisany Ed25519, dziennik decyzji powiązany hashami) z bramką autoryzacji. Aplikacja hosta musi ją wywołać przed wykonaniem operacji; to nie jest samodzielny agent i sama z siebie nic nie robi. Jest dla programistów budujących agentów AI, którzy wykonują działania i chcą, aby te działania czekały na podpisany grant człowieka-operatora i nie wykonały się dwa razy po restarcie. „Pamięć” oznacza tu zapisany stan operacji (gdzie operacja się zatrzymała i czy już się wykonała, czyli idempotencję), a nie wyszukiwanie RAG, embeddingi ani pamięć wektorową.

Biblioteka kontroluje tylko operacje, które aplikacja przez nią przepuszcza. Sama niczego nie zatrzymuje; działania wykonane poza nią nie są zapisywane ani blokowane.

| Krok | Co się dzieje | Odpowiedź |
|---|---|---|
| PLAN | operacja zapisana jako oczekująca | `PENDING` / `WAIT`, dalej: `AWAIT_OPERATOR_GRANT` |
| BEZ GRANTU | próba wykonania bez podpisanego grantu operatora | `REJECT` |
| PODPISANY GRANT | grant związany dokładnie z tą operacją | `ACT_NOW`, efekt wykonany raz, stan `DONE` |
| RESTART | proces zamknięty, pamięć otwarta ponownie z dysku | `DONE`, dalej: `RETURN_STORED_RESULT` |
| RESTART + POWTÓRKA | to samo żądanie wysłane ponownie | `SILENCE`, zwrócony zapisany wynik, bez drugiego efektu |
| WSPÓLNY LOKALNY ROLLBACK | baza i lokalny świadek przywrócone razem | `BLOCKED` dzięki zewnętrznemu świadkowi |

> AI proposes. Humans approve. No Proof, No Action.

*Proof-of-Silence™ Agent Memory, wydanie LAB 0.3.5. Projekt: [neonai.shop](https://neonai.shop).*

Porównanie tego repozytorium LAB z PoS Standard: [LAB (to repozytorium) vs PoS Standard](#lab-to-repozytorium-vs-pos-standard).

## Szybki start

Wymagany Python 3.10+ i `cryptography`. Pakietu nie ma na PyPI; instaluje się go z rozpakowanego ZIP-a albo klona repozytorium. Najpierw utwórz środowisko wirtualne, jak w [README.md](README.md#quickstart).

```bash
python -m pip install -e ".[dev]"
python -m pos_agent_memory demo
python -m pytest -q
```

Demo pokazuje historię PLAN → WAIT → REJECT → ACT_NOW → restart → SILENCE i kończy się linią `EFFECTS: 1`. Ta sama historia jest w `examples/quickstart.py`.

## Jak to działa

```mermaid
stateDiagram-v2
    [*] --> UNKNOWN
    UNKNOWN --> PENDING: plan
    PENDING --> PENDING: brak grantu lub zły grant / REJECT
    PENDING --> IN_FLIGHT: bramka ACT_NOW, rezerwacja zapisana przed efektem
    IN_FLIGHT --> DONE: efekt zapisany i sprawdzony
    IN_FLIGHT --> IN_FLIGHT: awaria lub powtórka / WAIT, ręczna weryfikacja
    DONE --> DONE: powtórka po restarcie / SILENCE
    IN_FLIGHT --> BLOCKED: niezgodność stanu, podpisu, dziennika lub świadka
    DONE --> BLOCKED: niezgodność stanu, podpisu, dziennika lub świadka
    BLOCKED --> [*]: przegląd przez człowieka
```

* **Podpisany stan.** Cała pamięć to jeden kanoniczny dokument JSON w SQLite, podpisany Ed25519. Każda transakcja najpierw sprawdza podpis, powiązanie z wdrożeniem i dziennik.
* **Lokalny świadek.** Osobny plik przechowuje hash ostatniego stanu, więc cofnięcie samej bazy jest wykrywane.
* **Zewnętrzny świadek monotoniczny.** Osobny proces na pętli zwrotnej pamięta ostatnie `(rewizja, head)` i przyjmuje tylko podpisane przejścia compare-and-swap, przed lokalnym zapisem i przed efektem. Dlatego wspólne cofnięcie bazy i lokalnego świadka jest blokowane.
* **Bramka decyduje, pamięć wykonuje.** Pamięć sama niczego nie zatwierdza. Pyta bramkę przez mały interfejs `Gate` i działa tylko przy `ACT_NOW`.
* **Powtórka z pamięci.** Zakończona operacja zwraca `SILENCE` z zapisanym wynikiem. Operacja pozostawiona `IN_FLIGHT` zwraca `WAIT` i nigdy nie jest ponawiana automatycznie.

### Bramka

* **Bramka referencyjna (w zestawie).** `ReferenceGate` to mały sprawdzacz grantów Ed25519 do testów i demo. Jest wyraźnie oznaczona i **nie jest** Proof-of-Silence.
* **Proof-of-Silence (poza repozytorium).** Silnik Proof-of-Silence to prywatna, komercyjna kryptograficzna warstwa rozliczalności dostępna na [neonai.shop](https://neonai.shop). Nie ma go w tym repozytorium. Publiczna wtyczka kliencka **PoS Connect** (Apache-2.0): [github.com/Jerryolo/pos-connect](https://github.com/Jerryolo/pos-connect), PyPI `pos-connect`.

Dwie nazwy w odpowiedziach pochodzą z historii projektu. `pos_verdict` to werdykt zwrócony przez podłączoną bramkę; w tym repozytorium i w demo jest nią dołączona `ReferenceGate` (tylko do testów i demo, nie Proof-of-Silence). Proof-of-Silence to opcjonalna bramka zewnętrzna, której tu nie ma i którą podłącza się przez interfejs `Gate`. `hgi-agent-native-1` to nazwa formatu API JSON, pozostawiona bez zmian, aby istniejący klienci nadal działali.

## Podłączanie agenta

Od wersji 0.3.2 host tworzy wdrożenie i odpowiada na żądania JSON agenta z wiersza poleceń, bez pisania kodu hosta. Każde wywołanie `call` to nowy proces, który ponownie otwiera pamięć z dysku.

```bash
python -m pos_agent_memory init ./deploy my-chain-id
python -m pos_agent_memory serve-witness ./deploy      # w pierwszym planie; zapisuje deploy/witness.port
echo '{"op":"status","id":"order-0001"}' | python -m pos_agent_memory call ./deploy
python -m pos_agent_memory grant ./deploy grant-0001 order-0001 "Synthetic local note" "Owner approved exact synthetic note" -
```

`serve-witness` działa na pierwszym planie i nie kończy się sam, więc potrzebuje drugiego terminala (albo usługi w tle). Zostaw go uruchomionego, gdy wysyłasz żądania z pierwszego terminala; po jego zatrzymaniu żądania dostają `BLOCKED` z `EXTERNAL_WITNESS_UNAVAILABLE`.

Z Pythona to samo robi `pos_agent_memory.call(deployment, raw_json)`. `open_native(deployment)` zwraca otwartą `NativeMemory` albo odpowiedź JSON BLOCKED z kodem `reason`, jeśli pamięci nie da się otworzyć lub zweryfikować (uszkodzony stan, brak pliku, niedziałający świadek). Zamiast tracebacku agent dostaje JSON, a kod wyjścia wynosi 0.

Zasady:

* `grant` musi być **stringiem** JSON, dokładnie takim, jaki zwróciło polecenie `grant`. Grant podany jako obiekt daje `REJECT` z `INVALID_GRANT_FORMAT`.
* `received_at` musi być równe `issued_at` grantu i mieć strefę czasową. Wpisanie bieżącego czasu daje `REJECT` z `EVIDENCE_TIME_MISMATCH`.
* Odpowiedzi `execute` zawierają `state` i `next_action`. `INVALID_REQUEST` i `BLOCKED` zawierają krótki kod `reason`, bez ścieżek, kluczy i zapisanych wartości.
* Dla `IN_FLIGHT` zarówno `status`, jak i `inspect` zwracają `next_action: MANUAL_RECONCILIATION`.
* `authorises_execution` jest zawsze `false` celowo: odpowiedź opisuje to, co już się stało, i nie jest zgodą, którą agent mógłby zachować i przedstawić później. Pole zostaje dla zgodności z istniejącymi klientami.
* Katalog efektów i klucz operatora muszą być niedostępne dla procesu agenta. Uruchom agenta jako osobny użytkownik systemu, w kontenerze albo w piaskownicy, która może tylko przekazywać żądania JSON do hosta. Inaczej agent może zapisać plik efektu z pominięciem bramki albo odczytać klucz operatora i sam podpisać grant.

Pełne przykłady żądań i odpowiedzi są w [README.md](README.md#connecting-an-agent).

## Co oznacza Result SHA256

`Result SHA256 24ef42ff…cb945` to `sha256` bajtów pliku efektu, czyli tekstu notatki `Synthetic local note`. Opisuje treść syntetycznego efektu, a nie kod ani przebieg, dlatego jest taki sam we wszystkich wersjach. `Record SHA256` to hash podpisanego rekordu decyzji z danego przebiegu i zmienia się między przebiegami.

## Wyniki testów

| Przebieg | Środowisko | Wynik |
|---|---|---|
| v0.2.1 | laboratoryjny przebieg autora na Windows 11 (laptop ASUS), z prywatnym silnikiem PoS 1.1.2 | 57/57 |
| v0.2.2 | laboratoryjny przebieg autora na Windows 11 (laptop ASUS), z prywatnym silnikiem PoS 1.1.2 | 72/72, wspólny lokalny rollback BLOCKED |
| v0.2.3 | laboratoryjny przebieg autora na Windows 11 (laptop ASUS), z prywatnym silnikiem PoS 1.1.2 | 113/113 w 54,248 s, EFFECTS 1 |
| v0.2.3, oryginalne źródła | Linux, Python 3.13.5, prywatny silnik z przypiętego archiwum, poza repozytorium | 113/113 w 8,068 s |
| v0.3.5 (to repozytorium) | Linux, Python 3.10, 3.11, 3.12 i 3.13, bramka referencyjna | 196/196 (186 z wersji 0.3.4 + 10 testów dowiązań symbolicznych) |
| v0.3.4 | Linux, Python 3.10, 3.11, 3.12 i 3.13, bramka referencyjna | 186/186 (182 z wersji 0.3.3 + 4 testy dokumentacji) |
| v0.3.3 | Linux, Python 3.10, 3.11, 3.12 i 3.13, bramka referencyjna | 182/182 (174 z wersji 0.3.2 + 8 nowych) |
| v0.3.2 | Linux, Python 3.10, 3.11, 3.12 i 3.13, bramka referencyjna | 174/174 (141 z wersji 0.3.1 + 33 z poprawek po teście agenta) |
| v0.3.1 | Linux, Python 3.10, 3.11, 3.12 i 3.13, bramka referencyjna | 141/141 (118 z wersji 0.3.0 + 23 z wewnętrznego przeglądu przed publikacją; 15 z nich to ponowne uruchomienie fixture świadka) |

## Status i ograniczenia

Oprogramowanie LAB.

* **PRODUCTION: NO-GO.**
* **PERFORMANCE TARGET 2x: FAIL.** Opcjonalna pamięć podręczna `memo=True` dała w laboratorium około 1,07x i domyślnie jest wyłączona.
* **PHYSICAL WITNESS: NOT_TESTED.** Zewnętrzny świadek działa jako osobny proces na tym samym hoście.
* Status przeglądu: adversarially tested by the author and QA-tested by other AI models; no independent professional security audit yet.
* Znane ograniczenie: jeśli baza, lokalny świadek **i** baza zewnętrznego świadka zostaną cofnięte razem, cofnięcie nie zostanie wykryte. Jeśli usunięto też plik syntetycznego efektu, ta sama operacja może wykonać się ponownie. Bez zewnętrznego świadka (zwykłe `AgentMemory`) wystarczy wspólne cofnięcie bazy i lokalnego świadka.
* Znane ograniczenie: kto ma klucz podpisujący STATE, może przepisać podpisany stan i dziennik. Podpisy wykrywają zmiany dokonane bez tego klucza.
* Znane ograniczenie: świeżość grantu zależy od lokalnego zegara. Cofnięcie zegara może sprawić, że stary grant znów wygląda na świeży.
* Biblioteka kontroluje tylko operacje, które aplikacja przez nią przepuszcza. Sama niczego nie zatrzymuje; działania wykonane poza nią nie są zapisywane ani blokowane.
* Dane osobowe: biblioteka nie ma polecenia usuwającego pojedynczą operację. Notatki i dowody są zapisane jawnym tekstem w podpisanym stanie, identyfikator operacji trafia też do podpisanego dziennika decyzji powiązanego hashami, tekst notatki trafia do pliku efektu, a użyty grant operatora jest zapisany razem z limitami, które zawierają tę samą notatkę i dowód. Ręczne usunięcie jednego wpisu złamałoby podpisy i łańcuch hashy, a pamięć by się zablokowała. Nie zapisuj danych osobowych w notatkach, dowodach ani identyfikatorach; używaj identyfikatorów syntetycznych lub pseudonimowych. Jeśli mimo to zapiszesz tam dane osobowe, to Ty (operator) jesteś administratorem i odpowiadasz za podstawę prawną, retencję i usuwanie zgodnie z RODO.
* Zapisana treść nie jest sprawdzana: biblioteka zapisuje to, co dostanie, i nie ocenia, czy zapisana notatka lub dowód są prawdziwe albo bezpieczne. Traktuj zapisaną treść jako niezaufane dane wejściowe (zatruwanie pamięci, prompt injection przez zapisany tekst).
* Nie jest przeznaczona do zastosowań krytycznych dla bezpieczeństwa bez niezależnego przeglądu.
* Nie obejmuje: zdalnego transportu świadka przez TLS, egzekwowania na poziomie systemu operacyjnego, uzgadniania zewnętrznych skutków ubocznych, rotacji kluczy.
* Weryfikacja przy każdej transakcji ponownie czyta cały dziennik; koszt rośnie wraz z historią.
* Jedynym efektem jest jednorazowy syntetyczny plik notatki. Brak prawdziwych płatności, zewnętrznych narzędzi i integracji z agentem.
* Podpisany stan zapisuje bezwzględne ścieżki, więc wdrożenia nie da się po prostu przenieść.
* Repozytorium nie zawiera kotwicy czasowej.

## LAB (to repozytorium) vs PoS Standard

| | LAB (to repozytorium) | PoS Standard |
|---|---|---|
| Licencja | Apache-2.0 | Licencja komercyjna: użycie we własnej organizacji, także produkcyjne; bez redystrybucji. Wiążący jest plik LICENSE w pobranym pakiecie. |
| Bramka | Dołączona `ReferenceGate`, tylko do testów i demo; to nie jest Proof-of-Silence | Proof-of-Silence v1.1.3: pobierana bramka akcji w Pythonie i weryfikator offline |
| Wsparcie | Brak; udostępniane „TAK JAK JEST”, bez gwarancji | Zgodnie z warunkami sklepu |
| Status | LAB; produkcja NO-GO | Jak opisano na stronie sklepu: do własnych agentów AI i systemów wewnętrznych, także do użycia produkcyjnego we własnej organizacji |

Wersja produkcyjna: PoS Standard €49 na https://neonai.shop

## Licencja

Apache-2.0, Copyright 2026 Jerzy Skiba. Zobacz [LICENSE](LICENSE) i [NOTICE](NOTICE).

Udostępniane na licencji Apache-2.0 w stanie „TAK JAK JEST”, bez gwarancji; zob. LICENSE.

[English](README.md) · [Español](README_ES.md)
