#!/usr/bin/env python3
"""Compara forks públicos sem aplicar nem executar código recebido."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import html
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
STATUSES = {"integrado", "equivalente", "adiado", "descartado"}


def git(repo: Path, *args: str, input_text: str | None = None) -> str:
    result = subprocess.run(
        ["git", "-c", f"safe.directory={repo.resolve().as_posix()}", "-C", str(repo), *args],
        input=input_text, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    if result.returncode:
        raise RuntimeError(f"git {args[0]} falhou: {result.stderr.strip()}")
    return result.stdout.strip()


def ancestor(repo: Path, base: str, head: str) -> bool:
    return git(repo, "merge-base", base, head) == git(repo, "rev-parse", base)


def load_config(path: Path) -> dict:
    config = json.loads(path.read_text(encoding="utf-8"))
    if config.get("schema_version") != 1 or not config.get("upstreams"):
        raise ValueError("Configuração sem versão suportada ou sem origens.")
    seen = set()
    for upstream in config["upstreams"]:
        name = upstream["repository"]
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", name) or name in seen:
            raise ValueError("Repositório inválido ou duplicado.")
        seen.add(name)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]*", upstream["branch"]):
            raise ValueError("Branch inválida.")
        if not re.fullmatch(r"[0-9a-f]{40}", upstream["reviewed_head"]):
            raise ValueError("A revisão deve fixar um SHA completo.")
        for sha, decision in upstream.get("decisions", {}).items():
            if not re.fullmatch(r"[0-9a-f]{40}", sha) or decision["status"] not in STATUSES or not decision.get("reason"):
                raise ValueError("Decisão sem SHA, estado ou justificativa válidos.")
    return config


def risk_for(paths: list[str]) -> list[str]:
    risks = set()
    for path in paths:
        if path.startswith(("core/profiles/", "core/recipes/")) or any(
            token in path for token in ("session_abi", "symbols", "patch_assembler", "migrator")
        ):
            risks.add("ABI, hooks ou compatibilidade por versão")
        if path.startswith((".github/", "scripts/")):
            risks.add("CI, ferramentas ou distribuição")
        if path.startswith(("core/host/", "standalone/launcher/")):
            risks.add("protocolo ou inicialização")
        if path.startswith("core/presentation/"):
            risks.add("renderização e ciclo de vida da GPU")
        if path.startswith(("core/sessions/", "core/world/", "core/input/")):
            risks.add("isolamento, concorrência ou entrada")
    return sorted(risks) or ["revisão manual"]


def patch_ids(repo: Path, revision: str) -> set[str]:
    # Patch-id identifica cherry-picks com SHA diferente. Adaptações e traduções
    # continuam exigindo a decisão explícita no registro de revisões.
    patches = git(repo, "log", "--no-merges", "--no-ext-diff", "--no-textconv", "-p", revision)
    return {line.split()[0] for line in git(repo, "patch-id", "--stable", input_text=patches + "\n").splitlines()}


def compare(repo: Path, config: dict, *, fetch: bool = True, local_ref: str = "HEAD") -> dict:
    local = git(repo, "rev-parse", "--verify", f"{local_ref}^{{commit}}")
    if git(repo, "rev-parse", "--is-shallow-repository") == "true":
        raise ValueError("A comparação exige histórico completo; use fetch-depth: 0.")
    result = {"schema_version": 1, "generated_at": datetime.now(timezone.utc).isoformat(),
              "local_head": local, "upstreams": [], "new_count": 0}
    local_patches = None
    for upstream in config["upstreams"]:
        name, branch, reviewed = (upstream[key] for key in ("repository", "branch", "reviewed_head"))
        ref = f"refs/remotes/upstream-review/{name}/{branch}"
        if fetch:
            git(repo, "fetch", "--no-tags", "--no-recurse-submodules", f"https://github.com/{name}.git",
                f"+refs/heads/{branch}:{ref}")
        tip = git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}")
        if not ancestor(repo, reviewed, tip):
            raise ValueError(f"{name}: histórico reescrito; revisar manualmente o marco {reviewed}.")
        decisions = upstream.get("decisions", {})
        rows = []
        for sha in git(repo, "rev-list", "--reverse", f"{reviewed}..{tip}").splitlines():
            subject = git(repo, "show", "-s", "--format=%s", sha)
            parents = git(repo, "show", "-s", "--format=%P", sha).split()
            paths = git(repo, "diff-tree", "--root", "--no-commit-id", "--name-only", "-r",
                        "-m", sha).splitlines()
            status = "novo"
            reason = "Examinar o patch, dependências e testes antes de integrar."
            if ancestor(repo, sha, local):
                status, reason = "integrado", "Commit presente na ancestralidade local."
            elif sha in decisions:
                status, reason = decisions[sha]["status"], decisions[sha]["reason"]
            elif len(parents) == 1:
                if local_patches is None:
                    local_patches = patch_ids(repo, local)
                patch = git(repo, "show", "--format=", "--no-ext-diff", "--no-textconv", sha)
                ids = git(repo, "patch-id", "--stable", input_text=patch + "\n").split()
                if ids and ids[0] in local_patches:
                    status, reason = "equivalente", "Patch equivalente encontrado no histórico local."
            rows.append({"sha": sha, "subject": subject, "status": status, "reason": reason,
                         "paths": sorted(set(paths)), "risks": risk_for(paths)})
        result["new_count"] += sum(row["status"] == "novo" for row in rows)
        result["upstreams"].append({"repository": name, "branch": branch, "head": tip,
                                    "reviewed_head": reviewed, "commits": rows, "decisions": decisions})
    return result


def cell(text: str) -> str:
    return html.escape(text).replace("|", "&#124;").replace("\n", " ").replace("\r", " ").replace("`", "&#96;")


def markdown(report: dict) -> str:
    lines = ["# Comparação dos forks", "", f"Base local: `{report['local_head']}`.", "",
             f"Commits novos para revisão: **{report['new_count']}**.", "",
             "A triagem não comprova compatibilidade nem aplica alterações. Mensagens dos commits são metadados da origem."]
    for upstream in report["upstreams"]:
        name = upstream["repository"]
        lines += ["", f"## {name}", "", f"HEAD consultado: `{upstream['head']}`.",
                  f"Marco revisado: `{upstream['reviewed_head']}`.", ""]
        if upstream["commits"]:
            lines += ["| Commit | Estado | Assunto original | Áreas de atenção |",
                      "| --- | --- | --- | --- |"]
            for row in upstream["commits"]:
                sha = row["sha"]
                lines.append(f"| [{sha[:7]}](https://github.com/{name}/commit/{sha}) | {row['status']} | "
                             f"{cell(row['subject'])} | {cell('; '.join(row['risks']))} |")
        else:
            lines.append("Nenhum commit posterior ao marco revisado.")
        lines += ["", "### Decisões registradas", "", "| Commit | Estado | Justificativa |", "| --- | --- | --- |"]
        for sha, decision in upstream["decisions"].items():
            lines.append(f"| [{sha[:7]}](https://github.com/{name}/commit/{sha}) | {decision['status']} | {cell(decision['reason'])} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=ROOT)
    parser.add_argument("--config", type=Path, default=ROOT / "upstream-review.json")
    parser.add_argument("--out", type=Path, default=ROOT / "obj/upstream-review")
    parser.add_argument("--no-fetch", action="store_true", help="Usa somente as referências da última consulta.")
    args = parser.parse_args(argv)
    try:
        report = compare(args.repo, load_config(args.config), fetch=not args.no_fetch)
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (args.out / "report.md").write_text(markdown(report), encoding="utf-8")
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f"Comparação incompleta: {error}", file=sys.stderr)
        return 1
    print(f"Comparação concluída: {report['new_count']} commits novos; relatório em {args.out}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
