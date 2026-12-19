#include "account_hotkey_config.h"

#include "runtime/mini_json.h"

#include <algorithm>
#include <cctype>
#include <cstdio>

namespace shared_engine::raccourcis {

namespace {

struct NomTouche {
    const char* nom;
    std::uint32_t vk;
};

// Ordenado para pesquisa binária; nomes em minúsculas.
constexpr NomTouche kTouchesNommees[] = {
    {"delete", VK_NOM_DELETE}, {"down", VK_NOM_DOWN},   {"end", VK_NOM_END},
    {"enter", VK_NOM_ENTER},   {"esc", VK_NOM_ESCAPE},  {"escape", VK_NOM_ESCAPE},
    {"home", VK_NOM_HOME},     {"insert", VK_NOM_INSERT}, {"left", VK_NOM_LEFT},
    {"pgdown", VK_NOM_NEXT},   {"pgup", VK_NOM_PRIOR},  {"right", VK_NOM_RIGHT},
    {"space", VK_NOM_SPACE},   {"tab", VK_NOM_TAB},     {"up", VK_NOM_UP},
};

std::string Minuscules(std::string_view texte) {
    std::string sortie(texte);
    std::transform(sortie.begin(), sortie.end(), sortie.begin(),
                   [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    return sortie;
}

std::string EspaceRetirado(std::string_view texte) {
    std::string sortie;
    sortie.reserve(texte.size());
    for (const char c : texte) {
        if (c != ' ' && c != '\t') sortie.push_back(c);
    }
    return sortie;
}

// Numpad0..Numpad9 e F1..F24 seguem padrões numéricos; demais nomes na tabela.
bool VkDeNomNumerico(const std::string& bas, std::uint32_t& vk) {
    if (bas.size() == 7 && bas.compare(0, 6, "numpad") == 0
        && bas[6] >= '0' && bas[6] <= '9') {
        vk = VK_NOM_NUMPAD0 + static_cast<std::uint32_t>(bas[6] - '0');
        return true;
    }
    if (bas.size() >= 2 && bas[0] == 'f') {
        std::uint32_t numero = 0;
        for (std::size_t i = 1; i < bas.size(); ++i) {
            if (bas[i] < '0' || bas[i] > '9') return false;
            numero = numero * 10 + static_cast<std::uint32_t>(bas[i] - '0');
        }
        if (numero >= 1 && numero <= 24) {
            vk = VK_NOM_F1 + numero - 1;
            return true;
        }
    }
    return false;
}

std::uint32_t VkDeNom(std::string_view nom) {
    if (nom.size() == 1) {
        const char c = nom[0];
        if (c >= 'A' && c <= 'Z') return VK_NOM_A + static_cast<std::uint32_t>(c - 'A');
        if (c >= 'a' && c <= 'z') return VK_NOM_A + static_cast<std::uint32_t>(c - 'a');
        if (c >= '0' && c <= '9') return VK_NOM_0 + static_cast<std::uint32_t>(c - '0');
        return 0;
    }
    const std::string bas = Minuscules(nom);
    const auto debut = std::begin(kTouchesNommees);
    const auto fin = std::end(kTouchesNommees);
    const auto it = std::lower_bound(debut, fin, bas,
                                     [](const NomTouche& touche, const std::string& valeur) {
                                         return touche.nom < valeur;
                                     });
    if (it != fin && bas == it->nom) return it->vk;
    std::uint32_t vk = 0;
    return VkDeNomNumerico(bas, vk) ? vk : 0;
}

const char* NomDeVk(std::uint32_t vk) {
    if (vk >= VK_NOM_A && vk <= VK_NOM_Z) {
        static char lettre[2];
        lettre[0] = static_cast<char>('A' + (vk - VK_NOM_A));
        return lettre;
    }
    if (vk >= VK_NOM_0 && vk <= VK_NOM_9) {
        static char chiffre[2];
        chiffre[0] = static_cast<char>('0' + (vk - VK_NOM_0));
        return chiffre;
    }
    if (vk >= VK_NOM_NUMPAD0 && vk <= VK_NOM_NUMPAD9) {
        static char pav[8];
        std::snprintf(pav, sizeof(pav), "Numpad%u", static_cast<unsigned>(vk - VK_NOM_NUMPAD0));
        return pav;
    }
    if (vk >= VK_NOM_F1 && vk <= VK_NOM_F24) {
        static char fn[8];
        std::snprintf(fn, sizeof(fn), "F%u", static_cast<unsigned>(vk - VK_NOM_F1 + 1));
        return fn;
    }
    for (const auto& touche : kTouchesNommees) {
        if (touche.vk == vk) {
            // Nome canônico: primeira forma da tabela para cada VK.
            switch (vk) {
            case VK_NOM_DELETE: return "Delete";
            case VK_NOM_DOWN: return "Down";
            case VK_NOM_END: return "End";
            case VK_NOM_ENTER: return "Enter";
            case VK_NOM_ESCAPE: return "Esc";
            case VK_NOM_HOME: return "Home";
            case VK_NOM_INSERT: return "Insert";
            case VK_NOM_LEFT: return "Left";
            case VK_NOM_NEXT: return "PgDown";
            case VK_NOM_PRIOR: return "PgUp";
            case VK_NOM_RIGHT: return "Right";
            case VK_NOM_SPACE: return "Space";
            case VK_NOM_TAB: return "Tab";
            case VK_NOM_UP: return "Up";
            default: return nullptr;
            }
        }
    }
    return nullptr;
}

void EcritAtalhoJson(std::string& sortie, const char* cle, const Raccourci& valeur) {
    sortie += '"';
    sortie += cle;
    sortie += "\":\"";
    sortie += EcritRaccourci(valeur);
    sortie += '"';
}

} // namespace


ConfigRaccourcis ConfigParDefaut() {
    ConfigRaccourcis config;
    for (int i = 0; i < MAX_SESSIONS; ++i) {
        config.selection[static_cast<std::size_t>(i)] =
            Raccourci{MODIF_CONTROL, VK_NOM_0 + static_cast<std::uint32_t>(i + 1)};
    }
    config.suivant = Raccourci{MODIF_CONTROL, VK_NOM_TAB};
    config.precedent = Raccourci{MODIF_CONTROL | MODIF_SHIFT, VK_NOM_TAB};
    config.deplaceGauche = Raccourci{MODIF_CONTROL | MODIF_SHIFT, VK_NOM_LEFT};
    config.deplaceDroite = Raccourci{MODIF_CONTROL | MODIF_SHIFT, VK_NOM_RIGHT};
    return config;
}


int TrouveOuAjoute(OrdreComptes& ordre, std::string_view identite) {
    const int rang = RangIdentite(ordre, identite);
    if (rang >= 0) return rang;
    if (ordre.nombre >= MAX_SESSIONS) return -1;
    auto& cible = ordre.identites[static_cast<std::size_t>(ordre.nombre)];
    std::fill(cible.begin(), cible.end(), '\0');
    std::copy(identite.begin(), identite.end(), cible.begin());
    return ordre.nombre++;
}

bool Deplace(OrdreComptes& ordre, std::string_view identite, int delta) {
    const int rang = RangIdentite(ordre, identite);
    const int cible = rang + delta;
    if (rang < 0 || cible < 0 || cible >= ordre.nombre) return false;
    std::swap(ordre.identites[static_cast<std::size_t>(rang)],
              ordre.identites[static_cast<std::size_t>(cible)]);
    return true;
}

bool Retire(OrdreComptes& ordre, std::string_view identite) {
    const int rang = RangIdentite(ordre, identite);
    if (rang < 0) return false;
    for (int i = rang; i + 1 < ordre.nombre; ++i) {
        ordre.identites[static_cast<std::size_t>(i)] =
            ordre.identites[static_cast<std::size_t>(i + 1)];
    }
    ordre.identites[static_cast<std::size_t>(--ordre.nombre)] = {};
    return true;
}

int RangIdentite(const OrdreComptes& ordre, std::string_view identite) {
    for (int i = 0; i < ordre.nombre; ++i) {
        const auto& candidate = ordre.identites[static_cast<std::size_t>(i)];
        if (identite == std::string_view(candidate.data())) return i;
    }
    return -1;
}


bool AnalyseRaccourci(std::string_view texte, Raccourci& sortie) noexcept {
    const std::string nettoye = EspaceRetirado(texte);
    if (nettoye.empty()) {
        sortie = kRaccourciInactif;
        return true;
    }
    Raccourci resultat;
    std::size_t debut = 0;
    while (debut <= nettoye.size()) {
        const std::size_t plus = nettoye.find('+', debut);
        const std::string jeton = Minuscules(nettoye.substr(
            debut, plus == std::string::npos ? std::string::npos : plus - debut));
        if (jeton.empty()) return false;
        const bool dernier = plus == std::string::npos;
        if (!dernier) {
            std::uint32_t modif = 0;
            if (jeton == "ctrl" || jeton == "control") modif = MODIF_CONTROL;
            else if (jeton == "alt") modif = MODIF_ALT;
            else if (jeton == "shift") modif = MODIF_SHIFT;
            else if (jeton == "win" || jeton == "meta") modif = MODIF_WIN;
            else return false;
            if (resultat.modificateurs & modif) return false; // modificador repetido
            resultat.modificateurs |= modif;
        } else {
            const std::uint32_t vk = VkDeNom(jeton);
            if (!vk) return false;
            resultat.vk = vk;
        }
        if (dernier) break;
        debut = plus + 1;
    }
    sortie = resultat;
    return true;
}

std::string EcritRaccourci(const Raccourci& valeur) {
    if (!valeur.vk) return "";
    std::string sortie;
    if (valeur.modificateurs & MODIF_CONTROL) sortie += "Ctrl+";
    if (valeur.modificateurs & MODIF_ALT) sortie += "Alt+";
    if (valeur.modificateurs & MODIF_SHIFT) sortie += "Shift+";
    if (valeur.modificateurs & MODIF_WIN) sortie += "Win+";
    const char* nom = NomDeVk(valeur.vk);
    if (nom) sortie += nom;
    else sortie += "?";
    return sortie;
}


std::array<char, 17> IdentiteDesChamps(
    const std::array<std::array<char, 256>, 5>& champs) noexcept {
    std::uint64_t hash = 1469598103934665603ull; // FNV-1a 64 bits, offset basis
    bool vazio = true;
    for (const auto& champ : champs) {
        for (const char c : champ) {
            if (c == '\0') break;
            vazio = false;
            hash ^= static_cast<unsigned char>(c);
            hash *= 1099511628211ull;
        }
        // Separador entre campos para evitar colisão de concatenação.
        hash ^= 0x1Full;
        hash *= 1099511628211ull;
    }
    std::array<char, 17> identite{};
    if (vazio) {
        std::copy_n("primary", 8, identite.begin());
        return identite;
    }
    static constexpr char kHex[] = "0123456789abcdef";
    for (int i = 0; i < 16; ++i) {
        identite[static_cast<std::size_t>(i)] =
            kHex[(hash >> ((15 - i) * 4)) & 0xF];
    }
    return identite;
}

bool IdentiteValide(std::string_view identite) noexcept {
    if (identite == "primary") return true;
    if (identite.size() != 16) return false;
    for (const char c : identite) {
        const bool hex = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
        if (!hex) return false;
    }
    return true;
}


void AnalyseConfig(std::string_view texte, ConfigRaccourcis& config, OrdreComptes& ordre) {
    config = ConfigParDefaut();
    ordre = {};
    if (texte.empty()) return;
    json::Value racine;
    std::string erreur;
    if (!json::ParseJson(texte, racine, erreur) || !racine.IsObject()) {
        config = ConfigParDefaut();
        ordre = {};
        return;
    }
    const auto atalho = [&config](const json::Value* valeur, Raccourci& destino) {
        if (!valeur) return;
        if (valeur->IsString()) {
            Raccourci analyse;
            if (AnalyseRaccourci(valeur->strVal, analyse)) destino = analyse;
        }
    };
    if (const auto* select = racine.Find("select")) {
        if (select->IsArray()) {
            int i = 0;
            for (const auto& item : select->arrVal) {
                if (i >= MAX_SESSIONS) break;
                if (!item.IsString()) { ++i; continue; }
                Raccourci analyse;
                if (AnalyseRaccourci(item.strVal, analyse)) {
                    config.selection[static_cast<std::size_t>(i)] = analyse;
                }
                ++i;
            }
        }
    }
    atalho(racine.Find("next"), config.suivant);
    atalho(racine.Find("prev"), config.precedent);
    atalho(racine.Find("moveLeft"), config.deplaceGauche);
    atalho(racine.Find("moveRight"), config.deplaceDroite);
    if (const auto* order = racine.Find("order")) {
        if (order->IsArray() && static_cast<int>(order->arrVal.size()) <= MAX_SESSIONS) {
            OrdreComptes lu{};
            bool valide = true;
            for (const auto& item : order->arrVal) {
                if (!item.IsString() || !IdentiteValide(item.strVal)
                    || RangIdentite(lu, item.strVal) >= 0) {
                    valide = false;
                    break;
                }
                auto& cible = lu.identites[static_cast<std::size_t>(lu.nombre)];
                std::fill(cible.begin(), cible.end(), '\0');
                std::copy(item.strVal.begin(), item.strVal.end(), cible.begin());
                ++lu.nombre;
            }
            if (valide) ordre = lu;
        }
    }
}

std::string EcritConfig(const ConfigRaccourcis& config, const OrdreComptes& ordre) {
    std::string sortie = "{\n  \"select\": [";
    for (int i = 0; i < MAX_SESSIONS; ++i) {
        if (i) sortie += ", ";
        sortie += '"';
        sortie += EcritRaccourci(config.selection[static_cast<std::size_t>(i)]);
        sortie += '"';
    }
    sortie += "],\n  ";
    EcritAtalhoJson(sortie, "next", config.suivant);
    sortie += ",\n  ";
    EcritAtalhoJson(sortie, "prev", config.precedent);
    sortie += ",\n  ";
    EcritAtalhoJson(sortie, "moveLeft", config.deplaceGauche);
    sortie += ",\n  ";
    EcritAtalhoJson(sortie, "moveRight", config.deplaceDroite);
    sortie += ",\n  \"order\": [";
    for (int i = 0; i < ordre.nombre; ++i) {
        if (i) sortie += ", ";
        sortie += '"';
        sortie += ordre.identites[static_cast<std::size_t>(i)].data();
        sortie += '"';
    }
    sortie += "]\n}\n";
    return sortie;
}

} // namespace shared_engine::raccourcis
