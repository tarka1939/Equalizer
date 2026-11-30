#include "PresetFile.h"

#include <charconv>
#include <cmath>
#include <map>
#include <memory>

namespace DSP
{
    namespace
    {
        // A minimal JSON value tree: enough for a preset file, nothing more.
        struct Value
        {
            enum class Kind { Null, Bool, Number, String, Array, Object } kind = Kind::Null;
            bool b = false;
            double n = 0.0;
            std::string s;
            std::vector<Value> items;
            std::map<std::string, Value> members;
        };

        // Recursive descent over RFC 8259, strict: no comments, no trailing
        // commas, no NaN / Infinity. Numbers go through std::from_chars, which
        // ignores the C locale (strtod would read "1.5" as 1 under a locale
        // whose decimal point is a comma).
        class Parser
        {
        public:
            explicit Parser(const std::string& text) : m_p(text.data()), m_end(text.data() + text.size()) {}

            bool Parse(Value& out, std::string& error)
            {
                SkipBom();
                if (!ParseValue(out, 0)) { error = m_error; return false; }
                SkipWs();
                if (m_p != m_end) { error = Where("unexpected text after the JSON value"); return false; }
                return true;
            }

        private:
            static constexpr int kMaxDepth = 16;
            const char* m_p;
            const char* m_end;
            std::string m_error;
            uint32_t m_line = 1;

            std::string Where(const char* what) const
            {
                return "JSON line " + std::to_string(m_line) + ": " + what;
            }
            bool Fail(const char* what) { m_error = Where(what); return false; }

            void SkipBom()
            {
                if (m_end - m_p >= 3 && static_cast<unsigned char>(m_p[0]) == 0xEF &&
                    static_cast<unsigned char>(m_p[1]) == 0xBB && static_cast<unsigned char>(m_p[2]) == 0xBF)
                    m_p += 3;
            }
            void SkipWs()
            {
                while (m_p != m_end && (*m_p == ' ' || *m_p == '\t' || *m_p == '\r' || *m_p == '\n'))
                {
                    if (*m_p == '\n') ++m_line;
                    ++m_p;
                }
            }
            bool Literal(const char* word)
            {
                for (const char* w = word; *w; ++w, ++m_p)
                    if (m_p == m_end || *m_p != *w) return false;
                return true;
            }

            bool ParseValue(Value& v, int depth)
            {
                if (depth > kMaxDepth) return Fail("nested too deeply");
                SkipWs();
                if (m_p == m_end) return Fail("unexpected end of file");
                switch (*m_p)
                {
                case '{': return ParseObject(v, depth);
                case '[': return ParseArray(v, depth);
                case '"': v.kind = Value::Kind::String; return ParseString(v.s);
                case 't': v.kind = Value::Kind::Bool; v.b = true;  return Literal("true")  || Fail("bad literal");
                case 'f': v.kind = Value::Kind::Bool; v.b = false; return Literal("false") || Fail("bad literal");
                case 'n': v.kind = Value::Kind::Null;              return Literal("null")  || Fail("bad literal");
                default:  return ParseNumber(v);
                }
            }

            bool ParseNumber(Value& v)
            {
                // JSON's grammar, checked before from_chars (which would also
                // take "+1", "01", ".5" and "1.").
                const char* start = m_p;
                const char* q = m_p;
                if (q != m_end && *q == '-') ++q;
                if (q == m_end || !(*q >= '0' && *q <= '9')) return Fail("expected a value");
                if (*q == '0') ++q; else while (q != m_end && *q >= '0' && *q <= '9') ++q;
                if (q != m_end && *q == '.')
                {
                    ++q;
                    if (q == m_end || !(*q >= '0' && *q <= '9')) return Fail("bad number");
                    while (q != m_end && *q >= '0' && *q <= '9') ++q;
                }
                if (q != m_end && (*q == 'e' || *q == 'E'))
                {
                    ++q;
                    if (q != m_end && (*q == '+' || *q == '-')) ++q;
                    if (q == m_end || !(*q >= '0' && *q <= '9')) return Fail("bad number");
                    while (q != m_end && *q >= '0' && *q <= '9') ++q;
                }
                double d = 0.0;
                const auto r = std::from_chars(start, q, d);
                if (r.ec != std::errc() || r.ptr != q || !std::isfinite(d)) return Fail("bad number");
                v.kind = Value::Kind::Number;
                v.n = d;
                m_p = q;
                return true;
            }

