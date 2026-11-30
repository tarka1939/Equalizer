# Przewodnik testów lokalnych (instalacja / włączenie / weryfikacja / wyłączenie / odinstalowanie)

*[English](../en/LOCAL_TEST_GUIDE.md) · Polski*

> **Zanim zrobisz cokolwiek z tego ręcznie:** dwa zautomatyzowane projekty
> testowe pokrywają teraz część tego, co ten przewodnik w przeciwnym razie
> sprawdza ręcznie — `Equalizer/tests/EqualizerRegistryUtilTests.vcxproj`
> (logika odczytu/zapisu rejestru, na roboczym kluczu `HKEY_CURRENT_USER`,
> bez uprawnień administratora) i `Equalizer/tests/EqualizerComExportsTests.vcxproj`
> (zachowanie `DllGetClassObject`/`DllCanUnloadNow`/fabryki klasy oraz
> `APOProcess()` wywoływane bezpośrednio z prawdziwymi buforami połączeń).
> Oba są w `Equalizer.sln`. **Nie** zastępują tego przewodnika — faktyczna
> rejestracja DLL (`DllRegisterServer`/`regsvr32`) i podpięcie jej do
> `FxProperties` prawdziwego urządzenia odtwarzającego nadal wymagają
> poniższych ręcznych kroków, bo potrzebują uprawnień administratora i
> zmieniają prawdziwy stan `HKEY_LOCAL_MACHINE` — ale uruchomienie najpierw
> testów automatycznych szybciej wyłapie zepsuty build, zanim przejdziesz
> całą procedurę. Co obejmuje każdy plik testowy, opisuje `ARCHITECTURE.md`
> §9.

Ten przewodnik służy do testowania APO `Equalizer.dll` na maszynie z Windows
przy minimum trwałych skutków.

> Założenia
> - 64-bitowy Windows (Win10/Win11)
> - Masz zbudowane **Release x64** `Equalizer.dll`
> - Skopiujesz je do: `C:\driver\Equalizer.dll`
> - CLSID APO: `{8E259F55-B32B-4FB8-8995-5965798B2C08}`

> [!IMPORTANT]
> **CLSID APO się zmienił.** Wcześniej był to ręcznie wpisany zastępnik
> `{12345678-9ABC-4DEF-8011-223344556677}`. Jeśli zarejestrowałeś na tej
> maszynie wcześniejszy build, wyrejestruj go ze **starym** GUID *przed*
> instalacją nowego — inaczej stare klucze `HKLM\SOFTWARE\Classes\CLSID\…` i
> katalogu APO zostają osierocone i nadal wskazują na DLL. W CMD z
> podniesionymi uprawnieniami:
>
> ```cmd
> reg delete "HKLM\SOFTWARE\Classes\CLSID\{12345678-9ABC-4DEF-8011-223344556677}" /f
> reg delete "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio\AudioEngine\AudioProcessingObjects\{12345678-9ABC-4DEF-8011-223344556677}" /f
> ```
>
> Wyczyść też wszelkie wartości `FxProperties` na urządzeniu odtwarzającym,
> które nadal odwołują się do starego GUID (zob. sekcję odinstalowania
> niżej), a potem uruchom ponownie komputer.

> [!IMPORTANT]
> **Wpis katalogu APO też się przeniósł.** Buildy sprzed poprawki
> `LIVE_TEST_PLAN.md` F15 zapisywały go do
> `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio\AudioEngine\AudioProcessingObjects\{CLSID}`
> (to właśnie usuwa drugi `reg delete` powyżej). Windows tego klucza ani nie
> tworzy, ani nie czyta, więc katalog nigdy nie wymieniał APO. Prawdziwy
> katalog to `HKLM\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects`
> (`HKCR\AudioEngine\…`), obok każdego innego APO na maszynie. Jeśli
> uruchomiłeś `regsvr32` na takim buildzie, usuń jego sierotę:
>
> ```cmd
> reg delete "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio\AudioEngine\AudioProcessingObjects\{8E259F55-B32B-4FB8-8995-5965798B2C08}" /f
> ```

---

## 0) Bezpieczeństwo: zrób kopie zapasowe, które da się przywrócić

Uruchom w **CMD z podniesionymi uprawnieniami**:

```cmd
mkdir C:\driver 2>NUL
reg export "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render" "C:\driver\mmdevices_render_backup.reg" /y
reg export "HKLM\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects" "C:\driver\apo_catalog_backup.reg" /y
reg export "HKLM\SOFTWARE\Classes\CLSID\{8E259F55-B32B-4FB8-8995-5965798B2C08}" "C:\driver\clsid_backup.reg" /y
```

