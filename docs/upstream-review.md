# Comparação e integração dos forks

## Revisão de 19/12/2026

Base local: `12e930fa9b5a41c8055cc5bea53b73dfe857e365`, com alterações locais de atalhos ainda não commitadas.
Consultado `main` de [Eternam001 em 64633a2](https://github.com/Eternam001/Shared-Engine/commit/64633a2a53440b77c9cf561c7709ee627a161336).
Havia dois commits posteriores ao marco anterior:

| Commit | Decisão e resultado |
| --- | --- |
| [`9d47d9b`](https://github.com/Eternam001/Shared-Engine/commit/9d47d9b272329a3398cc13b064ea2a270154a147) | Integrado com os testes da origem. Preserva VisualElements sem painel usados por listas recicláveis; isola os cartões do mercado por sessão; cancela a inicialização quando o construtor de uma coleção falha. |
| [`64633a2`](https://github.com/Eternam001/Shared-Engine/commit/64633a2a53440b77c9cf561c7709ee627a161336) | Adiado. Renomeia identificadores C++ e comentários em 122 arquivos; o patch não se aplica diretamente ao fork e demanda migração também dos atalhos locais e das adaptações universais. Não declara uma correção funcional. |

A correção usa `Ui_ViewHubClass`, já presente no catálogo e na receita pública. Não altera o enum de ABI, offsets, receita, protocolo ou exports da DLL. Os comentários adicionados foram traduzidos para PT-BR; nomes técnicos e chaves de diagnóstico foram preservados. Os seis commits anteriormente adiados continuam pendentes: esta é uma integração seletiva, não uma sincronização integral das árvores.

Antes da aplicação, foi criado `obj/upstream-sync-20261219/before-integration.zip`, acompanhado de um manifesto de hashes. Os 11 arquivos com alterações locais foram conferidos byte a byte; somente este registro em `PROGRESS.md` foi acrescentado depois. O backup inclui também os arquivos atingidos pela integração e os relatórios anteriores.

Validação:

- Build limpo MSVC x64, com `/W4 /WX`, em `obj/upstream-sync-20261219/tests`: todas as 260 etapas concluídas, incluindo os fontes locais dos atalhos.
- CTest no sandbox: **87/88 passaram**. Os cenários `view_collections` e `view_eviction` cobrem a correção; o teste `account_hotkey_config` também passou. O único erro, `d3d11_warp`, foi reproduzido no binário anterior de `obj/hotkeys-tests`, na mesma asserção de apresentação.
- `d3d11_warp` passou ao executar fora do sandbox. Os 88 testes tiveram resultado positivo, sendo esse caso gráfico validado separadamente no desktop. Evidências: `tests/results.xml` e `tests/d3d11-desktop.xml` sob o diretório desta revisão. Nenhum teste foi removido ou enfraquecido.
- DLL universal compilada em `obj/upstream-sync-20261219/dist/version.dll`; exports e identidade do núcleo validados. SHA-256: `99dd5479ca5443e4f35d6bce5e2658c78f75caf805518a0d725824e7563606b8`; `core_source_sha256=7dc630277d42843795b53321fb0d6e2d8fedc0ca1c30bd9ad63af2a6a9d9be43`.
- Comparação remota dos dois forks: nenhum commit novo sem revisão; sete decisões adiadas mantidas visíveis. Relatório: `obj/upstream-sync-20261219/comparison/report.md`. O marco revisado indica análise, não integração de todos os commits.

A DLL é um artefato de validação sem migrador embutido. Não foi instalada no jogo. Não houve teste com o cliente real, `standalone_e2e`, qualificação de reprodutibilidade, commit ou push nesta revisão.

## Revisão de 17/12/2026

Base local: `2ffd76c694ef2aaea83bbff2d5cbaff61b530f0e`.

Origens consultadas:

- [AlpaGit, 7e64a6b](https://github.com/AlpaGit/Shared-Engine/commit/7e64a6be8ae5ca9f30e6d4c54c73c1b1de37cf6a).
- [Eternam001, cc2111f](https://github.com/Eternam001/Shared-Engine/commit/cc2111fa7f835b9224cbbee6814a12ee1d03867f).

O merge mais recente do AlpaGit reúne `6aaf6b9` e `7b3ad10`, cujas funcionalidades já foram adaptadas em `2ffd76c`. A comparação das árvores confirmou diferenças locais intencionais: parsers portáteis, testes, tradução, inclusão dos parsers nos builds e limite de espera da migração. Não foi necessário reaplicar esse merge.

Dos 13 commits novos do Eternam001, sete foram incorporados seletivamente:

| Commit | Benefício |
| --- | --- |
| `a537c37` | Impede que o limite temporário de FPS em segundo plano seja salvo como preferência. |
| `742778e` | Ordena eventos de mouse e teclado, mantém a posição da soltura e restaura o contexto visual dos atalhos. |
| `33d2bc2` | Espera a conclusão da GPU para liberar texturas D3D12; registra remoção do dispositivo. |
| `b92dde1` | Isola serviços estáticos de atributos de personagem entre sessões. |
| `9c0bf41` | Preserva threads e eventos do Animator2D até o encerramento dos workers. |
| `46b8251` | Libera swap chains D3D11 após Present e descarta eventos de gerações antigas. |
| `cc2111f` | Limpa flags de opções ao fechar ou reutilizar uma sessão secundária. |

Os conflitos de `33d2bc2` em `win32_view.cpp` e `frame_delivery_cases.cpp` foram resolvidos preservando o viewport atual. Foram mantidas as correções de propriedade e liberação das texturas. Os comentários adicionados foram traduzidos para PT-BR. Identificadores, ABI, símbolos, protocolo e chaves existentes dos logs foram preservados; os novos diagnósticos GPU mantêm os nomes da origem. A identidade do núcleo continua sendo calculada automaticamente por `core_source_sha256`.

Seis commits permanecem **adiados**:

| Commits | Dependência pendente |
| --- | --- |
| `f9ab280`, `3f70fd1` | Símbolos de câmera e layout do viewport, ausentes do catálogo e da receita universal. |
| `4ee6a14` | Hook de ColorPicker e layout da coroutine validado por versão. |
| `e1cedad` | Hook da atualização adiada de SpellList. |
| `3c05aed` | Hooks e offsets de coroutines de portar/arremessar, modo criatura e área de movimento. |
| `d1ea7e3` | Três hooks de skins, além da validação da receita correspondente. |

Adicionar apenas os novos valores de `AppelSession` e seus handlers não instala esses hooks. A receita pública atual precisa ser atualizada com evidências do cliente correspondente antes de ativá-los. As decisões completas, com SHAs e justificativas, estão em [`upstream-review.json`](../upstream-review.json).

## Pipeline

O workflow [`upstream-review.yml`](../.github/workflows/upstream-review.yml) consulta os dois forks diariamente às 12:23 UTC (09:23 em Brasília), permite execução manual e roda quando seus arquivos mudam em push/PR. O agendamento depende de o workflow chegar à branch padrão do repositório no GitHub e de Actions estar habilitado. Um commit local, sozinho, não ativa a execução remota.

O comparador usa apenas Python padrão e Git. Ele:

1. Busca os históricos públicos em referências separadas, sem trocar a branch ou alterar os arquivos de trabalho.
2. Compara os commits posteriores ao último `reviewed_head` e identifica ancestralidade e patches equivalentes por `patch-id`.
3. Lista áreas sensíveis (ABI, perfis, renderização, protocolo, distribuição e isolamento).
4. Exibe decisões anteriores, inclusive as adiadas, e gera `report.md` e `report.json`.
5. Falha explicitamente se a consulta falhar, o histórico estiver incompleto ou a origem tiver sido reescrita.

O resumo aparece na execução do GitHub Actions; os relatórios ficam no artefato `comparacao-forks` por 30 dias. O workflow tem somente `contents: read`, usa ações fixadas por SHA e não aplica patches, executa fontes dos forks, publica releases nem abre issues/PRs. A presença de commits novos é uma descoberta para revisão, não uma falha do job.

```powershell
# Consulta atual e relatório local
python -B -X utf8 scripts/compare_upstreams.py

# Reprocessa as referências obtidas pela última consulta, sem rede
python -B -X utf8 scripts/compare_upstreams.py --no-fetch

# Testa o comparador com históricos Git sintéticos
python -B -X utf8 tests/unittest_runner.py upstream_review_tests.py
```

Após avaliar uma nova leva, acrescente cada decisão ao JSON (`integrado`, `equivalente`, `adiado` ou `descartado`) e avance `reviewed_head` apenas até o último commit efetivamente revisado. Preserve as decisões adiadas até resolver suas dependências. Traduções e adaptações podem mudar o `patch-id`; por isso o registro manual é parte do processo. O comparador sinaliza candidatos, mas não determina sozinho se uma mudança é adequada ao cliente.

## Validação

Os resultados desta integração e as limitações do ambiente estão em [`PROGRESS.md`](../PROGRESS.md). Os relatórios e binários locais ficam sob `obj/`, fora do Git. O teste interativo com o cliente real continua necessário para qualificar a execução em jogo.
