# Praca dyplomowa (projekt inżynierski)

„Systemowy korektor charakterystyki amplitudowej z akustycznym sprzężeniem
zwrotnym” - tekst pracy w Markdown (Pandoc), z którego powstają jednocześnie
`build/praca.docx` (Word) i `build/praca.pdf` (LaTeX/XeTeX). Format według
szablonu PG (ZR 22/2018, zał. 3): A4, marginesy 2,5/2,5/3,5/2,5 cm, Arial 10 pt,
interlinia 1,5, numeracja „1.”, „2.1.”.

## Budowanie

Wymagane: Pandoc 3.x, Tectonic (LaTeX), Python z `python-docx`
(`pip install python-docx`).

```powershell
winget install JohnMacFarlane.Pandoc
.\build.ps1             # docx + pdf
.\build.ps1 -Figures    # najpierw odtwarza rysunki (venv repo + Edge)
.\build.ps1 -DocxOnly   # albo -PdfOnly
```

Po otwarciu `praca.docx` w Wordzie: prawy klik na spisie treści → „Aktualizuj
pole” (spis jest polem, Pandoc go nie wypełnia).

## Struktura

| Ścieżka | Zawartość |
|---|---|
| `chapters/*.md` | rozdziały, w kolejności nazw plików |
| `metadata.yaml` | język, czcionka, marginesy, bibliografia |
| `bibliografia.bib`, `styles/pg.csl` | źródła i numeryczny styl cytowań PG |
| `styles/reference.docx` | style Worda (`make_reference_docx.py` go odtwarza) |
| `styles/postprocess_docx.py` | strona tytułowa, pusta strona 2, numeracja stron, tabele |
| `styles/pg-header.tex`, `pg-before.tex` | odpowiednik dla LaTeX-a |
| `styles/eqnum.lua` | numeruje wzory `$$ ... $$` jako (rozdział.numer); etykieta `\label{eq:nazwa}` we wzorze, odwołanie `[@eq:nazwa]` w tekście |
| `figures/make_figures.py` | wykresy liczone funkcjami `curvegen` |
| `figures/przebieg17.py` → `przebieg17.json` | porównanie z miernikiem XL2 (rys. 7.4, tabela 7.4), liczone z nagrań spoza repozytorium |
| `figures/petle.py` → `petle.json` | krzywe przed / po z raportów programu, przebiegi 16 i 17 (rys. 7.3 i 7.5), spoza repozytorium |
| `figures/*.svg` → `figures/out/*.png` | diagramy (`svg_to_png.ps1`) |
| `title/` | **poza repozytorium** - dane osobowe, patrz niżej |

## Strona tytułowa

Szablon wymaga strony tytułowej wygenerowanej w Moja PG. Do katalogu `title/`
(ignorowanego przez git) należy włożyć:

- `strona_tytulowa.pdf` - PDF z Moja PG (wstawiany do wersji LaTeX),
- `strona.json` - te same pola dla wersji Word (wzór: `styles/strona.example.json`),
- `img0.png` - logo z tego PDF.

Bez nich budowanie działa, ale strona tytułowa jest zastępcza.

## Do uzupełnienia przez autora

- Opcjonalnie zdjęcia stanowiska pomiarowego. Zrzuty ekranu GUI (Rys. 6.6,
  6.7: `figures/out/gui_*.png`) są gotowe; przy zmianie GUI trzeba je zrobić
  ponownie.
- Dziedzina OECD w streszczeniu - sprawdzić z opiekunem.
- Testy L7.5, L7.6 i uruchamianie przy logowaniu - po ich wykonaniu
  zaktualizować rozdział 7 i tabelę 7.6.
- Tekst jest pierwszą wersją przygotowaną z pomocą narzędzia AI na podstawie
  dokumentacji repozytorium: wymaga przeczytania, weryfikacji i ewentualnej
  deklaracji użycia AI zgodnie z aktualnymi zasadami PG.
