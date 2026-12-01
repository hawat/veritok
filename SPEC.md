# Specyfikacja języka VeriTok (v0.2)

Ten dokument opisuje kompletną składnię, statyczny system typów i efektów, protokół weryfikacji API oraz semantykę wykonawczą interpretera [`veritok.py`](./veritok.py).

---

## 1. Struktura programu i składnia SSA

Program VeriTok składa się z jednej lub wielu definicji funkcji w płaskiej strukturze (brak wcięć, brak nawiasów klamrowych otaczających bloki).

### 1.1. Komentarze i białe znaki

- Puste linie są ignorowane.
- Komentarze liniowe zaczynające się od `//` lub `#` (poza literałami napisowymi oraz poza `#<hash>` w wywołaniach `@ns.func#hash`) są ignorowane.
- Literały napisowe są tekstem Unicode i nie podlegają żadnej konwersji kodowania — `"zażółć gęślą jaźń 🦫"` dociera do runtime'u bez zmian. Rozpoznawane sekwencje ucieczki: `\n`, `\t`, `\r`, `\0`, `\a`, `\b`, `\f`, `\v`, `\\`, `\"`, `\'`, `\xHH`, `\uHHHH`, `\UHHHHHHHH`. Nieznana sekwencja (np. `\d` w `"\d+"`) jest zachowywana dosłownie, tak jak w Pythonie; uszkodzony `\x` / `\u` / `\U` daje `VeriTokSyntaxError`.
- Warunek dla `#` jako komentarza: musi znajdować się na początku linii lub być poprzedzony białym znakiem (dzięki temu `@py.sqrt#422a` nie jest obcinane).

### 1.2. Definicja funkcji

```text
f<id> (<param1>:<typ1>, <param2>:<typ2>, ...) -> <typ_zwrotny> <efekty>
<instrukcje...>
r <rejestr>
```

- Nazwa funkcji musi zaczynać się od litery `f` i pasować do `^f[A-Za-z0-9_]+$` (np. `f0`, `f1`, `f_main`).
- Nazwy parametrów muszą być unikalne, pasować do `^[A-Za-z_][A-Za-z0-9_]*$` i nie mogą być równe `T` ani `F` (zarezerwowane literały logiczne).
- Adnotacja `<efekty>` na końcu nagłówka funkcji jest **obowiązkowa**.
- Ciało funkcji musi kończyć się instrukcją powrotu `r <rejestr>` (lub `r _` dla typu zwrotnego `V`). Po `r` w obrębie tej samej funkcji nie mogą występować żadne dodatkowe instrukcje.

### 1.3. Instrukcje SSA i rejestry

```text
<numer_linii>: <opkod> <argumenty...> : <typ_wynikowy> <efekty>
```

- **Ciągłość linii:** Pierwsza instrukcja w funkcji musi mieć numer `00`, kolejna `01`, następnie `02` itd. (`line_index == 0, 1, 2, ...`). Przeskok lub duplikat numeru powoduje `LineNumberError`.
- **Etykieta linii musi mieć wiodące zero** (`^0[0-9]+$`): `00`, `01`, ... `09`, a dalej `010`, `011`, ... Etykieta `0` ani `10` nie jest poprawna i daje `LineNumberError`. Ta reguła jest tym, co czyni rozróżnienie rejestru od literału całkowitym (patrz niżej).
- **Niemutowalność SSA:** Wynik instrukcji z linii `00` zostaje zapisany w rejestrze `00` i nie może zostać nadpisany ani przesłonięty przez parametr o tej samej nazwie.
- **Rozróżnianie rejestrów i literałów liczbowych** jest całkowite i niezależne od kontekstu — ten sam token znaczy to samo w każdym miejscu programu:
  - Token pasujący do `^0[0-9]+$` (np. `00`, `01`, `09`, `010`, `012`) jest **zawsze** odwołaniem do rejestru. Odwołanie do niezdefiniowanego lub przyszłego rejestru powoduje natychmiastowy błąd `RegisterError`.
  - Każda inna liczba całkowita (np. `0`, `1`, `2`, `10`, `42`, `-5`) jest **zawsze** literałem typu `I`.
  - Dzięki temu `011: + 010 10 : I !p` znaczy jednoznacznie „rejestr `010` plus literał `10`". Nie istnieje token, którego znaczenie zależy od tego, które linie zdefiniowano wcześniej.

