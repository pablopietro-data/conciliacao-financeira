"""Motor de conciliação: vendas x acquirer x extrato, e contas a pagar/receber.

O motor lê as bases de data/, aplica as regras de conciliação e grava em out/:

  conciliacao.csv   um item por objeto conciliado (venda, lote de repasse, título)
  excecoes.csv      só o que não fechou, com impacto, prioridade e ação sugerida
  resumo.json       os números que alimentam o dashboard

Regras, tolerâncias e o contrato de MDR ficam todos neste arquivo, para quem for
auditar a conciliação não precisar caçar parâmetro espalhado.

Uso: python src/reconcile.py
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DADOS = RAIZ / "data"
SAIDA = RAIZ / "out"

CENTAVO = Decimal("0.01")
DATA_CORTE = date(2026, 12, 28)

# tolerâncias (em reais)
TOLERANCIA_VALOR = Decimal("0.02")     # diferença de valor na venda
TOLERANCIA_REPASSE = Decimal("0.05")   # diferença de valor no crédito do lote
TOLERANCIA_TITULO = Decimal("0.01")    # diferença de valor na baixa de título
TOLERANCIA_RELATIVA = Decimal("0.02")  # 2%: segunda passada, para achar valor divergente

# janelas (em dias corridos)
JANELA_REPASSE = 3
JANELA_BAIXA_ANTES = 3
JANELA_BAIXA_DEPOIS = 6

# contrato de MDR por modalidade (fração do valor bruto)
MDR_CONTRATADO = {
    "pix": Decimal("0.0099"),
    "cartao_credito": Decimal("0.0319"),
    "cartao_parcelado": Decimal("0.0429"),
    "cartao_debito": Decimal("0.0149"),
}
FEE_FIXO_BOLETO = Decimal("2.49")

PRAZO = {"pix": 0, "cartao_credito": 30, "cartao_parcelado": 30, "cartao_debito": 1, "boleto": 1}

ROTULO_MEIO = {
    "pix": "Pix",
    "cartao_credito": "Cartão de crédito",
    "cartao_parcelado": "Cartão parcelado",
    "cartao_debito": "Cartão de débito",
    "boleto": "Boleto",
}

ACAO = {
    "VENDA_SEM_TRANSACAO": "Reprocessar a captura ou cobrar o cliente por outro meio.",
    "TRANSACAO_SEM_VENDA": "Identificar a origem no acquirer antes de reconhecer a receita.",
    "VALOR_DIVERGENTE": "Contestar com o acquirer o valor capturado diferente da venda.",
    "DUPLICIDADE": "Pedir o estorno da cobrança duplicada.",
    "MDR_DIVERGENTE": "Revisar o contrato e pedir devolução do MDR cobrado a maior.",
    "REPASSE_NAO_IDENTIFICADO": "Localizar o crédito no extrato ou cobrar o repasse do acquirer.",
    "REPASSE_VALOR_DIVERGENTE": "Conferir o lote com o acquirer e lançar a diferença.",
    "REPASSE_SEM_ORIGEM": "Identificar o lote de origem do crédito antes de reconhecer a receita.",
    "ESTORNO_NAO_REPASSADO": "Verificar se o débito do chargeback foi compensado no extrato.",
    "PAGAMENTO_SEM_EXTRATO": "Confirmar se o pagamento saiu: risco de pagar em duplicidade.",
    "PAGAMENTO_SEM_TITULO": "Vincular o débito a um título ou classificar como despesa.",
    "LOTE_DIVERGENTE": "Conferir a soma do lote contra os títulos baixados.",
    "RECEBIMENTO_SEM_EXTRATO": "Confirmar o crédito antes de manter a baixa do título.",
    "RECEBIMENTO_SEM_TITULO": "Identificar o cliente e emitir o título do recebimento.",
    "BAIXA_PARCIAL": "Cobrar o saldo restante do título.",
    "TITULO_VENCIDO": "Cobrar ou pagar o título em atraso.",
}

PRIORIDADE_FIXA = {
    "PAGAMENTO_SEM_EXTRATO": "alta",
    "DUPLICIDADE": "alta",
    "TRANSACAO_SEM_VENDA": "alta",
}


def q2(valor) -> Decimal:
    return Decimal(valor).quantize(CENTAVO, rounding=ROUND_HALF_UP)


def dec(texto: str) -> Decimal:
    texto = (texto or "").strip()
    return Decimal(texto) if texto else Decimal("0")


def data(texto: str) -> date | None:
    texto = (texto or "").strip()
    return date.fromisoformat(texto) if texto else None


def ler_csv(nome: str) -> list[dict]:
    with (DADOS / nome).open(encoding="utf-8", newline="") as arquivo:
        return list(csv.DictReader(arquivo))


@dataclass
class Item:
    fase: str
    chave: str
    data: date | None
    referencia: str
    meio: str
    valor_esperado: Decimal
    valor_encontrado: Decimal | None = None
    status: str = "conciliado"
    tipo: str = ""
    observacao: str = ""
    impacto: Decimal = Decimal("0")   # efeito no caixa da empresa: negativo = perdeu dinheiro

    @property
    def diferenca(self) -> Decimal:
        if self.valor_encontrado is None:
            return Decimal("0")
        return q2(self.valor_encontrado - self.valor_esperado)


@dataclass
class Lancamento:
    data: date
    descricao: str
    documento: str
    tipo: str  # credito / debito
    valor: Decimal
    saldo: Decimal
    categoria: str = ""
    usado: bool = False
    origem: str = ""


def classificar(lancamento: Lancamento) -> str:
    """Diz a que família o lançamento pertence, pela descrição e pelo documento."""
    texto = lancamento.descricao.upper()
    if texto.startswith("ESTORNO"):
        return "estorno"
    if texto.startswith("REPASSE") or texto.startswith("PAGAMENTO CARTAO") \
            or texto.startswith("CREDITO PIX") or texto.startswith("PAGAMENTO BOLETO"):
        return "repasse"
    if texto.startswith("RECEB") or texto.startswith("PIX RECEBIDO"):
        return "recebimento"
    if texto.startswith("PAGTO") or texto.startswith("TED") or texto.startswith("LOTE"):
        return "pagamento"
    if texto.startswith("TARIFA") or texto.startswith("IOF") or texto.startswith("RENDIMENTO"):
        return "bancario"
    return "outro"


def prioridade(tipo: str, impacto: Decimal) -> str:
    if tipo in PRIORIDADE_FIXA:
        return PRIORIDADE_FIXA[tipo]
    valor = abs(impacto)
    if valor >= Decimal("1000"):
        return "alta"
    if valor >= Decimal("200"):
        return "media"
    return "baixa"


class Conciliacao:
    def __init__(self) -> None:
        self.itens: list[Item] = []
        self.lancamentos: list[Lancamento] = []
        self.vendas: list[dict] = []
        self.transacoes: list[dict] = []
        self.lotes: list[dict] = []
        self.titulos_ap: list[dict] = []
        self.titulos_ar: list[dict] = []

    # ------------------------------------------------------------------ carga
    def carregar(self) -> None:
        self.vendas = ler_csv("vendas_operadora.csv")
        self.transacoes = ler_csv("transacoes_acquirer.csv")
        self.lotes = ler_csv("lotes_repasse.csv")
        self.titulos_ap = ler_csv("contas_pagar.csv")
        self.titulos_ar = ler_csv("contas_receber.csv")
        for linha in ler_csv("extrato_bancario.csv"):
            lancamento = Lancamento(
                data=data(linha["data"]),
                descricao=linha["descricao"],
                documento=linha["documento"],
                tipo=linha["tipo"],
                valor=dec(linha["valor"]),
                saldo=dec(linha["saldo"]),
            )
            lancamento.categoria = classificar(lancamento)
            self.lancamentos.append(lancamento)

    # ------------------------------------------------- fase 1: venda x acquirer
    def conciliar_vendas(self) -> None:
        vendas_por_id = {v["id_venda"]: v for v in self.vendas}
        transacoes_por_venda: dict[str, list[dict]] = {}
        for transacao in self.transacoes:
            if dec(transacao["valor_bruto"]) < 0:
                continue  # estorno tem fase própria
            transacoes_por_venda.setdefault(transacao["id_venda"], []).append(transacao)

        for venda in self.vendas:
            valor_venda = dec(venda["valor_bruto"])
            encontradas = transacoes_por_venda.get(venda["id_venda"], [])
            item = Item(
                fase="venda_acquirer",
                chave=venda["id_venda"],
                data=data(venda["data_venda"]),
                referencia=venda["estabelecimento"],
                meio=ROTULO_MEIO[venda["meio"]],
                valor_esperado=valor_venda,
            )

            if not encontradas:
                item.status = "excecao"
                item.tipo = "VENDA_SEM_TRANSACAO"
                item.impacto = -valor_venda
                item.observacao = "venda aprovada no sistema, sem transação no arquivo do acquirer"
                self.itens.append(item)
                continue

            if len(encontradas) > 1:
                item.status = "excecao"
                item.tipo = "DUPLICIDADE"
                item.valor_encontrado = q2(sum(dec(t["valor_bruto"]) for t in encontradas))
                item.impacto = q2(item.valor_encontrado - valor_venda) * -1
                item.observacao = f"{len(encontradas)} transações para a mesma venda"
                self.itens.append(item)
                continue

            transacao = encontradas[0]
            valor_transacao = dec(transacao["valor_bruto"])
            item.valor_encontrado = valor_transacao
            if abs(valor_transacao - valor_venda) > TOLERANCIA_VALOR:
                item.status = "excecao"
                item.tipo = "VALOR_DIVERGENTE"
                item.impacto = q2(valor_transacao - valor_venda)
                item.observacao = "valor capturado diferente do valor da venda"
                self.itens.append(item)
                continue

            # MDR: a taxa efetiva tem que ser a do contrato
            if venda["meio"] == "boleto":
                fee_esperado = FEE_FIXO_BOLETO
            else:
                fee_esperado = q2(valor_transacao * MDR_CONTRATADO[transacao["modalidade"]])
            fee_cobrado = dec(transacao["mdr_fee"])
            if abs(fee_cobrado - fee_esperado) > TOLERANCIA_VALOR:
                item.status = "excecao"
                item.tipo = "MDR_DIVERGENTE"
                item.impacto = q2(fee_esperado - fee_cobrado)
                item.observacao = (f"MDR cobrado R$ {fee_cobrado} contra R$ {fee_esperado} "
                                   f"do contrato ({dec(transacao['mdr_pct']):.2%})")
            self.itens.append(item)

        # transação sem venda
        for transacao in self.transacoes:
            if dec(transacao["valor_bruto"]) < 0:
                continue
            if transacao["id_venda"] in vendas_por_id:
                continue
            self.itens.append(Item(
                fase="venda_acquirer",
                chave=transacao["id_venda"],
                data=data(transacao["data_transacao"]),
                referencia=transacao["estabelecimento"],
                meio=ROTULO_MEIO[transacao["meio"]],
                valor_esperado=dec(transacao["valor_bruto"]),
                valor_encontrado=dec(transacao["valor_bruto"]),
                status="excecao",
                tipo="TRANSACAO_SEM_VENDA",
                impacto=dec(transacao["valor_bruto"]),
                observacao=f"NSU {transacao['nsu']} sem venda no sistema",
            ))

    # --------------------------------------- fase 2: lote de repasse x extrato
    def conciliar_repasses(self) -> None:
        creditos = [l for l in self.lancamentos if l.tipo == "credito" and l.categoria == "repasse"]
        por_documento = {l.documento: l for l in creditos if l.documento}
        por_dia: dict[date, list[Lancamento]] = {}
        for lancamento in creditos:
            por_dia.setdefault(lancamento.data, []).append(lancamento)

        def achar(data_alvo: date, valor: Decimal, tolerancia: Decimal,
                  relativa: bool) -> Lancamento | None:
            candidatos = []
            for deslocamento in range(-JANELA_REPASSE, JANELA_REPASSE + 1):
                for lancamento in por_dia.get(data_alvo + timedelta(days=deslocamento), []):
                    if lancamento.usado:
                        continue
                    diferenca = abs(lancamento.valor - valor)
                    if diferenca <= tolerancia:
                        candidatos.append((diferenca, abs(deslocamento), lancamento))
                    elif relativa and valor > 0 and diferenca / valor <= TOLERANCIA_RELATIVA:
                        candidatos.append((diferenca, abs(deslocamento), lancamento))
            if not candidatos:
                return None
            candidatos.sort(key=lambda x: (x[0], x[1]))
            return candidatos[0][2]

        lotes_vencidos: list[dict] = []
        pendentes: list[tuple[dict, Item]] = []

        # primeira passada: documento do lote ou valor exato na janela
        for lote in self.lotes:
            data_repasse = data(lote["data_repasse"])
            esperado = dec(lote["valor_liquido"])
            item = Item(
                fase="repasse_extrato",
                chave=lote["lote"],
                data=data_repasse,
                referencia=lote["estabelecimento"],
                meio=ROTULO_MEIO[lote["modalidade"]],
                valor_esperado=esperado,
            )
            if data_repasse > DATA_CORTE:
                item.status = "em_transito"
                item.observacao = "repasse previsto depois da data de corte"
                self.itens.append(item)
                continue

            lotes_vencidos.append(lote)
            lancamento = por_documento.get(lote["lote"])
            if lancamento is None or lancamento.usado:
                lancamento = achar(data_repasse, esperado, TOLERANCIA_REPASSE, relativa=False)
            if lancamento is None:
                pendentes.append((lote, item))
                continue
            lancamento.usado = True
            lancamento.origem = lote["lote"]
            item.valor_encontrado = lancamento.valor
            if abs(lancamento.valor - esperado) > TOLERANCIA_REPASSE:
                item.status = "excecao"
                item.tipo = "REPASSE_VALOR_DIVERGENTE"
                item.impacto = q2(lancamento.valor - esperado)
                item.observacao = f"crédito de {lancamento.data} com valor diferente do lote"
            self.itens.append(item)

        # segunda passada: valor divergente dentro de 2%, para não confundir com repasse que não caiu
        restantes: list[tuple[dict, Item]] = []
        for lote, item in pendentes:
            data_repasse = data(lote["data_repasse"])
            lancamento = achar(data_repasse, dec(lote["valor_liquido"]), TOLERANCIA_REPASSE,
                               relativa=True)
            if lancamento is None:
                restantes.append((lote, item))
                continue
            lancamento.usado = True
            lancamento.origem = lote["lote"]
            item.valor_encontrado = lancamento.valor
            item.status = "excecao"
            item.tipo = "REPASSE_VALOR_DIVERGENTE"
            item.impacto = q2(lancamento.valor - item.valor_esperado)
            item.observacao = f"crédito de {lancamento.data} com valor diferente do lote"
            self.itens.append(item)

        for lote, item in restantes:
            item.status = "excecao"
            item.tipo = "REPASSE_NAO_IDENTIFICADO"
            item.impacto = -item.valor_esperado
            item.observacao = "lote vencido sem crédito correspondente no extrato"
            self.itens.append(item)

        # crédito de repasse sem lote
        for lancamento in creditos:
            if lancamento.usado:
                continue
            lancamento.usado = True
            self.itens.append(Item(
                fase="repasse_extrato",
                chave=f"{lancamento.descricao} {lancamento.data:%d/%m}",
                data=lancamento.data,
                referencia="extrato",
                meio="Cartão",
                valor_esperado=lancamento.valor,
                valor_encontrado=lancamento.valor,
                status="excecao",
                tipo="REPASSE_SEM_ORIGEM",
                impacto=lancamento.valor,
                observacao="crédito de repasse sem lote correspondente",
            ))

    # --------------------------------------------- fase 3: chargeback (estorno)
    def conciliar_chargebacks(self) -> None:
        debitos = [l for l in self.lancamentos if l.tipo == "debito" and l.categoria == "estorno"]
        for transacao in self.transacoes:
            if dec(transacao["valor_bruto"]) >= 0:
                continue
            data_prevista = data(transacao["data_prevista"])
            valor = abs(dec(transacao["valor_bruto"]))
            item = Item(
                fase="chargeback",
                chave=transacao["nsu_original"],
                data=data_prevista,
                referencia=transacao["estabelecimento"],
                meio=ROTULO_MEIO[transacao["meio"]],
                valor_esperado=valor,
            )
            if data_prevista > DATA_CORTE:
                item.status = "em_transito"
                item.observacao = "chargeback previsto depois da data de corte"
                self.itens.append(item)
                continue

            encontrado = None
            for lancamento in debitos:
                if lancamento.usado:
                    continue
                if lancamento.documento == transacao["nsu_original"] \
                        or transacao["nsu_original"] in lancamento.descricao:
                    encontrado = lancamento
                    break
            if encontrado is None:
                for lancamento in debitos:
                    if lancamento.usado:
                        continue
                    if abs(lancamento.data - data_prevista).days <= JANELA_REPASSE \
                            and abs(lancamento.valor - valor) <= TOLERANCIA_REPASSE:
                        encontrado = lancamento
                        break
            if encontrado is None:
                item.status = "excecao"
                item.tipo = "ESTORNO_NAO_REPASSADO"
                item.impacto = -valor
                item.observacao = "chargeback sem débito compensado no extrato"
                self.itens.append(item)
                continue
            encontrado.usado = True
            encontrado.origem = transacao["nsu_original"]
            item.valor_encontrado = encontrado.valor
            if abs(encontrado.valor - valor) > TOLERANCIA_REPASSE:
                item.status = "excecao"
                item.tipo = "VALOR_DIVERGENTE"
                item.impacto = q2(valor - encontrado.valor) * -1
                item.observacao = "débito de chargeback com valor diferente"
            self.itens.append(item)

    # ------------------------------------------------- fase 4: contas a pagar
    def conciliar_ap(self) -> None:
        debitos = [l for l in self.lancamentos if l.tipo == "debito" and l.categoria == "pagamento"]
        por_documento = {l.documento: l for l in debitos if l.documento}

        def achar(ancora: date, valor: Decimal) -> Lancamento | None:
            candidatos = []
            for lancamento in debitos:
                if lancamento.usado:
                    continue
                distancia = (lancamento.data - ancora).days
                if -JANELA_BAIXA_ANTES <= distancia <= JANELA_BAIXA_DEPOIS \
                        and abs(lancamento.valor - valor) <= TOLERANCIA_TITULO:
                    candidatos.append((abs(distancia), lancamento))
            if not candidatos:
                return None
            candidatos.sort(key=lambda x: x[0])
            return candidatos[0][1]

        # pagamento em lote: um débito para vários títulos
        lotes: dict[str, list[dict]] = {}
        for titulo in self.titulos_ap:
            if titulo["lote_pagamento"]:
                lotes.setdefault(titulo["lote_pagamento"], []).append(titulo)

        for numero, titulos in lotes.items():
            esperado = q2(sum(dec(t["valor"]) for t in titulos))
            ancora = max(data(t["vencimento"]) for t in titulos)
            item = Item(
                fase="contas_pagar",
                chave=f"lote-{numero}",
                data=ancora,
                referencia=f"{len(titulos)} títulos",
                meio="TED",
                valor_esperado=esperado,
            )
            lancamento = por_documento.get(numero)
            if lancamento is None:
                item.status = "excecao"
                item.tipo = "PAGAMENTO_SEM_EXTRATO"
                item.impacto = -esperado
                item.observacao = f"lote {numero} de {len(titulos)} títulos sem débito no extrato"
                self.itens.append(item)
                continue
            lancamento.usado = True
            lancamento.origem = f"lote-{numero}"
            item.valor_encontrado = lancamento.valor
            if abs(lancamento.valor - esperado) > TOLERANCIA_TITULO:
                item.status = "excecao"
                item.tipo = "LOTE_DIVERGENTE"
                item.impacto = q2(lancamento.valor - esperado)
                item.observacao = (f"lote de {len(titulos)} títulos saiu por R$ {lancamento.valor} "
                                   f"contra R$ {esperado} da soma dos títulos")
            self.itens.append(item)

        for titulo in self.titulos_ap:
            if titulo["lote_pagamento"]:
                continue
            vencimento = data(titulo["vencimento"])
            valor = dec(titulo["valor"])
            item = Item(
                fase="contas_pagar",
                chave=titulo["id_titulo"],
                data=vencimento,
                referencia=titulo["fornecedor"],
                meio="TED",
                valor_esperado=valor,
            )
            if titulo["status"] != "pago":
                if vencimento <= DATA_CORTE:
                    item.status = "excecao"
                    item.tipo = "TITULO_VENCIDO"
                    item.impacto = -valor
                    item.observacao = f"título em aberto vencido em {vencimento:%d/%m/%Y}"
                else:
                    item.status = "aberto"
                self.itens.append(item)
                continue

            lancamento = por_documento.get(titulo["id_titulo"])
            if lancamento is not None and lancamento.usado:
                lancamento = None
            if lancamento is None:
                ancora = data(titulo["data_pagamento"]) or vencimento
                lancamento = achar(ancora, valor)
            if lancamento is None:
                item.status = "excecao"
                item.tipo = "PAGAMENTO_SEM_EXTRATO"
                item.impacto = -valor
                item.observacao = "título marcado como pago sem débito no extrato"
                self.itens.append(item)
                continue
            lancamento.usado = True
            lancamento.origem = titulo["id_titulo"]
            item.valor_encontrado = lancamento.valor
            if abs(lancamento.valor - valor) > TOLERANCIA_TITULO:
                item.status = "excecao"
                item.tipo = "VALOR_DIVERGENTE"
                item.impacto = q2(lancamento.valor - valor)
                item.observacao = "pagamento com valor diferente do título"
            self.itens.append(item)

        for lancamento in debitos:
            if lancamento.usado:
                continue
            lancamento.usado = True
            self.itens.append(Item(
                fase="contas_pagar",
                chave=f"{lancamento.descricao} {lancamento.data:%d/%m}",
                data=lancamento.data,
                referencia=lancamento.descricao,
                meio="TED",
                valor_esperado=lancamento.valor,
                valor_encontrado=lancamento.valor,
                status="excecao",
                tipo="PAGAMENTO_SEM_TITULO",
                impacto=-lancamento.valor,
                observacao="débito no extrato sem título a pagar correspondente",
            ))

    # ---------------------------------------------- fase 5: contas a receber
    def conciliar_ar(self) -> None:
        creditos = [l for l in self.lancamentos if l.tipo == "credito" and l.categoria == "recebimento"]
        por_documento = {l.documento: l for l in creditos if l.documento}

        def achar(ancora: date, valor: Decimal) -> Lancamento | None:
            candidatos = []
            for lancamento in creditos:
                if lancamento.usado:
                    continue
                distancia = (lancamento.data - ancora).days
                if -JANELA_BAIXA_ANTES <= distancia <= JANELA_BAIXA_DEPOIS \
                        and abs(lancamento.valor - valor) <= TOLERANCIA_TITULO:
                    candidatos.append((abs(distancia), lancamento))
            if not candidatos:
                return None
            candidatos.sort(key=lambda x: x[0])
            return candidatos[0][1]

        for titulo in self.titulos_ar:
            vencimento = data(titulo["vencimento"])
            valor = dec(titulo["valor"])
            item = Item(
                fase="contas_receber",
                chave=titulo["id_titulo"],
                data=vencimento,
                referencia=titulo["cliente"],
                meio="Pix",
                valor_esperado=valor,
            )
            if titulo["status"] == "aberto":
                if vencimento <= DATA_CORTE:
                    item.status = "excecao"
                    item.tipo = "TITULO_VENCIDO"
                    item.impacto = valor
                    item.observacao = f"título em aberto vencido em {vencimento:%d/%m/%Y}"
                else:
                    item.status = "aberto"
                self.itens.append(item)
                continue

            recebido_erp = dec(titulo["valor_recebido"]) if titulo["valor_recebido"] else valor
            lancamento = por_documento.get(titulo["id_titulo"])
            if lancamento is not None and lancamento.usado:
                lancamento = None
            if lancamento is None:
                ancora = data(titulo["data_recebimento"]) or vencimento
                lancamento = achar(ancora, recebido_erp)
            if lancamento is None:
                item.status = "excecao"
                item.tipo = "RECEBIMENTO_SEM_EXTRATO"
                item.impacto = -recebido_erp
                item.observacao = "título baixado sem crédito no extrato"
                self.itens.append(item)
                continue
            lancamento.usado = True
            lancamento.origem = titulo["id_titulo"]
            item.valor_encontrado = lancamento.valor
            if titulo["status"] == "parcial" or abs(lancamento.valor - valor) > TOLERANCIA_TITULO:
                item.status = "excecao"
                item.tipo = "BAIXA_PARCIAL"
                item.impacto = q2(valor - lancamento.valor)
                item.observacao = f"recebido R$ {lancamento.valor} de R$ {valor}"
            self.itens.append(item)

        for lancamento in creditos:
            if lancamento.usado:
                continue
            lancamento.usado = True
            self.itens.append(Item(
                fase="contas_receber",
                chave=f"{lancamento.descricao} {lancamento.data:%d/%m}",
                data=lancamento.data,
                referencia=lancamento.descricao,
                meio="Pix",
                valor_esperado=lancamento.valor,
                valor_encontrado=lancamento.valor,
                status="excecao",
                tipo="RECEBIMENTO_SEM_TITULO",
                impacto=lancamento.valor,
                observacao="crédito no extrato sem título a receber correspondente",
            ))

    # -------------------------------------------------------------- resultados
    def conciliar(self) -> None:
        self.carregar()
        self.conciliar_vendas()
        self.conciliar_repasses()
        self.conciliar_chargebacks()
        self.conciliar_ap()
        self.conciliar_ar()

    def resumo(self) -> dict:
        itens = self.itens
        conciliaveis = [i for i in itens if i.status in ("conciliado", "excecao")]
        conciliados = [i for i in conciliaveis if i.status == "conciliado"]
        excecoes = [i for i in itens if i.status == "excecao"]
        em_transito = [i for i in itens if i.status == "em_transito"]

        valor_conciliado = q2(sum(i.valor_esperado for i in conciliados))
        valor_em_aberto = q2(sum(abs(i.impacto) for i in excecoes
                                if i.tipo in ("REPASSE_NAO_IDENTIFICADO", "PAGAMENTO_SEM_EXTRATO",
                                              "RECEBIMENTO_SEM_EXTRATO", "PAGAMENTO_SEM_TITULO",
                                              "RECEBIMENTO_SEM_TITULO", "REPASSE_SEM_ORIGEM",
                                              "TITULO_VENCIDO", "VENDA_SEM_TRANSACAO")))
        valor_a_recuperar = q2(sum(abs(i.impacto) for i in excecoes
                                   if i.tipo in ("MDR_DIVERGENTE", "VALOR_DIVERGENTE",
                                                 "REPASSE_VALOR_DIVERGENTE", "LOTE_DIVERGENTE",
                                                 "DUPLICIDADE", "BAIXA_PARCIAL",
                                                 "ESTORNO_NAO_REPASSADO")))
        taxa = 0.0
        if conciliaveis:
            taxa = round(100 * len(conciliados) / len(conciliaveis), 1)

        por_fase = []
        for fase in ("venda_acquirer", "repasse_extrato", "chargeback", "contas_pagar", "contas_receber"):
            do_fase = [i for i in conciliaveis if i.fase == fase]
            ok = [i for i in do_fase if i.status == "conciliado"]
            por_fase.append({
                "fase": fase,
                "itens": len(do_fase),
                "conciliados": len(ok),
                "excecoes": len(do_fase) - len(ok),
                "taxa": round(100 * len(ok) / len(do_fase), 1) if do_fase else 0.0,
                "valor_conciliado": float(q2(sum(i.valor_esperado for i in ok))),
            })

        tipos: dict[str, dict] = {}
        for item in excecoes:
            registro = tipos.setdefault(item.tipo, {
                "tipo": item.tipo, "quantidade": 0, "impacto": Decimal("0"),
                "acao": ACAO[item.tipo],
            })
            registro["quantidade"] += 1
            registro["impacto"] += abs(item.impacto)
        excecoes_por_tipo = sorted(
            ({"tipo": t["tipo"], "quantidade": t["quantidade"],
              "valor": float(q2(t["impacto"])), "acao": t["acao"],
              "prioridade": prioridade(t["tipo"], t["impacto"])} for t in tipos.values()),
            key=lambda x: -x["valor"])

        destaques = sorted(excecoes, key=lambda i: -abs(i.impacto))[:12]
        excecoes_destaque = [{
            "tipo": i.tipo,
            "chave": i.chave,
            "data": i.data.isoformat() if i.data else "",
            "referencia": i.referencia,
            "valor": float(q2(i.impacto)),
            "prioridade": prioridade(i.tipo, i.impacto),
        } for i in destaques]

        # por meio de pagamento
        por_meio = {}
        for transacao in self.transacoes:
            if dec(transacao["valor_bruto"]) < 0:
                continue
            meio = ROTULO_MEIO[transacao["modalidade"]]
            registro = por_meio.setdefault(meio, {
                "meio": meio, "transacoes": 0, "valor_bruto": Decimal("0"),
                "mdr_fee": Decimal("0"), "valor_liquido": Decimal("0"),
            })
            registro["transacoes"] += 1
            registro["valor_bruto"] += dec(transacao["valor_bruto"])
            registro["mdr_fee"] += dec(transacao["mdr_fee"])
            registro["valor_liquido"] += dec(transacao["valor_liquido"])
        meios = []
        for registro in por_meio.values():
            bruto = registro["valor_bruto"]
            meios.append({
                "meio": registro["meio"],
                "transacoes": registro["transacoes"],
                "valor_bruto": float(q2(bruto)),
                "valor_liquido": float(q2(registro["valor_liquido"])),
                "mdr_pct": round(float(100 * registro["mdr_fee"] / bruto), 2) if bruto else 0.0,
            })
        meios.sort(key=lambda x: -x["valor_bruto"])

        # série diária
        dias = sorted({i.data for i in conciliaveis if i.data})
        conciliado_dia = {d: Decimal("0") for d in dias}
        excecao_dia = {d: Decimal("0") for d in dias}
        for item in conciliaveis:
            if item.data not in conciliado_dia:
                continue
            if item.status == "conciliado":
                conciliado_dia[item.data] += item.valor_esperado
            else:
                excecao_dia[item.data] += abs(item.impacto)

        # contas a pagar / receber
        def bloco(titulos: list[dict], status_pago: str) -> dict:
            vencidos = [t for t in titulos if t["status"] == "aberto"
                        and data(t["vencimento"]) <= DATA_CORTE]
            pagos = [t for t in titulos if t["status"] in (status_pago, "parcial")]
            return {
                "titulos": len(titulos),
                "baixados": len(pagos),
                "vencidos": len(vencidos),
                "valor_vencido": float(q2(sum(dec(t["valor"]) for t in vencidos))),
                "valor_total": float(q2(sum(dec(t["valor"]) for t in titulos))),
            }

        ap = bloco(self.titulos_ap, "pago")
        ar = bloco(self.titulos_ar, "recebido")
        ap["baixa_automatica_pct"] = por_fase[3]["taxa"]
        ar["baixa_automatica_pct"] = por_fase[4]["taxa"]

        # aging dos títulos vencidos
        faixas = [("1 a 30 dias", 1, 30), ("31 a 60 dias", 31, 60), ("61 a 90 dias", 61, 90),
                  ("mais de 90 dias", 91, 10000)]
        aging = []
        for rotulo, de, ate in faixas:
            ap_faixa = sum(dec(t["valor"]) for t in self.titulos_ap
                           if t["status"] == "aberto" and t["vencimento"]
                           and 0 < (DATA_CORTE - data(t["vencimento"])).days <= ate
                           and (DATA_CORTE - data(t["vencimento"])).days >= de)
            ar_faixa = sum(dec(t["valor"]) for t in self.titulos_ar
                           if t["status"] == "aberto" and t["vencimento"]
                           and 0 < (DATA_CORTE - data(t["vencimento"])).days <= ate
                           and (DATA_CORTE - data(t["vencimento"])).days >= de)
            aging.append({"faixa": rotulo, "ap": float(q2(ap_faixa)), "ar": float(q2(ar_faixa))})

        valores_venda = q2(sum(dec(v["valor_bruto"]) for v in self.vendas))
        repasse_esperado = q2(sum(dec(l["valor_liquido"]) for l in self.lotes
                                  if data(l["data_repasse"]) <= DATA_CORTE))

        return {
            "meta": {
                "periodo_inicio": min(data(v["data_venda"]) for v in self.vendas).isoformat(),
                "periodo_fim": DATA_CORTE.isoformat(),
                "data_corte": DATA_CORTE.isoformat(),
                "gerado_em": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "moeda": "BRL",
                "dados": "sintéticos",
            },
            "volumes": {
                "vendas": len(self.vendas),
                "transacoes": sum(1 for t in self.transacoes if dec(t["valor_bruto"]) > 0),
                "lotes": len(self.lotes),
                "lancamentos_extrato": len(self.lancamentos),
                "titulos_ap": len(self.titulos_ap),
                "titulos_ar": len(self.titulos_ar),
            },
            "valores": {
                "vendas_brutas": float(valores_venda),
                "repasse_esperado": float(repasse_esperado),
            },
            "conciliacao": {
                "itens": len(conciliaveis),
                "conciliados": len(conciliados),
                "excecoes": len(excecoes),
                "taxa_automatica_pct": taxa,
                "valor_conciliado": float(valor_conciliado),
                "valor_em_aberto": float(valor_em_aberto),
                "valor_a_recuperar": float(valor_a_recuperar),
                "em_transito": len(em_transito),
                "em_transito_valor": float(q2(sum(i.valor_esperado for i in em_transito))),
            },
            "por_fase": por_fase,
            "por_meio": meios,
            "excecoes_por_tipo": excecoes_por_tipo,
            "excecoes_destaque": excecoes_destaque,
            "serie_diaria": {
                "labels": [d.isoformat() for d in dias],
                "conciliado": [float(q2(conciliado_dia[d])) for d in dias],
                "excecao": [float(q2(excecao_dia[d])) for d in dias],
            },
            "contas": {"ap": ap, "ar": ar, "aging": aging},
        }

    def gravar(self, resumo: dict) -> None:
        SAIDA.mkdir(exist_ok=True)
        with (SAIDA / "conciliacao.csv").open("w", encoding="utf-8", newline="") as arquivo:
            campos = ["fase", "chave", "data", "referencia", "meio", "valor_esperado",
                      "valor_encontrado", "diferenca", "status", "tipo_excecao", "observacao"]
            escritor = csv.DictWriter(arquivo, fieldnames=campos)
            escritor.writeheader()
            for item in sorted(self.itens, key=lambda i: (i.fase, i.data or date.min, i.chave)):
                escritor.writerow({
                    "fase": item.fase,
                    "chave": item.chave,
                    "data": item.data.isoformat() if item.data else "",
                    "referencia": item.referencia,
                    "meio": item.meio,
                    "valor_esperado": f"{item.valor_esperado:.2f}",
                    "valor_encontrado": "" if item.valor_encontrado is None else f"{item.valor_encontrado:.2f}",
                    "diferenca": f"{item.diferenca:.2f}" if item.valor_encontrado is not None else "",
                    "status": item.status,
                    "tipo_excecao": item.tipo,
                    "observacao": item.observacao,
                })

        excecoes = [i for i in self.itens if i.status == "excecao"]
        with (SAIDA / "excecoes.csv").open("w", encoding="utf-8", newline="") as arquivo:
            campos = ["tipo", "fase", "chave", "data", "referencia", "valor_esperado",
                      "valor_encontrado", "impacto", "prioridade", "acao_sugerida", "observacao"]
            escritor = csv.DictWriter(arquivo, fieldnames=campos)
            escritor.writeheader()
            for item in sorted(excecoes, key=lambda i: (-abs(i.impacto), i.tipo)):
                escritor.writerow({
                    "tipo": item.tipo,
                    "fase": item.fase,
                    "chave": item.chave,
                    "data": item.data.isoformat() if item.data else "",
                    "referencia": item.referencia,
                    "valor_esperado": f"{item.valor_esperado:.2f}",
                    "valor_encontrado": "" if item.valor_encontrado is None else f"{item.valor_encontrado:.2f}",
                    "impacto": f"{item.impacto:.2f}",
                    "prioridade": prioridade(item.tipo, item.impacto),
                    "acao_sugerida": ACAO[item.tipo],
                    "observacao": item.observacao,
                })

        with (SAIDA / "resumo.json").open("w", encoding="utf-8") as arquivo:
            json.dump(resumo, arquivo, ensure_ascii=False, indent=2)


def brl(valor: float | Decimal) -> str:
    texto = f"{Decimal(valor):,.2f}"
    return "R$ " + texto.replace(",", "#").replace(".", ",").replace("#", ".")


def inteiro(valor: int) -> str:
    return f"{valor:,}".replace(",", ".")


def main() -> None:
    conciliacao = Conciliacao()
    conciliacao.conciliar()
    resumo = conciliacao.resumo()
    conciliacao.gravar(resumo)

    c = resumo["conciliacao"]
    print("Conciliação concluída")
    print(f"  itens conciliáveis     {inteiro(c['itens'])}")
    print(f"  conciliados            {inteiro(c['conciliados'])}")
    print(f"  exceções               {inteiro(c['excecoes'])}")
    print(f"  taxa automática        {c['taxa_automatica_pct']}%")
    print(f"  em trânsito            {inteiro(c['em_transito'])} lotes, {brl(c['em_transito_valor'])}")
    print(f"  valor a recuperar      {brl(c['valor_a_recuperar'])}")
    print(f"  valor em aberto        {brl(c['valor_em_aberto'])}")
    print("  exceções por tipo:")
    for linha in resumo["excecoes_por_tipo"]:
        print(f"    {linha['tipo']:<26} {linha['quantidade']:>3}   {brl(linha['valor']):>14}")


if __name__ == "__main__":
    main()
