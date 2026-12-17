# Progresso do Shared Engine

## 1. Implementado

### Auditoria e localização

- Auditoria inicial de build, testes, compatibilidade e superfície de segurança.
- README traduzido para PT-BR em `README.md`.
- Identificadores técnicos, nomes de arquivos, chaves de log, protocolo e links externos foram preservados.

### Passo 1 — parsers testáveis

- Parser independente das cinco linhas do hot-attach:
  - `core/host/launch_request_parser.h`
  - `core/host/launch_request_parser.cpp`
- Parser independente das requisições Thrift binárias do endpoint loopback:
  - `standalone/launcher/neutral_zaap_protocol.h`
  - `standalone/launcher/neutral_zaap_protocol.cpp`
- `core/sessions/ui_bootstrap.cpp` passou a usar o parser de hot-attach.
- `standalone/launcher/neutral_zaap_stub.cpp` passou a usar o parser Thrift.
- Os novos fontes foram incluídos nos builds em:
  - `scripts/core_build.py`
  - `scripts/build_standalone.py`
- Novos testes portáteis:
  - `tests/launch_request_parser_tests.cpp`
  - `tests/neutral_zaap_protocol_tests.cpp`
- Os testes foram registrados em `tests/CMakeLists.txt` e `tests/test_scope.cmake`.

### Validação atual

- 31 testes Python e os dois novos testes C++ passaram na validação portátil anterior.
- A validação MSVC integrada posterior registrou 56 testes; `auto_update` passa e `d3d11_warp` exige uma sessão gráfica real para concluir a apresentação WARP.
- O ambiente Windows possui Visual Studio 2022 Community, MSVC 19.44.35230 e `VsDevCmd.bat` x64.
- Com MSVC/SEH, o build local compilou os alvos nativos, incluindo `stall_sampler`; a falha restante é específica do ambiente headless/WARP, não de compilação.
- Comando de validação: `call "C:\\Program Files\\Microsoft Visual Studio\\2022\\Community\\Common7\\Tools\\VsDevCmd.bat" -arch=x64` seguido de CMake/Ninja em `obj/msvc-build2`.

### Integração do fork AlpaGit

- Sincronizado o `main` do repositório original em `7b3ad10` e integrado o fork `AlpaGit/Shared-Engine` em `6aaf6b9`, preservando o host multi-instância mais recente e o wait de migração.
- Adicionado o caminho universal: `core/recipes/reference-recipe.json.gz`, símbolos em runtime, migrador/profile/symbol tools, assembler de patches, workflow de release e scripts de instalação/desinstalação.
- Removidos `FileCheck` e seus testes; a DLL não tenta ocultar sua presença.
- Corrigidas duas omissões de integração descobertas no build limpo: `using hot_attach::DecodeLauncherFields` e `neutral_zaap_protocol.cpp` no build universal.
- Validado `python scripts/build_universal.py --out obj/universal-no-private-dist --work obj/universal-no-private-work` com sucesso, produzindo `version.dll` sem ler `core/profiles`, `scripts/patch_profiles.py` nem arquivos do Discord.
- Os arquivos privados encontrados na raiz (`patch_profiles.py`, `profile-3.8.4.9.json`, `symbols-3.8.4.9.json`) foram mantidos fora do Git e passaram a ser ignorados nessa localização. O build legado ainda espera `scripts/patch_profiles.py` e os pares de perfil em `core/profiles/`.
- O CTest integrado tem 56 testes: o teste `auto_update` passa após instalar `capstone`; `d3d11_warp` permanece inconclusivo neste ambiente headless/WARP (`active=1`, `failed=0`, `imagesPresented=0`) e não foi mascarado.

### Auditoria de segurança

- Não foram encontrados indicadores de malware como download externo, exfiltração, persistência, tarefas agendadas ou alteração do Registro.
- As ações sensíveis são compatíveis com o objetivo declarado: side-load de `version.dll`, hooks de Unity, patch de memória, socket apenas local, cache em `%LOCALAPPDATA%` e execução do migrador.
- O perfil carregado é associado aos hashes SHA-256 dos binários do cliente e os pontos de patch são validados byte a byte antes da aplicação.
- Fragilidade pendente: o fallback aceita `shared-engine-migrator.exe` externo ao lado da DLL ou do cliente sem assinatura/hash de confiança. A próxima revisão deve restringir esse fallback ou verificar assinatura/autenticidade.
- Os três arquivos privados legados da raiz foram removidos; `version.dll` e o caminho universal foram preservados.

### Revisão dos forks e integração seletiva — 17/12/2026

- Consultados os históricos públicos de `AlpaGit/Shared-Engine` em `7e64a6be8ae5ca9f30e6d4c54c73c1b1de37cf6a` e `Eternam001/Shared-Engine` em `cc2111fa7f835b9224cbbee6814a12ee1d03867f`.
- O merge novo do AlpaGit não exige outra integração: suas funcionalidades já estavam adaptadas em `2ffd76c`, com melhorias locais nos parsers, builds e espera da migração.
- Dos 13 commits posteriores a `7b3ad10` no Eternam001, integrados `a537c37`, `742778e`, `33d2bc2`, `b92dde1`, `9c0bf41`, `46b8251` e `cc2111f`: preferências de FPS, ordem de entrada, descarte D3D12/D3D11, isolamento de atributos, encerramento de workers e limpeza de opções por sessão.
- Resolvidos os conflitos de `33d2bc2` sem incorporar o viewport que depende de novos símbolos. Mantidos os parsers locais, o enum de ABI, a receita universal e as chaves existentes dos logs. Comentários novos e documentação em PT-BR.
- Adiados `f9ab280`, `4ee6a14`, `e1cedad`, `3c05aed`, `d1ea7e3` e `3f70fd1`: exigem símbolos/hooks/offsets ainda ausentes da receita universal. Não estão ativos nesta integração. Detalhes em `docs/upstream-review.md` e `upstream-review.json`.
- Criado `scripts/compare_upstreams.py`: consulta os dois forks, detecta ancestralidade e patches equivalentes, lista áreas de risco e gera relatórios Markdown/JSON, mantendo as decisões adiadas visíveis. Falhas de rede, histórico raso ou reescrito não são tratadas como ausência de novidades.
- Criado `.github/workflows/upstream-review.yml`: execução diária às 12:23 UTC, manual e por alterações do comparador; permissões somente de leitura; ações fixadas por SHA; relatórios retidos por 30 dias. Não aplica nem executa código recebido dos forks.
- O pipeline foi criado e validado localmente. Sua execução remota depende de publicação na branch padrão e Actions habilitado; não foi feito push nesta etapa.

