-- PDF: cienka pozioma linia między wierszami każdej tabeli. Pandoc rysuje tylko
-- linie nad nagłówkiem, pod nim i na końcu, więc wielowierszowe komórki
-- sąsiednich wierszy (np. tabela 7.6) zlewały się ze sobą.
--
-- \pgrowrule (pg-header.tex) musi stać na samym początku wiersza, dlatego
-- trafia do pierwszej komórki. Pierwszy wiersz jej nie dostaje: nad nim jest
-- linia nagłówka. DOCX ma pełną siatkę z postprocess_docx.py.

if not FORMAT:match('latex') then return {} end

function Table(t)
  local first = true
  for _, body in ipairs(t.bodies) do
    for _, row in ipairs(body.body) do
      if not first and row.cells[1] then
        local c = row.cells[1].contents
        local rule = pandoc.RawInline('latex', '\\pgrowrule ')
        if c[1] and c[1].content then
          c[1].content:insert(1, rule)
        else
          c:insert(1, pandoc.Plain({rule}))
        end
        row.cells[1].contents = c
      end
      first = false
    end
  end
  return t
end
