#pragma once

// Configuração portátil dos atalhos de troca de conta e da ordem das janelas.
// Não depende de Win32, threads ou estado global: os códigos de tecla seguem os
// valores de MOD_* e VK da Win32 sem incluir windows.h, permitindo testes
// unitários e fuzzing isolados em qualquer plataforma.

#include "session_slots.h"
#include <array>
#include <cstdint>
#include <string>
#include <string_view>

namespace shared_engine::raccourcis {

inline constexpr std::uint32_t MODIF_ALT = 0x0001;
inline constexpr std::uint32_t MODIF_CONTROL = 0x0002;
inline constexpr std::uint32_t MODIF_SHIFT = 0x0004;
inline constexpr std::uint32_t MODIF_WIN = 0x0008;
inline constexpr std::uint32_t MODIF_NOREPEAT = 0x4000;

// Subconjunto de VK usado pelos atalhos (valores idênticos aos da Win32).
inline constexpr std::uint32_t VK_NOM_TAB = 0x09;
inline constexpr std::uint32_t VK_NOM_ENTER = 0x0D;
inline constexpr std::uint32_t VK_NOM_ESCAPE = 0x1B;
inline constexpr std::uint32_t VK_NOM_SPACE = 0x20;
inline constexpr std::uint32_t VK_NOM_PRIOR = 0x21;
inline constexpr std::uint32_t VK_NOM_NEXT = 0x22;
inline constexpr std::uint32_t VK_NOM_END = 0x23;
inline constexpr std::uint32_t VK_NOM_HOME = 0x24;
inline constexpr std::uint32_t VK_NOM_LEFT = 0x25;
inline constexpr std::uint32_t VK_NOM_UP = 0x26;
inline constexpr std::uint32_t VK_NOM_RIGHT = 0x27;
inline constexpr std::uint32_t VK_NOM_DOWN = 0x28;
inline constexpr std::uint32_t VK_NOM_INSERT = 0x2D;
inline constexpr std::uint32_t VK_NOM_DELETE = 0x2E;
inline constexpr std::uint32_t VK_NOM_0 = 0x30;
inline constexpr std::uint32_t VK_NOM_9 = 0x39;
inline constexpr std::uint32_t VK_NOM_A = 0x41;
inline constexpr std::uint32_t VK_NOM_Z = 0x5A;
inline constexpr std::uint32_t VK_NOM_NUMPAD0 = 0x60;
inline constexpr std::uint32_t VK_NOM_NUMPAD9 = 0x69;
inline constexpr std::uint32_t VK_NOM_F1 = 0x70;
inline constexpr std::uint32_t VK_NOM_F24 = 0x87;

struct Raccourci {
    std::uint32_t modificateurs = 0; // combinação de MODIF_*
    std::uint32_t vk = 0;            // código virtual da tecla principal; 0 = inativo
};

inline constexpr bool operator==(const Raccourci& a, const Raccourci& b) {
    return a.modificateurs == b.modificateurs && a.vk == b.vk;
}
inline constexpr bool operator!=(const Raccourci& a, const Raccourci& b) {
    return !(a == b);
}

inline constexpr Raccourci kRaccourciInactif{};

struct ConfigRaccourcis {
    // selection[i] ativa a (i+1)-ésima conta da ordem atual das janelas.
    std::array<Raccourci, MAX_SESSIONS> selection{};
    Raccourci suivant{};
    Raccourci precedent{};
    Raccourci deplaceGauche{};
    Raccourci deplaceDroite{};
};

// Padrão: Ctrl+1..Ctrl+9 selecionam, Ctrl+Tab / Ctrl+Shift+Tab navegam,
// Ctrl+Shift+Setas reordenam a conta atual na lista.
ConfigRaccourcis ConfigParDefaut();

struct OrdreComptes {
    // Identidades em hex FNV-1a 64 bits (16 caracteres + terminador) ou "primary".
    std::array<std::array<char, 17>, MAX_SESSIONS> identites{};
    int nombre = 0;
};

// Retorna o índice da identidade, inserindo-a no fim se ainda não constar.
// Retorna -1 quando a lista está cheia e a identidade é desconhecida.
int TrouveOuAjoute(OrdreComptes& ordre, std::string_view identite);
// Troca a identidade de posição com o vizinho (delta = -1 ou +1).
bool Deplace(OrdreComptes& ordre, std::string_view identite, int delta);
bool Retire(OrdreComptes& ordre, std::string_view identite);
// Índice na ordem ou -1 quando ausente.
int RangIdentite(const OrdreComptes& ordre, std::string_view identite);

// Texto tipo "Ctrl+Shift+Tab"; texto vazio produz atalho inativo.
bool AnalyseRaccourci(std::string_view texte, Raccourci& sortie) noexcept;
std::string EcritRaccourci(const Raccourci& valeur);

// Identidade estável de uma conta: hash FNV-1a 64 dos cinco campos do lançador.
// Campos todos vazios produzem "primary".
std::array<char, 17> IdentiteDesChamps(
    const std::array<std::array<char, 256>, 5>& champs) noexcept;
// 16 hex minúsculos ou a literal "primary".
bool IdentiteValide(std::string_view identite) noexcept;

// Formato JSON: {"select": [...], "next": "...", "prev": "...",
//                "moveLeft": "...", "moveRight": "...", "order": [...]}.
// Entradas ausentes ou malformadas caem no padrão; "order" inválida é
// descartada inteira para nunca expor uma ordem parcialmente decodificada.
void AnalyseConfig(std::string_view texte, ConfigRaccourcis& config, OrdreComptes& ordre);
std::string EcritConfig(const ConfigRaccourcis& config, const OrdreComptes& ordre);

} // namespace shared_engine::raccourcis