### Validação desta integração — 17/12/2026

- Build MSVC x64 completo dos testes: `obj/upstream-review-tests`, com `SHARED_ENGINE_SYMBOLS_DIR` apontando para `core`. Os 45 fontes de `CORE_SOURCES` estão vinculados ao executável de integração.
- CTest: **86/87 passaram**, incluindo todos os 10 casos do comparador, os parsers, as opções por sessão, o isolamento de atributos, os workers Animator2D e os cenários D3D12. Relatório: `obj/upstream-review-tests/results.xml`.
- `d3d11_warp` falhou na asserção de apresentação (`imagesPresented == 1`). A mesma asserção falha no binário anterior em `obj/msvc-merged/d3d11_warp.exe`, datado de 16/12/2026. A limitação preexistente permanece aberta; não foi excluída nem mascarada. Os casos D3D11 posteriores a essa asserção ainda precisam de uma sessão gráfica funcional.
- Build universal final concluído com `python -B -X utf8 scripts/build_universal.py --out obj/upstream-review-dist --work obj/upstream-review-work`, sem perfis privados. DLL de validação: `obj/upstream-review-dist/version.dll`.
- SHA-256 da DLL: `525c8be59b105f36ecbf15340113fa2881454e51a24380713c939a24ff2f4e49`.
- Identidade validada com `scripts/core_build.py`: `core_source_sha256=3c16f23a68fbec2504e173b30fde55acb2ed409414e9b28cea303a4f7ccf60f3`. Exports verificados pelo build universal.
- Consulta real do comparador concluída: nenhum commit posterior aos dois marcos revisados; as seis decisões adiadas seguem no relatório. YAML, permissões e agendamento verificados; `git diff --check` passou.
- Este build de validação não embute o migrador, não substitui a DLL instalada e não constitui teste com o cliente real. `standalone_e2e` e reprodutibilidade de pacote não foram executados nesta etapa.

## 2. Decisões técnicas e restrições

- O parser não depende de Win32, sockets, threads ou estado global; isso permite testes unitários e fuzzing isolados.
- Entradas inválidas devem falhar de forma determinística e não podem expor campos parcialmente decodificados.
- O hot-attach aceita apenas os cinco campos existentes, com os limites e alfabetos atuais.
- Bytes extras após a quinta linha do hot-attach são rejeitados; não devem ser ignorados silenciosamente.
- O parser Thrift preserva suporte ao formato estrito e ao formato legado já aceitos pelo cliente.
- O parser Thrift mantém limites de tamanho, quantidade e profundidade para evitar consumo descontrolado de memória/CPU.
- Não alterar nomes de métodos, IDs de campos, tipos binários ou respostas esperadas pelo cliente.
- Não alterar chaves estruturadas dos logs sem atualizar consumidores e testes.
- Não traduzir identificadores C++, nomes de símbolos IL2CPP, nomes de arquivos de perfil, exports DLL ou contratos de ABI.
- A DLL depende de offsets, símbolos e metadados exatos por versão do cliente; versões desconhecidas devem continuar sendo rejeitadas com segurança.
- Toda mudança em fontes do núcleo deve atualizar a identidade de build e manter `CORE_SOURCES` consistente.
- Alterações devem preservar trabalho existente e não incluir `obj/` ou outros artefatos gerados.

## 3. Próximos passos exatos

1. Reexecutar `d3d11_warp` em uma sessão Windows com desktop/monitor para fechar a validação de apresentação WARP.
2. Empacotar e validar `shared-engine-migrator.exe` com `pyinstaller`, incluindo-o como recurso da DLL universal.
3. Adicionar testes de integração Windows para ACL do named pipe, rejeição de clientes remotos, identidade do processo e timeout do hot-attach.
4. Adicionar fuzz/property tests para `DecodeLauncherFields` e `ParseRpcRequest`, cobrindo truncamento, tamanhos máximos, profundidade e mensagens concatenadas.
5. Revisar segurança do migrador: ACLs do cache, reparse points/TOCTOU, permissões, autenticação de executáveis externos e retenção de logs.
6. Criar uma camada explícita de compatibilidade por versão: validação de perfil, motivo de rejeição, diagnóstico legível e testes para cliente novo/desconhecido.
7. Expandir a CI para MSVC e clang-cl no Windows, mantendo testes portáteis em Linux/macOS e adicionando análise estática/fuzzing quando disponível.
8. Continuar a tradução para PT-BR em documentação, comentários e mensagens humanas, mantendo intactos protocolos, chaves de log e identificadores técnicos.
9. Atualizar e validar a receita universal antes de retomar os seis commits adiados em `upstream-review.json`; manter esse registro a cada revisão futura.
10. Após publicar o workflow na branch padrão, verificar a primeira execução remota de **Comparar forks** e seu artefato `comparacao-forks`.