---

## 2. Gramatyka formalna (EBNF)

```ebnf
program        := { function_def } ;

function_def   := func_name "(" [ param_list ] ")" "->" type effects NEWLINE
                  { instruction NEWLINE }
                  "r" return_target NEWLINE ;

func_name      := "f" ident_chars ;
param_list     := param_def { "," param_def } ;
param_def      := ident ":" type ;
return_target  := register | ident | "_" ;

instruction    := reg_label ":" expr ":" type effects ;
reg_label      := "0" digit { digit } ;

expr           := bin_op expr expr
                | "mp" expr lambda
                | "fl" expr lambda
                | "gt" expr expr
                | "?" expr expr expr
                | "?ok" expr
                | "?df" expr expr
                | ( "Ok" | "ok" ) expr
                | ( "Err" | "err" ) expr
                | "Ok(" expr ")"
                | "Err(" expr ")"
                | builtin_op expr { expr } [ lambda ]
                | api_call { expr } { kwarg }
                | func_name { expr }
                | "(" expr ")"
                | atom ;

lambda         := "(" lambda_param { "," lambda_param } "->" expr ")" ;
lambda_param   := ident ":" type ;
kwarg          := ident "=" expr ;        (* no spaces around '=' *)

builtin_op     := "!" | "ln" | "sm" | "mn" | "mx" | "srt" | "rv" | "rd"
                | "rng" | "has" | "kz" | "vz" | "sp" | "jn" | "up" | "lo"
                | "tr" | "sub" | "ts" | "tf" | "ti" ;
api_call       := "@" ident "." dotted_ident "#" hex4 ;

atom           := float_lit | int_lit | str_lit | "T" | "F" | "~" | "_"
                | list_lit | dict_lit | register | ident ;

list_lit       := "[" [ expr { "," expr } ] "]" ;
dict_lit       := "{" [ expr ":" expr { "," expr ":" expr } ] "}" ;

bin_op         := "+" | "-" | "*" | "/" | "%" | "=" | "!=" | "<" | ">" | "<=" | ">="
                | "&" | "|" ;

type           := prim_type | "[" type "]" | "{" type ":" type "}" | type "?" ;
prim_type      := "I" | "F" | "S" | "B" | "V" | "Obj" | "Res" ;

effects        := "!p" | effect_flag { effect_flag } ;
effect_flag    := "!e" | "!io" | "!st" ;
```

---

## 3. System typów

### 3.1. Typy i literały

| Zapis | Znaczenie | Odpowiednik Pythona | Przykładowe literały |
| --- | --- | --- | --- |
| `I` | Liczba całkowita | `int` | `0`, `42`, `-7` |
| `F` | Liczba zmiennoprzecinkowa | `float` | `1.23`, `-0.5`, `3.0`, `.5`, `2.`, `1e3`, `-1.5e-2` |
| `S` | Łańcuch znaków | `str` | `"hello"`, `'a:b'` |
| `B` | Wartość logiczna | `bool` | `T` (True), `F` (False) |
| `V` | Brak wartości (void) | `None` | `_` |
| `[T]` | Lista jednorodna elementów `T` | `list[T]` | `[1, 2, 3]`, `[]` |
| `{K:V}` | Słownik kluczy `K` i wartości `V` | `dict[K, V]` | `{"a": 1}`, `{}` |
| `Obj` | Dowolny obiekt (typ górny / dynamiczny) | `Any` / `object` | dowolna wartość |
| `T?` | Typ opcjonalny (`Optional[T]`) | `T \| None` | wartość `T` lub `~` (`None`) |
| `Res` | Wynik mogący zawierać błąd (`Result`) o nieznanym payloadzie; skrót od `Res[Obj]` | `Ok(val)` / `Err(msg)` | `Ok(42)`, `Err("fail")` |
| `Res[T]` | Wynik z payloadem typu `T` — `?ok` daje `T` bez utraty typowania | `Ok(T)` / `Err(str)` | `Ok(4.0)` dla `Res[F]` |

