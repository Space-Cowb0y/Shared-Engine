// Minimal, self-contained C++17 JSON parser (zero external dependencies, /W4 /WX clean).
#pragma once

#include <cctype>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <map>
#include <string>
#include <string_view>
#include <vector>

namespace shared_engine::json {

struct Value {
    enum class Kind : std::uint8_t { Null, Bool, Int, String, Array, Object };

    Kind kind = Kind::Null;
    bool boolVal = false;
    std::int64_t intVal = 0;
    std::string strVal;
    std::vector<Value> arrVal;
    std::map<std::string, Value> objVal;

    bool IsNull() const { return kind == Kind::Null; }
    bool IsBool() const { return kind == Kind::Bool; }
    bool IsInt() const { return kind == Kind::Int; }
    bool IsString() const { return kind == Kind::String; }
    bool IsArray() const { return kind == Kind::Array; }
    bool IsObject() const { return kind == Kind::Object; }

    const Value* Find(const std::string& key) const {
        if (kind != Kind::Object) return nullptr;
        const auto it = objVal.find(key);
        return it == objVal.end() ? nullptr : &it->second;
    }
};

class Parser {
public:
    explicit Parser(std::string_view input) : src_(input) {}

    bool Parse(Value& out, std::string& err) {
        SkipWs();
        if (!ParseValue(out, err)) return false;
        SkipWs();
        if (pos_ != src_.size()) {
            err = "trailing characters after JSON value";
            return false;
        }
        return true;
    }

private:
    std::string_view src_;
    std::size_t pos_ = 0;

    void SkipWs() {
        while (pos_ < src_.size()) {
            const char c = src_[pos_];
            if (c == ' ' || c == '\t' || c == '\r' || c == '\n') {
                ++pos_;
            } else {
                break;
            }
        }
    }

    bool ParseValue(Value& out, std::string& err) {
        SkipWs();
        if (pos_ >= src_.size()) {
            err = "unexpected end of JSON";
            return false;
        }
        const char c = src_[pos_];
        if (c == '{') return ParseObject(out, err);
        if (c == '[') return ParseArray(out, err);
        if (c == '"') {
            out = Value{};
            out.kind = Value::Kind::String;
            return ParseString(out.strVal, err);
        }
        if (c == 't') return ParseLiteral("true", Value::Kind::Bool, true, out, err);
        if (c == 'f') return ParseLiteral("false", Value::Kind::Bool, false, out, err);
        if (c == 'n') return ParseLiteral("null", Value::Kind::Null, false, out, err);
        if (c == '-' || (c >= '0' && c <= '9')) return ParseNumber(out, err);
        err = "unexpected token in JSON";
        return false;
    }

    bool ParseLiteral(std::string_view lit, Value::Kind kind, bool bval, Value& out, std::string& err) {
        if (src_.substr(pos_, lit.size()) != lit) {
            err = "invalid JSON literal";
            return false;
        }
        pos_ += lit.size();
        out = Value{};
        out.kind = kind;
        out.boolVal = bval;
        return true;
    }

    static bool ParseHex4(std::string_view s, std::uint32_t& out) {
        if (s.size() < 4) return false;
        std::uint32_t v = 0;
        for (std::size_t i = 0; i < 4; ++i) {
            const char c = s[i];
            v <<= 4;
            if (c >= '0' && c <= '9') v |= static_cast<std::uint32_t>(c - '0');
            else if (c >= 'a' && c <= 'f') v |= static_cast<std::uint32_t>(c - 'a' + 10);
            else if (c >= 'A' && c <= 'F') v |= static_cast<std::uint32_t>(c - 'A' + 10);
            else return false;
        }
        out = v;
        return true;
    }

    static void AppendUtf8(std::string& dst, std::uint32_t cp) {
        if (cp <= 0x7Fu) {
            dst.push_back(static_cast<char>(cp));
        } else if (cp <= 0x7FFu) {
            dst.push_back(static_cast<char>(0xC0u | (cp >> 6)));
            dst.push_back(static_cast<char>(0x80u | (cp & 0x3Fu)));
        } else if (cp <= 0xFFFFu) {
            dst.push_back(static_cast<char>(0xE0u | (cp >> 12)));
            dst.push_back(static_cast<char>(0x80u | ((cp >> 6) & 0x3Fu)));
            dst.push_back(static_cast<char>(0x80u | (cp & 0x3Fu)));
        } else {
            dst.push_back(static_cast<char>(0xF0u | (cp >> 18)));
            dst.push_back(static_cast<char>(0x80u | ((cp >> 12) & 0x3Fu)));
            dst.push_back(static_cast<char>(0x80u | ((cp >> 6) & 0x3Fu)));
            dst.push_back(static_cast<char>(0x80u | (cp & 0x3Fu)));
        }
    }

