"""Deterministic Critique Gate: validates `## Crítica & Premissas` and extracts plan checkpoints."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

CRITIQUE_HEADING_RE = re.compile(
    r"^##\s+Cr[ií]tica\s*(?:&|e)\s*Premissas\b.*$", re.IGNORECASE | re.MULTILINE
)
NEXT_H2_RE = re.compile(r"^##\s+", re.MULTILINE)
CHECKPOINTS_HEADING_RE = re.compile(
    r"^##\s+(?:Checkpoints|Plano|Etapas)\b.*$", re.IGNORECASE | re.MULTILINE
)
BULLET_RE = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+(.*\S)\s*$")
UNVERIFIED_TAG_RE = re.compile(r"\[N[ÃA]O\s+VERIFICADO\]", re.IGNORECASE)


@dataclass
class CritiqueGateResult:
    passed: bool
    reasons: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    tradeoffs: list[str] = field(default_factory=list)
    unverified: list[str] = field(default_factory=list)
    objections: list[str] = field(default_factory=list)
    checkpoints: list[dict[str, Any]] = field(default_factory=list)
    critique_section: str = ""


def _extract_section(markdown: str, heading_regex: re.Pattern[str]) -> str:
    match = heading_regex.search(markdown)
    if not match:
        return ""
    start = match.end()
    next_h2 = NEXT_H2_RE.search(markdown, pos=start)
    end = next_h2.start() if next_h2 else len(markdown)
    return markdown[start:end].strip()


def validate_and_parse_plan(plan_markdown: str) -> CritiqueGateResult:
    """Deterministically verify that Planner output includes a structured `## Crítica & Premissas` block."""
    text = (plan_markdown or "").replace("\r\n", "\n").strip()
    if not text:
        return CritiqueGateResult(
            passed=False,
            reasons=["Saída do Planejador está vazia."],
        )

    section = _extract_section(text, CRITIQUE_HEADING_RE)
    if not section:
        return CritiqueGateResult(
            passed=False,
            reasons=[
                "Bloco obrigatório `## Crítica & Premissas` ausente na saída do Planejador."
            ],
        )

    risks: list[str] = []
    tradeoffs: list[str] = []
    unverified: list[str] = []
    objections: list[str] = []
    current_bucket = "risk"

    for raw_line in section.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()

        # Detect sub-headings or labeled groups
        if line.startswith("###") or re.match(r"^\*\*(riscos?|trade-?offs?|n[ãa]o verificado|obje[çc][õo]es?)", low):
            if "trade" in low:
                current_bucket = "tradeoff"
            elif "verificado" in low or "premissa" in low:
                current_bucket = "unverified"
            elif "obje" in low:
                current_bucket = "objection"
            elif "risco" in low:
                current_bucket = "risk"
            # If the bold header also contains inline content after `:`, parse it as an item
            after_colon = line.split(":", 1)[1].strip(" *") if ":" in line else ""
            if len(after_colon) >= 8:
                _append_item(after_colon, current_bucket, risks, tradeoffs, unverified, objections)
            continue

        m = BULLET_RE.match(raw_line)
        if not m:
            continue
        item = m.group(1).strip()
        if not item:
            continue

        item_low = item.lower()
        if UNVERIFIED_TAG_RE.search(item) or item_low.startswith(("**não verificado", "não verificado", "[nao verificado]")):
            unverified.append(item)
        elif item_low.startswith(("**trade-off", "**tradeoff", "trade-off", "tradeoff")):
            tradeoffs.append(item)
        elif item_low.startswith(("**risco", "risco:", "riscos:")):
            risks.append(item)
        elif item_low.startswith(("**objeção", "objeção:", "**premissa")):
            objections.append(item)
        else:
            _append_item(item, current_bucket, risks, tradeoffs, unverified, objections)

    reasons: list[str] = []
    total_items = len(risks) + len(tradeoffs) + len(unverified) + len(objections)
    if total_items == 0:
        reasons.append(
            "Bloco `## Crítica & Premissas` está vazio: é obrigatório listar Riscos, Trade-offs e itens [NÃO VERIFICADO]."
        )
    elif len(risks) == 0 and len(tradeoffs) == 0:
        reasons.append(
            "Bloco `## Crítica & Premissas` deve explicitar ao menos um Risco ou Trade-off real."
        )

    checkpoints = parse_checkpoints(text)
    return CritiqueGateResult(
        passed=len(reasons) == 0,
        reasons=reasons,
        risks=risks,
        tradeoffs=tradeoffs,
        unverified=unverified,
        objections=objections,
        checkpoints=checkpoints,
        critique_section=section,
    )


def _append_item(
    item: str,
    bucket: str,
    risks: list[str],
    tradeoffs: list[str],
    unverified: list[str],
    objections: list[str],
) -> None:
    if UNVERIFIED_TAG_RE.search(item):
        unverified.append(item)
    elif bucket == "tradeoff":
        tradeoffs.append(item)
    elif bucket == "unverified":
        unverified.append(item)
    elif bucket == "objection":
        objections.append(item)
    else:
        risks.append(item)


def parse_checkpoints(plan_markdown: str) -> list[dict[str, Any]]:
    section = _extract_section(plan_markdown, CHECKPOINTS_HEADING_RE)
    checkpoints: list[dict[str, Any]] = []
    if section:
        for line in section.splitlines():
            m = BULLET_RE.match(line)
            if not m:
                continue
            raw = m.group(1).strip()
            # Format: **Title** — description | Critério: ...
            criteria = ""
            if "Critério:" in raw:
                raw, criteria = raw.split("Critério:", 1)
                raw = raw.rstrip(" |")
                criteria = criteria.strip()
            elif "Criterio:" in raw:
                raw, criteria = raw.split("Criterio:", 1)
                raw = raw.rstrip(" |")
                criteria = criteria.strip()
            parts = re.split(r"\s+[—–-]\s+", raw.strip(), maxsplit=1)
            title = parts[0].strip("* `")
            desc = parts[1].strip() if len(parts) > 1 else ""
            if title:
                checkpoints.append(
                    {
                        "seq": len(checkpoints) + 1,
                        "title": title,
                        "description": desc,
                        "acceptance_criteria": criteria or "Validação executada sem regressões.",
                    }
                )
    if not checkpoints:
        checkpoints.append(
            {
                "seq": 1,
                "title": "Execução Principal da Tarefa",
                "description": "Implementar e validar o escopo aprovado do plano.",
                "acceptance_criteria": "Testes e verificações do escopo concluídos.",
            }
        )
    return checkpoints
