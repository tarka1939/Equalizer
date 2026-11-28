# Raport z prób instalacji APO (Win11 + stos Realtek UAPO)

*[English](../en/REPORT_APO_INSTALL_ATTEMPTS.md) · Polski*

## Cel
Zaimplementować własny 10-pasmowy equalizer jako Windows Audio Processing
Object (APO) i zainstalować go tak, żeby przetwarzał dźwięk w całym systemie
bez narzędzi do obróbki dźwięku od firm trzecich.

## Środowisko
- System: Windows 11 (maszyna fizyczna)
- Zaangażowany stos audio:
  - Realtek UAPO: `RltkAPOU642.dll` (ładowany przez `audiodg.exe`)
  - Nahimic APO: `NahimicAPO4.dll` (ładowany przez `audiodg.exe`)
- Zabezpieczenia i funkcje napotkane w trakcie pracy:
  - Secure Boot najpierw włączony, później wyłączony
  - Obecne oznaki zabezpieczeń opartych na wirtualizacji (wcześniej
    zaobserwowana usługa DeviceGuard `{2}`)
  - Egzekwowanie ACL rejestru na kluczach efektów urządzenia (zapisy
    blokowane nawet jako SYSTEM)

## Zebrane dowody
- Lista modułów `audiodg.exe` pokazała, że ładowane są APO producenta
  (Realtek UAPO i Nahimic APO).
- Plik śladu (`C:\driver\eq_apo.txt`), służący do wykrywania prób aktywacji
  COM, nie powstał podczas odtwarzania → silnik audio nie próbował utworzyć
  instancji własnego APO.
- `FxProperties` urządzenia zawierało dodatkowe właściwości list i trybów
  poza `StreamEffectClsid`/`ModeEffectClsid`:
  - `{d3993a3f-99c2-4402-b5ec-a92a0367664b},5/6/7/11/12` były listami
    `MultiString` z istniejącym CLSID.
  - Obecnych było kilka grup GUID związanych z trybami (np.
    `{670173E3-78CF-11E5-A837-0800200C9A66}`), co wskazuje na bardziej
    złożony model łańcucha efektów.

## Podejście 1 — rejestracja COM i rejestracja w katalogu APO
### Co zrobiono
- Zarejestrowano DLL jako serwer COM w procesie (`regsvr32`), co tworzy:
  - `HKLM\SOFTWARE\Classes\CLSID\{APO-CLSID}\InprocServer32`
- Zarejestrowano APO w katalogu silnika audio:
  - `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio\AudioEngine\AudioProcessingObjects\{APO-CLSID}`

> **Późniejsze ustalenie (`LIVE_TEST_PLAN.md` F15):** to nie jest katalog
> silnika audio. Windows tego klucza ani nie tworzy, ani nie czyta; katalog
> to `HKLM\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects`
> (`HKCR\AudioEngine\…`), gdzie wymienione jest każde inne APO na maszynie.
> `DllRegisterServer` pisał w złe miejsce i zapisywał tylko 5 z 12 wartości,
> które ma wpis, więc każda poniższa próba odbywała się bez APO w katalogu.
> Naprawione w `Equalizer/ComExports.cpp` / `RegistryUtil.cpp`.

### Oczekiwanie
Gdy łańcuch urządzenia się do niego odwoła, `audiodg.exe` powinien załadować
DLL i utworzyć instancję APO.

### Wynik
- Rejestracja się powiodła.
- APO nie zostało utworzone podczas odtwarzania.

### Dlaczego nie zadziałało
Na Win11 ze stosami UAPO producenta samo bycie zarejestrowanym APO nie
wystarcza. Łańcuch urządzenia musi je przyjąć i się do niego odwołać
mechanizmem, którego używa stos sterownika.

## Podejście 2 — ustawienie CLSID efektów Stream/Mode urządzenia przez `FxProperties` w MMDevices
### Co zrobiono
Próbowano ustawić właściwości urządzenia:
- `{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5` (StreamEffectClsid)
- `{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},6` (ModeEffectClsid)
pod:
- `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render\{endpoint}\FxProperties`

### Oczekiwanie
Silnik audio załaduje własne APO dla tego urządzenia.

### Wynik
Zaobserwowano dwie przeszkody:
- Część zapisów do rejestru była blokowana z odmową dostępu („Requested
  registry access is not allowed”).
- Gdy wartości udało się ustawić (przez instalację z INF), `audiodg.exe` i
  tak nie ładował własnej DLL.