### 3.2. Reguły kompatybilności typów (`is_type_compatible`)

Walidator sprawdza, czy typ wywnioskowany `actual` może trafić do miejsca oczekującego `expected`:

1. **Równość:** `actual == expected` → dozwolone.
2. **Puste kolekcje:** puste `[]` i `{}` mają wewnętrzny element wildcard i pasują do dowolnego `[T]` lub `{K:V}`.
3. **`Obj` jako typ uniwersalny:** dowolny `T` jest kompatybilny z `Obj`, a `Obj` może zostać przypisany do typu docelowego `T` (ułatwia pracę z dynamicznym JSON / `@py.*`).
4. **Opcjonalność (`T?`):**
   - `~` (`_Null`) pasuje do dowolnego `T?`, ale **nie** pasuje do zwykłego `T` (wymaga rozpakowania przez `?df`).
   - Wartość typu `T` jest kompatybilna z `T?`.
   - `U?` jest kompatybilne z `T?`, jeśli `U` jest kompatybilne z `T`.
   - `T?` **nie** jest bezpośrednio kompatybilne z `T` — należy użyć `?df`.
5. **Kontenery:** `[U]` pasuje do `[T]` gdy `U` pasuje do `T`; analogicznie `{K1:V1}` do `{K2:V2}`.
6. **`Res[U]` pasuje do `Res[T]`**, gdy `U` pasuje do `T`. `Err(...)` ma payload wildcard, więc wpada do każdego `Res[T]`. Bare `Res` to `Res[Obj]`, czyli payload dynamiczny.
7. **Brak automatycznej konwersji między `I`, `F`, `S`, `B`, `Res`:** `I` nie pasuje bezpośrednio do `F` (np. konwersja `02` z `I` na `F`: `* 02 1.0 : F !p`), a `Res` nie pasuje do `F` (wymaga `?ok`).

> **`Obj` jest typem sprawdzanym dynamicznie, nie obejściem systemu typów.** Reguła 3 przepuszcza `Obj` w obie strony, bo inaczej nieadnotowane funkcje Pythona (`math.sqrt`, `json.loads`) byłyby bezużyteczne. W zamian VM weryfikuje deklarowany typ **każdej** instrukcji, argumentu wywołania i argumentu wejściowego (`runtime_type_matches`), więc `Obj`, który skłamał, wywala się w `TypeContractError` dokładnie na tej linii, która go zadeklarowała — nie trzy linie dalej na niezrozumiałym błędzie operatora. Adnotowanie funkcji Pythona przenosi tę kontrolę z fazy 2 do fazy 1 (`Res[F]` zamiast `Res`).
> Kontrola kontenerów jest ograniczona do `MAX_CHECKED_ELEMENTS` (256) elementów, żeby koszt pozostał ograniczony; wyłącza ją `VeriTokVM(check_types=False)` (~20-40% szybciej na ciasnej arytmetyce).

---

## 4. System efektów ubocznych

### 4.1. Dostępne flagi efektów

- `!p` — **Pure**: brak efektów ubocznych (pusty zbiór efektów). Nie wolno łączyć `!p` z innymi flagami (np. `!p!e` jest błędem składni).
- `!e` — **Error**: możliwość wystąpienia błędu lub wczesnego zwrotu `Err` (np. `?ok`, wywołania `@py.*`).
- `!io` — **I/O**: operacje wejścia/wyjścia (np. `print`, `open`, sieć, zapis do plików).
- `!st` — **State**: mutacja lub odczyt stanu zewnętrznego.

Flagi można łączyć w dowolnej kolejności (np. `!io!e`, `!st!e`). Kanoniczna kolejność formatowania to `!io`, `!st`, `!e`.

### 4.2. Reguła propagacji efektów

Dla każdej instrukcji $i$ w funkcji $f$ muszą zachodzić dwie relacje zbiorów efektów:

$$\text{required}(i) \subseteq \text{declared}(i) \subseteq \text{effects}(f)$$

