#include "host/account_hotkey_config.h"
#include "test_check.h"

#include <algorithm>
#include <string>
#include <string_view>

using shared_engine::MAX_SESSIONS;
using namespace shared_engine::raccourcis;

namespace {

void DefaultsMatchDocumentedShortcuts() {
    const ConfigRaccourcis config = ConfigParDefaut();
    CHECK(config.selection[0].modificateurs == MODIF_CONTROL);
    CHECK(config.selection[0].vk == VK_NOM_0 + 1);
    CHECK(config.selection[MAX_SESSIONS - 1].vk == VK_NOM_0 + MAX_SESSIONS);
    CHECK(config.suivant.modificateurs == MODIF_CONTROL);
    CHECK(config.suivant.vk == VK_NOM_TAB);
    CHECK(config.precedent.modificateurs == (MODIF_CONTROL | MODIF_SHIFT));
    CHECK(config.precedent.vk == VK_NOM_TAB);
    CHECK(config.deplaceGauche.vk == VK_NOM_LEFT);
    CHECK(config.deplaceDroite.vk == VK_NOM_RIGHT);
}

void ParsesShortcutNames() {
    Raccourci valeur{};
    CHECK(AnalyseRaccourci("Ctrl+Shift+Tab", valeur));
    CHECK(valeur.modificateurs == (MODIF_CONTROL | MODIF_SHIFT));
    CHECK(valeur.vk == VK_NOM_TAB);

    CHECK(AnalyseRaccourci("ctrl+alt+f4", valeur));
    CHECK(valeur.modificateurs == (MODIF_CONTROL | MODIF_ALT));
    CHECK(valeur.vk == VK_NOM_F1 + 3);

    CHECK(AnalyseRaccourci("Win+Numpad7", valeur));
    CHECK(valeur.modificateurs == MODIF_WIN);
    CHECK(valeur.vk == VK_NOM_NUMPAD0 + 7);

    CHECK(AnalyseRaccourci("A", valeur));
    CHECK(valeur.modificateurs == 0);
    CHECK(valeur.vk == VK_NOM_A);

    // Texto vazio é atalho inativo, não erro.
    CHECK(AnalyseRaccourci("", valeur));
    CHECK(valeur.vk == 0);

    for (const std::string_view invalido : {
             "Ctrl+", "+Tab", "Ctrl+Ctrl+A", "Bogus+A", "Ctrl+Bogus", "F25", "Ctrl+1+2", "Alt+ "}) {
        CHECK(!AnalyseRaccourci(invalido, valeur));
    }
}

void RoundTripsShortcutText() {
    for (const std::string_view texto :
         {"Ctrl+1", "Ctrl+Shift+Tab", "Alt+F9", "Win+Numpad0", "Shift+Left", "Ctrl+Alt+Shift+Win+F24"}) {
        Raccourci valeur{};
        CHECK(AnalyseRaccourci(texto, valeur));
        CHECK(EcritRaccourci(valeur) == texto);
    }
    CHECK(EcritRaccourci(kRaccourciInactif).empty());
}

void HashesStableAccountIdentity() {
    std::array<std::array<char, 256>, 5> champs{};
    std::copy_n("5555", 5, champs[0].begin());
    std::copy_n("token-a", 8, champs[1].begin());
    const auto identite = IdentiteDesChamps(champs);
    CHECK(IdentiteValide(std::string_view(identite.data())));
    CHECK(std::string_view(identite.data()) != "primary");
    CHECK(IdentiteDesChamps(champs) == identite);

    // Ordem dos campos importa; campo extra muda o hash.
    std::array<std::array<char, 256>, 5> invertidos{};
    std::copy_n("token-a", 8, invertidos[0].begin());
    std::copy_n("5555", 5, invertidos[1].begin());
    CHECK(IdentiteDesChamps(invertidos) != identite);

    std::array<std::array<char, 256>, 5> vazios{};
    const auto primaria = IdentiteDesChamps(vazios);
    CHECK(std::string_view(primaria.data()) == "primary");

    CHECK(!IdentiteValide("deadbeef"));
    CHECK(!IdentiteValide("0123456789abcdef0"));
    CHECK(!IdentiteValide("0123456789abcdeG"));
    CHECK(IdentiteValide("0123456789abcdef"));
    CHECK(IdentiteValide("primary"));
}

void ManagesOrderDeterministically() {
    OrdreComptes ordre{};
    CHECK(TrouveOuAjoute(ordre, "aaaaaaaaaaaaaaaa") == 0);
    CHECK(TrouveOuAjoute(ordre, "bbbbbbbbbbbbbbbb") == 1);
    CHECK(TrouveOuAjoute(ordre, "primary") == 2);
    // Reinseção não duplica.
    CHECK(TrouveOuAjoute(ordre, "bbbbbbbbbbbbbbbb") == 1);
    CHECK(ordre.nombre == 3);

    CHECK(Deplace(ordre, "bbbbbbbbbbbbbbbb", -1));
    CHECK(RangIdentite(ordre, "bbbbbbbbbbbbbbbb") == 0);
    CHECK(RangIdentite(ordre, "aaaaaaaaaaaaaaaa") == 1);
    CHECK(!Deplace(ordre, "bbbbbbbbbbbbbbbb", -1)); // limite inferior
    CHECK(!Deplace(ordre, "ffffffffffffffff", 1)); // desconhecida
    CHECK(!Deplace(ordre, "primary", 1)); // última posição

    CHECK(Retire(ordre, "aaaaaaaaaaaaaaaa"));
    CHECK(ordre.nombre == 2);
    CHECK(RangIdentite(ordre, "aaaaaaaaaaaaaaaa") == -1);
    CHECK(!Retire(ordre, "aaaaaaaaaaaaaaaa"));

    // Lista cheia rejeita novas identidades.
    OrdreComptes plein{};
    for (int i = 0; i < MAX_SESSIONS; ++i) {
        char identite[17]{};
        for (int c = 0; c < 16; ++c) identite[c] = static_cast<char>('a' + ((i + c) % 26));
        CHECK(TrouveOuAjoute(plein, identite) == i);
    }
    CHECK(plein.nombre == MAX_SESSIONS);
    CHECK(TrouveOuAjoute(plein, "dddddddddddddddd") == -1);
}

void ParsesConfigJson() {
    ConfigRaccourcis config;
    OrdreComptes ordre;
    AnalyseConfig(
        "{\n"
        "  \"select\": [\"Ctrl+1\", \"Alt+F2\", \"\", \"Ctrl+4\"],\n"
        "  \"next\": \"Ctrl+Tab\",\n"
        "  \"prev\": \"Ctrl+Shift+Tab\",\n"
        "  \"moveLeft\": \"Ctrl+Shift+Left\",\n"
        "  \"moveRight\": \"Ctrl+Shift+Right\",\n"
        "  \"order\": [\"aaaaaaaaaaaaaaaa\", \"primary\", \"bbbbbbbbbbbbbbbb\"]\n"
        "}\n",
        config, ordre);
    CHECK(config.selection[0].vk == VK_NOM_0 + 1);
    CHECK(config.selection[1].vk == VK_NOM_F1 + 1);
    CHECK(config.selection[1].modificateurs == MODIF_ALT);
    CHECK(config.selection[2].vk == 0); // atalho vazio = inativo
    CHECK(config.selection[3].vk == VK_NOM_0 + 4);
    CHECK(ordre.nombre == 3);
    CHECK(RangIdentite(ordre, "primary") == 1);
}

void FallsBackPerEntryAndDiscardsInvalidOrder() {
    ConfigRaccourcis config;
    OrdreComptes ordre;
    // Atalho malformado cai no padrão; ordem com duplicata/identidade inválida é descartada inteira.
    AnalyseConfig(
        "{\"select\": [\"Bogus+Key\", \"Ctrl+2\"], \"next\": 7,"
        " \"order\": [\"aaaaaaaaaaaaaaaa\", \"aaaaaaaaaaaaaaaa\"]}",
        config, ordre);
    CHECK(config.selection[0].vk == VK_NOM_0 + 1); // padrão restaurado
    CHECK(config.selection[1].vk == VK_NOM_0 + 2);
    CHECK(config.suivant.vk == VK_NOM_TAB); // tipo errado ignora, padrão permanece
    CHECK(ordre.nombre == 0);

    // JSON quebrado: tudo no padrão, sem ordem parcial.
    AnalyseConfig("{\"select\": [\"Ctrl+1\"]", config, ordre);
    CHECK(config.selection[0].vk == VK_NOM_0 + 1);
    CHECK(ordre.nombre == 0);

    // Texto vazio: padrão puro.
    AnalyseConfig("", config, ordre);
    CHECK(config.suivant.vk == VK_NOM_TAB);
    CHECK(ordre.nombre == 0);
}

void RoundTripsConfigFile() {
    const ConfigRaccourcis attendu = ConfigParDefaut();
    OrdreComptes ordre{};
    TrouveOuAjoute(ordre, "0123456789abcdef");
    TrouveOuAjoute(ordre, "primary");
    const std::string texte = EcritConfig(attendu, ordre);

    ConfigRaccourcis relu;
    OrdreComptes ordreRelu;
    AnalyseConfig(texte, relu, ordreRelu);
    CHECK(relu.selection == attendu.selection);
    CHECK(relu.suivant.vk == attendu.suivant.vk);
    CHECK(relu.suivant.modificateurs == attendu.suivant.modificateurs);
    CHECK(relu.precedent.vk == attendu.precedent.vk);
    CHECK(relu.deplaceGauche.vk == attendu.deplaceGauche.vk);
    CHECK(relu.deplaceDroite.vk == attendu.deplaceDroite.vk);
    CHECK(ordreRelu.nombre == 2);
    CHECK(RangIdentite(ordreRelu, "0123456789abcdef") == 0);
    CHECK(RangIdentite(ordreRelu, "primary") == 1);
}

} // namespace

int main() {
    DefaultsMatchDocumentedShortcuts();
    ParsesShortcutNames();
    RoundTripsShortcutText();
    HashesStableAccountIdentity();
    ManagesOrderDeterministically();
    ParsesConfigJson();
    FallsBackPerEntryAndDiscardsInvalidOrder();
    RoundTripsConfigFile();
}