            static void AppendUtf8(std::string& s, uint32_t cp)
            {
                if (cp < 0x80) s += static_cast<char>(cp);
                else if (cp < 0x800) { s += static_cast<char>(0xC0 | (cp >> 6)); s += static_cast<char>(0x80 | (cp & 0x3F)); }
                else if (cp < 0x10000)
                {
                    s += static_cast<char>(0xE0 | (cp >> 12));
                    s += static_cast<char>(0x80 | ((cp >> 6) & 0x3F));
                    s += static_cast<char>(0x80 | (cp & 0x3F));
                }
                else
                {
                    s += static_cast<char>(0xF0 | (cp >> 18));
                    s += static_cast<char>(0x80 | ((cp >> 12) & 0x3F));
                    s += static_cast<char>(0x80 | ((cp >> 6) & 0x3F));
                    s += static_cast<char>(0x80 | (cp & 0x3F));
                }
            }

            bool Hex4(uint32_t& cp)
            {
                cp = 0;
                for (int i = 0; i < 4; ++i, ++m_p)
                {
                    if (m_p == m_end) return false;
                    const char c = *m_p;
                    cp <<= 4;
                    if (c >= '0' && c <= '9') cp |= static_cast<uint32_t>(c - '0');
                    else if (c >= 'a' && c <= 'f') cp |= static_cast<uint32_t>(c - 'a' + 10);
                    else if (c >= 'A' && c <= 'F') cp |= static_cast<uint32_t>(c - 'A' + 10);
                    else return false;
                }
                return true;
            }

            bool ParseString(std::string& s)
            {
                ++m_p;   // opening quote
                while (true)
                {
                    if (m_p == m_end) return Fail("unterminated string");
                    const char c = *m_p++;
                    if (c == '"') return true;
                    if (static_cast<unsigned char>(c) < 0x20) return Fail("control character in a string");
                    if (c != '\\') { s += c; continue; }
                    if (m_p == m_end) return Fail("unterminated string");
                    const char e = *m_p++;
                    switch (e)
                    {
                    case '"': s += '"'; break;
                    case '\\': s += '\\'; break;
                    case '/': s += '/'; break;
                    case 'b': s += '\b'; break;
                    case 'f': s += '\f'; break;
                    case 'n': s += '\n'; break;
                    case 'r': s += '\r'; break;
                    case 't': s += '\t'; break;
                    case 'u':
                    {
                        uint32_t cp = 0;
                        if (!Hex4(cp)) return Fail("bad \\u escape");
                        if (cp >= 0xD800 && cp <= 0xDBFF)
                        {
                            uint32_t lo = 0;
                            if (m_end - m_p < 2 || m_p[0] != '\\' || m_p[1] != 'u') return Fail("lone surrogate");
                            m_p += 2;
                            if (!Hex4(lo) || lo < 0xDC00 || lo > 0xDFFF) return Fail("lone surrogate");
                            cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
                        }
                        else if (cp >= 0xDC00 && cp <= 0xDFFF) return Fail("lone surrogate");
                        AppendUtf8(s, cp);
                        break;
                    }
                    default: return Fail("bad escape");
                    }
                }
            }

            bool ParseArray(Value& v, int depth)
            {
                v.kind = Value::Kind::Array;
                ++m_p;
                SkipWs();
                if (m_p != m_end && *m_p == ']') { ++m_p; return true; }
                while (true)
                {
                    v.items.emplace_back();
                    if (!ParseValue(v.items.back(), depth + 1)) return false;
                    SkipWs();
                    if (m_p == m_end) return Fail("unterminated array");
                    if (*m_p == ',') { ++m_p; continue; }
                    if (*m_p == ']') { ++m_p; return true; }
                    return Fail("expected ',' or ']'");
                }
            }

            bool ParseObject(Value& v, int depth)
            {
                v.kind = Value::Kind::Object;
                ++m_p;
                SkipWs();
                if (m_p != m_end && *m_p == '}') { ++m_p; return true; }
                while (true)
                {
                    SkipWs();
                    if (m_p == m_end || *m_p != '"') return Fail("expected a key");
                    std::string key;
                    if (!ParseString(key)) return false;
                    SkipWs();
                    if (m_p == m_end || *m_p != ':') return Fail("expected ':'");
                    ++m_p;
                    Value member;
                    if (!ParseValue(member, depth + 1)) return false;
                    if (!v.members.emplace(std::move(key), std::move(member)).second)
                        return Fail("duplicate key");
                    SkipWs();
                    if (m_p == m_end) return Fail("unterminated object");
                    if (*m_p == ',') { ++m_p; continue; }
                    if (*m_p == '}') { ++m_p; return true; }
                    return Fail("expected ',' or '}'");
                }
            }
        };

