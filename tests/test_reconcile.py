"""Testes do motor de conciliação.

O gerador planta defeitos de propósito e registra cada um em
data/defeitos_plantados.json. O teste principal confere que o motor encontra
todos eles, na fase certa. Os outros testes cobrem as regras que sustentam o
resultado: tolerância, soma dos lotes, saldo do extrato e prioridade.

Uso: python -m unittest discover -s tests
"""

from __future__ import annotations

import csv
import json
import sys
import unittest
from collections import Counter
from decimal import Decimal
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "src"))

import reconcile  # noqa: E402

FASE_DO_DEFEITO = {
    "VENDA_SEM_TRANSACAO": "venda_acquirer",
    "TRANSACAO_SEM_VENDA": "venda_acquirer",
    "VALOR_DIVERGENTE": "venda_acquirer",
    "DUPLICIDADE": "venda_acquirer",
    "MDR_DIVERGENTE": "venda_acquirer",
    "REPASSE_NAO_IDENTIFICADO": "repasse_extrato",
    "REPASSE_VALOR_DIVERGENTE": "repasse_extrato",
    "REPASSE_SEM_ORIGEM": "repasse_extrato",
    "ESTORNO_NAO_REPASSADO": "chargeback",
    "PAGAMENTO_SEM_EXTRATO": "contas_pagar",
    "PAGAMENTO_SEM_TITULO": "contas_pagar",
    "LOTE_DIVERGENTE": "contas_pagar",
    "RECEBIMENTO_SEM_EXTRATO": "contas_receber",
    "RECEBIMENTO_SEM_TITULO": "contas_receber",
    "BAIXA_PARCIAL": "contas_receber",
}


class TesteConciliacao(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.conciliacao = reconcile.Conciliacao()
        cls.conciliacao.conciliar()
        cls.resumo = cls.conciliacao.resumo()
        manifesto = json.loads((RAIZ / "data" / "defeitos_plantados.json")
                               .read_text(encoding="utf-8"))
        cls.defeitos = manifesto["defeitos"]

    def test_encontra_todos_os_defeitos_plantados(self) -> None:
        plantados = Counter((FASE_DO_DEFEITO[d["tipo"]], d["tipo"]) for d in self.defeitos)
        encontrados = Counter((i.fase, i.tipo) for i in self.conciliacao.itens
                              if i.status == "excecao")
        for chave, quantidade in sorted(plantados.items()):
            with self.subTest(defeito=chave):
                self.assertEqual(quantidade, encontrados.get(chave, 0),
                                 f"{chave} plantado {quantidade}x, encontrado "
                                 f"{encontrados.get(chave, 0)}x")

    def test_taxa_de_conciliacao(self) -> None:
        conciliacao = self.resumo["conciliacao"]
        self.assertEqual(conciliacao["itens"],
                         conciliacao["conciliados"] + conciliacao["excecoes"])
        self.assertGreaterEqual(conciliacao["taxa_automatica_pct"], 90.0)
        self.assertLess(conciliacao["taxa_automatica_pct"], 100.0)

    def test_repasse_em_transito_nao_e_excecao(self) -> None:
        for item in self.conciliacao.itens:
            if item.status == "em_transito":
                self.assertEqual(item.tipo, "")

    def test_soma_dos_lotes_bate_com_as_transacoes(self) -> None:
        aprovadas: dict[str, Decimal] = {}
        for transacao in self.conciliacao.transacoes:
            # venda estornada não entra no lote: o acquirer cancela antes de repassar
            if transacao["status"] != "aprovada":
                continue
            aprovadas[transacao["lote"]] = (aprovadas.get(transacao["lote"], Decimal("0"))
                                            + Decimal(transacao["valor_liquido"]))
        for lote in self.conciliacao.lotes:
            with self.subTest(lote=lote["lote"]):
                self.assertEqual(Decimal(lote["valor_liquido"]),
                                 aprovadas[lote["lote"]].quantize(Decimal("0.01")))

    def test_valor_divergente_esta_acima_da_tolerancia(self) -> None:
        for item in self.conciliacao.itens:
            if item.tipo == "VALOR_DIVERGENTE":
                with self.subTest(chave=item.chave):
                    self.assertGreater(abs(item.diferenca), reconcile.TOLERANCIA_VALOR)

    def test_mdr_cobrado_acima_do_contrato_da_prejuizo(self) -> None:
        divergentes = [i for i in self.conciliacao.itens if i.tipo == "MDR_DIVERGENTE"]
        self.assertTrue(divergentes)
        for item in divergentes:
            self.assertLess(item.impacto, 0)

    def test_pagamento_sem_extrato_tem_prioridade_alta(self) -> None:
        for item in self.conciliacao.itens:
            if item.tipo == "PAGAMENTO_SEM_EXTRATO":
                self.assertEqual(reconcile.prioridade(item.tipo, item.impacto), "alta")

    def test_saldo_do_extrato_fecha(self) -> None:
        with (RAIZ / "data" / "extrato_bancario.csv").open(encoding="utf-8", newline="") as arquivo:
            linhas = list(csv.DictReader(arquivo))
        saldo = Decimal(linhas[0]["saldo"]) - (
            Decimal(linhas[0]["valor"]) if linhas[0]["tipo"] == "credito"
            else -Decimal(linhas[0]["valor"]))
        for linha in linhas:
            saldo = (saldo + Decimal(linha["valor"])) if linha["tipo"] == "credito" \
                else (saldo - Decimal(linha["valor"]))
            self.assertEqual(saldo.quantize(Decimal("0.01")), Decimal(linha["saldo"]))


if __name__ == "__main__":
    unittest.main()
