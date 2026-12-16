#pragma once

#include <array>
#include <string_view>

namespace shared_engine::hot_attach {

using LauncherFields = std::array<std::array<char, 256>, 5>;

// Decodes and validates the five-line hot-attach request without Win32 state.
// On failure, values is cleared and no partial request is exposed.
bool DecodeLauncherFields(std::string_view request, LauncherFields& values) noexcept;

} // namespace shared_engine::hot_attach
