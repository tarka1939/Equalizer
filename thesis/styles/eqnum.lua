-- Numeruje wzory wyświetlane ($$ ... $$) w rozdziałach numerowanych jako
-- (rozdział.numer), np. (2.3), i rozwiązuje odwołania do nich.
--
-- Etykieta: \label{eq:nazwa} wewnątrz wzoru (usuwana z wyjścia).
-- Odwołanie w tekście: [@eq:nazwa] -> "(2.3)". Filtr musi działać przed
-- --citeproc, by citeproc nie uznał etykiety za brakującą pozycję literatury.
--
-- PDF (LaTeX): numer jako \tag{2.3} w środowisku \[ \] (amsmath).
-- DOCX: wzór i numer w jednym akapicie: wzór, tabulator, "(2.3)".

local labels = {}

local function is_numbered(h)
  return h.level == 1 and not h.classes:includes('unnumbered')
end

local function number_equations(blocks)
  local chapter, eq = 0, 0
  for _, b in ipairs(blocks) do
    if b.t == 'Header' and b.level == 1 then
      if is_numbered(b) then chapter = chapter + 1 end
      eq = 0
    elseif chapter > 0 and (b.t == 'Para' or b.t == 'Plain') then
      for _, il in ipairs(b.content) do
        if il.t == 'Math' and il.mathtype == 'DisplayMath' then
          eq = eq + 1
          local num = chapter .. '.' .. eq
          local label = il.text:match('\\label{(eq:[^}]+)}')
          if label then
            labels[label] = num
            il.text = il.text:gsub('\\label{eq:[^}]+}', '')
          end
          if FORMAT:match('latex') then
            il.text = il.text .. ' \\tag{' .. num .. '}'
          else
            il.text = il.text .. '%%EQNUM:' .. num
          end
        end
      end
    end
  end
end

local function docx_para(p)
  local out = pandoc.List()
  local changed = false
  for _, il in ipairs(p.content) do
    if il.t == 'Math' and il.mathtype == 'DisplayMath' then
      local body, num = il.text:match('^(.*)%%%%EQNUM:([%d%.]+)$')
      if num then
        il.text = body
        out:insert(pandoc.RawInline('openxml', '<w:r><w:tab/></w:r>'))
        out:insert(pandoc.Math('InlineMath', '\\displaystyle ' .. body))
        out:insert(pandoc.RawInline('openxml', '<w:r><w:tab/></w:r>'))
        out:insert(pandoc.Str('(' .. num .. ')'))
        changed = true
      else
        out:insert(il)
      end
    else
      out:insert(il)
    end
  end
  if changed then
    -- akapit wzoru: tabulator środkowy dla wzoru i prawy dla numeru
    return pandoc.Div(pandoc.Para(out), {['custom-style'] = 'Wzor'})
  end
  return nil
end

local function resolve_cites(c)
  local id = c.citations[1].id
  if #c.citations == 1 and labels[id] then
    return pandoc.Str('(' .. labels[id] .. ')')
  end
  if id:match('^eq:') then
    io.stderr:write('eqnum: brak etykiety ' .. id .. '\n')
    return pandoc.Str('(??)')
  end
end

function Pandoc(doc)
  number_equations(doc.blocks)
  doc = doc:walk({Cite = resolve_cites})
  if not FORMAT:match('latex') then
    doc = doc:walk({Para = docx_para})
  end
  return doc
end
