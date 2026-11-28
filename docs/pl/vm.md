# Testowe maszyny wirtualne

*[English](../en/vm.md) · Polski*

Dwie jednorazowe maszyny VirtualBox, na których działają te części
[`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md), które nie powinny dotykać
konfiguracji audio komputera deweloperskiego. Każde uruchomienie zaczyna się
od tego samego snapshotu, więc wynik nigdy nie zależy od tego, co zostawiło
wcześniejsze uruchomienie (albo człowiek).

| VM | Gość | Co uruchamia | Fazy planu |
|---|---|---|---|
| `eq-linux` | obraz chmurowy Ubuntu 24.04, PipeWire 1.0, bez sprzętu audio | pierwsza kompilacja `pipewire_backend.cpp`, ctest, pytest CurveGen, build GUI, demon w działającym grafie PipeWire | L1, L5 |
| `eq-win` | Windows 11 (nieaktywowany), VirtualBox HDA na sterowniku hosta *null* | pytest CurveGen, Equalizer APO stosujący krzywe CurveGen, repozytoryjny `Equalizer.dll` w `audiodg.exe` | L2.1–L2.4, L4 |

Żadna z maszyn nie odtwarza niczego przez głośniki hosta. Obie mierzą
cyfrowo: test linuksowy nagrywa porty wyjściowe demona wewnątrz grafu
PipeWire; test windowsowy nagrywa loopback WASAPI urządzenia (miks silnika
*po* APO). Nie ma mikrofonu, pomieszczenia ani szumu tła, więc progi
zaliczenia są ciasne (0,05 dB na Linuksie, 0,25 dB na Windows).

## Wymagania hosta

- VirtualBox 7.x (testowany 7.2.8). Nic więcej: skrypty używają tylko
  biblioteki standardowej Pythona, VBoxManage i klienta OpenSSH dostarczanego
  z Windows.
- Wolne miejsce pod `--base` (domyślnie `D:/VMs`): ok. 12 GB na zbudowanie
  `eq-linux` i 6 GB na uruchomienie; ok. 45 GB na zbudowanie `eq-win` i
  10 GB na uruchomienie. Skrypty sprawdzają to przed startem. **Pełny dysk
  hosta nie wywala gościa — VirtualBox *wstrzymuje* VM**, więc SSH i
  guestcontrol po prostu przekraczają czas; skrypty rozpoznają teraz ten stan
  i wypisują przyczynę z VBox.log. Pilnuj też pliku stronicowania hosta: na
  komputerze deweloperskim leży na `D:` z zakresem 8–32 GB i urósł do
  30,9 GB podczas działania VM.
- **Hosty z Hyper-V są wolne.** Gdy Hyper-V jest aktywny (WSL2, VBS,
  integralność pamięci), VirtualBox działa przez Windows Hypervisor Platform
  (`NEM` w `VBox.log`). Działa, ale gość linuksowy z 4 vCPU zgłaszał
  zawieszenia RCU, więc `eq-linux` domyślnie ma jeden vCPU. Instalacja
  Windows trwa ponad godzinę. Wyłączenie Hyper-V przyspieszyłoby obie, ale to
  ustawienie bezpieczeństwa hosta i te skrypty nigdy go nie zmieniają.
- **Pod Hyper-V ciepły reset może zawiesić gościa EFI z 2 vCPU.** Gdy Windows
  sam się restartuje (Setup robi to kilka razy; `shutdown /r` też),
  firmware potrafi stanąć zaraz po załadowaniu `PciHostBridgeDxe.efi`, nigdy
  nie dojść do menedżera rozruchu (`BdsDxe.efi`) i kręcić jednym rdzeniem
  hosta przy czarnym ekranie (`VBoxManage controlvm … screenshotpng` kończy
  się błędem "invalid size"). Zdarza się to sporadycznie: przy pierwszym
  budowaniu zawiesił się pierwszy restart Setupu i `controlvm reset`, a drugi
  restart Setupu przeszedł. Zimne starty nigdy się nie zawiesiły, więc
  `Guest.reboot()` to wyłączenie plus `startvm`. Podczas Setupu i wewnątrz
  `Guest.wait_ready()` funkcja `vbox.recover_hung_reset()` wykrywa
  zawieszenie w `VBox.log` i wyłącza i włącza VM.
- **Host potrafi zamrozić całą VM na minuty.** Na komputerze deweloperskim
  `eq-win` stanęła trzy razy jednego wieczoru: na 10 s, 553 s i 863 s. Hostowi
  brakowało wtedy pamięci (31 GB, VM WSL2 trzymała 5,7 GB, wolne poniżej
  2 GB, 3 GB zapasu commit) i nie usypiał, więc prawdopodobną przyczyną jest
  presja pamięci, choć nie jest to udowodnione. W tym czasie w gościu nic nie
  działa, więc krok trwa po prostu tyle dłużej, a trwający pomiar jest
  zepsuty. `VBox.log` pokazuje to jako `TM: Giving up catch-up attempt at a
  … ns lag`, a po nim `vmmDevHeartbeatFlatlinedTimer: Guest seems to be
  unresponsive. Last heartbeat received N seconds ago`, po czym gość
  resetuje swój port AHCI. `loopback.py` odrzuca nagranie, którego
  przechwytywanie stanęło, a zgodność dwóch nagrań wyłapuje resztę, więc
  zamrożenie kosztuje czas, a nie błędny werdykt. Zamknięcie innych VM
  (łącznie z WSL) przed uruchomieniem temu zapobiega; te skrypty nigdy nie
  robią tego za Ciebie. `run_tests.py` odmawia uruchomienia VM Windows przy
  mniej niż 6,5 GB wolnej pamięci RAM lub commit. Pod tą samą presją gość
  zawiesił się też na dobre (`LIVE_TEST_PLAN.md` F21): sześć minut po
  rozruchu jego heartbeat ustał i żaden vCPU już się nie poruszył, przy
  3,3 GB wolnej pamięci hosta. Z tego wyprowadza tylko `VBoxManage controlvm
  eq-win poweroff`. Jego procesy `VBoxHeadless` zostały potem w pamięci,
  bezczynne i trzymające 4 GB gościa, a następny `startvm` się nie udał
  ("The VM session was closed before any attempt to power it on");
  `vbox.power_off()` kończy teraz pozostałe procesy VM po twardym
  wyłączeniu.

- **Host, który usypia, wstrzymuje VM.** Podczas jednego uruchomienia
  `eq-win` komputer deweloperski spał prawie pięć godzin; trwający krok
  zakończył się potem przekroczeniem czasu guestcontrol, zanim zdążył cofnąć
  swoje zmiany w rejestrze (`LIVE_TEST_PLAN.md` F18). Skrypty proszą teraz
  Windows, żeby nie usypiał z bezczynności, gdy działają — tak samo jak robi
  to odtwarzacz multimediów; nie zmienia to żadnego ustawienia i kończy się
  razem ze skryptem. Zamknięta pokrywa albo ręczne uśpienie nadal usypia.

## Obrazy (poza gitem)

| Plik | Skąd | Weryfikacja |
|---|---|---|
| `ubuntu-24.04-server-cloudimg-amd64.vmdk` | cloud-images.ubuntu.com/releases/24.04/release/ | `SHA256SUMS` z tego samego folderu |
| `Win11_*_English_x64.iso` | microsoft.com/software-download/windows11 | SHA-256 podany na stronie pobierania |
| `win-setup/python-3.12.10-amd64.exe` | python.org | Authenticode: Python Software Foundation |
| `win-setup/vc_redist.x64.exe` | aka.ms/vs/17/release/vc_redist.x64.exe | Authenticode: Microsoft |
| `win-setup/EqualizerAPO-x64-1.4.2.exe` | sourceforge.net/projects/equalizerapo | niepodpisany przez autora; MD5 `410aab9749ae4673b950bc29a4eb226f` według listy plików SourceForge |

## Jednorazowe budowanie

```bash
python vm/linux/create_vm.py --image D:/VMs/images/ubuntu-24.04-server-cloudimg-amd64.vmdk
```

```bash
python vm/windows/create_vm.py --iso D:/VMs/images/Win11_26H2_English_x64.iso --setup D:/VMs/images/win-setup
```

Każde kończy się wykonaniem snapshotu o nazwie `provisioned`. Przebuduj z
`--recreate`. Jeśli budowanie Windows zostanie przerwane po rozpoczęciu
instalacji, uruchom to samo polecenie z `--resume`; provisioning można
bezpiecznie powtarzać.

## Uruchamianie

```bash
python vm/linux/run_tests.py --worktree
```

```bash
python vm/windows/run_tests.py --worktree
```

`--worktree` testuje też niezacommitowane zmiany (tymczasowy obiekt commitu;
żadna gałąź, indeks ani stash nie są dotykane); bez tej opcji testowany jest
`HEAD`. Uruchomienie Windows wysyła `Equalizer/x64/Release/Equalizer.dll`,
więc najpierw zbuduj go z tego samego drzewa (`Equalizer.vcxproj`,
Release|x64). Wyniki trafiają do `D:/VMs/results/{linux,windows}-<znacznik
czasu>/` z plikiem `summary.tsv`, jednym logiem na krok i `commit.txt`.

## Jak to działa

- **Linux:** źródło danych NoCloud dla cloud-init serwuje jednorazowy serwer
  HTTP na `127.0.0.1` hosta, widoczny z gościa jako `10.0.2.2`. VirtualBox 7
  domyślnie to blokuje; `--nat-localhostreachable1 on` to przywraca, a bez
  tego gość po cichu startuje z `DataSourceNone` (bez użytkownika, bez SSH).
  Logowanie jest wyłącznie kluczem, przez przekierowanie NAT na
  `127.0.0.1:2222`. Kod trafia do gościa jako git bundle jednego commitu.
  `pw_live_test.py` steruje demonem przez dwa klienty JACK
  (`pipewire-jack`) taktowane atrapowym sterownikiem PipeWire. Te klienty to
  Python na jednym vCPU i czasem gubią cykl grafu; nagranie, które go
  zgubiło, jest wykrywane z ich czasów ramek i powtarzane, a liczba powtórzeń
  jest raportowana jako `rig_retakes` (`LIVE_TEST_PLAN.md` F11). Scenariusz,
  który mimo to się nie powiedzie, zachowuje to, co odtworzył i nagrał, w
  `live/<id>-fail.npz`.
- **Windows:** `VBoxManage unattended install` z wygenerowanym hasłem
  trzymanym w `<folder VM>/guest-password.txt` (przekazywanym do VBoxManage
  tylko jako plik). Krok poinstalacyjny kończy się wyłączeniem: instalowane
  przez niego Guest Additions zostawiają `VBoxService` zatrzymany do
  następnego rozruchu (kod wyjścia 1077), a bez niego host nie widzi gościa i
  nie może się z nim połączyć.
  Polecenia idą przez Guest Additions (`guestcontrol`), które uruchamia je w
  sesji 0; `as_task.ps1` ponownie uruchamia jako zaplanowane zadanie
  wszystko, co potrzebuje pulpitu albo LocalSystem. Device Selector z
  Equalizer APO nie ma wiersza poleceń, więc `eqapo_attach.ps1` znajduje
  wiersz urządzenia przez UI Automation i zaznacza go prawdziwym kliknięciem
  myszy, jak zrobiłby to użytkownik. Własne `Toggle()` z UIA tam nie działa:
  na komórce widoku elementów Qt przełącza zaznaczenie wiersza, a nie pole
  wyboru. Device Selector musi być uruchamiany ze swojego folderu
  instalacyjnego: wtyczki Qt znajduje przez względną ścieżkę `qt`.
  Repozytoryjne APO instaluje `set_fx.ps1`. Klucz `FxProperties` urządzenia
  odmawia zapisu nawet SYSTEM-owi, więc skrypt otwiera go z
  `REG_OPTION_BACKUP_RESTORE` z uprawnieniami kopii zapasowej i
  przywracania, najpierw zapisuje każdą wartość i przywraca je po każdym
  wariancie (`LIVE_TEST_PLAN.md` F16). Wariant, który nie może przywrócić
  wartości, kończy się kodem 3, a `run_tests.py` pomija resztę zestawu — tak
  samo jak wtedy, gdy zawiedzie sam guestcontrol (kod wyjścia poniżej 32), a
  wariant mógł niczego nie przywrócić. W pozostałych przypadkach jeden
  nieudany pomiar nie pomija następnego: każdy zostawia VM w stanie, w jakim
  ją zastał.
  Uruchomienie testów nie potrzebuje sieci. `provision.ps1` umieszcza backend
  budowania CurveGen (setuptools, wheel) w venv, a każde uruchomienie
  instaluje CurveGen z `--no-build-isolation`. Wcześniej pip pobierał
  setuptools z PyPI przy każdym uruchomieniu, a w tym gościu pip zawiesił się
  trzy razy, raz na cały 30-minutowy limit kroku testowego. Jedyne
  zawieszenie złapane z `pip -v` zaczęło się od tego, że sprawdzanie TLS
  pipa przez API certyfikatów Windows (`truststore`) zgłosiło `access
  violation writing 0x…48`; ponowna próba po nim nigdy nie wróciła.
  `provision.ps1` ustawia `PIP_USE_DEPRECATED=legacy-certs`, więc pip używa
  zamiast tego dołączonej listy CA.
  Pomiary to `CurveGen/tools/loopback.py`, jak na prawdziwej maszynie. Z
  domyślnymi 10-milisekundowymi buforami soundcard nagrania wracały w tej VM
  z ciszą wklejoną w sweep, więc teraz używa buforów na całe nagranie,
  sprawdza każde nagranie i powtarza złe; krok, którego log mówi `RIG
  FAILURE` (kod 2), niczego nie zmierzył (`LIVE_TEST_PLAN.md` F13). Sam
  `python.exe` też co jakiś czas padał (`0xC000070A` w `ntdll.dll`, mniej
  więcej co ósme nagranie, nic nie wypisując), więc `guest_tests.ps1`
  uruchamia go bez buforowania i powtarza, gdy kończy się kodem innym niż 0,
  1 lub 2 (F19). Gość jest ogólnie wolny: PowerShell potrafi startować ponad
  minutę. `as_task.ps1` restartuje zaplanowane zadanie, które po dwóch
  minutach nie ma procesu, i zapisuje to w logu kroku.