        // --- Schema checks -------------------------------------------------

        struct Checker
        {
            std::string error;

            bool Fail(const std::string& path, const char* what)
            {
                error = path + ": " + what;
                return false;
            }

            const Value* Get(const Value& obj, const char* key) const
            {
                const auto it = obj.members.find(key);
                return it == obj.members.end() ? nullptr : &it->second;
            }

            // A required (or, with `optional`, possibly absent) number in [lo, hi].
            bool Number(const Value& obj, const std::string& path, const char* key, double lo, double hi,
                        double& out, bool optional = false, bool exclusiveLo = false)
            {
                const Value* v = Get(obj, key);
                const std::string at = path.empty() ? std::string(key) : path + "." + key;
                if (!v) return optional || Fail(at, "missing");
                return InRange(*v, at, lo, hi, out, exclusiveLo);
            }

            bool InRange(const Value& v, const std::string& at, double lo, double hi, double& out,
                         bool exclusiveLo = false)
            {
                if (v.kind != Value::Kind::Number) return Fail(at, "must be a number");
                if (exclusiveLo ? !(v.n > lo) : !(v.n >= lo)) return Fail(at, exclusiveLo ? "too small (must be > its minimum)" : "below its minimum");
                if (!(v.n <= hi)) return Fail(at, "above its maximum");
                out = v.n;
                return true;
            }
        };

        bool FilterTypeFromName(const std::string& s, FilterType& t)
        {
            static const char* const kNames[] = { "PK", "LSC", "HSC", "LP", "HP", "BP", "NO", "AP" };
            for (uint8_t i = 0; i < 8; ++i)
                if (s == kNames[i]) { t = static_cast<FilterType>(i); return true; }
            return false;
        }

        bool ReadFilters(Checker& c, const Value& list, std::vector<FilterSpec>& out)
        {
            if (list.kind != Value::Kind::Array) return c.Fail("filters", "must be an array");
            if (list.items.size() > FilterBank::kMaxFilters) return c.Fail("filters", "more than 128 filters");
            for (size_t i = 0; i < list.items.size(); ++i)
            {
                const Value& f = list.items[i];
                const std::string at = "filters[" + std::to_string(i) + "]";
                if (f.kind != Value::Kind::Object) return c.Fail(at, "must be an object");
                FilterSpec spec;
                const Value* type = c.Get(f, "type");
                if (!type) return c.Fail(at + ".type", "missing");
                if (type->kind != Value::Kind::String || !FilterTypeFromName(type->s, spec.type))
                    return c.Fail(at + ".type", "must be one of PK LSC HSC LP HP BP NO AP");
                double fc = 0, q = 0, g = 0;
                if (!c.Number(f, at, "fc", 0.0, 1e6, fc, false, true)) return false;
                if (!c.Number(f, at, "q", 0.0, 100.0, q, false, true)) return false;
                if (!c.Number(f, at, "gain_db", -30.0, 30.0, g)) return false;
                spec.fc = static_cast<float>(fc);
                spec.q = static_cast<float>(q);
                spec.gainDb = static_cast<float>(g);
                if (const Value* en = c.Get(f, "enabled"))
                {
                    if (en->kind != Value::Kind::Bool) return c.Fail(at + ".enabled", "must be true or false");
                    spec.enabled = en->b;
                }
                if (const Value* ch = c.Get(f, "channels"))
                {
                    if (ch->kind != Value::Kind::Array || ch->items.empty() || ch->items.size() > 32)
                        return c.Fail(at + ".channels", "must be a list of 1 to 32 channel numbers");
                    uint32_t mask = 0;
                    for (const Value& n : ch->items)
                    {
                        double idx = 0;
                        if (!c.InRange(n, at + ".channels", 0.0, 31.0, idx)) return false;
                        if (idx != std::floor(idx)) return c.Fail(at + ".channels", "must be whole numbers");
                        mask |= 1u << static_cast<uint32_t>(idx);
                    }
                    spec.channelMask = mask;
                }
                out.push_back(spec);
            }
            return true;
        }

