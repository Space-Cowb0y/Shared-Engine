<p align="center">
  <img src=".github/mark.svg" width="92" alt="Shared Engine">
</p>

<h1 align="center">Shared Engine</h1>
<p align="center"><strong>Um único motor Unity para várias janelas do DOFUS 3.</strong></p>
<p align="center">
  <kbd>Beta aberta</kbd> &nbsp; <kbd>Windows x64</kbd> &nbsp; <kbd>Projeto independente</kbd>
</p>

O Shared Engine busca reduzir o uso de **memória, CPU e GPU** ao jogar com várias contas, aplicando também ajustes de desempenho (gerenciamento do coletor de lixo, multithreading das animações 2D e taxa adaptativa de quadros das visualizações em segundo plano). Até oito janelas compartilham uma mesma instância do Unity. Cada conta mantém sua própria visualização, e a janela ativa recebe prioridade de renderização e áudio.

> [!WARNING]
> **O Shared Engine é um projeto independente, sem vínculo com a Ankama. A Ankama não o aprova nem oferece suporte a ele.**
> A extensão modifica o funcionamento do cliente em memória. [A Ankama proíbe clientes modificados](https://support.ankama.com/hc/fr/articles/201376953-Reconna%C3%AEtre-le-phishing-et-s-en-prot%C3%A9ger); seu uso é por sua conta e risco e pode expor sua conta a uma [sanção](https://support.ankama.com/hc/fr/articles/203883193-Les-diff%C3%A9rents-types-de-sanction).
> O software é fornecido "no estado em que se encontra", sem qualquer garantia: autores e colaboradores não assumem responsabilidade por sanções, falhas, perda de dados ou qualquer outro dano relacionado ao uso.

## Créditos e origem

Este repositório é um fork independente de [Eternam001/Shared-Engine](https://github.com/Eternam001/Shared-Engine), o projeto original. Ele incorpora e adapta as melhorias de distribuição universal desenvolvidas no fork [AlpaGit/Shared-Engine](https://github.com/AlpaGit/Shared-Engine), mantendo os commits de sincronização do repositório original. O trabalho de arquitetura, isolamento de sessões e apresentação multi-janela continua sendo derivado do projeto original.

## Beta aberta

A beta serve para avaliar a **estabilidade** e a **compatibilidade** em diferentes máquinas. Os ganhos de memória, CPU/GPU e fluidez ainda precisam ser medidos em cada configuração. Uma atualização do DOFUS pode tornar a extensão incompatível.

| Plataforma | Disponibilidade |
| :--- | :--- |
| Windows 10 e 11 · x64 | Única versão oferecida na beta |
| macOS | Nenhuma versão disponível |
| Linux | Nenhuma versão disponível |

**Você usa macOS ou Linux?** Entre no [Discord do projeto](https://discord.gg/V4t4Xg8Ahz) para participar do trabalho de portabilidade e dos próximos testes.

> [!NOTE]
> O repositório público contém o caminho universal de compilação. A versão universal usa `scripts/build_universal.py` e uma receita estrutural pública; a adaptação de uma versão futura pode falhar se o cliente alterar profundamente sua estrutura interna.

## Adaptação automática e distribuição universal

`version.dll` pode carregar um migrador embutido que lê `GameAssembly.dll`, `UnityPlayer.dll` e `global-metadata.dat` do cliente instalado, gera e valida `symbols.json` e `profile.json` em runtime e salva o resultado em `%LOCALAPPDATA%\DofusSharedEngine\profiles\<sha256>\`.

O primeiro lançamento após uma atualização pode ser mais demorado; os lançamentos seguintes reutilizam o cache. Se a validação byte a byte dos pontos de patch falhar, o cliente não é modificado. O hook `FileCheck` foi removido, portanto esta versão não tenta ocultar a presença da DLL.

Para criar o pacote universal no Windows, instale Visual Studio Build Tools/MSVC x64, Python 3.12, `pefile`, `capstone` e `pyinstaller`:

```powershell
$env:PYTHONPATH = "$PWD/tests"
python -m unittest discover -s tests -p "*_tests.py" -v

$recipe = (Resolve-Path "core/recipes/reference-recipe.json.gz").Path
pyinstaller --onefile --noconsole --name shared-engine-migrator `
  --paths scripts --collect-binaries capstone --add-data "$recipe;." `
  --distpath build-migrator --workpath build-pyinstaller --specpath build-pyinstaller `
  scripts/runtime_migrator.py

python scripts/build_universal.py --out release-stage --work build-obj `
  --migrator build-migrator/shared-engine-migrator.exe
```

## Acompanhamento dos forks

O pipeline **Comparar forks** gera relatórios diários em PT-BR sobre mudanças de AlpaGit e Eternam001, identifica patches equivalentes e preserva as decisões de integração ou adiamento. Consulte a [revisão e os comandos locais](docs/upstream-review.md). As mudanças de código continuam passando por análise de compatibilidade e testes antes da integração.

## Enviar feedback

Um resultado estável após duas horas é tão útil quanto uma falha reproduzível. Em uma issue do GitHub, informe as versões do Windows, do DOFUS e do Shared Engine, o processador, a placa de vídeo, a memória RAM e o número de monitores.

Informe também o número de janelas, a duração do teste e o que aconteceu. Por exemplo: “Após 45 minutos com quatro janelas, o áudio continua na primeira quando mudo para a segunda.”

**Proteja seus dados privados.** Remova nomes de contas, caminhos pessoais, logs brutos e arquivos de dump de memória.

---

A [licença MIT](LICENSE) cobre as contribuições originais ao projeto. Ela não se estende ao cliente DOFUS, às marcas ou aos conteúdos da Ankama.
