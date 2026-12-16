#include "launch_request_parser.h"

#include <charconv>
#include <climits>
#include <cstring>

namespace shared_engine::hot_attach {
namespace {

bool IsPositiveDecimal(std::string_view value, long minimum, long maximum) noexcept {
    if (value.empty()) return false;
    for (const char character : value) {
        if (character < '0' || character > '9') return false;
    }
    long parsed = 0;
    const auto result = std::from_chars(value.data(), value.data() + value.size(), parsed, 10);
    return result.ec == std::errc{} && result.ptr == value.data() + value.size()
        && parsed >= minimum && parsed <= maximum;
}

bool IsAsciiToken(std::string_view value, std::size_t maximum, bool allowBase64) noexcept {
    if (value.empty() || value.size() > maximum) return false;
    for (const unsigned char character : value) {
        const bool alphanumeric = (character >= '0' && character <= '9')
            || (character >= 'A' && character <= 'Z') || (character >= 'a' && character <= 'z');
        const bool punctuation = character == '.' || character == '_' || character == '-';
        const bool base64 = allowBase64 && (character == '+' || character == '/' || character == '=');
        if (!alphanumeric && !punctuation && !base64) return false;
    }
    return true;
}

} // namespace

bool DecodeLauncherFields(std::string_view request, LauncherFields& values) noexcept {
    values = {};
    if (request.find('\0') != std::string_view::npos) return false;

    LauncherFields parsed{};
    for (auto& field : parsed) {
        const auto separator = request.find('\n');
        auto value = request.substr(0, separator);
        while (!value.empty() && value.back() == '\r') value.remove_suffix(1);
        if (value.empty() || value.size() >= field.size()) return false;
        std::memcpy(field.data(), value.data(), value.size());
        request.remove_prefix(separator == std::string_view::npos ? request.size() : separator + 1);
    }
    if (!request.empty()) return false;

    if (!IsPositiveDecimal(parsed[0].data(), 1, 65535)
        || !IsAsciiToken(parsed[1].data(), 64, false)
        || !IsAsciiToken(parsed[2].data(), 64, false)
        || !IsPositiveDecimal(parsed[3].data(), 1, LONG_MAX)
        || !IsAsciiToken(parsed[4].data(), parsed[4].size() - 1, true)) {
        return false;
    }
    values = parsed;
    return true;
}

} // namespace shared_engine::hot_attach