1. Jeśli instrukcja deklaruje mniej efektów niż wymaga opkod/API/lambda (np. próbuje ukryć `!io` opisując linię jako `!p`) → `EffectViolationError`.
2. Jeśli instrukcja deklaruje efekt nieobecny w nagłówku funkcji (np. instrukcja `!io` lub `!e` wewnątrz funkcji `!p`) → `EffectViolationError`.

---

## 5. Katalog opkodów

### 5.1. Arytmetyka, logika i porównania

| Opkod | Składnia | Dozwolone typy argumentów | Typ wynikowy | Wymagane efekty |
| --- | --- | --- | --- | --- |
| `+` | `+ a b` | `(I,I)->I`, `(I\|F,I\|F)->F`, `(S,S)->S`, `([T],[T])->[T]` | j.w. | `!p` |
| `-`, `*` | `- a b`, `* a b` | `(I,I)->I`, `(I\|F,I\|F)->F` | j.w. | `!p` |
| `/` | `/ a b` | `(I,I)->F` (lub `I` jeśli linia deklaruje `: I`, wtedy `//`), `(I\|F,I\|F)->F` | `F` / `I` | `!p` |
| `%` | `% a b` | `(I,I)->I`, `(I\|F,I\|F)->F` | j.w. | `!p` |
| `=`, `!=` | `= a b`, `!= a b` | typy kompatybilne lub `(I, F)` | `B` | `!p` |
| `<`, `>`, `<=`, `>=` | `< a b`, `> a b` | oba numeryczne (`I`/`F`) lub oba `S` | `B` | `!p` |
| `&`, `\|` | `& a b`, `\| a b` | oba `B` | `B` | `!p` |

> Dzielenie/modulo przez `0` w runtime zgłasza `VeriTokRuntimeError`.
> `&` i `\|` **skracają wyliczanie**: prawa strona jest wyliczana tylko wtedy, gdy lewa nie rozstrzyga wyniku. Dzięki temu działa idiom straży, bez którego trzeba było zagnieżdżać `?`:
>
> ```text
> 00: fl rows (r:{S:I} -> & (has r "qty") (> (gt r "qty") 0)) : [{S:I}] !p
> ```
>
> Walidator nadal wymaga **sumy** efektów obu stron — deklarowane efekty są ograniczeniem górnym, więc skracanie pozostaje zgodne z regułą z §4.2. Negacja to opkod `!` z §5.5 (`! 00`), niezależny od adnotacji efektów `!p` / `!e`, która stoi w innym slocie linii.

### 5.2. Kolekcje i lambdy `(x:Typ -> wyrażenie)`

Ciało lambdy może używać operatorów prefiksowych, zagnieżdżonych podwyrażeń w nawiasach `(> (* x 2) 10)`, zewnętrznych rejestrów zdefiniowanych przed bieżącą linią oraz wywołań API.

Lambda przyjmuje **jeden lub więcej parametrów** rozdzielonych przecinkiem: `(x:I -> * x 2)` dla `mp` / `fl` / `srt`, `(acc:A, x:T -> expr)` dla `rd` (§5.5). Liczba parametrów musi zgadzać się z opkodem — inaczej `VeriTokSyntaxError` już przy parsowaniu. Nazwy parametrów nie mogą być równe `T` ani `F` i nie mogą się powtarzać.

| Opkod | Składnia | Semantyka | Wymagania statyczne | Efekty |
| --- | --- | --- | --- | --- |
| `mp` | `mp col (x:T -> expr)` | Mapowanie elementów listy `col` | `col: [T]`; `expr: U`; wynik `[U]` | efekty z `col` i `expr` |
| `fl` | `fl col (x:T -> pred)` | Filtrowanie listy `col` | `col: [T]`; `pred: B`; wynik `[T]` | efekty z `col` i `pred` |
| `gt` | `gt col key` | Pobranie elementu listy/słownika | lista `[T]` + indeks `I` lub słownik `{K:V}` + klucz `K` | efekty argumentów |

