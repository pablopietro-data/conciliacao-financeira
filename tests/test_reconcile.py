"""Testes do motor de conciliação.

O gerador planta defeitos de propósito e registra cada um em
data/defeitos_plantados.json, com a fase, o tipo e o desfecho esperado. O teste
principal confere que o motor acha todos eles e termina no estado certo:
exceção quando precisa de gente, resolvido quando o próprio motor fecha.

Os outros testes cobrem o que sustenta o resultado: nenhum lançamento do extrato
sem classificação, nenhuma exceção abaixo da tolerância, soma dos lotes, saldo do
extrato e resíduo de centavo registrado.

A camada de divergências tem teste próprio, porque é ela que sustenta o número
de fechamento: todo item que não casa precisa sair com categoria, sentido e
justificativa, e nenhum defeito plantado pode virar "resíduo de centavo" só
para a taxa subir.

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

# tipo plantado -> (fase, status que o item tem que terminar)
DESTINO_DO_DEFEITO = {
    "VENDA_SEM_TRANSACAO": ("venda_acquirer", "excecao"),
    "TRANSACAO_SEM_VENDA": ("venda_acquirer", "excecao"),
    "VALOR_DIVERGENTE": ("venda_acquirer", "excecao"),
    "DUPLICIDADE": ("venda_acquirer", "excecao"),
    "MDR_DIVERGENTE": ("venda_acquirer", "excecao"),
    "MDR_A_FAVOR": ("venda_acquirer", "resolvido"),
    "AJUSTE_CENTAVOS": ("venda_acquirer", "conciliado"),
    "REPASSE_NAO_IDENTIFICADO": ("repasse_extrato", "excecao"),
    "REPASSE_VALOR_DIVERGENTE": ("repasse_extrato", "excecao"),
    "REPASSE_SEM_ORIGEM": ("repasse_extrato", "excecao"),
    "REPASSE_CONSOLIDADO": ("repasse_extrato", "resolvido"),
    "REPASSE_FRACIONADO": ("repasse_extrato", "resolvido"),
    "ESTORNO_NAO_REPASSADO": ("chargeback", "excecao"),
    "CHARGEBACK_DEDUZIDO": ("chargeback", "resolvido"),
    "PAGAMENTO_SEM_EXTRATO": ("contas_pagar", "excecao"),
    "PAGAMENTO_SEM_TITULO": ("contas_pagar", "excecao"),
    "LOTE_DIVERGENTE": ("contas_pagar", "excecao"),
    "RECEBIMENTO_SEM_EXTRATO": ("contas_receber", "excecao"),
    "RECEBIMENTO_SEM_TITULO": ("contas_receber", "excecao"),
    "BAIXA_PARCIAL": ("contas_receber", "excecao"),
    "RECEBIMENTO_AGRUPADO": ("contas_receber", "resolvido"),
    "RECEBIMENTO_FRACIONADO": ("contas_receber", "resolvido"),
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
        plantados = Counter()
        for defeito in self.defeitos:
            fase, status = DESTINO_DO_DEFEITO[defeito["tipo"]]
            plantados[(fase, defeito["tipo"], status)] += 1
        encontrados = Counter((i.fase, i.tipo, i.status) for i in self.conciliacao.itens)
        for chave, quantidade in sorted(plantados.items()):
            with self.subTest(defeito=chave):
                self.assertEqual(quantidade, encontrados.get(chave, 0),
                                 f"{chave} plantado {quantidade}x, encontrado "
                                 f"{encontrados.get(chave, 0)}x")

    def test_todo_lancamento_do_extrato_esta_classificado(self) -> None:
        sem_escopo = [l for l in self.conciliacao.lancamentos if not l.escopo]
        self.assertEqual([], [(l.data, l.descricao, l.valor) for l in sem_escopo],
                         "lançamento do extrato sem classificação: a cobertura tem que ser 100%")
        self.assertEqual(100.0, self.resumo["cobertura"]["pct"])

    def test_nenhuma_excecao_abaixo_da_tolerancia(self) -> None:
        for item in self.conciliacao.itens:
            if item.status != "excecao" or item.valor_encontrado is None:
                continue
            with self.subTest(chave=item.chave, tipo=item.tipo):
                if item.tipo == "MDR_DIVERGENTE":
                    self.assertGreater(abs(item.impacto), reconcile.TOLERANCIA_VALOR)
                elif item.tipo in ("VALOR_DIVERGENTE", "REPASSE_VALOR_DIVERGENTE"):
                    self.assertGreater(abs(item.diferenca), reconcile.TOLERANCIA_VALOR)

    def test_toda_resolucao_tem_regra_documentada(self) -> None:
        for item in self.conciliacao.itens:
            if item.status != "resolvido":
                continue
            with self.subTest(chave=item.chave, tipo=item.tipo):
                self.assertIn(item.tipo, reconcile.RESOLUCOES)
                self.assertTrue(item.regra, "resolução sem regra registrada")

    def test_taxa_de_conciliacao(self) -> None:
        conciliacao = self.resumo["conciliacao"]
        self.assertEqual(conciliacao["itens"],
                         conciliacao["conciliados"] + conciliacao["resolvidos"]
                         + conciliacao["excecoes"])
        self.assertGreaterEqual(conciliacao["taxa_automatica_pct"], 98.0)
        self.assertLess(conciliacao["taxa_automatica_pct"], 100.0)
        self.assertGreater(conciliacao["taxa_automatica_pct"],
                           conciliacao["taxa_exata_pct"],
                           "resolver sozinho tem que melhorar a taxa em relação ao casamento exato")

    def test_pendencia_de_prazo_nao_e_excecao(self) -> None:
        for item in self.conciliacao.itens:
            if item.status == "aberto":
                self.assertEqual("", item.tipo)
                self.assertIn(item.fase, ("contas_pagar", "contas_receber"))

    def test_repasse_em_transito_nao_e_excecao(self) -> None:
        for item in self.conciliacao.itens:
            if item.status == "em_transito":
                self.assertEqual("", item.tipo)

    def test_residuo_de_centavo_fica_registrado(self) -> None:
        residuos = [i for i in self.conciliacao.itens
                    if i.status == "conciliado" and i.residuo]
        self.assertTrue(residuos, "nenhum resíduo registrado: o gerador planta ajuste de centavo")
        for item in residuos:
            self.assertLessEqual(abs(item.residuo), reconcile.TOLERANCIA_VALOR)
        total = sum(abs(i.residuo) for i in residuos)
        self.assertEqual(float(reconcile.q2(total)), self.resumo["conciliacao"]["residuo"]["valor"])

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

    def test_mdr_cobrado_acima_do_contrato_da_prejuizo(self) -> None:
        divergentes = [i for i in self.conciliacao.itens if i.tipo == "MDR_DIVERGENTE"]
        self.assertTrue(divergentes)
        for item in divergentes:
            self.assertLess(item.impacto, 0)

    def test_pagamento_sem_extrato_tem_prioridade_alta(self) -> None:
        for item in self.conciliacao.itens:
            if item.tipo == "PAGAMENTO_SEM_EXTRATO":
                self.assertEqual(reconcile.prioridade(item.tipo, item.impacto), "alta")

    # ------------------------------------------------ divergências classificadas
    def test_toda_divergencia_tem_categoria_sentido_e_justificativa(self) -> None:
        for item in self.conciliacao.itens:
            if item.status != "excecao":
                continue
            with self.subTest(chave=item.chave, tipo=item.tipo):
                self.assertIn(item.categoria, reconcile.CATEGORIAS,
                              "exceção sem categoria: a fila volta a chegar como 'não bateu'")
                self.assertIn(item.sentido, reconcile.SENTIDOS)
                self.assertTrue(item.justificativa, "divergência sem justificativa")
                self.assertIn("R$", item.justificativa, "justificativa sem o valor que a sustenta")

    def test_nenhum_defeito_plantado_virou_residuo(self) -> None:
        """Resíduo é centavo de arredondamento, não defeito: se um defeito cair lá, a taxa subiu mentindo."""
        for item in self.conciliacao.itens:
            if item.status != "excecao":
                continue
            with self.subTest(chave=item.chave, tipo=item.tipo):
                if abs(item.impacto) > reconcile.LIMITE_RESIDUO:
                    self.assertNotEqual("RESIDUO_CENTAVOS", item.categoria)

    def test_categoria_segue_o_sinal_do_dinheiro(self) -> None:
        for item in self.conciliacao.itens:
            if item.tipo != "VALOR_DIVERGENTE":
                continue
            with self.subTest(chave=item.chave):
                esperado = ("RECEBIMENTO_INDEVIDO" if item.impacto > 0
                            else "RECEBIMENTO_NAO_REALIZADO")
                self.assertEqual(esperado, item.categoria)
        for item in self.conciliacao.itens:
            if item.tipo == "MDR_DIVERGENTE":
                self.assertEqual("COBRANCA_INDEVIDA", item.categoria)
            if item.tipo == "PAGAMENTO_SEM_TITULO":
                self.assertEqual("PAGAMENTO_INDEVIDO", item.categoria)

    def test_residuo_de_centavo_vira_categoria(self) -> None:
        item = reconcile.Item(fase="venda_acquirer", chave="X", data=None, referencia="",
                              meio="Pix", valor_esperado=Decimal("10.00"),
                              valor_encontrado=Decimal("10.02"), impacto=Decimal("0.02"))
        self.assertEqual("RESIDUO_CENTAVOS", reconcile.categoria_do_item(item))
        residuo = [c for c in self.resumo["divergencias"]["por_categoria"]
                   if c["categoria"] == "RESIDUO_CENTAVOS"][0]
        self.assertEqual(self.resumo["conciliacao"]["residuo"]["itens"], residuo["itens"])
        self.assertEqual(self.resumo["conciliacao"]["residuo"]["valor"], residuo["valor"])

    def test_categorias_fecham_com_o_total_de_divergencias(self) -> None:
        divergencias = self.resumo["divergencias"]
        reais = [c for c in divergencias["por_categoria"] if c["categoria"] != "RESIDUO_CENTAVOS"]
        self.assertEqual(divergencias["itens"], sum(c["itens"] for c in reais))
        self.assertEqual(divergencias["valor"],
                         float(reconcile.q2(sum(Decimal(str(c["valor"])) for c in reais))))
        self.assertEqual(divergencias["itens"], len(divergencias["itens_detalhe"]))
        self.assertEqual(divergencias["itens"],
                         self.resumo["conciliacao"]["excecoes"],
                         "toda exceção tem que sair classificada")

    def test_fechamento_cobre_todos_os_itens(self) -> None:
        conciliacao = self.resumo["conciliacao"]
        self.assertEqual(0, conciliacao["sem_explicacao"])
        self.assertGreaterEqual(conciliacao["taxa_fechamento_pct"], 99.91)
        self.assertLessEqual(conciliacao["taxa_fechamento_pct"], 100.0)
        self.assertEqual(conciliacao["itens"],
                         conciliacao["conciliados"] + conciliacao["resolvidos"]
                         + conciliacao["divergencias"])
        self.assertGreater(conciliacao["taxa_fechamento_pct"],
                           conciliacao["taxa_automatica_pct"],
                           "classificar a divergência tem que melhorar o fechamento")

    def test_sentido_diz_o_que_fazer(self) -> None:
        for item in self.conciliacao.itens:
            if item.status != "excecao":
                continue
            if item.sentido in ("a_recuperar", "a_devolver", "a_cobrar", "a_apurar"):
                continue
            self.assertEqual("RESIDUO_CENTAVOS", item.categoria,
                             f"{item.chave}: sentido {item.sentido} sem categoria de resíduo")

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