    bool ParseString(std::string& out, std::string& err) {
        if (pos_ >= src_.size() || src_[pos_] != '"') {
            err = "expected '\"'";
            return false;
        }
        ++pos_;
        out.clear();
        while (pos_ < src_.size()) {
            const char c = src_[pos_++];
            if (c == '"') return true;
            if (c == '\\') {
                if (pos_ >= src_.size()) {
                    err = "unterminated escape";
                    return false;
                }
                const char e = src_[pos_++];
                switch (e) {
                case '"': out.push_back('"'); break;
                case '\\': out.push_back('\\'); break;
                case '/': out.push_back('/'); break;
                case 'b': out.push_back('\b'); break;
                case 'f': out.push_back('\f'); break;
                case 'n': out.push_back('\n'); break;
                case 'r': out.push_back('\r'); break;
                case 't': out.push_back('\t'); break;
                case 'u': {
                    if (pos_ + 4 > src_.size()) {
                        err = "truncated \\u escape";
                        return false;
                    }
                    std::uint32_t cp = 0;
                    if (!ParseHex4(src_.substr(pos_, 4), cp)) {
                        err = "invalid \\u escape";
                        return false;
                    }
                    pos_ += 4;
                    if (cp >= 0xD800u && cp <= 0xDBFFu && pos_ + 6 <= src_.size()
                        && src_[pos_] == '\\' && src_[pos_ + 1] == 'u') {
                        std::uint32_t low = 0;
                        if (ParseHex4(src_.substr(pos_ + 2, 4), low) && low >= 0xDC00u && low <= 0xDFFFu) {
                            pos_ += 6;
                            cp = 0x10000u + (((cp - 0xD800u) << 10) | (low - 0xDC00u));
                        }
                    }
                    AppendUtf8(out, cp);
                    break;
                }
                default:
                    err = "invalid escape character";
                    return false;
                }
            } else {
                out.push_back(c);
            }
        }
        err = "unterminated string";
        return false;
    }

    bool ParseNumber(Value& out, std::string& err) {
        const std::size_t start = pos_;
        if (src_[pos_] == '-') ++pos_;
        if (pos_ >= src_.size() || src_[pos_] < '0' || src_[pos_] > '9') {
            err = "invalid number";
            return false;
        }
        while (pos_ < src_.size() && src_[pos_] >= '0' && src_[pos_] <= '9') ++pos_;
        if (pos_ < src_.size() && (src_[pos_] == '.' || src_[pos_] == 'e' || src_[pos_] == 'E')) {
            while (pos_ < src_.size() && (std::isalnum(static_cast<unsigned char>(src_[pos_]))
                                          || src_[pos_] == '.' || src_[pos_] == '+' || src_[pos_] == '-')) {
                ++pos_;
            }
        }
        const std::string token(src_.substr(start, pos_ - start));
        char* endPtr = nullptr;
        const std::int64_t val = std::strtoll(token.c_str(), &endPtr, 10);
        out = Value{};
        out.kind = Value::Kind::Int;
        out.intVal = val;
        return true;
    }

    bool ParseArray(Value& out, std::string& err) {
        ++pos_; // '['
        out = Value{};
        out.kind = Value::Kind::Array;
        SkipWs();
        if (pos_ < src_.size() && src_[pos_] == ']') {
            ++pos_;
            return true;
        }
        while (pos_ < src_.size()) {
            Value elem;
            if (!ParseValue(elem, err)) return false;
            out.arrVal.push_back(std::move(elem));
            SkipWs();
            if (pos_ >= src_.size()) {
                err = "unterminated array";
                return false;
            }
            if (src_[pos_] == ']') {
                ++pos_;
                return true;
            }
            if (src_[pos_] != ',') {
                err = "expected ',' or ']' in array";
                return false;
            }
            ++pos_;
        }
        err = "unterminated array";
        return false;
    }

    bool ParseObject(Value& out, std::string& err) {
        ++pos_; // '{'
        out = Value{};
        out.kind = Value::Kind::Object;
        SkipWs();
        if (pos_ < src_.size() && src_[pos_] == '}') {
            ++pos_;
            return true;
        }
        while (pos_ < src_.size()) {
            SkipWs();
            std::string key;
            if (!ParseString(key, err)) return false;
            SkipWs();
            if (pos_ >= src_.size() || src_[pos_] != ':') {
                err = "expected ':' after object key";
                return false;
            }
            ++pos_;
            Value val;
            if (!ParseValue(val, err)) return false;
            out.objVal[std::move(key)] = std::move(val);
            SkipWs();
            if (pos_ >= src_.size()) {
                err = "unterminated object";
                return false;
            }
            if (src_[pos_] == '}') {
                ++pos_;
                return true;
            }
            if (src_[pos_] != ',') {
                err = "expected ',' or '}' in object";
                return false;
            }
            ++pos_;
        }
        err = "unterminated object";
        return false;
    }
};

inline bool ParseJson(std::string_view text, Value& out, std::string& err) {
    Parser p(text);
    return p.Parse(out, err);
}

} // namespace shared_engine::json