**Zachowanie `gt` w runtime dla brakującego klucza lub indeksu poza zakresem:**
- Jeśli instrukcja deklaruje typ opcjonalny `T?` (np. `02: gt 01 "score" : I? !p`), brakujący klucz/indeks zwraca `None` (`~`).
- Jeśli instrukcja deklaruje typ nieopcjonalny `T` (np. `02: gt 01 0 : I !p`), brakujący klucz/indeks zgłasza `VeriTokRuntimeError`.

### 5.3. Kontrola przepływu i typy `Res` / `T?`

| Opkod | Składnia | Semantyka | Wymagania statyczne | Wymagane efekty |
| --- | --- | --- | --- | --- |
| `?` | `? cond a b` | Wybór warunkowy (`a` gdy `cond=T`, inaczej `b`) | `cond: B`; `a` i `b` kompatybilne | suma efektów argumentów |
| `?ok` | `?ok res_reg` | Jeśli `Ok(v)` zwraca `v`; jeśli `Err(m)` natychmiast przerywa funkcję zwracając `Err(m)` | `res_reg: Res[T]` → wynik `T` (dla bare `Res` wynik to `Obj` weryfikowany w runtime); **funkcja musi zwracać `Res`** (lub `Obj`) | wymaga `!e` |
| `?df` | `?df opt default` | Jeśli `opt` to `~`, zwraca `default`; inaczej wartość `opt` | `opt: T?`; `default: T`; wynik `T` | suma efektów argumentów |
| `Ok` / `Err` | `Ok val` / `Ok(val)`, `Err msg` / `Err(msg)` | Konstruktory wariantów `Res` | dla `Err`: `msg: S`; wynik `Res` | efekty argumentu |

### 5.4. Wywołania zewnętrznych API oraz funkcji użytkownika

- **Zewnętrzne API:** `@<namespace>.<func>#<4_char_hash> <args...> [<nazwa>=<expr> ...]`
  - Musi istnieć w `Manifest` pod `(namespace, func)`.
  - 4-znakowy hash musi dokładnie odpowiadać hashowi z manifestu (porównanie case-insensitive).
  - Liczba i typy argumentów oraz typ zwracany muszą zgadzać się z wpisem w manifeście.
  - Efekty wpisu manifestu muszą być zawarte w efektach instrukcji.
  - **Argumenty nazwane:** parametry Pythona z wartością domyślną i `KEYWORD_ONLY` trafiają do manifestu jako `nazwa?=Typ` i wywołuje się je przez `indent=2` (bez spacji wokół `=`; wartością może być dowolne wyrażenie w nawiasach, np. `retries=(+ n 1)`). Nazwa musi istnieć w manifeście — literówka to `TypeValidationError` w fazie 1 z listą dozwolonych nazw. Argument pozycyjny nie może stać po nazwanym, a nazwa nie może się powtórzyć.
- **Funkcje użytkownika:** `f<id> <args...>` (tylko pozycyjnie — argument nazwany daje `VeriTokSyntaxError`)
  - Sprawdza liczbę/typy argumentów, typ zwrotny i propagację `callee.effects <= instr.effects`.
  - Maksymalna głębokość wywołań w VM wynosi domyślnie `64` (`max_call_depth`).

### 5.5. Biblioteka wbudowana

Opkody poniżej są **częścią języka**, nie wpisami manifestu: nie mają hasha sygnatury (literówka w nazwie opkodu jest odrzucana już przez parser) i nie trzeba ich wstrzykiwać w prompt. Wszystkie są czyste (`!p`); wymagane efekty instrukcji to suma efektów argumentów i ciała lambdy.

