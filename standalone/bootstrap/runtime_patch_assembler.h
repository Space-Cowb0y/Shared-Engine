// Runtime C++17 patch assembler: parses `profile.json` and assembles the standalone
// trampoline block `[code | data | fixups | unwinds | sites]` in memory directly
// from the live `GameAssembly.dll` image, eliminating build-time JSON dependencies.
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <map>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace shared_engine::runtime_patch {

struct ScopedCall {
    std::string name;
    std::uint32_t site = 0;
    std::uint32_t original = 0;
    std::uint32_t operation = 0;
    std::vector<std::uint8_t> owner;
    std::vector<std::uint8_t> methodRegister;
    bool filterReturn = false;
    bool entityFlags = false;
};

struct OptionStateAccess {
    std::string name;
    std::uint32_t site = 0;
    std::uint8_t ownerRegister = 0;
    std::uint8_t destinationRegister = 0;
};

struct InterfaceAccess {
    std::string name;
    std::uint32_t site = 0;
    std::vector<std::uint8_t> original;
    std::string kind;
    std::vector<std::uint8_t> busBytes;
    std::optional<int> ripOffset;
    std::optional<std::uint32_t> target;
};

struct RuntimeProfile {
    std::string version;
    std::array<std::uint8_t, 32> assemblySha256{};
    std::array<std::uint8_t, 32> metadataSha256{};
    std::array<std::uint8_t, 32> unityPlayerSha256{};
    std::string registryField;
    std::uint32_t updateRva = 0;
    std::vector<std::uint8_t> updatePrologue;
    std::optional<int> updateRipOffset;
    std::vector<std::uint8_t> updateUnwind;
    std::uint32_t populationNoEntitySite = 0;
    std::vector<ScopedCall> scoped;
    std::vector<OptionStateAccess> options;
    std::vector<InterfaceAccess> interfaces;
    std::map<std::string, std::vector<std::uint8_t>> unwindPrologues;
};

struct UnwindEntry {
    std::uint32_t beginOffset = 0;
    std::uint32_t endOffset = 0;
    std::uint32_t unwindInfoOffset = 0;
};

struct SitePatch {
    std::uint32_t siteRva = 0;
    std::uint32_t targetCodeOffset = 0;
    std::uint8_t totalLen = 0;
    std::uint8_t opcodeLen = 0;
    std::uint8_t opcode[2]{};
    std::uint8_t expected[24]{};
};

struct AssembledPatch {
    std::uint32_t expectedCodeRva = 0;
    std::vector<std::uint8_t> codeBytes;
    std::size_t dataOffset = 0;
    std::vector<std::uint8_t> dataBytes;
    std::size_t rodataSize = 0;
    std::size_t totalSize = 0;
    std::size_t iatOffset = 0;
    std::size_t optionsOffset = 0;
    std::vector<std::uint32_t> fixups;
    std::vector<UnwindEntry> unwinds;
    std::vector<SitePatch> sites;
};

bool ParseProfileJson(std::string_view profileJsonText, RuntimeProfile& outProfile, std::string& outError);

bool AssembleRuntimePatch(
    const RuntimeProfile& profile,
    const std::uint8_t* gameBase,
    std::size_t imageSize,
    AssembledPatch& outPatch,
    std::string& outError);

} // namespace shared_engine::runtime_patch
