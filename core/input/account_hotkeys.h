#pragma once

// Atalhos de troca de conta: registro global via RegisterHotKey na primeira
// janela secundária disponível e despacho no VueWndProc (WM_HOTKEY).
// A ordem das janelas persiste em JSON ao lado do módulo, identificando cada
// conta pelo hash dos campos do lançador capturado no momento do staging.

#include "host/account_hotkey_config.h"
#include "host/launch_request_parser.h"
#include <array>
#include <cstdint>

namespace shared_engine {

#ifdef DOFUS_SHARED_ENGINE

// Identidades estáveis capturadas no staging (os campos do lançador são zerados
// após o uso, então o hash precisa ser memorizado antes).
inline std::array<std::array<char, 17>, MAX_SESSIONS> identitesSessions{};

void MemoriseIdentiteSession(int s, const hot_attach::LauncherFields& champs);

// Ponteiro para a identidade do slot ("primary" no slot 0); válido até a
// próxima escrita. String vazia quando o slot nunca teve identidade.
const char* IdentiteSession(int s);

void ActualiseInscriptionRaccourcisComptes();
// Despacha o wParam de um WM_HOTKEY; retorna false quando o id é estranho.
bool SurRaccourciCompte(std::uint32_t id);

#endif // DOFUS_SHARED_ENGINE

} // namespace shared_engine