| Opkod | Składnia | Argumenty | Typ wynikowy |
| --- | --- | --- | --- |
| `!` | `! b` | `B` | `B` |
| `ln` | `ln col` | `[T]`, `{K:V}` lub `S` | `I` |
| `sm` | `sm col` | `[I]` → `I`, `[F]` → `F` | j.w. |
| `mn`, `mx` | `mn col` | `[T]`, `T` porównywalne (`I`/`F`/`S`) | `T` |
| `srt` | `srt col` lub `srt col (x:T -> klucz)` | `[T]`; klucz porównywalny | `[T]` |
| `rv` | `rv col` | `[T]` | `[T]` |
| `rd` | `rd col init (acc:A, x:T -> expr)` | `[T]`, `init: A`, ciało → `A` | `A` |
| `rng` | `rng n` lub `rng a b` | `I` (`[0,n)` albo `[a,b)`) | `[I]` |
| `has` | `has col key` | lista + element, słownik + klucz, `S` + podnapis | `B` |
| `kz`, `vz` | `kz d` | `{K:V}` | `[K]` / `[V]` |
| `sp` | `sp s sep` | `S`, `S` (separator niepusty) | `[S]` |
| `jn` | `jn parts sep` | `[S]`, `S` | `S` |
| `up`, `lo`, `tr` | `up s` | `S` | `S` |
| `sub` | `sub s od do` | `S`, `I`, `I` (semantyka wycinka Pythona) | `S` |
| `ts` | `ts v` | dowolna wartość (`str()` Pythona, więc `ts T` to `"True"`) | `S` |
| `tf`, `ti` | `tf v` | `I`/`F`/`B` (`ti` obcina w stronę zera) | `F` / `I` |

Uwagi:

- `tf` zastępuje idiom `* x 1.0` przy przejściu `I` → `F`.
- `mn` / `mx` na pustej liście to `VeriTokRuntimeError` (nie ma sensownej wartości do zwrócenia).
- `rng` dolicza długość wyniku do budżetu kroków (§8.2), więc `rng 100000000` nie wymknie się sandboxowi przez alokację pamięci.
- **Nie ma `zip`**, bo język nie ma typu krotkowego, a więc i sensownego typu wyniku. Parowanie po indeksie wyraża się przez `rng` + `gt`:

```text
00: ln a : I !p
01: rng 00 : [I] !p
02: mp 01 (i:I -> + (gt a i) (gt b i)) : [I] !p
```

- Parsowanie napisu na liczbę celowo **nie** jest opkodem: zależy od lokalizacji i polityki błędów, więc należy do manifestu hosta (`bridge.register(int, param_types=["S"], effects="!e")` daje wpis `Res`, a niepoprawny napis wraca jako `Err("ValueError: ...")` i propaguje się przez `?ok`).

---

## 6. Manifest zewnętrzny i bridge `@py.*`

### 6.1. Algorytm hasha sygnatury (ochrona przed halucynacjami)

Funkcja `compute_signature_hash(namespace, name, param_types, return_type, effects, variadic=False)` buduje kanoniczny ciąg znaków (`canonical_signature`) i wylicza pierwsze 4 znaki heksadecymalne SHA-256:

```python
sig = f"{namespace}.{name}({','.join(str(t) for t in param_types)})->{return_type}"
sig_hash = hashlib.sha256(sig.encode("utf-8")).hexdigest()[:4]
```

Przykład: dla `py.sqrt` z parametrem `F`, wynikiem `Res` i efektem `!e`:
`py.sqrt(F)->Res!e` → SHA-256 prefix → `422a` → wywołanie w VeriTok: `@py.sqrt#422a`.

**Zbiór efektów jest częścią sygnatury.** Jeśli zmieni się poziom zaufania funkcji, zmienia się też jej token — zacache'owany prompt przestaje walidować, zamiast działać dalej pod kontraktem efektów, który już nie obowiązuje. Funkcja variadyczna dokłada do listy parametrów `...`. **Docstring nie wchodzi do hasha**: poprawianie opisu nie może unieważniać działających programów.

Cały manifest ma własny, niezależny od kolejności rejestracji skrót: `Manifest.digest()` (8 znaków, liczony z `Manifest.canonical()`). Wstrzyknij go razem z manifestem (`describe(digest=True)`) i każ modelowi go odesłać — niezgodność znaczy, że program napisano pod inny zestaw narzędzi.

### 6.2. Automatyczne mapowanie typów w `PyBridge`

`PyBridge.register(fn, ...)` analizuje `inspect.signature(fn)` oraz `typing.get_type_hints(fn)`:

| Adnotacja Pythona | Typ VeriTok |
| --- | --- |
| `int` | `I` |
| `float` | `F` |
| `str` | `S` |
| `bool` | `B` |
| `None` / `NoneType` | `V` |
| `list` / `list[T]` / `tuple[T]` | `[Obj]` / `[T]` |
| `dict` / `dict[K, V]` | `{Obj:Obj}` / `{K:V}` |
| `Optional[T]` / `T \| None` | `T?` |
| brak adnotacji / `Any` / `object` | `Obj` |

Uwagi dotyczące `PyBridge`:
- Parametry z wartością domyślną oraz `KEYWORD_ONLY` stają się **argumentami nazwanymi** (`ManifestEntry.kwarg_types`, renderowane jako `nazwa?=Typ`), więc są osiągalne z VeriTok; `*args` oznacza wpis `variadic=True`, a `**kwargs` pozostaje nieosiągalne, bo nie da się z niego wyczytać nazw. Dla funkcji C bez adnotacji (np. `math.sqrt`, `json.loads`) można jawnie podać `param_types=["F"]`, a zestaw argumentów nazwanych nadpisać przez `kwarg_types={"indent": "I"}` (`{}` usuwa je całkowicie).
- Domyślnie `wrap_result=True`: typ zwrotny w manifeście to `Res[T]`, gdzie `T` pochodzi z adnotacji zwrotnej funkcji Pythona (`-> float` → `Res[F]`, brak adnotacji → `Res`, czyli `Res[Obj]`).
- **`effects` należy podawać zawsze.** Efektów nie da się wywnioskować z obiektu Pythona, więc ich brak oznacza założenie najszerszego zbioru: `!io!st!e` (albo `!io!st` bez kanału `Res`). Milczenie kosztuje więc permisywność wołającego, nigdy bezpieczeństwo — funkcję zarejestrowaną bez `effects` może wywołać tylko funkcja VeriTok, która sama deklaruje `!io!st`. (W wersji 0.1 heurystyka zgadywała I/O z nazwy funkcji, przez co `fetch_url` czy `delete_file` trafiały do manifestu jako zwykłe `!e`.)
- `ManifestEntry.doc` jest wypełniany pierwszą linią docstringa; `Manifest.describe()` dokleja ją po `#`, bo model trafniej wybiera funkcję z jednozdaniowego opisu niż z samych typów.
- **Przechwytywanie wyjątków:** W runtime VM każde wywołanie `@py.*` jest objęte blokiem `try ... except Exception as exc`. Wyjątek jest zamieniany na `Err(f"{type(exc).__name__}: {exc}")` **tylko wtedy, gdy miejsce wywołania ma kanał `Res`** — czyli przy `wrap_result=True` albo gdy typ zwrotny wpisu w manifeście to `Res`. Dla wpisu z `wrap_result=False` i typem zwrotnym `I` / `F` / `S` / ... zwrócenie `Err` wstrzyknęłoby wartość `Res` do slotu o innym typie statycznym, więc zamiast tego zgłaszany jest `VeriTokRuntimeError`.
- **Faza 2 zgłasza wyłącznie `VeriTokError`.** Błędy operatorów (`+` na niezgodnych wartościach `Obj`), przekroczenie limitu rekurencji Pythona i każdy inny nieprzewidziany wyjątek hosta są przepakowywane w `VeriTokRuntimeError` z zachowanym `__cause__`. Dzięki temu wołający (np. pętla samonaprawy LLM) zawsze odróżnia błąd programu od awarii środowiska.

---

## 7. Hierarchia wyjątków

Każdy wyjątek niesie, poza komunikatem, miejsce powstania (`function`, `line_label`, `source_line`, `raw`), ewentualną podpowiedź (`hint`) oraz dwie metody: `render()` (komunikat + linia źródłowa z daszkiem + podpowiedź) i `to_dict()` (payload `kind` / `phase` / `message` / `function` / `line` / `source_line` / `raw` / `hint`, do przetwarzania przez kod, bez parsowania prozy).