Uwagi:
- Eksport CLSID może się nie udać, jeśli klucz jeszcze nie istnieje; to w
  porządku.

---

## 1) Instalacja (rejestracja COM + katalogu APO)

### 1.1 Skopiuj DLL
Skopiuj build **Release x64** do `C:\driver\Equalizer.dll`.

### 1.2 Zarejestruj
Uruchom w **CMD z podniesionymi uprawnieniami**:

```cmd
C:\Windows\System32\regsvr32.exe /u "C:\driver\Equalizer.dll"
C:\Windows\System32\regsvr32.exe "C:\driver\Equalizer.dll"
```

### 1.3 Sprawdź rejestrację COM
Uruchom w **PowerShell (administrator)**:

```powershell
$clsid = "{8E259F55-B32B-4FB8-8995-5965798B2C08}"
Get-ItemProperty "HKLM:\SOFTWARE\Classes\CLSID\$clsid\InprocServer32" | Select '(default)', ThreadingModel
```

Oczekiwane:
- `(default)` wskazuje na `C:\driver\Equalizer.dll`
- `ThreadingModel` to `Both`

### 1.4 Sprawdź rejestrację w katalogu APO
Uruchom w **PowerShell (administrator)**:

```powershell
$clsid = "{8E259F55-B32B-4FB8-8995-5965798B2C08}"
Get-ItemProperty "HKLM:\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects\$clsid" |
  Select FriendlyName, MajorVersion, MinorVersion, Flags, MaxInstances, NumAPOInterfaces, APOInterface0
```

Oczekuj tych samych dwunastu wartości, które ma każdy inny wpis w tym kluczu
(`FriendlyName` … `NumAPOInterfaces`, `APOInterface0`), wszystkich wziętych z
tego, co zgłasza `Equalizer::GetRegistrationProperties()`.

---

## 2) Włączenie na urządzeniu wyjściowym (efekty stream/mode)

### 2.1 Znajdź urządzenia odtwarzające
Uruchom w **PowerShell (administrator)**:

```powershell
$renderBase = "Registry::HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render"
Get-ChildItem $renderBase | ForEach-Object {
  $props = "Registry::$($_.Name)\Properties"
  $name = (Get-ItemProperty -Path $props -ErrorAction SilentlyContinue)."{b3f8fa53-0004-438e-9003-51a46e139bfc},6"
  [PSCustomObject]@{ RenderGuid = $_.PSChildName; FriendlyName = $name }
} | Format-Table -AutoSize
```

Wybierz `{GUID}`, który chcesz zmienić (aktywne wyjście).

### 2.2 Obejrzyj bieżące wartości FX
`set_fx.ps1` (§2.3) zapisuje cały klucz, zanim cokolwiek zmieni. Żeby
najpierw zobaczyć, co tam jest, w **PowerShell (administrator)** (podmień
GUID urządzenia):

```powershell
$ep = "{312a1cfb-cb49-4bbe-a050-6745dd210145}"
$fx = Get-Item "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render\$ep\FxProperties"
$fx.GetValueNames() | ForEach-Object { "{0} = {1}" -f $_, ((@($fx.GetValue($_)) | ForEach-Object { "$_" }) -join ' | ') }
```

`{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5` / `,6` / `,7` to przestarzałe APO
efektów stream / mode / endpoint, `,13` / `,14` / `,15` to złożone listy z
Windows 11. Wartości `{d3993a3f…}` to tryby przetwarzania, a nie APO.

### 2.3 Wskaż CLSID Equalizera jako efekt strumienia urządzenia
Klucz `FxProperties` urządzenia **odmawia zapisu wszystkim, łącznie z
SYSTEM** (`LIVE_TEST_PLAN.md` F16). PowerShell z podniesionymi uprawnieniami
dostaje "Requested registry access is not allowed", tak samo jak powłoka
SYSTEM (PsExec `-s`, zaplanowane zadanie SYSTEM) — i właśnie tu zatrzymały
się podejścia 3 i 7 z `REPORT_APO_INSTALL_ATTEMPTS.md`. Obejść to można na
dwa sposoby:

- przejąć własność klucza i przepisać jego ACL, co robi Device Selector z
  Equalizer APO — trwała zmiana klucza systemowego; albo
- otworzyć klucz z `REG_OPTION_BACKUP_RESTORE` z uprawnieniami
  `SeBackupPrivilege` i `SeRestorePrivilege`. Administratorzy z podniesionymi
  uprawnieniami mają oba, domyślnie wyłączone. To zostawia ACL w spokoju.

`vm/windows/set_fx.ps1` robi to drugie. W **PowerShell z podniesionymi
uprawnieniami**, z katalogu głównego repozytorium (podmień GUID urządzenia):

