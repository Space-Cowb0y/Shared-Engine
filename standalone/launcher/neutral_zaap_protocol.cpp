#include "neutral_zaap_protocol.h"

#include <utility>

namespace shared_engine::neutral_zaap {
namespace {

constexpr std::uint8_t kTypeStop = 0;
constexpr std::uint8_t kTypeBool = 2;
constexpr std::uint8_t kTypeByte = 3;
constexpr std::uint8_t kTypeDouble = 4;
constexpr std::uint8_t kTypeI16 = 6;
constexpr std::uint8_t kTypeI32 = 8;
constexpr std::uint8_t kTypeI64 = 10;
constexpr std::uint8_t kTypeString = 11;
constexpr std::uint8_t kTypeStruct = 12;
constexpr std::uint8_t kTypeMap = 13;
constexpr std::uint8_t kTypeSet = 14;
constexpr std::uint8_t kTypeList = 15;

class Reader {
public:
    Reader(const std::uint8_t* data, std::size_t length) : data_(data), length_(length) {}

    std::size_t Position() const noexcept { return position_; }
    bool Incomplete() const noexcept { return incomplete_; }
    bool Error() const noexcept { return error_; }

    bool Take(std::size_t count, const std::uint8_t*& output) noexcept {
        if (count > length_ - position_) {
            incomplete_ = true;
            return false;
        }
        output = data_ + position_;
        position_ += count;
        return true;
    }

    bool ReadByte(std::uint8_t& value) noexcept {
        const std::uint8_t* data = nullptr;
        if (!Take(1, data)) return false;
        value = *data;
        return true;
    }

    bool ReadI16(std::int16_t& value) noexcept {
        const std::uint8_t* data = nullptr;
        if (!Take(2, data)) return false;
        value = static_cast<std::int16_t>((static_cast<std::uint16_t>(data[0]) << 8) | data[1]);
        return true;
    }

    bool ReadI32(std::int32_t& value) noexcept {
        const std::uint8_t* data = nullptr;
        if (!Take(4, data)) return false;
        const auto unsignedValue = (static_cast<std::uint32_t>(data[0]) << 24)
            | (static_cast<std::uint32_t>(data[1]) << 16)
            | (static_cast<std::uint32_t>(data[2]) << 8)
            | static_cast<std::uint32_t>(data[3]);
        value = static_cast<std::int32_t>(unsignedValue);
        return true;
    }

    bool ReadString(std::string& value) {
        std::int32_t length = 0;
        if (!ReadI32(length)) return false;
        if (length < 0 || length > 65536) {
            error_ = true;
            return false;
        }
        const std::uint8_t* data = nullptr;
        if (!Take(static_cast<std::size_t>(length), data)) return false;
        value.assign(reinterpret_cast<const char*>(data), static_cast<std::size_t>(length));
        return true;
    }

    bool Skip(std::uint8_t type, int depth = 0) {
        if (depth > 16) {
            error_ = true;
            return false;
        }
        const std::uint8_t* data = nullptr;
        switch (type) {
        case kTypeBool:
        case kTypeByte: return Take(1, data);
        case kTypeI16: return Take(2, data);
        case kTypeI32: return Take(4, data);
        case kTypeI64:
        case kTypeDouble: return Take(8, data);
        case kTypeString: {
            std::int32_t length = 0;
            if (!ReadI32(length)) return false;
            if (length < 0 || length > 65536) {
                error_ = true;
                return false;
            }
            return Take(static_cast<std::size_t>(length), data);
        }
        case kTypeStruct: {
            for (;;) {
                std::uint8_t fieldType = 0;
                if (!ReadByte(fieldType)) return false;
                if (fieldType == kTypeStop) return true;
                std::int16_t fieldId = 0;
                if (!ReadI16(fieldId) || !Skip(fieldType, depth + 1)) return false;
            }
        }
        case kTypeMap: {
            std::uint8_t keyType = 0;
            std::uint8_t valueType = 0;
            std::int32_t count = 0;
            if (!ReadByte(keyType) || !ReadByte(valueType) || !ReadI32(count)) return false;
            if (count < 0 || count > 4096) {
                error_ = true;
                return false;
            }
            for (std::int32_t i = 0; i < count; ++i) {
                if (!Skip(keyType, depth + 1) || !Skip(valueType, depth + 1)) return false;
            }
            return true;
        }
        case kTypeSet:
        case kTypeList: {
            std::uint8_t elementType = 0;
            std::int32_t count = 0;
            if (!ReadByte(elementType) || !ReadI32(count)) return false;
            if (count < 0 || count > 4096) {
                error_ = true;
                return false;
            }
            for (std::int32_t i = 0; i < count; ++i) {
                if (!Skip(elementType, depth + 1)) return false;
            }
            return true;
        }
        default:
            error_ = true;
            return false;
        }
    }

private:
    const std::uint8_t* data_;
    std::size_t length_;
    std::size_t position_ = 0;
    bool incomplete_ = false;
    bool error_ = false;
};

} // namespace

RpcParseResult ParseRpcRequest(const std::uint8_t* data, std::size_t length,
                               RpcRequest& request, std::size_t& consumed) noexcept {
    request = {};
    consumed = 0;
    if (!data && length != 0) return RpcParseResult::Invalid;

    try {
        Reader reader(data, length);
        std::int32_t first = 0;
        if (!reader.ReadI32(first)) return RpcParseResult::Incomplete;
        if (first < 0) {
            if ((static_cast<std::uint32_t>(first) & 0xFFFF0000u) != 0x80010000u) {
                return RpcParseResult::Invalid;
            }
            if (!reader.ReadString(request.method) || !reader.ReadI32(request.sequence)) {
                return reader.Error() ? RpcParseResult::Invalid : RpcParseResult::Incomplete;
            }
        } else {
            if (first > 128) return RpcParseResult::Invalid;
            const std::uint8_t* method = nullptr;
            if (!reader.Take(static_cast<std::size_t>(first), method)) return RpcParseResult::Incomplete;
            request.method.assign(reinterpret_cast<const char*>(method), static_cast<std::size_t>(first));
            std::uint8_t legacyType = 0;
            if (!reader.ReadByte(legacyType) || !reader.ReadI32(request.sequence)) {
                return RpcParseResult::Incomplete;
            }
        }

        bool structDone = false;
        while (!reader.Incomplete() && !reader.Error()) {
            std::uint8_t fieldType = 0;
            if (!reader.ReadByte(fieldType)) break;
            if (fieldType == kTypeStop) {
                structDone = true;
                break;
            }
            std::int16_t fieldId = 0;
            if (!reader.ReadI16(fieldId)) break;
            if (fieldType == kTypeString && fieldId == 1) {
                if (!reader.ReadString(request.session)) break;
            } else if (fieldType == kTypeString && fieldId == 2) {
                if (!reader.ReadString(request.setting)) break;
            } else if (fieldType == kTypeString && fieldId == 4) {
                if (!reader.ReadString(request.credential)) break;
            } else if (!reader.Skip(fieldType)) {
                break;
            }
        }
        if (reader.Error()) return RpcParseResult::Invalid;
        if (!structDone || reader.Incomplete()) return RpcParseResult::Incomplete;
        consumed = reader.Position();
        return RpcParseResult::Complete;
    } catch (...) {
        request = {};
        consumed = 0;
        return RpcParseResult::Invalid;
    }
}

} // namespace shared_engine::neutral_zaap