`StaticValidator.collect(program)` i `VeriTokInterpreter.diagnose(source)` zwracają **wszystkie** problemy fazy 1 w jednym przebiegu, zamiast przerywać na pierwszym. Jest to możliwe dzięki SSA: późniejsza linia zależy wyłącznie od **deklarowanego** typu rejestrów, które czyta, więc jedna błędna linia nie zatruwa reszty funkcji. Błędy składniowe są odtwarzane per instrukcja (linia dostaje zastępczą instrukcję o deklarowanym typie); problemy strukturalne — zepsuty nagłówek funkcji, brak `r` — pozostają fatalne i wracają same, bo odtwarzanie ich znaczyłoby wymyślanie programu, którego nikt nie napisał.

```text
VeriTokError
├── VeriTokValidationError          # Faza 1: błąd wykryty PRZED wykonaniem
│   ├── VeriTokSyntaxError          # Błąd składniowy
│   ├── LineNumberError             # Brak ciągłości numeracji linii SSA
│   ├── RegisterError               # Odwołanie do przyszłego/nieistniejącego rejestru
│   ├── TypeValidationError         # Niezgodność typów
│   ├── EffectViolationError        # Naruszenie kontraktu efektów (!p vs !io/!e/!st)
│   └── ManifestError               # Brak funkcji w manifeście API
│       └── SignatureHashError      # Błędny 4-znakowy hash (wykryta halucynacja)
└── VeriTokRuntimeError             # Faza 2: błąd wykonania VM (np. dzielenie przez 0, zły indeks bez T?)
    ├── TypeContractError           # Wartość w runtime przeczy deklarowanemu typowi (dynamiczna połowa `Obj`)
    └── ResourceLimitError          # Przekroczony budżet kroków, czasu lub głębokości wywołań
```

---

## 8. Kolejność wyliczania i limity wykonania

### 8.1. Instrukcje są wyliczane zachłannie

Instrukcje funkcji wykonują się **w kolejności, wszystkie, bezwarunkowo** — numer linii to pozycja w ciągu, nie etykieta skoku. VeriTok nie ma skoków ani pętli, a jedynymi leniwymi miejscami są:

- gałęzie `?` (`? cond a b` wylicza tylko wybraną gałąź),
- wartość domyślna `?df` (wyliczana tylko gdy `opt` to `~`).

Z tego wynika niekoczywista konsekwencja dla rekurencji: **warunek bazowy w osobnej linii nie zatrzyma wywołania rekurencyjnego**, bo linia z wywołaniem wykona się i tak. Ten program nigdy nie kończy się poprawnie (biegnie do `ResourceLimitError`):

```text
f0 (n:I) -> I !p
00: < n 2 : B !p
01: - n 1 : I !p
02: f0 01 : I !p          // wykona się ZAWSZE, zanim '?' cokolwiek wybierze
03: ? 00 n 02 : I !p
r 03
```

Rekurencja musi stać **wewnątrz leniwej gałęzi `?`**, jako podwyrażenie w nawiasach:

```text
f0 (n:I) -> I !p
00: < n 1 : B !p
01: - n 1 : I !p
02: ? 00 0 (+ n (f0 01)) : I !p
r 02
```

### 8.2. Budżety wykonania

`VeriTokVM` (i `VeriTokInterpreter`, który je przekazuje) przyjmuje cztery limity:

| Parametr | Domyślnie | Znaczenie |
| --- | --- | --- |
| `max_steps` | `5_000_000` | Liczba wyliczonych węzłów wyrażeń. `None` wyłącza limit. Przekroczenie → `ResourceLimitError`. |
| `max_seconds` | `None` | Budżet czasu (sprawdzany co 1024 kroki). |
| `max_call_depth` | `64` | Głębokość stosu wywołań funkcji VeriTok. |
| `check_types` | `True` | Weryfikacja deklarowanych typów w runtime (§3.2). |

Limit głębokości sam nie wystarcza: funkcja wywołująca się dwa razy w jednej gałęzi `?` rozgałęzia się wykładniczo, nie schodząc głębiej niż 64 ramki (`fib(24)` ≈ 2,1 mln kroków, `fib(32)` to już minuty). Dopiero budżet kroków czyni wykonanie wygenerowanego kodu **skończonym**, a nie tylko płytkim.
