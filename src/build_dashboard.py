"""Monta o index.html do dashboard a partir do resumo da conciliação.

O template fica em src/dashboard_template.html e recebe o JSON no lugar de
{{DADOS}}. Nada é calculado aqui: o dashboard só desenha o que o motor apurou.

Uso: python src/build_dashboard.py
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
TEMPLATE = RAIZ / "src" / "dashboard_template.html"
RESUMO = RAIZ / "out" / "resumo.json"
SAIDA = RAIZ / "index.html"


def main() -> None:
    resumo = json.loads(RESUMO.read_text(encoding="utf-8"))
    template = TEMPLATE.read_text(encoding="utf-8")
    dados = json.dumps(resumo, ensure_ascii=False, separators=(",", ":"))
    html = template.replace("{{DADOS}}", dados)
    SAIDA.write_text(html, encoding="utf-8")
    print(f"index.html gerado: {len(html) / 1024:.1f} KB")


if __name__ == "__main__":
    main()