        bool ReadBands(Checker& c, const Value& list, std::vector<FilterSpec>& out)
        {
            if (list.kind != Value::Kind::Array || list.items.size() != 10)
                return c.Fail("bands", "must be a list of exactly 10 bands");
            for (size_t i = 0; i < list.items.size(); ++i)
            {
                const Value& b = list.items[i];
                const std::string at = "bands[" + std::to_string(i) + "]";
                if (b.kind != Value::Kind::Object) return c.Fail(at, "must be an object");
                double hz = 0, g = 0, q = 1.0;
                if (!c.Number(b, at, "hz", 0.0, 1e6, hz, false, true)) return false;
                if (!c.Number(b, at, "gain_db", -30.0, 30.0, g)) return false;
                if (!c.Number(b, at, "q", 0.0, 100.0, q, true, true)) return false;
                FilterSpec spec;
                spec.type = FilterType::Peaking;
                spec.fc = static_cast<float>(hz);
                spec.q = static_cast<float>(q);
                spec.gainDb = static_cast<float>(g);
                out.push_back(spec);
            }
            return true;
        }
    } // namespace

    bool ParsePreset(const std::string& json, EnginePreset& out, std::string& error)
    {
        Value root;
        if (!Parser(json).Parse(root, error)) return false;
        Checker c;
        if (root.kind != Value::Kind::Object) { error = "the preset must be a JSON object"; return false; }

        EnginePreset p;
        double version = 0;
        if (!c.Number(root, "", "version", 1, 2, version) || version != std::floor(version))
        {
            error = c.error.empty() ? "version: must be 1 or 2" : c.error;
            return false;
        }
        p.version = static_cast<int>(version);

        const Value* name = c.Get(root, "name");
        if (!name || name->kind != Value::Kind::String) { error = "name: missing or not a string"; return false; }
        p.name = name->s;

        double preamp = 0;
        if (!c.Number(root, "", "preamp_db", -30.0, 30.0, preamp)) { error = c.error; return false; }
        p.preampDb = static_cast<float>(preamp);

        if (p.version == 1)
        {
            const Value* bands = c.Get(root, "bands");
            if (!bands) { error = "bands: missing (version 1)"; return false; }
            if (!ReadBands(c, *bands, p.filters)) { error = c.error; return false; }
            out = std::move(p);
            return true;
        }

        const Value* filters = c.Get(root, "filters");
        if (!filters) { error = "filters: missing (version 2)"; return false; }
        if (!ReadFilters(c, *filters, p.filters)) { error = c.error; return false; }

        if (const Value* gains = c.Get(root, "channel_gains_db"))
        {
            if (gains->kind != Value::Kind::Array || gains->items.size() > FilterBank::kMaxChannelGains)
            {
                error = "channel_gains_db: must be a list of at most 8 numbers";
                return false;
            }
            for (const Value& g : gains->items)
            {
                double db = 0;
                if (!c.InRange(g, "channel_gains_db", -60.0, 60.0, db)) { error = c.error; return false; }
                p.channelGainsDb.push_back(static_cast<float>(db));
            }
        }

        if (const Value* fir = c.Get(root, "fir"))
        {
            if (fir->kind != Value::Kind::Object) { error = "fir: must be an object"; return false; }
            double rate = 0;
            if (!c.Number(*fir, "fir", "sample_rate", 8000, 768000, rate)) { error = c.error; return false; }
            if (rate != std::floor(rate)) { error = "fir.sample_rate: must be a whole number"; return false; }
            const Value* taps = c.Get(*fir, "taps");
            if (!taps || taps->kind != Value::Kind::Array || taps->items.empty() ||
                taps->items.size() > EnginePreset::kMaxFirTaps)
            {
                error = "fir.taps: must be a list of 1 to 65536 numbers";
                return false;
            }
            p.firSampleRate = static_cast<uint32_t>(rate);
            p.firTaps.reserve(taps->items.size());
            for (const Value& t : taps->items)
            {
                if (t.kind != Value::Kind::Number) { error = "fir.taps: must be numbers"; return false; }
                const float f = static_cast<float>(t.n);
                if (!std::isfinite(f)) { error = "fir.taps: out of float range"; return false; }
                p.firTaps.push_back(f);
            }
        }

        out = std::move(p);
        return true;
    }
} // namespace DSP
