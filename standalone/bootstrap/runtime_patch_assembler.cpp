// Runtime C++17 port of `patch_profiles.assemble_standalone_patch`.
#include "standalone/bootstrap/runtime_patch_assembler.h"
#include "core/runtime/mini_json.h"

#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <cstring>
#include <unordered_map>

namespace shared_engine::runtime_patch {

namespace {

constexpr std::uint32_t kViewsSecondary = 8;
constexpr std::uint32_t kOptionSlotSize = 32;
constexpr std::uint32_t kInterfaceOffset = 16;
constexpr std::uint32_t kOriginauxOffset = 88;
constexpr std::uint32_t kTrampolineInterfaceOffset = 64;

const std::vector<std::uint8_t> kUpdatePrologue{0x40, 0x57, 0x48, 0x83, 0xEC, 0x20};
const std::vector<std::uint8_t> kMethodRcx{0x48, 0x89, 0x4C, 0x24, 0x28};
const std::vector<std::uint8_t> kMethodRdx{0x48, 0x89, 0x54, 0x24, 0x28};
const std::vector<std::uint8_t> kMethodR8{0x4C, 0x89, 0x44, 0x24, 0x28};
const std::vector<std::uint8_t> kMethodR9{0x4C, 0x89, 0x4C, 0x24, 0x28};
const std::vector<std::uint8_t> kMethodPile5{0x48, 0x8B, 0x44, 0x24, 0x60, 0x48, 0x89, 0x44, 0x24, 0x28};
const std::vector<std::uint8_t> kNoOwner{0x45, 0x33, 0xC0};
const std::vector<std::uint8_t> kOwnerR9{0x4D, 0x8B, 0xC1};
const std::vector<std::uint8_t> kOwnerRcx20{0x4C, 0x8B, 0x41, 0x20};
const std::vector<std::uint8_t> kOwnerRcx18{0x4C, 0x8B, 0x41, 0x18};

struct InterfaceEntrySpec {
    std::uint32_t operation;
    const std::vector<std::uint8_t>* owner;
    const std::vector<std::uint8_t>* methodReg;
};

const std::unordered_map<std::string, InterfaceEntrySpec>& GetInterfaceEntries() {
    static const std::unordered_map<std::string, InterfaceEntrySpec> kTable{
        {"constructeur", {44, &kNoOwner, &kMethodR9}},
        {"constructeur_position", {46, &kOwnerR9, &kMethodPile5}},
        {"rayon_panneau", {47, &kNoOwner, &kMethodR9}},
        {"charge_options", {48, &kNoOwner, &kMethodR8}},
        {"verifie_option", {49, &kNoOwner, &kMethodRdx}},
        {"initialise_rendu_entites", {50, &kNoOwner, &kMethodRdx}},
        {"prepare_interaction_carte", {52, &kNoOwner, &kMethodRdx}},
        {"recycle_entite", {54, &kNoOwner, &kMethodRdx}},
        {"charge_vue", {63, &kNoOwner, &kMethodR8}},
        {"apparence_entite", {64, &kNoOwner, &kMethodR8}},
        {"souris_grille", {66, &kNoOwner, &kMethodR8}},
        {"souris_curseur", {67, &kNoOwner, &kMethodRdx}},
        {"souris_curseur_update", {67, &kNoOwner, &kMethodRdx}},
        {"composition_visuelle", {69, &kOwnerRcx20, &kMethodRdx}},
        {"init_services_visuels", {69, &kOwnerRcx18, &kMethodRdx}},
        {"evenement_local", {70, &kNoOwner, &kMethodR8}},
        {"evenement_local_type", {71, &kNoOwner, &kMethodR9}},
        {"camera_de_session", {72, &kNoOwner, &kMethodRcx}},
        {"document_de_session", {73, &kNoOwner, &kMethodRdx}},
        {"focus_de_session", {74, &kNoOwner, &kMethodRcx}},
        {"zone_ecran_de_session", {75, &kNoOwner, &kMethodRdx}},
        {"largeur_ecran_de_session", {76, &kNoOwner, &kMethodRcx}},
        {"hauteur_ecran_de_session", {77, &kNoOwner, &kMethodRcx}},
        {"scene_active_de_session", {79, &kNoOwner, &kMethodRcx}},
        {"visibilite_entite", {86, &kNoOwner, &kMethodRdx}},
        {"deplacement_entite", {87, &kNoOwner, &kMethodR8}},
        {"evenement_reseau", {88, &kOwnerR9, &kMethodPile5}},
        {"mise_a_jour_carte", {89, &kNoOwner, &kMethodRdx}},
        {"initialise_convertisseurs_acteurs", {90, &kNoOwner, &kMethodRdx}},
        {"cree_info_acteur_type", {91, &kNoOwner, &kMethodR9}},
        {"convertit_acteur_carte", {92, &kNoOwner, &kMethodR8}},
        {"registre_convertisseur", {93, &kNoOwner, &kMethodRdx}},
        {"focus_application_compositeur", {94, &kNoOwner, &kMethodR8}},
        {"mode_arriere_plan_carte", {95, &kNoOwner, &kMethodRdx}},
        {"distribution_souris_capture", {96, &kOwnerR9, &kMethodPile5}},
        {"distribution_souris_panneau", {97, &kOwnerR9, &kMethodPile5}},
        {"document_ui_statique", {98, &kNoOwner, &kMethodRcx}},
        {"racine_ui_statique", {99, &kNoOwner, &kMethodRcx}},
        {"automate_carte_epf_18", {100, &kNoOwner, &kMethodRdx}},
        {"automate_carte_epf_10", {101, &kNoOwner, &kMethodRdx}},
        {"automate_carte_ue_18", {102, &kNoOwner, &kMethodRdx}},
        {"automate_carte_ue_28", {103, &kNoOwner, &kMethodRdx}},
        {"mise_a_jour_combat_input", {104, &kNoOwner, &kMethodRdx}},
        {"focus_audio_application", {105, &kNoOwner, &kMethodR8}},
        {"sonde_exception_unity", {107, &kNoOwner, &kMethodR9}},
        {"position_souris_legacy", {108, &kNoOwner, &kMethodRdx}},
        {"activation_element_sol", {109, &kNoOwner, &kMethodRdx}},
        {"automate_fleche_bordure", {110, &kNoOwner, &kMethodRdx}},
        {"automate_popup_quantite_position", {111, &kNoOwner, &kMethodRdx}},
        {"automate_previsu_combat", {112, &kNoOwner, &kMethodRdx}},
        {"automate_popup_quantite_focus", {114, &kNoOwner, &kMethodRdx}},
        {"automate_reseau_gzk_10", {115, &kNoOwner, &kMethodRdx}},
        {"automate_reseau_gzk_18", {116, &kNoOwner, &kMethodRdx}},
        {"traite_file_reseau_gzk", {117, &kNoOwner, &kMethodRdx}},
        {"automate_placement_combat", {118, &kNoOwner, &kMethodRdx}},
        {"automate_chemin_combat", {119, &kNoOwner, &kMethodRdx}},
        {"automate_delai_combat", {120, &kNoOwner, &kMethodRdx}},
        {"automate_sequenceur_gph", {122, &kNoOwner, &kMethodRdx}},
        {"automate_previsu_combat_18", {123, &kNoOwner, &kMethodRdx}},
        {"automate_reprise_combat", {124, &kNoOwner, &kMethodRdx}},
        {"mise_a_jour_selection_cellules", {125, &kNoOwner, &kMethodRdx}},
        {"retrait_selection_cellules", {126, &kNoOwner, &kMethodR8}},
        {"automate_drag_carte_ui", {129, &kNoOwner, &kMethodRdx}},
        {"automate_focus_menu_contextuel", {130, &kNoOwner, &kMethodRdx}},
        {"automate_vie_personnage", {131, &kNoOwner, &kMethodRdx}},
        {"transition_carte_epa_1", {132, &kNoOwner, &kMethodRdx}},
        {"transition_carte_epa_2", {133, &kNoOwner, &kMethodR8}},
        {"flou_panneau", {134, &kNoOwner, &kMethodRdx}},
        {"fenetre_session_hwnd", {135, &kNoOwner, &kMethodRcx}},
        {"titre_fenetre_eyb", {136, &kNoOwner, &kMethodR8}},
        {"automate_icone_fenetre_eyb", {137, &kNoOwner, &kMethodRdx}},
        {"uu_release_ensemble", {138, &kNoOwner, &kMethodRdx}},
        {"uu_release_carte", {139, &kNoOwner, &kMethodR8}},
        {"rafraichit_slot_disabled", {143, &kNoOwner, &kMethodRdx}},
        {"rafraichit_slot_timer", {143, &kNoOwner, &kMethodRdx}},
        {"rafraichit_slot_quantite", {143, &kNoOwner, &kMethodRdx}},
        {"demarre_icones_entites", {144, &kNoOwner, &kMethodRdx}},
        {"cree_icone_entite", {145, &kNoOwner, &kMethodR9}},
        {"initialise_service_textes_exu", {148, &kNoOwner, &kMethodRdx}},
        {"met_a_jour_post_process", {149, &kNoOwner, &kMethodRdx}},
        {"recupere_texte_flottant_exu", {151, &kNoOwner, &kMethodRdx}},
        {"ajoute_composant_texte_style", {152, &kNoOwner, &kMethodRdx}},
        {"reset_console_debug_eob", {153, &kNoOwner, &kMethodRdx}},
        {"automate_infobulle_cours", {154, &kNoOwner, &kMethodRdx}},
        {"automate_page_boutique", {159, &kNoOwner, &kMethodRdx}},
        {"sauvegarde_options", {161, &kNoOwner, &kMethodR8}},
        {"automate_onglet_options_10", {162, &kNoOwner, &kMethodRdx}},
        {"automate_onglet_options_18", {163, &kNoOwner, &kMethodRdx}},
        {"demarre_regen_vie_hh", {164, &kNoOwner, &kMethodR8}},
        {"automate_regen_vie_hh", {165, &kNoOwner, &kMethodRdx}},
        {"automate_entites_euz_10", {166, &kNoOwner, &kMethodRdx}},
        {"automate_entites_euz_20", {167, &kNoOwner, &kMethodRdx}},
        {"automate_entites_evh_20", {168, &kNoOwner, &kMethodRdx}},
        {"automate_audio_init_ezn", {170, &kNoOwner, &kMethodRdx}},
        {"automate_audio_menu_ezn", {171, &kNoOwner, &kMethodRdx}},
        {"applique_volumes_audio_ezn", {172, &kNoOwner, &kMethodRdx}},
        {"joue_musique_audio_ezn", {173, &kNoOwner, &kMethodR8}},
        {"sons_carte_audio_ezn", {174, &kNoOwner, &kMethodR8}},
        {"sons_position_audio_ezn", {175, &kNoOwner, &kMethodR9}},
        {"automate_son_event_ezn", {176, &kNoOwner, &kMethodRdx}},
        {"automate_entites_evh_10", {178, &kNoOwner, &kMethodRdx}},
        {"automate_entites_evh_28", {179, &kNoOwner, &kMethodRdx}},
        {"reset_entites_evh", {180, &kNoOwner, &kMethodRdx}},
        {"reset_icones_ewm", {181, &kNoOwner, &kMethodRdx}},
        {"cree_conteneur_icone_entite", {182, &kNoOwner, &kMethodRdx}},
        {"automate_mode_creature_ext", {183, &kNoOwner, &kMethodRdx}},
        {"automate_cache_combat_fxw_10", {184, &kNoOwner, &kMethodRdx}},
        {"automate_cache_combat_fxw_18", {185, &kNoOwner, &kMethodRdx}},
        {"prepare_infobulle_manipulateur", {186, &kNoOwner, &kMethodRdx}},
        {"automate_infobulle_combat_fyu", {187, &kNoOwner, &kMethodRdx}},
        {"ecrit_option_json", {188, &kNoOwner, &kMethodR8}},
        {"infobulle_banniere_timer", {189, &kNoOwner, &kMethodRdx}},
        {"infobulle_banniere_timer_6", {189, &kNoOwner, &kMethodRdx}},
        {"infobulle_banniere_timer_10", {189, &kNoOwner, &kMethodRdx}},
        {"automate_audio_init_ezn_10", {190, &kNoOwner, &kMethodRdx}},
        {"pause_audio_application", {191, &kNoOwner, &kMethodR8}},
        {"auto_mute_audio_inactif", {192, &kNoOwner, &kMethodRdx}},
        {"volume_global_audio_ezn", {193, &kNoOwner, &kMethodR8}},
        {"audio_master_eyo", {194, &kNoOwner, &kMethodRdx}},
        {"automate_son_anime_ezn", {195, &kNoOwner, &kMethodRdx}},
        {"automate_apparition_joueur_fdn", {196, &kNoOwner, &kMethodRdx}},
        {"url_video_partagee", {197, &kNoOwner, &kMethodR8}},
        {"arret_jeu_options", {198, &kNoOwner, &kMethodRdx}},
        {"init_onglet_options", {199, &kOwnerR9, &kMethodPile5}},
        {"effet_sort_eal", {200, &kNoOwner, &kMethodR8}},
        {"joue_ambiance_audio_ezn", {201, &kNoOwner, &kMethodR8}},
        {"play_music_inner_ezn", {202, &kNoOwner, &kMethodR8}},
        {"play_amb_inner_ezn", {203, &kNoOwner, &kMethodR8}},
        {"release_music_instance_audio", {204, &kNoOwner, &kMethodRdx}},
        {"sauvegarde_conteneur_options_json", {205, &kNoOwner, &kMethodRdx}},
        {"dofus_cursor_reset", {206, &kNoOwner, &kMethodRcx}},
        {"dofus_cursor_update_texture", {206, &kNoOwner, &kMethodRcx}},
        {"dofus_cursor_apply", {207, &kNoOwner, &kMethodRdx}},
        {"dofus_cursor_clear_layers", {207, &kNoOwner, &kMethodRdx}},
        {"dofus_cursor_enable_layers", {208, &kNoOwner, &kMethodR8}},
        {"dofus_cursor_remove", {208, &kNoOwner, &kMethodR8}},
        {"automate_attente_jeton_relogin", {211, &kNoOwner, &kMethodRdx}},
        {"constructeur_ecran_auth_bdc", {212, &kNoOwner, &kMethodR9}},
        {"affiche_banniere_minimap", {218, &kNoOwner, &kMethodR8}},
    };
    return kTable;
}

std::size_t AlignUp(std::size_t value, std::size_t alignment) {
    return (value + alignment - 1) / alignment * alignment;
}

void AppendBytes(std::vector<std::uint8_t>& dst, const std::vector<std::uint8_t>& src) {
    dst.insert(dst.end(), src.begin(), src.end());
}

void AppendBytes(std::vector<std::uint8_t>& dst, std::initializer_list<std::uint8_t> src) {
    dst.insert(dst.end(), src.begin(), src.end());
}

void AppendI32(std::vector<std::uint8_t>& dst, std::int32_t v) {
    std::uint8_t buf[4]{};
    std::memcpy(buf, &v, 4);
    dst.insert(dst.end(), buf, buf + 4);
}

void AppendU32(std::vector<std::uint8_t>& dst, std::uint32_t v) {
    std::uint8_t buf[4]{};
    std::memcpy(buf, &v, 4);
    dst.insert(dst.end(), buf, buf + 4);
}

std::vector<std::uint8_t> Branch(std::initializer_list<std::uint8_t> opcode, std::uint32_t current, std::uint32_t target) {
    std::vector<std::uint8_t> out(opcode);
    const auto rel = static_cast<std::int32_t>(
        static_cast<std::int64_t>(target) - static_cast<std::int64_t>(current)
        - static_cast<std::int64_t>(opcode.size()) - 4);
    AppendI32(out, rel);
    return out;
}

std::vector<std::uint8_t> OptionExpectedBytes(const OptionStateAccess& access) {
    return {
        0x48,
        0x8B,
        static_cast<std::uint8_t>(0x80u | (static_cast<unsigned>(access.destinationRegister) << 3)),
        0xB8, 0x00, 0x00, 0x00,
    };
}

std::vector<std::uint8_t> InitWrapper(std::uint32_t rva, std::uint32_t original, std::uint32_t callback, std::uint32_t optionsRva) {
    std::vector<std::uint8_t> code{0x48, 0x83, 0xEC, 0x38};
    AppendBytes(code, Branch({0xE8}, rva + static_cast<std::uint32_t>(code.size()), original));
    AppendBytes(code, {0x48, 0x89, 0x44, 0x24, 0x20, 0x85, 0xC0});
    const std::uint32_t callRva = rva + static_cast<std::uint32_t>(code.size()) + 2;
    std::vector<std::uint8_t> invoke = Branch({0x48, 0x8D, 0x0D}, callRva, 0);
    if (optionsRva != 0) {
        AppendBytes(invoke, Branch({0x48, 0x8D, 0x15}, callRva + static_cast<std::uint32_t>(invoke.size()), optionsRva));
    } else {
        AppendBytes(invoke, {0x31, 0xD2});
    }
    AppendBytes(invoke, Branch({0xFF, 0x15}, callRva + static_cast<std::uint32_t>(invoke.size()), callback));
    code.push_back(0x74);
    code.push_back(static_cast<std::uint8_t>(invoke.size()));
    AppendBytes(code, invoke);
    AppendBytes(code, {0x48, 0x8B, 0x44, 0x24, 0x20, 0x48, 0x83, 0xC4, 0x38, 0xC3});
    return code;
}

std::vector<std::uint8_t> ScopedWrapper(std::uint32_t rva, const ScopedCall& site, std::uint32_t callback) {
    if (site.filterReturn) {
        std::vector<std::uint8_t> code{0x48, 0x83, 0xEC, 0x38};
        AppendBytes(code, Branch({0xE8}, rva + static_cast<std::uint32_t>(code.size()), site.original));
        AppendBytes(code, {0x48, 0x8B, 0xC8, 0x31, 0xD2});
        AppendBytes(code, site.owner);
        AppendBytes(code, {0x41, 0xB9});
        AppendU32(code, site.operation);
        AppendBytes(code, {0x31, 0xC0, 0x48, 0x89, 0x44, 0x24, 0x20, 0x48, 0x89, 0x44, 0x24, 0x28, 0x48, 0x89, 0x44, 0x24, 0x30});
        AppendBytes(code, Branch({0xFF, 0x15}, rva + static_cast<std::uint32_t>(code.size()), callback));
        AppendBytes(code, {0x48, 0x83, 0xC4, 0x38, 0xC3});
        return code;
    }
    std::vector<std::uint8_t> code{0x48, 0x83, 0xEC, 0x38};
    AppendBytes(code, site.methodRegister);
    AppendBytes(code, {0x4C, 0x89, 0x44, 0x24, 0x30});
    if (site.entityFlags) {
        AppendBytes(code, {0x44, 0x88, 0x4C, 0x24, 0x34, 0x8A, 0x44, 0x24, 0x60, 0x88, 0x44, 0x24, 0x35});
    }
    AppendBytes(code, site.owner);
    AppendBytes(code, {0x41, 0xB9});
    AppendU32(code, site.operation);
    AppendBytes(code, Branch({0x48, 0x8D, 0x05}, rva + static_cast<std::uint32_t>(code.size()), site.original));
    AppendBytes(code, {0x48, 0x89, 0x44, 0x24, 0x20});
    AppendBytes(code, Branch({0xFF, 0x15}, rva + static_cast<std::uint32_t>(code.size()), callback));
    AppendBytes(code, {0x48, 0x83, 0xC4, 0x38, 0xC3});
    return code;
}

std::vector<std::uint8_t> OptionStateWrapper(std::uint32_t rva, const OptionStateAccess& access, std::uint32_t optionsRva) {
    const std::uint8_t owner = access.ownerRegister;
    const std::uint8_t target = access.destinationRegister;
    std::vector<std::uint8_t> code{
        static_cast<std::uint8_t>(0x48u | (owner >> 3)),
        0x8B,
        static_cast<std::uint8_t>(0x40u | (target << 3) | (owner & 7u)),
        0x18,
    };
    constexpr std::uint32_t slotBlockLen = kViewsSecondary * 17u;
    AppendBytes(code, {0x48, 0x85, static_cast<std::uint8_t>(0xC0u | (target << 3) | target)});
    if constexpr (slotBlockLen <= 127u) {
        AppendBytes(code, {0x74, static_cast<std::uint8_t>(slotBlockLen)});
    } else {
        AppendBytes(code, {0x0F, 0x84});
        AppendI32(code, static_cast<std::int32_t>(slotBlockLen));
    }
    for (std::uint32_t slotIdx = 0; slotIdx < kViewsSecondary; ++slotIdx) {
        const std::uint32_t slotRva = optionsRva + slotIdx * kOptionSlotSize;
        AppendBytes(code, Branch({0x48, 0x3B, static_cast<std::uint8_t>(0x05u | (target << 3))},
                                 rva + static_cast<std::uint32_t>(code.size()), slotRva));
        AppendBytes(code, {0x75, 0x08});
        AppendBytes(code, Branch({0x48, 0x8D, static_cast<std::uint8_t>(0x05u | (target << 3))},
                                 rva + static_cast<std::uint32_t>(code.size()), slotRva + 8u));
        code.push_back(0xC3);
    }
    AppendBytes(code, OptionExpectedBytes(access));
    code.push_back(0xC3);
    return code;
}

std::vector<std::uint8_t> SelectionInterface(
    std::uint32_t rva, const std::vector<std::uint8_t>& busBytes,
    std::uint32_t optionsRva, const std::vector<std::uint8_t>& selection) {
    const std::uint32_t tailLen = 3u + 2u + static_cast<std::uint32_t>(selection.size());
    const std::uint32_t slotsLen = (kViewsSecondary - 1u) * 18u + 16u;
    std::vector<std::uint8_t> code(busBytes);
    AppendBytes(code, {0x4D, 0x85, 0xDB, 0x0F, 0x84});
    AppendI32(code, static_cast<std::int32_t>(slotsLen + tailLen));
    for (std::uint32_t slotIdx = 0; slotIdx < kViewsSecondary; ++slotIdx) {
        const std::uint32_t slotRva = optionsRva + slotIdx * kOptionSlotSize;
        AppendBytes(code, Branch({0x4C, 0x3B, 0x1D}, rva + static_cast<std::uint32_t>(code.size()), slotRva));
        if (slotIdx < kViewsSecondary - 1u) {
            AppendBytes(code, {0x75, 0x09});
            AppendBytes(code, Branch({0x4C, 0x8B, 0x1D}, rva + static_cast<std::uint32_t>(code.size()), slotRva + kInterfaceOffset));
            const std::uint8_t remaining = static_cast<std::uint8_t>((kViewsSecondary - 2u - slotIdx) * 18u + 16u);
            AppendBytes(code, {0xEB, remaining});
        } else {
            AppendBytes(code, {0x75, static_cast<std::uint8_t>(7u + tailLen)});
            AppendBytes(code, Branch({0x4C, 0x8B, 0x1D}, rva + static_cast<std::uint32_t>(code.size()), slotRva + kInterfaceOffset));
        }
    }
    AppendBytes(code, {0x4D, 0x85, 0xDB, 0x74, static_cast<std::uint8_t>(selection.size())});
    AppendBytes(code, selection);
    return code;
}

bool InterfaceWrapper(
    std::uint32_t rva, const InterfaceAccess& acces, std::uint32_t optionsRva,
    std::uint32_t callback, std::vector<std::uint8_t>& outCode, std::string& err) {
    if (acces.kind == "effet_aquatique") {
        std::vector<std::uint8_t> code = acces.busBytes.empty() ? std::vector<std::uint8_t>{0x45, 0x33, 0xED} : acces.busBytes;
        const std::uint32_t cible = acces.target.value_or(0x019919F4u);
        AppendBytes(code, Branch({0xE9}, rva + static_cast<std::uint32_t>(code.size()), cible));
        outCode = std::move(code);
        return true;
    }
    if (acces.kind == "entite_absente") {
        if (acces.original.size() < 6) {
            err = "entite_absente original too short";
            return false;
        }
        std::vector<std::uint8_t> code{0xBA};
        AppendU32(code, acces.site);
        std::int32_t rel = 0;
        std::memcpy(&rel, acces.original.data() + 2, 4);
        const auto cible = static_cast<std::uint32_t>(
            static_cast<std::int64_t>(acces.site) + static_cast<std::int64_t>(acces.original.size()) + rel);
        AppendBytes(code, Branch({0xE9}, rva + static_cast<std::uint32_t>(code.size()), cible));
        outCode = std::move(code);
        return true;
    }
    if (acces.kind == "receveur") {
        if (acces.original.size() < 6) {
            err = "receveur original too short";
            return false;
        }
        std::vector<std::uint8_t> code{0x48, 0x89, 0x4C, 0x24, 0x38};
        std::int32_t origRel = 0;
        std::memcpy(&origRel, acces.original.data() + 2, 4);
        const std::int64_t cible = static_cast<std::int64_t>(acces.site)
            + static_cast<std::int64_t>(acces.original.size()) + origRel;
        const auto newRel = static_cast<std::int32_t>(
            cible - (static_cast<std::int64_t>(rva) + static_cast<std::int64_t>(code.size())
                     + static_cast<std::int64_t>(acces.original.size())));
        AppendBytes(code, {0x80, 0x3D});
        AppendI32(code, newRel);
        AppendBytes(code, {0x00, 0xC3});
        outCode = std::move(code);
        return true;
    }
    if (acces.kind == "virtuel") {
        if (acces.original.size() < 2) {
            err = "virtuel original too short";
            return false;
        }
        std::vector<std::uint8_t> code{0x48, 0x83, 0xEC, 0x38, 0x48, 0x89, 0x44, 0x24, 0x20};
        code.insert(code.end(), acces.original.begin(), acces.original.end() - 2);
        AppendBytes(code, kMethodRdx);
        AppendBytes(code, {0x4C, 0x89, 0x44, 0x24, 0x30, 0x4C, 0x8B, 0xC1, 0x41, 0xB9, 0x29, 0x00, 0x00, 0x00});
        AppendBytes(code, Branch({0xFF, 0x15}, rva + static_cast<std::uint32_t>(code.size()), callback));
        AppendBytes(code, {0x48, 0x83, 0xC4, 0x38, 0xC3});
        outCode = std::move(code);
        return true;
    }
    if (acces.kind == "activation" || acces.kind == "activation_appel") {
        if (acces.original.size() < 4) {
            err = "activation original too short";
            return false;
        }
        std::vector<std::uint8_t> code{0x48, 0x83, 0xEC, 0x38, 0x48, 0x8B, 0x80};
        code.insert(code.end(), acces.original.end() - 4, acces.original.end());
        AppendBytes(code, {0x48, 0x89, 0x44, 0x24, 0x20});
        AppendBytes(code, kMethodRdx);
        AppendBytes(code, {0x4C, 0x89, 0x44, 0x24, 0x30, 0x4C, 0x8B, 0xC1, 0x41, 0xB9, 0x2A, 0x00, 0x00, 0x00});
        AppendBytes(code, Branch({0xFF, 0x15}, rva + static_cast<std::uint32_t>(code.size()), callback));
        AppendBytes(code, {0x48, 0x83, 0xC4, 0x38, 0xC3});
        outCode = std::move(code);
        return true;
    }
    const auto& entries = GetInterfaceEntries();
    if (const auto it = entries.find(acces.kind); it != entries.end()) {
        const auto& spec = it->second;
        const std::uint32_t trampoline = rva + kTrampolineInterfaceOffset;
        ScopedCall appel{};
        appel.name = acces.name;
        appel.site = acces.site;
        appel.original = trampoline;
        appel.operation = spec.operation;
        appel.owner = *spec.owner;
        appel.methodRegister = *spec.methodReg;
        std::vector<std::uint8_t> code = ScopedWrapper(rva, appel, callback);
        if (code.size() > kTrampolineInterfaceOffset) {
            err = "interface wrapper exceeds trampoline offset: " + acces.name;
            return false;
        }
        code.resize(kTrampolineInterfaceOffset, 0xCC);
        std::vector<std::uint8_t> prologue = acces.original;
        if (acces.ripOffset.has_value()) {
            const auto off = static_cast<std::size_t>(*acces.ripOffset);
            if (off + 4 > prologue.size()) {
                err = "rip_offset out of bounds: " + acces.name;
                return false;
            }
            std::int32_t rel = 0;
            std::memcpy(&rel, prologue.data() + off, 4);
            const auto adj = static_cast<std::int32_t>(
                static_cast<std::int64_t>(rel) + static_cast<std::int64_t>(acces.site)
                - static_cast<std::int64_t>(trampoline));
            std::memcpy(prologue.data() + off, &adj, 4);
        }
        AppendBytes(code, prologue);
        AppendBytes(code, Branch({0xE9},
                                 trampoline + static_cast<std::uint32_t>(acces.original.size()),
                                 acces.site + static_cast<std::uint32_t>(acces.original.size())));
        outCode = std::move(code);
        return true;
    }
    if (acces.kind == "statiques") {
        if (acces.original.size() < 3) {
            err = "statiques original too short";
            return false;
        }
        const std::vector<std::uint8_t> charge = (acces.original[2] == 0x80)
            ? std::vector<std::uint8_t>{0x49, 0x8B, 0xC3, 0xC3}
            : std::vector<std::uint8_t>{0x49, 0x8B, 0xCB, 0xC3};
        std::vector<std::uint8_t> code = SelectionInterface(rva, acces.busBytes, optionsRva, charge);
        AppendBytes(code, acces.original);
        code.push_back(0xC3);
        outCode = std::move(code);
        return true;
    }

    // `ajout` or `chargement`
    const bool ajout = (acces.kind == "ajout");
    if (!ajout && acces.original.size() < 4) {
        err = "chargement original too short";
        return false;
    }
    const std::uint8_t reg = ajout ? 2u : 1u;
    std::vector<std::uint8_t> charge{
        0x44, 0x8B, static_cast<std::uint8_t>(0x50u | reg), 0x10,
        0x41, 0x83, 0xFA, 0x09, 0x77, 0x0B,
        0x4B, 0x3B, static_cast<std::uint8_t>(0x44u | (reg << 3)), 0xD3, static_cast<std::uint8_t>(kOriginauxOffset),
        0x75, 0x04, 0x4B, 0x8B, static_cast<std::uint8_t>(0x04u | (reg << 3)), 0xD3,
    };
    std::vector<std::uint8_t> code;
    if (!ajout) {
        code.insert(code.end(), acces.original.begin(), acces.original.begin() + 4);
    }
    AppendBytes(code, {0x48, 0x85, static_cast<std::uint8_t>(0xC0u | (reg << 3) | reg)});
    const std::vector<std::uint8_t> choix = SelectionInterface(
        rva + static_cast<std::uint32_t>(code.size()) + 6u, acces.busBytes, optionsRva, charge);
    AppendBytes(code, {0x0F, 0x84});
    AppendI32(code, static_cast<std::int32_t>(choix.size()));
    AppendBytes(code, choix);
    if (ajout) {
        AppendBytes(code, acces.original);
        AppendBytes(code, Branch({0xE9},
                                 rva + static_cast<std::uint32_t>(code.size()),
                                 acces.site + static_cast<std::uint32_t>(acces.original.size())));
    } else {
        code.insert(code.end(), acces.original.begin() + 4, acces.original.end());
        code.push_back(0xC3);
    }
    outCode = std::move(code);
    return true;
}

bool ParseHexBytes(std::string_view hex, std::vector<std::uint8_t>& out) {
    out.clear();
    std::string clean;
    clean.reserve(hex.size());
    for (char c : hex) {
        if (!std::isspace(static_cast<unsigned char>(c))) clean.push_back(c);
    }
    if ((clean.size() & 1u) != 0) return false;
    out.reserve(clean.size() / 2);
    auto nib = [](char c) -> int {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'a' && c <= 'f') return c - 'a' + 10;
        if (c >= 'A' && c <= 'F') return c - 'A' + 10;
        return -1;
    };
    for (std::size_t i = 0; i < clean.size(); i += 2) {
        const int hi = nib(clean[i]);
        const int lo = nib(clean[i + 1]);
        if (hi < 0 || lo < 0) return false;
        out.push_back(static_cast<std::uint8_t>((hi << 4) | lo));
    }
    return true;
}

bool ParseSha256Hex(std::string_view hex, std::array<std::uint8_t, 32>& out) {
    std::vector<std::uint8_t> bytes;
    if (!ParseHexBytes(hex, bytes) || bytes.size() != 32) return false;
    std::memcpy(out.data(), bytes.data(), 32);
    return true;
}

bool ParseHexU32(std::string_view s, std::uint32_t& out) {
    if (s.empty()) return false;
    const std::string tmp(s);
    char* endPtr = nullptr;
    const unsigned long long val = std::strtoull(tmp.c_str(), &endPtr, 16);
    if (!endPtr || *endPtr != '\0' || val > 0xFFFFFFFFull) return false;
    out = static_cast<std::uint32_t>(val);
    return true;
}

bool FindPeInfoFromLoadedImage(
    const std::uint8_t* gameBase, std::size_t imageSize,
    std::uint32_t& outIl2CppInitRva, std::uint32_t& outExpectedCodeRva, std::string& err) {
    if (!gameBase || imageSize < 0x1000) {
        err = "invalid gameBase";
        return false;
    }
    const auto* dos = reinterpret_cast<const IMAGE_DOS_HEADER*>(gameBase);
    if (dos->e_magic != IMAGE_DOS_SIGNATURE || dos->e_lfanew < 0 || static_cast<std::size_t>(dos->e_lfanew) + sizeof(IMAGE_NT_HEADERS64) > imageSize) {
        err = "invalid DOS header";
        return false;
    }
    const auto* nt = reinterpret_cast<const IMAGE_NT_HEADERS64*>(gameBase + dos->e_lfanew);
    if (nt->Signature != IMAGE_NT_SIGNATURE || nt->FileHeader.Machine != IMAGE_FILE_MACHINE_AMD64
        || nt->OptionalHeader.Magic != IMAGE_NT_OPTIONAL_HDR64_MAGIC) {
        err = "invalid PE64 header";
        return false;
    }

    // Compute expectedCodeRva = AlignUp(max(section.VirtualAddress + max(Misc.VirtualSize, SizeOfRawData)), SectionAlignment).
    const auto* secs = IMAGE_FIRST_SECTION(nt);
    std::size_t maxEnd = 0;
    for (WORD i = 0; i < nt->FileHeader.NumberOfSections; ++i) {
        const std::size_t sz = std::max<std::size_t>(secs[i].Misc.VirtualSize, secs[i].SizeOfRawData);
        maxEnd = std::max<std::size_t>(maxEnd, static_cast<std::size_t>(secs[i].VirtualAddress) + sz);
    }
    const std::size_t secAlign = nt->OptionalHeader.SectionAlignment ? nt->OptionalHeader.SectionAlignment : 0x1000u;
    outExpectedCodeRva = static_cast<std::uint32_t>(AlignUp(maxEnd, secAlign));

    // Locate `il2cpp_init` export RVA directly in the export directory.
    const auto& expDir = nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_EXPORT];
    if (!expDir.VirtualAddress || !expDir.Size || expDir.VirtualAddress + sizeof(IMAGE_EXPORT_DIRECTORY) > imageSize) {
        err = "missing export directory";
        return false;
    }
    const auto* exp = reinterpret_cast<const IMAGE_EXPORT_DIRECTORY*>(gameBase + expDir.VirtualAddress);
    const auto* names = reinterpret_cast<const std::uint32_t*>(gameBase + exp->AddressOfNames);
    const auto* ordinals = reinterpret_cast<const std::uint16_t*>(gameBase + exp->AddressOfNameOrdinals);
    const auto* funcs = reinterpret_cast<const std::uint32_t*>(gameBase + exp->AddressOfFunctions);

