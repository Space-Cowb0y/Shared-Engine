# Comparação e integração dos forks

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