```powershell
$ep = "{312a1cfb-cb49-4bbe-a050-6745dd210145}"
.\vm\windows\set_fx.ps1 -Endpoint $ep -Variant sfx -Backup C:\driver\fxproperties-backup.clixml
```

Jego pierwsza zmiana zapisuje każdą wartość klucza (nazwę, rodzaj, surowe
dane) do `-Backup`; §4 przywraca je stamtąd. Zachowaj ten plik.

`-Variant sfx` ustawia tylko `PKEY_FX_StreamEffectClsid` (`{d04e05a6…},5`).
Tego układu używaj: w VM `eq-win` stosuje wkompilowaną krzywą jeden raz, z
dokładnością do 0,014 dB (`TEST_RESULTS.md`, przebieg 4).

Ten przewodnik ustawiał kiedyś na ten sam CLSID także
`PKEY_FX_ModeEffectClsid` (`,6`). Nie rób tego: silnik tworzy dwie instancje
mimo `u32MaxInstances = 1` w APO i krzywa jest stosowana **dwa razy**
(zmierzone przez `-Variant sfx_mfx`: zgadza się z podwojoną krzywą do
0,023 dB). `-Variant csfx` umieszcza zamiast tego CLSID na początku złożonej
listy Windows 11 `{d04e05a6…},13`; na urządzeniu, które nadal ma
przestarzałą wartość `,5`, silnik ją ignoruje, a APO nawet nie jest
ładowane.

`DisableProtectedAudioDG` nie miało w VM znaczenia: niepodpisane APO ładowało
się i przetwarzało przy wartości 0 i 1. Lista modułów audiodg pozostawała
jednak czytelna w obu przypadkach, więc ten gość nigdy nie uruchomił
chronionego audiodg; na maszynie, która to robi, ustaw wartość na 1 (robi to
instalator Equalizer APO), jak niżej, przed restartem audio. Wpuszcza to
niepodpisane DLL do audiodg i może zablokować odtwarzanie dźwięku chronionego
DRM, więc usuń to po zakończeniu testów (chyba że zainstalowany jest
Equalizer APO, który tego potrzebuje).

```powershell
New-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio' -Name DisableProtectedAudioDG -PropertyType DWord -Value 1 -Force
```

### 2.4 Zrestartuj silnik audio
Uruchom w **CMD z podniesionymi uprawnieniami**:

```cmd
net stop audiosrv
net start audiosrv
```

---

## 3) Sprawdź, czy faktycznie jest załadowane i aktywne

### 3.1 Sprawdź audiodg i załadowane moduły
Uruchom w **PowerShell (administrator)**:

```powershell
Get-Process audiodg -ErrorAction SilentlyContinue | Select Id, ProcessName
(Get-Process audiodg -ErrorAction SilentlyContinue).Modules |
  Where-Object { $_.ModuleName -ieq 'Equalizer.dll' } |
  Select FileName
```
**Załadowane to nie to samo co przetwarzające.** Przed poprawką
`LIVE_TEST_PLAN.md` F17 audiodg ładował tu `Equalizer.dll`, a potem
obsługiwał urządzenie bez niego, bo fabryka klasy odmawiała agregacji COM.
Zmierz wyjście (L4 albo `CurveGen/tools/loopback.py --expect`) lub przeczytaj
poniższy ślad.

### 3.2 Sprawdź ślad w pliku (jeśli zbudowano ze śledzeniem)
Build ze zdefiniowanym `EQUALIZER_ENABLE_FILE_LOG` (dla MSBuild ustaw przed
budowaniem zmienną środowiskową `CL=/DEQUALIZER_ENABLE_FILE_LOG`) zapisuje
każdą aktywację, `QueryInterface` i wywołanie APO, wraz z wynikiem, do:
- `C:\driver\eq_apo.txt`

audiodg działa jako LocalService z tokenem o ograniczonym zapisie, więc
domyślnie nie może ani utworzyć tego pliku, ani do niego pisać. Utwórz go
najpierw i nadaj prawa modyfikacji grupie Everyone i SID-owi ograniczonego
zapisu:

```powershell
New-Item -ItemType File C:\driver\eq_apo.txt -Force | Out-Null
icacls C:\driver\eq_apo.txt /grant '*S-1-1-0:(M)' '*S-1-5-33:(M)' '*S-1-5-19:(M)'
```

Działające APO zapisuje kolejno: zagregowane `CreateInstance` dla
`IID_IUnknown`, `QueryInterface` dla interfejsów APO, `Initialize`,
`IsInputFormatSupported`, `LockForProcess` i pierwsze `APOProcess`. Plik jest
w UTF-16; sprawdź go:

