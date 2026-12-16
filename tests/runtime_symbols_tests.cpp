// Portable C++17 unit tests for mini_json.h and runtime symbol catalog loading.
#include "client_symbols_generated.h"
#include "runtime/mini_json.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>

#define CHECK(cond)                                                                         \
    do {                                                                                    \
        if (!(cond)) {                                                                      \
            std::fprintf(stderr, "CHECK failed at %s:%d: %s\n", __FILE__, __LINE__, #cond); \
            return 1;                                                                       \
        }                                                                                   \
    } while (false)

namespace {

std::string BuildValidSymbolsJson() {
    std::string out = R"({"version":"3.9.0.0","symbols":{)";
    bool first = true;
#define APPEND_SYM(name)                                           \
    if (!first) out += ",";                                        \
    first = false;                                                 \
    out += "\"" #name "\":\"val_" #name "\"";
    SHARED_ENGINE_STRING_SYMBOLS(APPEND_SYM)
#undef APPEND_SYM
    out += R"(},"arrays":{)";
    out += R"("Ui_LayerStaticFields":["l0","l1","l2","l3","l4","l5","l6","l7","l8","l9"],)";
    out += R"("World_MapDataTextureFields":["t0","t1","t2","t3"],)";
    out += R"("World_FrustumShapeFields":["f0","f1","f2","f3"],)";
    out += R"("Entities_FactoryRefFields":["r0","r1","r2","r3","r4","r5","r6"],)";
    out += R"("Entities_SolversRefFields":["s0","s1","s2"],)";
    out += R"("Entities_OptionsRefFields":["o0","o1","o2"],)";
    out += R"("Entities_YhRefFields":["y0","y1"],)";
    out += R"("Entities_TnRefFields":["n0","n1"],)";
    out += R"("Entities_FactoryBoundsFields":["b0","b1"],)";
    out += R"("Entities_PopulationDepFields":["d0","d1","d2"])";
    out += R"(},"zoneRenderers":[)";
    out += R"({"class":"z0","mapField":"m0"},{"class":"z1","mapField":"m1"},)";
    out += R"({"class":"z2","mapField":"m2"},{"class":"z3","mapField":"m3"},)";
    out += R"({"class":"z4","mapField":"m4"},{"class":"z5","mapField":"m5"})";
    out += R"(],"staticIsolation":[)";
    out += R"({"namespace":"Core.Test","name":"Alpha","mode":"mutable"},)";
    out += R"({"namespace":"","name":"xyz","mode":"mutableAndReadonlyCollections"})";
    out += R"(]})";
    return out;
}

} // namespace

int main() {
    // 1. JSON parser round-trip and error rejection.
    {
        shared_engine::json::Value v;
        std::string err;
        CHECK(shared_engine::json::ParseJson(
            R"({"s":"ok\n\u0041","i":-42,"b":true,"n":null,"a":[1,false]})", v, err));
        CHECK(v.IsObject());
        CHECK(v.Find("s") && v.Find("s")->strVal == "ok\nA");
        CHECK(v.Find("i") && v.Find("i")->intVal == -42);
        CHECK(v.Find("b") && v.Find("b")->boolVal);
        CHECK(v.Find("n") && v.Find("n")->IsNull());
        CHECK(v.Find("a") && v.Find("a")->arrVal.size() == 2);

        shared_engine::json::Value bad;
        CHECK(!shared_engine::json::ParseJson("{unterminated", bad, err));
    }

    // 2. Runtime symbols loading populates all symbols, arrays, zoneRenderers, and staticIsolation.
    {
        const std::string validJson = BuildValidSymbolsJson();
        std::string err;
        CHECK(shared_engine::symbols::LoadRuntimeSymbols(validJson, 0x123456u, err));
        CHECK(shared_engine::symbols::AreRuntimeSymbolsLoaded());
        CHECK(std::strcmp(shared_engine::symbols::Bus_Class, "val_Bus_Class") == 0);
        CHECK(std::strcmp(shared_engine::symbols::Ui_LayerServiceClass, "val_Ui_LayerServiceClass") == 0);
        CHECK(shared_engine::symbols::Entities_PopulationNoEntitySite == 0x123456u);
        CHECK(std::strcmp(shared_engine::symbols::Ui_LayerStaticFields[9], "l9") == 0);
        CHECK(std::strcmp(shared_engine::symbols::World_ZoneRenderers[5].first, "z5") == 0);
        CHECK(std::strcmp(shared_engine::symbols::World_ZoneRenderers[5].second, "m5") == 0);
        CHECK(shared_engine::symbols::StaticIsolationClasses.size() == 2);
        CHECK(shared_engine::symbols::StaticIsolationClasses[0].mode
              == shared_engine::symbols::StaticIsolationMode::MutableOnly);
        CHECK(shared_engine::symbols::StaticIsolationClasses[1].mode
              == shared_engine::symbols::StaticIsolationMode::MutableAndReadonlyCollections);
    }

    // 3. Reject incomplete JSON missing required symbols.
    {
        std::string err;
        CHECK(!shared_engine::symbols::LoadRuntimeSymbols(
            R"({"symbols":{},"arrays":{},"zoneRenderers":[],"staticIsolation":[]})", 0u, err));
        CHECK(!err.empty());
    }

    return 0;
}
