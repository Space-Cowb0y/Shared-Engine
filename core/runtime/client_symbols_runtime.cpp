// Runtime loader for `symbols.json` into `shared_engine::symbols`.
#include "client_symbols_generated.h"
#include "runtime/mini_json.h"

#include <deque>
#include <string>

namespace shared_engine::symbols {

namespace {

std::deque<std::string> g_stringArena;
bool g_symbolsLoaded = false;

const char* Intern(const std::string& value) {
    g_stringArena.push_back(value);
    return g_stringArena.back().c_str();
}

template <std::size_t N>
bool LoadStringArray(const json::Value& arraysObj, const char* key, std::array<const char*, N>& dst, std::string& err) {
    const auto* arr = arraysObj.Find(key);
    if (!arr || !arr->IsArray() || arr->arrVal.size() != N) {
        err = std::string("invalid or missing array symbol: ") + key;
        return false;
    }
    for (std::size_t i = 0; i < N; ++i) {
        if (!arr->arrVal[i].IsString()) {
            err = std::string("non-string element in array symbol: ") + key;
            return false;
        }
        dst[i] = Intern(arr->arrVal[i].strVal);
    }
    return true;
}

} // namespace

#define SHARED_ENGINE_DEFINE_SYM(name) const char* name = "";
SHARED_ENGINE_STRING_SYMBOLS(SHARED_ENGINE_DEFINE_SYM)
#undef SHARED_ENGINE_DEFINE_SYM

std::uint32_t Entities_PopulationNoEntitySite = 0u;

std::array<const char*, 10> Ui_LayerStaticFields{};
std::array<const char*, 4> World_MapDataTextureFields{};
std::array<const char*, 4> World_FrustumShapeFields{};
std::array<const char*, 7> Entities_FactoryRefFields{};
std::array<const char*, 3> Entities_SolversRefFields{};
std::array<const char*, 3> Entities_OptionsRefFields{};
std::array<const char*, 2> Entities_YhRefFields{};
std::array<const char*, 2> Entities_TnRefFields{};
std::array<const char*, 2> Entities_FactoryBoundsFields{};
std::array<const char*, 3> Entities_PopulationDepFields{};

std::array<std::pair<const char*, const char*>, 6> World_ZoneRenderers{};
std::vector<StaticIsolationEntry> StaticIsolationClasses{};

bool LoadRuntimeSymbols(std::string_view symbolsJsonText, std::uint32_t populationNoEntitySite, std::string& outError) {
    json::Value root;
    if (!json::ParseJson(symbolsJsonText, root, outError) || !root.IsObject()) {
        if (outError.empty()) outError = "symbols.json root is not an object";
        return false;
    }
    const auto* symsObj = root.Find("symbols");
    const auto* arrsObj = root.Find("arrays");
    const auto* zonesArr = root.Find("zoneRenderers");
    const auto* siArr = root.Find("staticIsolation");
    if (!symsObj || !symsObj->IsObject() || !arrsObj || !arrsObj->IsObject()
        || !zonesArr || !zonesArr->IsArray() || !siArr || !siArr->IsArray()) {
        outError = "symbols.json missing required sections";
        return false;
    }

    g_stringArena.clear();
    g_symbolsLoaded = false;

#define SHARED_ENGINE_LOAD_SYM(name) \
    do { \
        const auto* v = symsObj->Find(#name); \
        if (!v || !v->IsString() || v->strVal.empty()) { \
            outError = "missing symbol: " #name; \
            return false; \
        } \
        name = Intern(v->strVal); \
    } while (false);

    SHARED_ENGINE_STRING_SYMBOLS(SHARED_ENGINE_LOAD_SYM)
#undef SHARED_ENGINE_LOAD_SYM

    if (!LoadStringArray(*arrsObj, "Ui_LayerStaticFields", Ui_LayerStaticFields, outError)
        || !LoadStringArray(*arrsObj, "World_MapDataTextureFields", World_MapDataTextureFields, outError)
        || !LoadStringArray(*arrsObj, "World_FrustumShapeFields", World_FrustumShapeFields, outError)
        || !LoadStringArray(*arrsObj, "Entities_FactoryRefFields", Entities_FactoryRefFields, outError)
        || !LoadStringArray(*arrsObj, "Entities_SolversRefFields", Entities_SolversRefFields, outError)
        || !LoadStringArray(*arrsObj, "Entities_OptionsRefFields", Entities_OptionsRefFields, outError)
        || !LoadStringArray(*arrsObj, "Entities_YhRefFields", Entities_YhRefFields, outError)
        || !LoadStringArray(*arrsObj, "Entities_TnRefFields", Entities_TnRefFields, outError)
        || !LoadStringArray(*arrsObj, "Entities_FactoryBoundsFields", Entities_FactoryBoundsFields, outError)
        || !LoadStringArray(*arrsObj, "Entities_PopulationDepFields", Entities_PopulationDepFields, outError)) {
        return false;
    }

    if (zonesArr->arrVal.size() != World_ZoneRenderers.size()) {
        outError = "zoneRenderers length mismatch";
        return false;
    }
    for (std::size_t i = 0; i < World_ZoneRenderers.size(); ++i) {
        const auto& item = zonesArr->arrVal[i];
        const auto* cls = item.Find("class");
        const auto* fld = item.Find("mapField");
        if (!cls || !cls->IsString() || !fld || !fld->IsString()) {
            outError = "invalid zoneRenderer entry";
            return false;
        }
        World_ZoneRenderers[i] = {Intern(cls->strVal), Intern(fld->strVal)};
    }

    StaticIsolationClasses.clear();
    StaticIsolationClasses.reserve(siArr->arrVal.size());
    for (const auto& item : siArr->arrVal) {
        const auto* ns = item.Find("namespace");
        const auto* nm = item.Find("name");
        const auto* md = item.Find("mode");
        if (!ns || !ns->IsString() || !nm || !nm->IsString() || !md || !md->IsString()) {
            outError = "invalid staticIsolation entry";
            return false;
        }
        const auto mode = md->strVal == "mutableAndReadonlyCollections"
            ? StaticIsolationMode::MutableAndReadonlyCollections
            : StaticIsolationMode::MutableOnly;
        StaticIsolationClasses.push_back(StaticIsolationEntry{Intern(ns->strVal), Intern(nm->strVal), mode});
    }

    Entities_PopulationNoEntitySite = populationNoEntitySite;
    g_symbolsLoaded = true;
    return true;
}

bool AreRuntimeSymbolsLoaded() noexcept {
    return g_symbolsLoaded;
}

} // namespace shared_engine::symbols
