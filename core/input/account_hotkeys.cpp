#include "account_hotkeys.h"

#include "presentation/view_state.h"
#include "presentation/window_visibility.h"
#include "runtime/journal.h"
#include "runtime/log_files.h"

#include <windows.h>

#include <algorithm>
#include <cstdio>
#include <string>
#include <string_view>
#include <vector>

namespace shared_engine {

#ifdef DOFUS_SHARED_ENGINE

namespace {

using raccourcis::ConfigRaccourcis;
using raccourcis::OrdreComptes;
using raccourcis::Raccourci;

constexpr wchar_t kFichierConfig[] = L"shared-engine-hotkeys.json";
constexpr wchar_t kVarDesactivation[] = L"SHARED_ENGINE_DISABLE_HOTKEYS";

// IDs privados do WM_HOTKEY; não devem colidir com nenhum outro uso do engine.
constexpr std::uint32_t kIdBase = 0x0000AE00;
constexpr std::uint32_t kIdSuivant = kIdBase + 0x20;
constexpr std::uint32_t kIdPrecedent = kIdBase + 0x21;
constexpr std::uint32_t kIdDeplaceGauche = kIdBase + 0x22;
constexpr std::uint32_t kIdDeplaceDroite = kIdBase + 0x23;

ConfigRaccourcis g_config;
OrdreComptes g_ordre;
bool g_initialise = false;
bool g_desactive = false;
bool g_journaliseEnregistrement = false;
HWND g_fenetreInscrite = nullptr;

std::wstring DossierModule() {
    HMODULE module = nullptr;
    GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS
                           | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                       reinterpret_cast<const wchar_t*>(&DossierModule), &module);
    auto chemin = LogModulePath(module);
    const auto separateur = chemin.find_last_of(L'\\');
    if (separateur == std::wstring::npos) return {};
    chemin.resize(separateur + 1);
    return chemin;
}

std::wstring CheminConfig() {
    return LogPathInDirectory(DossierModule(), kFichierConfig);
}

std::string LitFichierConfig(const std::wstring& chemin) {
    const HANDLE fichier = CreateFileW(chemin.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr,
                                       OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (fichier == INVALID_HANDLE_VALUE) return {};
    constexpr DWORD kTailleMax = 64 * 1024;
    std::string contenu(kTailleMax, '\0');
    DWORD lu = 0;
    const BOOL ok = ReadFile(fichier, contenu.data(), kTailleMax, &lu, nullptr);
    CloseHandle(fichier);
    if (!ok) return {};
    contenu.resize(lu);
    return contenu;
}

void EcritFichierConfig(const std::wstring& chemin, std::string_view contenu) {
    const std::wstring temporaire = chemin + L".tmp";
    const HANDLE fichier = CreateFileW(temporaire.c_str(), GENERIC_WRITE, 0, nullptr,
                                       CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (fichier == INVALID_HANDLE_VALUE) {
        Log("hotkeys=save_failed");
        return;
    }
    DWORD ecrit = 0;
    const BOOL ok = WriteFile(fichier, contenu.data(), static_cast<DWORD>(contenu.size()), &ecrit, nullptr)
        && ecrit == contenu.size();
    CloseHandle(fichier);
    if (!ok || !MoveFileExW(temporaire.c_str(), chemin.c_str(),
                            MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
        DeleteFileW(temporaire.c_str());
        Log("hotkeys=save_failed");
        return;
    }
    Log("hotkeys=saved");
}

void ChargeSiBesoin() {
    if (g_initialise) return;
    g_initialise = true;
    wchar_t valeur[2]{};
    if (GetEnvironmentVariableW(kVarDesactivation, valeur, 2) == 1 && valeur[0] == L'1') {
        g_desactive = true;
        Log("hotkeys=disabled");
        return;
    }
    g_config = raccourcis::ConfigParDefaut();
    const auto chemin = CheminConfig();
    if (chemin.empty()) {
        Log("hotkeys=defaults");
        return;
    }
    const std::string contenu = LitFichierConfig(chemin);
    if (contenu.empty()) {
        Log("hotkeys=defaults");
        return;
    }
    raccourcis::AnalyseConfig(contenu, g_config, g_ordre);
    Log("hotkeys=loaded");
}

void SauvegardeOrdre() {
    const auto chemin = CheminConfig();
    if (chemin.empty()) return;
    EcritFichierConfig(chemin, raccourcis::EcritConfig(g_config, g_ordre));
}

// A janela que recebe os WM_HOTKEY: a primeira janela secundária viva.
HWND FenetreCible() {
    for (int s = PREMIERE_SESSION_SECONDAIRE; s < MAX_SESSIONS; ++s) {
        if (vues[s].window && IsWindow(vues[s].window)) return vues[s].window;
    }
    return nullptr;
}

int EnregistreAtalhos(HWND fenetre) {
    int nombre = 0;
    const auto enregistre = [fenetre, &nombre](std::uint32_t id, const Raccourci& raccourci) {
        if (!raccourci.vk) return;
        if (RegisterHotKey(fenetre, id, MOD_NOREPEAT | raccourci.modificateurs, raccourci.vk)) {
            ++nombre;
        }
    };
    for (int i = 0; i < MAX_SESSIONS; ++i) {
        enregistre(kIdBase + static_cast<std::uint32_t>(i), g_config.selection[static_cast<std::size_t>(i)]);
    }
    enregistre(kIdSuivant, g_config.suivant);
    enregistre(kIdPrecedent, g_config.precedent);
    enregistre(kIdDeplaceGauche, g_config.deplaceGauche);
    enregistre(kIdDeplaceDroite, g_config.deplaceDroite);
    return nombre;
}

void DesenregistreAtalhos() {
    if (!g_fenetreInscrite) return;
    const auto desenregistre = [](std::uint32_t id) {
        UnregisterHotKey(g_fenetreInscrite, id);
    };
    for (int i = 0; i < MAX_SESSIONS; ++i) desenregistre(kIdBase + static_cast<std::uint32_t>(i));
    desenregistre(kIdSuivant);
    desenregistre(kIdPrecedent);
    desenregistre(kIdDeplaceGauche);
    desenregistre(kIdDeplaceDroite);
    g_fenetreInscrite = nullptr;
}

bool SessionActive(int s) {
    if (s == 0) return fenetrePrincipaleUnity && IsWindow(fenetrePrincipaleUnity);
    return EstSessionSecondaire(s) && vues[s].window && IsWindow(vues[s].window);
}

// Slots ativos na ordem persistente; identidades novas entram no fim da ordem.
std::vector<int> SlotsActifsOrdonnes() {
    struct SlotClasse {
        int rang;
        int slot;
    };
    std::vector<SlotClasse> classes;
    for (int s = 0; s < MAX_SESSIONS; ++s) {
        if (!SessionActive(s)) continue;
        const int rang = raccourcis::TrouveOuAjoute(g_ordre, IdentiteSession(s));
        classes.push_back({rang < 0 ? MAX_SESSIONS + s : rang, s});
    }
    std::stable_sort(classes.begin(), classes.end(), [](const SlotClasse& a, const SlotClasse& b) {
        return a.rang < b.rang;
    });
    std::vector<int> slots;
    slots.reserve(classes.size());
    for (const auto& c : classes) slots.push_back(c.slot);
    return slots;
}

void BasculeVersSession(int s) {
    HWND cible = s == 0 ? fenetrePrincipaleUnity : vues[s].window;
    if (!cible || !IsWindow(cible)) return;
    if (GetForegroundWindow() == cible) return;
    if (IsIconic(cible)) ShowWindow(cible, SW_RESTORE);
    if (SetForegroundWindow(cible)) {
        Log("hotkeys=switch_session");
        return;
    }
    // Fallback para quando a thread perdeu o direito de primeiro plano:
    // anexa temporariamente à thread que o detém.
    const DWORD threadCible = GetCurrentThreadId();
    const HWND avantPlan = GetForegroundWindow();
    const DWORD threadAvantPlan = avantPlan ? GetWindowThreadProcessId(avantPlan, nullptr) : 0;
    if (threadAvantPlan && threadAvantPlan != threadCible
        && AttachThreadInput(threadAvantPlan, threadCible, TRUE)) {
        SetForegroundWindow(cible);
        BringWindowToTop(cible);
        AttachThreadInput(threadAvantPlan, threadCible, FALSE);
        Log("hotkeys=switch_session");
    }
}

bool PremierPlanoDoProcesso() {
    const HWND avantPlan = GetForegroundWindow();
    if (!avantPlan) return false;
    DWORD pid = 0;
    GetWindowThreadProcessId(avantPlan, &pid);
    return pid == GetCurrentProcessId();
}

} // namespace


void MemoriseIdentiteSession(int s, const hot_attach::LauncherFields& champs) {
    if (!EstSessionValide(s)) return;
    identitesSessions[static_cast<std::size_t>(s)] = raccourcis::IdentiteDesChamps(champs);
}

const char* IdentiteSession(int s) {
    if (!EstSessionValide(s)) return "";
    if (s == 0) return "primary";
    const auto& memorisee = identitesSessions[static_cast<std::size_t>(s)];
    if (memorisee[0] != '\0') return memorisee.data();
    // Slot ativo sem staging conhecido: identidade posicional estável apenas
    // para esta execução (não passa na validação de formato e nunca é salva).
    static std::array<std::array<char, 17>, MAX_SESSIONS> posicional{};
    auto& caiu = posicional[static_cast<std::size_t>(s)];
    if (caiu[0] == '\0') {
        const int ecrit = std::snprintf(caiu.data(), caiu.size(), "slot-%d", s);
        if (ecrit <= 0) return "";
    }
    return caiu.data();
}


void ActualiseInscriptionRaccourcisComptes() {
    ChargeSiBesoin();
    if (g_desactive) return;
    if (g_fenetreInscrite && !IsWindow(g_fenetreInscrite)) g_fenetreInscrite = nullptr;
    const HWND cible = FenetreCible();
    if (cible == g_fenetreInscrite) return;
    DesenregistreAtalhos();
    if (!cible) return;
    if (EnregistreAtalhos(cible) > 0) {
        g_fenetreInscrite = cible;
        if (!g_journaliseEnregistrement) {
            g_journaliseEnregistrement = true;
            Log("hotkeys=registered");
        }
    }
}

bool SurRaccourciCompte(std::uint32_t id) {
    if (g_desactive) return false;
    const bool estSelection = id >= kIdBase && id < kIdBase + MAX_SESSIONS;
    if (!estSelection && id != kIdSuivant && id != kIdPrecedent
        && id != kIdDeplaceGauche && id != kIdDeplaceDroite) {
        return false;
    }
    // Não age quando outro aplicativo está em primeiro plano; a combinação já
    // foi consumida pelo RegisterHotKey global, então ao menos não surpreende.
    if (!PremierPlanoDoProcesso()) return true;
    ChargeSiBesoin();
    if (estSelection) {
        const auto slots = SlotsActifsOrdonnes();
        const std::size_t rang = id - kIdBase;
        if (rang < slots.size()) BasculeVersSession(slots[rang]);
        return true;
    }
    if (id == kIdDeplaceGauche || id == kIdDeplaceDroite) {
        const int focus = SessionFenetrePremierPlan();
        if (!EstSessionValide(focus)) return true;
        const int delta = id == kIdDeplaceGauche ? -1 : 1;
        if (raccourcis::Deplace(g_ordre, IdentiteSession(focus), delta)) {
            SauvegardeOrdre();
            Log("hotkeys=order_moved");
        }
        return true;
    }
    const auto slots = SlotsActifsOrdonnes();
    if (slots.empty()) return true;
    const int focus = SessionFenetrePremierPlan();
    const auto trouve = std::find(slots.begin(), slots.end(), focus);
    std::size_t rang;
    if (trouve == slots.end()) {
        rang = 0; // foco fora das contas: próxima vai à primeira, anterior à última
        if (id == kIdPrecedent) rang = slots.size() - 1;
    } else {
        const std::size_t taille = slots.size();
        const std::size_t position = static_cast<std::size_t>(trouve - slots.begin());
        rang = id == kIdSuivant ? (position + 1) % taille : (position + taille - 1) % taille;
    }
    BasculeVersSession(slots[rang]);
    return true;
}

#endif // DOFUS_SHARED_ENGINE

} // namespace shared_engine