```powershell
Get-Content "C:\driver\eq_apo.txt" -Encoding Unicode -ErrorAction SilentlyContinue
```

---

## 4) Wyłączenie (przywrócenie poprzednich ustawień)

W **PowerShell z podniesionymi uprawnieniami**, z katalogu głównego
repozytorium, z tym samym urządzeniem i plikiem kopii co w §2.3:

```powershell
.\vm\windows\set_fx.ps1 -Endpoint $ep -Variant restore -Backup C:\driver\fxproperties-backup.clixml
```

Usuwa wartości, których nie było w kopii, i zapisuje z powrotem każdą
zachowaną wartość z niezmienionym rodzajem i danymi. Potem zrestartuj audio:

```cmd
net stop audiosrv
net start audiosrv
```

---

## 5) Odinstalowanie (czyste usunięcie)

### 5.1 Wyrejestruj
Uruchom w **CMD z podniesionymi uprawnieniami**:

```cmd
C:\Windows\System32\regsvr32.exe /u "C:\driver\Equalizer.dll"
```

### 5.2 Przywróć kopie rejestru (opcjonalnie)
Uruchom w **CMD z podniesionymi uprawnieniami**. Import
`mmdevices_render_backup.reg` nie może zapisać kluczy `FxProperties` urządzeń
(ten sam ACL co w §2.3) i zgłasza dla nich odmowę dostępu; te przywraca §4.

```cmd
reg import "C:\driver\mmdevices_render_backup.reg"
reg import "C:\driver\apo_catalog_backup.reg"
```

Zrestartuj audio:

```cmd
net stop audiosrv
net start audiosrv
```

### 5.3 Usuń DLL (opcjonalnie)
```cmd
del "C:\driver\Equalizer.dll"
```

---

## Inna opcja instalacji: przez INF (tylko testowo)

Jeśli bezpośrednie edycje `...\\MMDevices\\Audio\\Render\\{...}\\FxProperties`
są blokowane (odmowa dostępu), możesz spróbować instalacji przez testowy INF z
tego repozytorium: `installer/EqualizerTest.inf`.

### A) Przygotuj INF
1. Skopiuj zbudowany `Equalizer.dll` do tego samego katalogu co INF (np.
   `C:\driver\eqinf`).
2. Otwórz `EqualizerTest.inf` i zastąp:
   - `{REPLACE-WITH-ENDPOINT-GUID}` GUID-em docelowego urządzenia
     odtwarzającego.

### B) Zainstaluj
Uruchom w **CMD z podniesionymi uprawnieniami**:

```cmd
rundll32.exe setupapi.dll,InstallHinfSection DefaultInstall 132 C:\driver\eqinf\EqualizerTest.inf
```

### C) Odinstaluj
Uruchom w **CMD z podniesionymi uprawnieniami**:

```cmd
rundll32.exe setupapi.dll,InstallHinfSection DefaultUninstall 132 C:\driver\eqinf\EqualizerTest.inf
```

### D) Logi, jeśli instalacja się nie uda
Sprawdź:
- `C:\Windows\INF\setupapi.dev.log`

## Inna opcja instalacji: INF rozszerzenia urządzenia Realtek (tylko testowo)

Jeśli chcesz, żeby pakiet był powiązany z urządzeniem (większa szansa na
Win11), użyj:
- `installer/EqualizerRealtekExtension.inf`

### A) Przygotuj
1. Skopiuj zbudowany `Equalizer.dll` obok INF (np. `C:\driver\eqext`).
2. Skopiuj `installer/EqualizerRealtekExtension.inf` do tego samego folderu.
3. Edytuj INF i zastąp:
   - `{REPLACE-WITH-ENDPOINT-GUID}` GUID-em urządzenia odtwarzającego Realtek.

### B) Zainstaluj (powiązane z urządzeniem)
Uruchom w **CMD z podniesionymi uprawnieniami**:

```cmd
pnputil /add-driver C:\driver\eqext\EqualizerRealtekExtension.inf /install
```

### C) Odinstaluj
Wypisz zainstalowane pakiety sterowników i usuń ten, który odpowiada Twojemu
INF:

```cmd
pnputil /enum-drivers
```

Potem:

```cmd
pnputil /delete-driver oemXX.inf /uninstall /force
```

(Zastąp `oemXX.inf` opublikowaną nazwą wypisaną przez `/enum-drivers`.)

Opcjonalne ręczne sprzątanie przez sekcję INF:

```cmd
rundll32.exe setupapi.dll,InstallHinfSection DefaultUninstall 132 C:\driver\eqext\EqualizerRealtekExtension.inf
```
