#pragma once

#include <cstddef>
#include <cstdint>
#include <string>

namespace shared_engine::neutral_zaap {

struct RpcRequest {
    std::string method;
    std::int32_t sequence = 0;
    std::string session;
    std::string setting;
    std::string credential;
};

enum class RpcParseResult { Incomplete, Invalid, Complete };

// Parses one supported Thrift binary request and reports how many bytes it consumed.
// No socket, thread, or global endpoint state is required.
RpcParseResult ParseRpcRequest(const std::uint8_t* data, std::size_t length,
                               RpcRequest& request, std::size_t& consumed) noexcept;

} // namespace shared_engine::neutral_zaap