### Dlaczego nie zadziałało
Łańcuch producenta (Realtek UAPO + Nahimic) wydaje się budować i oceniać
efekty na podstawie innych właściwości i list trybów. Silnik nie próbował
aktywacji COM nawet wtedy, gdy `StreamEffectClsid`/`ModeEffectClsid`
wskazywały na własny CLSID.

## Podejście 3 — podniesienie do SYSTEM, żeby obejść ACL rejestru
### Co zrobiono
- Uruchomiono PowerShell jako SYSTEM przez PsExec z Sysinternals
  (`psexec -i -s`).
- Ponowiono edycje rejestru jako SYSTEM.

### Oczekiwanie
SYSTEM będzie mógł modyfikować klucze łańcucha efektów urządzenia.

### Wynik
Zapisy do odpowiednich właściwości łańcucha urządzenia nadal były blokowane.

### Dlaczego nie zadziałało
Odpowiednie części konfiguracji urządzenia są chronione silniejszymi ACL lub
politykami (prawdopodobnie deskryptorami bezpieczeństwa zdefiniowanymi przez
sterownik). To nie jest prosty problem uprawnień UAC/administratora.

> **Późniejsze ustalenie (`LIVE_TEST_PLAN.md` F16):** potwierdzone w VM
> `eq-win`: ACL klucza `FxProperties` odmawia zapisu także SYSTEM-owi. Żeby
> to obejść, nie trzeba jednak przejmować własności ani zmieniać ACL: klucz
> otwarty z `REG_OPTION_BACKUP_RESTORE` z uprawnieniami `SeBackupPrivilege` i
> `SeRestorePrivilege`, które mają administratorzy z podniesionymi
> uprawnieniami, przyjmuje zapisy. Robi to `vm/windows/set_fx.ps1`, z pełną
> kopią i przywróceniem. Z APO w katalogu (F15) i ustawionym w ten sposób
> `{d04e05a6…},5` `audiodg` załadował `Equalizer.dll` w VM. Nie mówi to
> jeszcze nic o łańcuchu producenta na pierwotnej maszynie (druga przeszkoda
> z podejścia 2).
>
> **I trzecia przeszkoda, w samym APO (`LIVE_TEST_PLAN.md` F17):** nawet
> załadowane, nigdy nie przetwarzało. audiodg tworzy każde APO przez agregację
> COM, a fabryka klasy `Equalizer` jej odmawiała (`CLASS_E_NOAGGREGATION`,
> `0x80040110`), więc silnik obsługiwał urządzenie bez niego. Każde podejście
> z tego raportu też by się tu zatrzymało, nawet po poprawieniu rejestru.
> Naprawione; w VM APO stosuje teraz swoją krzywą z dokładnością do
> 0,014 dB (`TEST_RESULTS.md`, przebieg 4).

## Podejście 4 — testowy INF przez `InstallHinfSection` (kopiowanie + rejestracja + ustawienie urządzenia)
### Co zrobiono
- Utworzono testowy INF `installer/EqualizerTest.inf`, który:
  - kopiuje `Equalizer.dll`
  - wywołuje rejestrację COM przez `RegisterDlls`
  - zapisuje wartości `FxProperties` urządzenia
- Zainstalowano przez:
  - `rundll32 setupapi.dll,InstallHinfSection ...`

### Oczekiwanie
Zautomatyzować konfigurację rejestru i COM.

### Wynik
- Akcje instalacji się wykonały (kopiowanie pliku / rejestracja COM /
  wartości obecne).
- `audiodg.exe` nadal nie ładował APO.

### Dlaczego nie zadziałało
Problemem nie była metoda instalacji, tylko to, że aktywny stos sterownika
nie traktował nadpisanych wpisów jako źródła do utworzenia instancji.

## Podejście 5 — próba instalacji powiązanej z urządzeniem Realtek przez `pnputil`
### Co zrobiono
- Utworzono INF celujący w identyfikator sprzętu Realtek i spróbowano:
  - `pnputil /add-driver ... /install`

### Wynik
- `pnputil` zakończył się ogólnymi błędami INF.
- SetupAPI i `infverif` pokazały, że INF nie jest poprawnym pakietem
  sterownika rozszerzenia.