    bool found = false;
    for (DWORD i = 0; i < exp->NumberOfNames; ++i) {
        const char* nm = reinterpret_cast<const char*>(gameBase + names[i]);
        if (std::strcmp(nm, "il2cpp_init") == 0) {
            const std::uint32_t rva = funcs[ordinals[i]];
            if (rva >= expDir.VirtualAddress && rva < expDir.VirtualAddress + expDir.Size) {
                continue; // forwarder
            }
            outIl2CppInitRva = rva;
            found = true;
            break;
        }
    }
    if (!found) {
        err = "il2cpp_init export not found";
        return false;
    }
    return true;
}

} // namespace

bool ParseProfileJson(std::string_view profileJsonText, RuntimeProfile& outProfile, std::string& outError) {
    json::Value root;
    if (!json::ParseJson(profileJsonText, root, outError) || !root.IsObject()) {
        if (outError.empty()) outError = "profile.json root is not an object";
        return false;
    }

    RuntimeProfile p{};
    const auto getStr = [&](const json::Value& obj, const char* key, std::string& dst) -> bool {
        const auto* v = obj.Find(key);
        if (!v || !v->IsString()) {
            outError = std::string("missing string field: ") + key;
            return false;
        }
        dst = v->strVal;
        return true;
    };

    std::string asmHex, metaHex, upHex, updHex;
    if (!getStr(root, "version", p.version)
        || !getStr(root, "assembly_sha256", asmHex)
        || !getStr(root, "metadata_sha256", metaHex)
        || !getStr(root, "unity_player_sha256", upHex)
        || !getStr(root, "registry_field", p.registryField)
        || !getStr(root, "update_rva", updHex)) {
        return false;
    }
    if (!ParseSha256Hex(asmHex, p.assemblySha256)
        || !ParseSha256Hex(metaHex, p.metadataSha256)
        || !ParseSha256Hex(upHex, p.unityPlayerSha256)
        || !ParseHexU32(updHex, p.updateRva)) {
        outError = "invalid hash or update_rva in profile.json";
        return false;
    }

    p.updatePrologue = kUpdatePrologue;
    p.updateUnwind = {0x01, 0x06, 0x02, 0x00, 0x06, 0x32, 0x02, 0x70};
    if (const auto* upHexV = root.Find("update_prologue_hex"); upHexV && upHexV->IsString() && !upHexV->strVal.empty()) {
        if (!ParseHexBytes(upHexV->strVal, p.updatePrologue) || p.updatePrologue.size() < 5 || p.updatePrologue.size() > 24) {
            outError = "invalid update_prologue_hex in profile.json";
            return false;
        }
    }
    if (const auto* upRipV = root.Find("update_rip_offset"); upRipV && upRipV->IsInt()) {
        p.updateRipOffset = static_cast<int>(upRipV->intVal);
    }
    if (const auto* upUwV = root.Find("update_unwind_hex"); upUwV && upUwV->IsString() && !upUwV->strVal.empty()) {
        if (!ParseHexBytes(upUwV->strVal, p.updateUnwind) || p.updateUnwind.size() < 4) {
            outError = "invalid update_unwind_hex in profile.json";
            return false;
        }
    }

    const auto* scopedArr = root.Find("scoped");
    const auto* optionsArr = root.Find("options");
    const auto* ifaceArr = root.Find("interface");
    const auto* unwindObj = root.Find("unwind_prologues");
    if (!scopedArr || !scopedArr->IsArray() || !optionsArr || !optionsArr->IsArray()
        || !ifaceArr || !ifaceArr->IsArray() || !unwindObj || !unwindObj->IsObject()) {
        outError = "profile.json missing scoped/options/interface/unwind_prologues";
        return false;
    }

    p.scoped.reserve(scopedArr->arrVal.size());
    for (const auto& item : scopedArr->arrVal) {
        ScopedCall sc{};
        std::string siteHex, origHex, ownerHex, mregHex;
        if (!getStr(item, "name", sc.name) || !getStr(item, "site", siteHex)
            || !getStr(item, "original", origHex) || !getStr(item, "owner_hex", ownerHex)
            || !getStr(item, "method_register_hex", mregHex)) {
            return false;
        }
        const auto* opV = item.Find("operation");
        const auto* frV = item.Find("filter_return");
        const auto* efV = item.Find("entity_flags");
        if (!opV || !opV->IsInt() || !frV || !frV->IsBool() || !efV || !efV->IsBool()
            || !ParseHexU32(siteHex, sc.site) || !ParseHexU32(origHex, sc.original)
            || !ParseHexBytes(ownerHex, sc.owner) || !ParseHexBytes(mregHex, sc.methodRegister)) {
            outError = "invalid scoped entry: " + sc.name;
            return false;
        }
        sc.operation = static_cast<std::uint32_t>(opV->intVal);
        sc.filterReturn = frV->boolVal;
        sc.entityFlags = efV->boolVal;
        if (sc.operation == 210u || sc.name == "file_check_version_dll") {
            continue; // FileCheck interception is intentionally disabled.
        }
        p.scoped.push_back(std::move(sc));
    }

    p.options.reserve(optionsArr->arrVal.size());
    for (const auto& item : optionsArr->arrVal) {
        OptionStateAccess oa{};
        std::string siteHex;
        if (!getStr(item, "name", oa.name) || !getStr(item, "site", siteHex)) return false;
        const auto* ownV = item.Find("owner_register");
        const auto* dstV = item.Find("destination_register");
        if (!ownV || !ownV->IsInt() || !dstV || !dstV->IsInt() || !ParseHexU32(siteHex, oa.site)) {
            outError = "invalid option entry: " + oa.name;
            return false;
        }
        oa.ownerRegister = static_cast<std::uint8_t>(ownV->intVal);
        oa.destinationRegister = static_cast<std::uint8_t>(dstV->intVal);
        p.options.push_back(std::move(oa));
    }

    p.interfaces.reserve(ifaceArr->arrVal.size());
    for (const auto& item : ifaceArr->arrVal) {
        InterfaceAccess ia{};
        std::string siteHex, origHex, busHex;
        if (!getStr(item, "name", ia.name) || !getStr(item, "site", siteHex)
            || !getStr(item, "original_hex", origHex) || !getStr(item, "kind", ia.kind)
            || !getStr(item, "bus_hex", busHex)) {
            return false;
        }
        if (!ParseHexU32(siteHex, ia.site) || !ParseHexBytes(origHex, ia.original)
            || !ParseHexBytes(busHex, ia.busBytes)) {
            outError = "invalid interface entry: " + ia.name;
            return false;
        }
        if (const auto* roV = item.Find("rip_offset"); roV && roV->IsInt()) {
            ia.ripOffset = static_cast<int>(roV->intVal);
        }
        if (const auto* tgV = item.Find("target"); tgV && tgV->IsString()) {
            std::uint32_t tgt = 0;
            if (!ParseHexU32(tgV->strVal, tgt)) {
                outError = "invalid interface target: " + ia.name;
                return false;
            }
            ia.target = tgt;
        }
        if (ia.name == "entite_absente_1991b05") {
            p.populationNoEntitySite = ia.site;
        }
        p.interfaces.push_back(std::move(ia));
    }

    for (const auto& [k, v] : unwindObj->objVal) {
        if (!v.IsString()) {
            outError = "invalid unwind_prologues entry: " + k;
            return false;
        }
        std::vector<std::uint8_t> raw;
        if (!ParseHexBytes(v.strVal, raw)) {
            outError = "invalid hex in unwind_prologues: " + k;
            return false;
        }
        p.unwindPrologues[k] = std::move(raw);
    }

    outProfile = std::move(p);
    return true;
}

