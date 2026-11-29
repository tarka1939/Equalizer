#pragma once

#include "FilterBank.h"

#include <cstdint>
#include <string>
#include <vector>

namespace DSP
{
    // A preset file (shared/preset_schema.json) as the engine needs it: what
    // `eq-curvegen layers --preset` / `autoeq --preset` / `eqapo --preset`
    // and the GUI write, and what the daemon gets through set_filters /
    // set_fir. The Windows APO reads one from a file (Equalizer.cpp); the
    // parser lives here, without Windows headers, so the CMake build tests it
    // on every platform (DSP/tests/test_preset_file.cpp).
    //
    // Version 1 (10 "bands", hz / gain_db / optional q) arrives as ten PK
    // filters; version 2 as its filter list, channel gains and FIR.
    struct EnginePreset
    {
        // The largest FIR the file may carry. The same 65536 as
        // EqState::kMaxFirTaps, curvegen.fir.MAX_FIR_TAPS, the schema's
        // fir.taps maxItems and EnginePreset.MaxFirTaps (GUI) -- see
        // CLAUDE.md, which lists every place this limit lives.
        static constexpr uint32_t kMaxFirTaps = 65536;

        int version = 0;
        std::string name;
        float preampDb = 0.0f;
        std::vector<FilterSpec> filters;          // at most FilterBank::kMaxFilters
        std::vector<float> channelGainsDb;        // at most FilterBank::kMaxChannelGains
        uint32_t firSampleRate = 0;               // 0: no FIR stage
        std::vector<float> firTaps;
    };

    // Non-RT (allocates). Parses `json` as a version-1 or version-2 preset.
    // Strict about everything the schema bounds -- types, ranges, counts,
    // required keys -- because a preset nobody checked would otherwise reach
    // the audio path; keys the schema does not know are ignored, so a newer
    // writer's extras do not lock an older reader out. On failure returns
    // false, leaves `out` untouched and puts a one-line reason in `error`
    // (e.g. "filters[3].fc: must be > 0").
    bool ParsePreset(const std::string& json, EnginePreset& out, std::string& error);
} // namespace DSP