### Dlaczego nie zadziałało
Poprawny Extension INF na Win10/11 musi spełniać ścisłe reguły:
- Musi deklarować `ExtensionId` i zwykle `PnpLockdown=1`.
- Musi mieć zakres urządzenia (`HKR`), a nie zapisywać dowolnych kluczy
  `HKLM\...\MMDevices`.
- Nie może używać przestarzałych dyrektyw takich jak
  `RegisterDlls`/`UnregisterDlls`.
- Musi przestrzegać ograniczeń pakowania i izolacji.

## Podejście 6 — zbudowanie zgodnego szkieletu Extension INF (zainstalowany pomyślnie)
### Co zrobiono
- Zastąpiono poprzedni INF zgodnym szkieletem Extension INF:
  - Dodano `ExtensionId`, `PnpLockdown`, `CatalogFile`.
  - Ograniczono modyfikacje rejestru do `HKR`.
  - Wygenerowano i podpisano `.cat` dla pakietu.
  - Zainstalowano pomyślnie przez `pnputil`.

### Wynik
- Pakiet zainstalował się poprawnie jako rozszerzenie urządzenia.
- Przetwarzanie dźwięku pozostało bez zmian.

### Dlaczego nie włączyło przetwarzania
Zgodny Extension INF nie może bezpośrednio:
- zapisywać kluczy łańcucha efektów `MMDevices` urządzenia,
- wykonywać samorejestracji COM (`RegisterDlls`),
- ani nadpisywać list efektów producenta.

Potwierdziło to więc ścieżkę pakowania sterownika rozszerzenia, ale nie
wstrzyknęło (i nie może wstrzyknąć) własnego APO do łańcucha kontrolowanego
przez producenta.

## Podejście 7 — próba dopisania do właściwości list efektów producenta
### Co próbowano
- Zidentyfikowano listy `MultiString` pod:
  - `{d3993a3f-99c2-4402-b5ec-a92a0367664b},5/6/7/11/12`
- Planowano dopisać do tych list własny CLSID.

### Wynik
- Zapisy do rejestru były blokowane („Requested registry access is not
  allowed”) nawet jako SYSTEM.

### Dlaczego nie zadziałało
Te właściwości list też są chronione, co uniemożliwia wstawienie do łańcucha
przez edycję rejestru.

> **Późniejsze ustalenie:** ochrona to ten sam ACL `FxProperties` co w
> podejściu 3, a `set_fx.ps1` go obchodzi (F16). Zauważ też, że
> `{d3993a3f…},5/6/7` przechowują *tryby przetwarzania*, a nie APO
> (`AUDIO_SIGNALPROCESSINGMODE_DEFAULT` to `{C18E2F7E…}`); złożone listy APO
> to `{d04e05a6…},13/14/15` (`LIVE_TEST_PLAN.md` F5).

## Wniosek: ocena wykonalności
Praca ustaliła, że:
- Aktywny łańcuch audio maszyny jest kontrolowany przez producenta
  (Realtek UAPO + Nahimic).
- Konfiguracja łańcucha efektów urządzenia jest chroniona tak, że nie da się
  jej zmienić edycją rejestru, nawet jako SYSTEM.
- Reguły pakowania sterowników rozszerzeń w Win11 nie pozwalają użyć
  zgodnego Extension INF do wymaganych zmian łańcucha i COM.

### Dlaczego natywne, ogólnosystemowe wstawienie APO nie było wykonalne w rozsądnym zakresie
Osiągnięcie pierwotnego celu wymagałoby integracji na poziomie producenta:
- zaimplementowania oficjalnego modelu Audio Effects Discovery z Win11 dla
  konkretnego stosu sterownika,
- spakowania i podpisania z właściwą rejestracją w zakresie urządzenia,
- i być może użycia nieudokumentowanych lub dostępnych tylko dla producenta
  interfejsów (np. API Realtek UAPO).

To nieproporcjonalne do początkowego zakresu projektu (napisanie własnej DLL
APO), bo przesuwa wysiłek z implementacji DSP/APO na integrację ze
sterownikiem producenta i zgodność z platformą audio Windows.

## Artefakty w tym repozytorium związane z próbami
- `LOCAL_TEST_GUIDE.md` — zestaw poleceń instalacji, testowania i
  odinstalowania używany podczas eksperymentów.
- `installer/EqualizerTest.inf` — testowy INF, który kopiuje, rejestruje i
  ustawia właściwości urządzenia.
- `installer/EqualizerRealtekExtension.inf` — zgodny szkielet Extension INF
  (znacznik pakietu powiązanego z urządzeniem).
