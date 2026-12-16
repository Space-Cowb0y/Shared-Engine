#include "standalone/launcher/neutral_zaap_protocol.h"
#include "test_check.h"

#include <cstdint>
#include <string>
#include <vector>

using shared_engine::neutral_zaap::ParseRpcRequest;
using shared_engine::neutral_zaap::RpcParseResult;
using shared_engine::neutral_zaap::RpcRequest;

namespace {

void PutI16(std::vector<std::uint8_t>& bytes, std::int16_t value) {
    const auto unsignedValue = static_cast<std::uint16_t>(value);
    bytes.push_back(static_cast<std::uint8_t>(unsignedValue >> 8));
    bytes.push_back(static_cast<std::uint8_t>(unsignedValue));
}

void PutI32(std::vector<std::uint8_t>& bytes, std::int32_t value) {
    const auto unsignedValue = static_cast<std::uint32_t>(value);
    bytes.push_back(static_cast<std::uint8_t>(unsignedValue >> 24));
    bytes.push_back(static_cast<std::uint8_t>(unsignedValue >> 16));
    bytes.push_back(static_cast<std::uint8_t>(unsignedValue >> 8));
    bytes.push_back(static_cast<std::uint8_t>(unsignedValue));
}

void PutString(std::vector<std::uint8_t>& bytes, const std::string& value) {
    PutI32(bytes, static_cast<std::int32_t>(value.size()));
    bytes.insert(bytes.end(), value.begin(), value.end());
}

void PutFieldString(std::vector<std::uint8_t>& bytes, std::int16_t id, const std::string& value) {
    bytes.push_back(11);
    PutI16(bytes, id);
    PutString(bytes, value);
}

std::vector<std::uint8_t> StrictRequest() {
    std::vector<std::uint8_t> bytes;
    PutI32(bytes, static_cast<std::int32_t>(0x80010001u));
    PutString(bytes, "settings_get");
    PutI32(bytes, 42);
    PutFieldString(bytes, 1, "session-hash");
    PutFieldString(bytes, 2, "language");
    bytes.push_back(15); // Unknown list field must be safely skipped.
    PutI16(bytes, 3);
    bytes.push_back(3);
    PutI32(bytes, 1);
    bytes.push_back(7);
    PutFieldString(bytes, 4, "credential");
    bytes.push_back(0);
    return bytes;
}

void ParsesStrictRequestsAndReportsConsumedBytes() {
    auto bytes = StrictRequest();
    bytes.push_back(0xFF);
    RpcRequest request;
    std::size_t consumed = 0;
    CHECK(ParseRpcRequest(bytes.data(), bytes.size(), request, consumed) == RpcParseResult::Complete);
    CHECK(consumed == bytes.size() - 1);
    CHECK(request.method == "settings_get");
    CHECK(request.sequence == 42);
    CHECK(request.session == "session-hash");
    CHECK(request.setting == "language");
    CHECK(request.credential == "credential");
}

void DistinguishesIncompleteAndInvalidMessages() {
    const auto valid = StrictRequest();
    for (std::size_t length = 0; length < valid.size(); ++length) {
        RpcRequest request;
        std::size_t consumed = 99;
        CHECK(ParseRpcRequest(valid.data(), length, request, consumed) == RpcParseResult::Incomplete);
        CHECK(consumed == 0);
    }

    auto badVersion = valid;
    badVersion[0] = 0x80;
    badVersion[1] = 0x02;
    RpcRequest request;
    std::size_t consumed = 0;
    CHECK(ParseRpcRequest(badVersion.data(), badVersion.size(), request, consumed) == RpcParseResult::Invalid);

    auto badLength = valid;
    badLength[4] = 0;
    badLength[5] = 1;
    badLength[6] = 0;
    badLength[7] = 1;
    CHECK(ParseRpcRequest(badLength.data(), badLength.size(), request, consumed) == RpcParseResult::Invalid);
}

void AcceptsLegacyRequests() {
    std::vector<std::uint8_t> bytes;
    PutI32(bytes, 4);
    bytes.insert(bytes.end(), {'p', 'i', 'n', 'g'});
    bytes.push_back(1);
    PutI32(bytes, 7);
    bytes.push_back(0);
    RpcRequest request;
    std::size_t consumed = 0;
    CHECK(ParseRpcRequest(bytes.data(), bytes.size(), request, consumed) == RpcParseResult::Complete);
    CHECK(request.method == "ping" && request.sequence == 7 && consumed == bytes.size());
}

} // namespace

int main() {
    ParsesStrictRequestsAndReportsConsumedBytes();
    DistinguishesIncompleteAndInvalidMessages();
    AcceptsLegacyRequests();
}