bool AssembleRuntimePatch(
    const RuntimeProfile& profile,
    const std::uint8_t* gameBase,
    std::size_t imageSize,
    AssembledPatch& outPatch,
    std::string& outError) {
    std::uint32_t originalInit = 0;
    std::uint32_t expectedCodeRva = 0;
    if (!FindPeInfoFromLoadedImage(gameBase, imageSize, originalInit, expectedCodeRva, outError)) {
        return false;
    }

    auto checkBytes = [&](std::uint32_t rva, const std::vector<std::uint8_t>& exp) -> bool {
        if (static_cast<std::size_t>(rva) + exp.size() > imageSize) return false;
        return std::memcmp(gameBase + rva, exp.data(), exp.size()) == 0;
    };

    const auto& updatePrologue = profile.updatePrologue.empty() ? kUpdatePrologue : profile.updatePrologue;
    const std::vector<std::uint8_t> defaultUpdateUnwind{0x01, 0x06, 0x02, 0x00, 0x06, 0x32, 0x02, 0x70};
    const auto& updateUnwind = profile.updateUnwind.empty() ? defaultUpdateUnwind : profile.updateUnwind;

    if (!checkBytes(profile.updateRva, updatePrologue)) {
        outError = "Compositor.Update prologue mismatch";
        return false;
    }

    std::unordered_map<std::uint32_t, bool> seenSites;
    for (const auto& call : profile.scoped) {
        const auto exp = Branch({0xE8}, call.site, call.original);
        if (seenSites.count(call.site) || !checkBytes(call.site, exp)) {
            outError = "scoped site mismatch: " + call.name;
            return false;
        }
        seenSites[call.site] = true;
    }
    for (const auto& opt : profile.options) {
        const auto exp = OptionExpectedBytes(opt);
        if (seenSites.count(opt.site) || !checkBytes(opt.site, exp)) {
            outError = "option site mismatch: " + opt.name;
            return false;
        }
        seenSites[opt.site] = true;
    }
    if (!profile.interfaces.empty() && (profile.options.empty() || profile.scoped.empty())) {
        outError = "interface routing requires scoped and options";
        return false;
    }
    for (const auto& iface : profile.interfaces) {
        if (seenSites.count(iface.site) || !checkBytes(iface.site, iface.original)) {
            outError = "interface site mismatch: " + iface.name;
            return false;
        }
        seenSites[iface.site] = true;
    }

    const std::size_t scopedStart = 160;
    const std::size_t scopedSize = 64;
    const std::size_t optionsStart = scopedStart + profile.scoped.size() * scopedSize;
    const std::size_t optionsSize = 192;
    const std::size_t interfaceStart = optionsStart + profile.options.size() * optionsSize;
    const std::size_t interfaceSize = 256;
    const std::size_t codeSize = interfaceStart + profile.interfaces.size() * interfaceSize;
    const std::size_t dataOffset = AlignUp(codeSize, 0x1000);
    const std::size_t callbackCount = 3;

    struct PassResult {
        std::vector<std::uint8_t> code;
        std::vector<std::uint8_t> data;
        std::size_t rodataSize = 0;
        std::size_t iatOffset = 0;
        std::size_t optionsOffset = 0;
        std::vector<UnwindEntry> unwinds;
        std::vector<SitePatch> sites;
    };

    const auto& ifaceEntries = GetInterfaceEntries();

    auto assembleAt = [&](std::uint32_t baseCodeRva, PassResult& res) -> bool {
        const std::uint32_t dataRva = baseCodeRva + static_cast<std::uint32_t>(dataOffset);
        std::vector<std::uint8_t> data;

        auto appendData = [&](const std::vector<std::uint8_t>& val, std::size_t alignment) -> std::uint32_t {
            const std::size_t pad = AlignUp(data.size(), alignment) - data.size();
            data.insert(data.end(), pad, 0);
            const std::uint32_t at = dataRva + static_cast<std::uint32_t>(data.size());
            data.insert(data.end(), val.begin(), val.end());
            return at;
        };

        const std::uint32_t iatRva = appendData(std::vector<std::uint8_t>(8 * (callbackCount + 1), 0), 8);
        const std::uint32_t initUnwind = appendData({0x01, 0x04, 0x01, 0x00, 0x04, 0x62, 0x00, 0x00}, 4);
        (void)appendData({0x01, 0x04, 0x01, 0x00, 0x04, 0x82, 0x00, 0x00}, 4); // tick_unwind (matches layout)

        std::map<std::string, std::uint32_t> unwindMap;
        for (const auto& [genre, info] : profile.unwindPrologues) {
            const bool used = std::any_of(profile.interfaces.begin(), profile.interfaces.end(),
                                          [&](const InterfaceAccess& a) { return a.kind == genre || a.name == genre; });
            if (used) {
                unwindMap[genre] = appendData(info, 4);
            }
        }
        const std::uint32_t trampolineUnwind = appendData(updateUnwind, 4);
        const std::size_t rodataSize = AlignUp(data.size(), 0x1000);
        const std::uint32_t optionsRva = profile.options.empty()
            ? 0u
            : appendData(std::vector<std::uint8_t>(kOptionSlotSize * kViewsSecondary, 0), 0x1000);

        const auto init = InitWrapper(baseCodeRva, originalInit, iatRva, optionsRva);
        const std::uint32_t tickRva = baseCodeRva + 64u;
        const std::uint32_t trampolineRva = baseCodeRva + 128u;
        ScopedCall cycle{};
        cycle.name = "cycle_visuel";
        cycle.site = profile.updateRva;
        cycle.original = trampolineRva;
        cycle.operation = 68u;
        cycle.owner = kNoOwner;
        cycle.methodRegister = kMethodRdx;
        const auto tick = ScopedWrapper(tickRva, cycle, iatRva + 16u);
        std::vector<std::uint8_t> trampoline = updatePrologue;
        if (profile.updateRipOffset.has_value()) {
            const auto off = static_cast<std::size_t>(*profile.updateRipOffset);
            if (off + 4 > trampoline.size()) {
                outError = "update_rip_offset out of bounds";
                return false;
            }
            std::int32_t rel = 0;
            std::memcpy(&rel, trampoline.data() + off, 4);
            const auto adj = static_cast<std::int32_t>(
                static_cast<std::int64_t>(rel) + static_cast<std::int64_t>(profile.updateRva)
                - static_cast<std::int64_t>(trampolineRva));
            std::memcpy(trampoline.data() + off, &adj, 4);
        }
        AppendBytes(trampoline, Branch({0xE9},
                                       trampolineRva + static_cast<std::uint32_t>(updatePrologue.size()),
                                       profile.updateRva + static_cast<std::uint32_t>(updatePrologue.size())));
        if (init.size() > 64 || tick.size() > 64 || 128 + trampoline.size() > codeSize) {
            outError = "standalone bootstrap exceeds allocated space";
            return false;
        }

        std::vector<std::uint8_t> code(codeSize, 0xCC);
        std::memcpy(code.data(), init.data(), init.size());
        std::memcpy(code.data() + 64, tick.data(), tick.size());
        std::memcpy(code.data() + 128, trampoline.data(), trampoline.size());

        std::vector<UnwindEntry> unwinds{
            {0u, static_cast<std::uint32_t>(init.size()), initUnwind - baseCodeRva},
            {64u, 64u + static_cast<std::uint32_t>(tick.size()), initUnwind - baseCodeRva},
            {128u, 128u + static_cast<std::uint32_t>(trampoline.size()), trampolineUnwind - baseCodeRva},
        };

        auto makeSite = [](std::uint32_t siteRva, std::uint32_t targetOff,
                           std::initializer_list<std::uint8_t> opc, const std::vector<std::uint8_t>& exp) -> SitePatch {
            SitePatch sp{};
            sp.siteRva = siteRva;
            sp.targetCodeOffset = targetOff;
            sp.totalLen = static_cast<std::uint8_t>(exp.size());
            sp.opcodeLen = static_cast<std::uint8_t>(opc.size());
            std::size_t idx = 0;
            for (auto b : opc) sp.opcode[idx++] = b;
            std::memcpy(sp.expected, exp.data(), std::min<std::size_t>(exp.size(), sizeof(sp.expected)));
            return sp;
        };

        std::vector<SitePatch> sites;
        sites.reserve(1 + profile.scoped.size() + profile.options.size() + profile.interfaces.size());
        sites.push_back(makeSite(profile.updateRva, 64u, {0xE9}, updatePrologue));

        for (std::size_t i = 0; i < profile.scoped.size(); ++i) {
            const auto& call = profile.scoped[i];
            const std::uint32_t offset = static_cast<std::uint32_t>(scopedStart + i * scopedSize);
            const auto wrapper = ScopedWrapper(baseCodeRva + offset, call, iatRva + 16u);
            if (wrapper.size() > scopedSize) {
                outError = "scoped wrapper overflow: " + call.name;
                return false;
            }
            std::memcpy(code.data() + offset, wrapper.data(), wrapper.size());
            unwinds.push_back({offset, offset + static_cast<std::uint32_t>(wrapper.size()), initUnwind - baseCodeRva});
            sites.push_back(makeSite(call.site, offset, {0xE8}, Branch({0xE8}, call.site, call.original)));
        }

        for (std::size_t i = 0; i < profile.options.size(); ++i) {
            const auto& opt = profile.options[i];
            const std::uint32_t offset = static_cast<std::uint32_t>(optionsStart + i * optionsSize);
            const auto wrapper = OptionStateWrapper(baseCodeRva + offset, opt, optionsRva);
            if (wrapper.size() > optionsSize) {
                outError = "options wrapper overflow: " + opt.name;
                return false;
            }
            std::memcpy(code.data() + offset, wrapper.data(), wrapper.size());
            sites.push_back(makeSite(opt.site, offset, {0xE8}, OptionExpectedBytes(opt)));
        }

        for (std::size_t i = 0; i < profile.interfaces.size(); ++i) {
            const auto& iface = profile.interfaces[i];
            const std::uint32_t offset = static_cast<std::uint32_t>(interfaceStart + i * interfaceSize);
            std::vector<std::uint8_t> wrapper;
            if (!InterfaceWrapper(baseCodeRva + offset, iface, optionsRva, iatRva + 16u, wrapper, outError)) {
                return false;
            }
            if (wrapper.size() > interfaceSize) {
                outError = "interface wrapper overflow: " + iface.name;
                return false;
            }
            std::memcpy(code.data() + offset, wrapper.data(), wrapper.size());
            const bool isEntryKind = ifaceEntries.count(iface.kind) != 0;
            if (iface.kind == "virtuel" || iface.kind == "activation" || iface.kind == "activation_appel") {
                unwinds.push_back({offset, offset + static_cast<std::uint32_t>(wrapper.size()), initUnwind - baseCodeRva});
            } else if (isEntryKind) {
                const std::uint32_t suite = offset + kTrampolineInterfaceOffset;
                unwinds.push_back({offset, suite, initUnwind - baseCodeRva});
                auto itU = unwindMap.find(iface.name);
                if (itU == unwindMap.end()) itU = unwindMap.find(iface.kind);
                if (itU != unwindMap.end()) {
                    unwinds.push_back({suite, offset + static_cast<std::uint32_t>(wrapper.size()), itU->second - baseCodeRva});
                }
            }
            if (iface.kind == "effet_aquatique" || iface.kind == "entite_absente") {
                sites.push_back(makeSite(iface.site, offset, {0x0F, 0x84}, iface.original));
            } else if (isEntryKind || iface.kind == "ajout" || iface.kind == "activation") {
                sites.push_back(makeSite(iface.site, offset, {0xE9}, iface.original));
            } else {
                sites.push_back(makeSite(iface.site, offset, {0xE8}, iface.original));
            }
        }

        res.code = std::move(code);
        res.data = std::move(data);
        res.rodataSize = rodataSize;
        res.iatOffset = iatRva - baseCodeRva;
        res.optionsOffset = optionsRva ? (optionsRva - baseCodeRva) : 0u;
        res.unwinds = std::move(unwinds);
        res.sites = std::move(sites);
        return true;
    };

    constexpr std::uint32_t kShift1 = 0x01010101u;
    constexpr std::uint32_t kShift2 = 0x02030507u;
    PassResult p0{}, p1{}, p2{};
    if (!assembleAt(expectedCodeRva, p0)
        || !assembleAt(expectedCodeRva + kShift1, p1)
        || !assembleAt(expectedCodeRva + kShift2, p2)) {
        return false;
    }

    if (p0.data != p1.data || p0.data != p2.data || p0.rodataSize != p1.rodataSize || p0.rodataSize != p2.rodataSize
        || p0.iatOffset != p1.iatOffset || p0.iatOffset != p2.iatOffset
        || p0.optionsOffset != p1.optionsOffset || p0.optionsOffset != p2.optionsOffset) {
        outError = "data section mismatch across relocation passes";
        return false;
    }

    std::vector<std::uint32_t> fixups;
    std::size_t pos = 0;
    while (pos < p0.code.size()) {
        if (p0.code[pos] != p1.code[pos] || p0.code[pos] != p2.code[pos]) {
            if (pos + 4 > p0.code.size()) {
                outError = "truncated RIP fixup at end of code";
                return false;
            }
            std::int32_t d0 = 0, d1 = 0, d2 = 0;
            std::memcpy(&d0, p0.code.data() + pos, 4);
            std::memcpy(&d1, p1.code.data() + pos, 4);
            std::memcpy(&d2, p2.code.data() + pos, 4);
            if (static_cast<std::int64_t>(d1) - static_cast<std::int64_t>(d0) != -static_cast<std::int64_t>(kShift1)
                || static_cast<std::int64_t>(d2) - static_cast<std::int64_t>(d0) != -static_cast<std::int64_t>(kShift2)) {
                outError = "unexpected RIP displacement delta during fixup detection";
                return false;
            }
            fixups.push_back(static_cast<std::uint32_t>(pos));
            pos += 4;
        } else {
            ++pos;
        }
    }
    if (fixups.empty()) {
        outError = "no RIP fixups detected";
        return false;
    }

    std::sort(p0.unwinds.begin(), p0.unwinds.end(),
              [](const UnwindEntry& a, const UnwindEntry& b) { return a.beginOffset < b.beginOffset; });
    std::uint32_t prevEnd = 0;
    for (const auto& u : p0.unwinds) {
        if (u.beginOffset < prevEnd || u.endOffset <= u.beginOffset
            || u.unwindInfoOffset < dataOffset || u.unwindInfoOffset + 4 > dataOffset + p0.data.size()) {
            outError = "invalid unwind entry";
            return false;
        }
        prevEnd = u.endOffset;
    }

    outPatch.expectedCodeRva = expectedCodeRva;
    outPatch.codeBytes = std::move(p0.code);
    outPatch.dataOffset = dataOffset;
    outPatch.dataBytes = std::move(p0.data);
    outPatch.rodataSize = p0.rodataSize;
    outPatch.totalSize = AlignUp(dataOffset + std::max(outPatch.dataBytes.size(), outPatch.rodataSize), 0x1000);
    outPatch.iatOffset = p0.iatOffset;
    outPatch.optionsOffset = p0.optionsOffset;
    outPatch.fixups = std::move(fixups);
    outPatch.unwinds = std::move(p0.unwinds);
    outPatch.sites = std::move(p0.sites);
    return true;
}

} // namespace shared_engine::runtime_patch
