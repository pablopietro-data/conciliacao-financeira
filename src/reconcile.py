"""Motor de conciliação v3: venda x acquirer x extrato, e contas a pagar/receber.

O que mudou em relação à primeira versão:

  - cada item termina em um de cinco estados: conciliado, resolvido (o motor
    fechou sozinho e registra como), aberto (pendência de prazo, não de
    conciliação), excecao (precisa de gente) e em_transito (fora do corte);
  - o casamento deixou de ser só 1:1. O motor fecha crédito que quita vários
    títulos, título recebido em partes, lote consolidado pelo acquirer, lote
    pago em duas partes e chargeback descontado dentro do repasse;
  - toda diferença abaixo da tolerância fica registrada em out/residuo.csv:
    centavo que sobra tem nome e origem;
  - todo lançamento do extrato termina classificado (conciliado, exceção ou
    fora do escopo), e o resumo publica essa cobertura;
  - o que não fecha sai classificado: categoria, sentido e justificativa com os
    números do próprio item, para a fila chegar pronta ao analista em vez de
    chegar como "não bateu".

Regras, tolerâncias e contrato de MDR ficam todos neste arquivo.

Uso: python src/reconcile.py
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DADOS = RAIZ / "data"
SAIDA = RAIZ / "out"

CENTAVO = Decimal("0.01")
DATA_CORTE = date(2026, 12, 28)

# tolerâncias (em reais)
TOLERANCIA_VALOR = Decimal("0.02")     # venda x captura
TOLERANCIA_REPASSE = Decimal("0.05")   # lote x crédito no extrato
TOLERANCIA_TITULO = Decimal("0.01")    # título x baixa
TOLERANCIA_RELATIVA = Decimal("0.02")  # 2% na segunda passada do repasse

# janelas (em dias corridos)
JANELA_REPASSE = 3
JANELA_BAIXA_ANTES = 3
JANELA_BAIXA_DEPOIS = 6
JANELA_CHARGEBACK = 5

# casamento de grupo
MAX_PARTES = 4          # itens de um lado de um casamento N:N
LIMITE_BUSCA = 6000     # nós visitados na busca de subconjunto

# contrato de MDR por adquirente e modalidade (fração do valor bruto).
# Cada adquirente negocia a própria taxa: comparar tudo contra uma tabela só
# esconde exatamente o erro que a conciliação precisa achar.
MDR_CONTRATO = {
    "Getnet": {"pix": Decimal("0.0099"), "cartao_credito": Decimal("0.0319"),
               "cartao_parcelado": Decimal("0.0429"), "cartao_debito": Decimal("0.0149")},
    "Rede": {"pix": Decimal("0.0129"), "cartao_credito": Decimal("0.0349"),
             "cartao_parcelado": Decimal("0.0469"), "cartao_debito": Decimal("0.0169")},
    "Cielo": {"pix": Decimal("0.0119"), "cartao_credito": Decimal("0.0339"),
              "cartao_parcelado": Decimal("0.0449"), "cartao_debito": Decimal("0.0159")},
}
ADQUIRENTE_PADRAO = "Getnet"
FEE_FIXO_BOLETO = Decimal("2.49")

ROTULO_MEIO = {
    "pix": "Pix",
    "cartao_credito": "Cartão de crédito",
    "cartao_parcelado": "Cartão parcelado",
    "cartao_debito": "Cartão de débito",
    "boleto": "Boleto",
}

FASES = ("venda_acquirer", "repasse_extrato", "chargeback", "contas_pagar", "contas_receber")

# tipo -> (família, ação sugerida)
EXCECOES = {
    "VENDA_SEM_TRANSACAO": ("Reprocessar a captura ou cobrar o cliente por outro meio."),
    "TRANSACAO_SEM_VENDA": ("Identificar a origem no acquirer antes de reconhecer a receita."),
    "VALOR_DIVERGENTE": ("Contestar com o acquirer o valor capturado diferente da venda."),
    "DUPLICIDADE": ("Pedir o estorno da cobrança duplicada."),
    "MDR_DIVERGENTE": ("Revisar o contrato e pedir devolução do MDR cobrado a maior."),
    "REPASSE_NAO_IDENTIFICADO": ("Localizar o crédito no extrato ou cobrar o repasse do acquirer."),
    "REPASSE_VALOR_DIVERGENTE": ("Conferir o lote com o acquirer e lançar a diferença."),
    "REPASSE_SEM_ORIGEM": ("Identificar o lote de origem do crédito antes de reconhecer a receita."),
    "ESTORNO_NAO_REPASSADO": ("Verificar se o débito do chargeback foi compensado no extrato."),
    "PAGAMENTO_SEM_EXTRATO": ("Confirmar se o pagamento saiu: risco de pagar em duplicidade."),
    "PAGAMENTO_SEM_TITULO": ("Vincular o débito a um título ou classificar como despesa."),
    "LOTE_DIVERGENTE": ("Conferir a soma do lote contra os títulos baixados."),
    "RECEBIMENTO_SEM_EXTRATO": ("Confirmar o crédito antes de manter a baixa do título."),
    "RECEBIMENTO_SEM_TITULO": ("Identificar o cliente e emitir o título do recebimento."),
    "BAIXA_PARCIAL": ("Cobrar o saldo restante do título."),
}

# tipo -> (o que o motor fez, por que é seguro fechar sozinho)
RESOLUCOES = {
    "MDR_A_FAVOR": "MDR cobrado abaixo do contrato: não há valor a recuperar, diferença registrada.",
    "DUPLICIDADE_ESTORNADA": "Captura repetida já estornada no arquivo do acquirer: nada a cobrar.",
    "REPASSE_CONSOLIDADO": "Crédito único cobre vários lotes do mesmo dia: soma confere com a soma dos lotes.",
    "REPASSE_FRACIONADO": "Lote caiu em duas partes dentro da janela: soma das partes fecha o lote.",
    "REPASSE_COM_CHARGEBACK": "Crédito do lote veio menor exatamente pelo chargeback do mesmo período.",
    "CHARGEBACK_DEDUZIDO": "Chargeback descontado dentro do repasse, sem débito separado no extrato.",
    "RECEBIMENTO_AGRUPADO": "Um crédito quitou vários títulos do mesmo cliente: soma confere.",
    "RECEBIMENTO_FRACIONADO": "Título recebido em duas parcelas que somam o valor do título.",
    "PAGAMENTO_AGRUPADO": "Um débito pagou vários títulos do mesmo fornecedor: soma confere.",
    "AJUSTE_CENTAVOS": "Diferença de centavo dentro da tolerância: registrada no extrato de resíduo.",
}

PRIORIDADE_FIXA = {
    "PAGAMENTO_SEM_EXTRATO": "alta",
    "DUPLICIDADE": "alta",
    "TRANSACAO_SEM_VENDA": "alta",
}

# ---------------------------------------------------------- divergências (v3)
# Item que não casa não é "não bateu". Toda exceção sai da fila com categoria,
# sentido e justificativa: a categoria diz o que a diferença é, o sentido diz o
# que fazer com ela e a justificativa carrega o número que sustenta a
# classificação. Exceção sem categoria é falha do motor, e o teste falha se
# aparecer uma.
LIMITE_RESIDUO = Decimal("0.05")   # abaixo disso é centavo, não divergência

CATEGORIAS = {
    "RESIDUO_CENTAVOS": {
        "rotulo": "Resíduo de centavos",
        "sentido": "absorvido",
        "definicao": "diferença de centavo dentro da tolerância, absorvida e registrada",
        "acao": "Nada a fazer: a diferença está dentro da tolerância e sai no extrato de resíduo.",
    },
    "COBRANCA_INDEVIDA": {
        "rotulo": "Cobrança indevida",
        "sentido": "a_recuperar",
        "definicao": "o adquirente cobrou acima do contrato, cobrou duas vezes ou não devolveu o estorno",
        "acao": "Contestar com o adquirente e pedir a devolução do valor.",
    },
    "RECEBIMENTO_INDEVIDO": {
        "rotulo": "Recebimento indevido",
        "sentido": "a_devolver",
        "definicao": "entrou dinheiro sem venda, sem lote ou sem título que o justifique",
        "acao": "Identificar a origem antes de reconhecer a receita; sem lastro, devolver.",
    },
    "RECEBIMENTO_NAO_REALIZADO": {
        "rotulo": "Recebimento não realizado",
        "sentido": "a_cobrar",
        "definicao": "o dinheiro era para ter entrado e não entrou, ou entrou a menor",
        "acao": "Cobrar do adquirente ou do cliente e acompanhar até o crédito.",
    },
    "PAGAMENTO_INDEVIDO": {
        "rotulo": "Pagamento indevido",
        "sentido": "a_recuperar",
        "definicao": "saiu dinheiro sem título, saiu a maior, ou o título foi baixado sem o débito",
        "acao": "Apurar o débito e pedir a devolução do que saiu sem lastro.",
    },
}

SENTIDOS = {
    "a_recuperar": "A recuperar",
    "a_devolver": "A devolver",
    "a_cobrar": "A cobrar",
    "a_apurar": "A apurar",
    "absorvido": "Absorvido",
}

# tipo de exceção -> categoria. O que depende do sinal do impacto (valor
# capturado para mais ou para menos) é decidido em categoria_do_item.
CATEGORIA_POR_TIPO = {
    "MDR_DIVERGENTE": "COBRANCA_INDEVIDA",
    "DUPLICIDADE": "COBRANCA_INDEVIDA",
    "ESTORNO_NAO_REPASSADO": "COBRANCA_INDEVIDA",
    "TRANSACAO_SEM_VENDA": "RECEBIMENTO_INDEVIDO",
    "RECEBIMENTO_SEM_TITULO": "RECEBIMENTO_INDEVIDO",
    "REPASSE_SEM_ORIGEM": "RECEBIMENTO_INDEVIDO",
    "VENDA_SEM_TRANSACAO": "RECEBIMENTO_NAO_REALIZADO",
    "REPASSE_NAO_IDENTIFICADO": "RECEBIMENTO_NAO_REALIZADO",
    "REPASSE_VALOR_DIVERGENTE": "RECEBIMENTO_NAO_REALIZADO",
    "BAIXA_PARCIAL": "RECEBIMENTO_NAO_REALIZADO",
    "RECEBIMENTO_SEM_EXTRATO": "RECEBIMENTO_NAO_REALIZADO",
    "PAGAMENTO_SEM_TITULO": "PAGAMENTO_INDEVIDO",
    "PAGAMENTO_SEM_EXTRATO": "PAGAMENTO_INDEVIDO",
    "LOTE_DIVERGENTE": "PAGAMENTO_INDEVIDO",
}

# casos em que ainda não se sabe se o dinheiro saiu: vão para "a apurar"
SENTIDO_POR_TIPO = {
    "PAGAMENTO_SEM_EXTRATO": "a_apurar",
    "RECEBIMENTO_SEM_EXTRATO": "a_apurar",
}


def q2(valor) -> Decimal:
    return Decimal(valor).quantize(CENTAVO, rounding=ROUND_HALF_UP)


def dec(texto: str) -> Decimal:
    texto = (texto or "").strip()
    return Decimal(texto) if texto else Decimal("0")


def pct_txt(valor) -> str:
    """Taxa em porcentagem com vírgula decimal: 0.0409 vira 4,09%."""
    return f"{Decimal(valor) * 100:.2f}".replace(".", ",") + "%"


def data(texto: str) -> date | None:
    texto = (texto or "").strip()
    return date.fromisoformat(texto) if texto else None


def ler_csv(nome: str) -> list[dict]:
    with (DADOS / nome).open(encoding="utf-8", newline="") as arquivo:
        return list(csv.DictReader(arquivo))


def prioridade(tipo: str, impacto: Decimal) -> str:
    if tipo in PRIORIDADE_FIXA:
        return PRIORIDADE_FIXA[tipo]
    valor = abs(impacto)
    if valor >= Decimal("1000"):
        return "alta"
    if valor >= Decimal("200"):
        return "media"
    return "baixa"


def subconjunto(alvo: Decimal, candidatos: list[tuple[object, Decimal]],
                tolerancia: Decimal, max_partes: int = MAX_PARTES) -> list[object] | None:
    """Acha um grupo de candidatos cuja soma fecha com o alvo.

    Busca em profundidade limitada: os candidatos entram em ordem decrescente de
    valor, o que corta rápido quando a soma já passou do alvo. Serve para o caso
    de um crédito que quita vários títulos e para o lote consolidado pelo
    acquirer. Devolve os objetos do grupo ou None.
    """
    if not candidatos:
        return None
    itens = [(obj, valor) for obj, valor in candidatos if valor <= alvo + tolerancia]
    itens.sort(key=lambda par: -par[1])
    nos = [0]

    def busca(inicio: int, restante: Decimal, escolhidos: list[object], usados: int):
        if abs(restante) <= tolerancia and escolhidos:
            return list(escolhidos)
        if usados >= max_partes or nos[0] > LIMITE_BUSCA:
            return None
        for posicao in range(inicio, len(itens)):
            obj, valor = itens[posicao]
            if valor > restante + tolerancia:
                continue
            nos[0] += 1
            escolhidos.append(obj)
            achado = busca(posicao + 1, restante - valor, escolhidos, usados + 1)
            escolhidos.pop()
            if achado:
                return achado
        return None

    return busca(0, alvo, [], 0)


@dataclass
class Item:
    fase: str
    chave: str
    data: date | None
    referencia: str
    meio: str
    valor_esperado: Decimal
    valor_encontrado: Decimal | None = None
    status: str = "conciliado"      # conciliado | resolvido | aberto | excecao | em_transito
    tipo: str = ""
    regra: str = ""
    impacto: Decimal = Decimal("0")  # efeito no caixa: negativo = dinheiro que saiu/sumiu
    observacao: str = ""
    partes: list[str] = field(default_factory=list)
    adquirente: str = ""
    bandeira: str = ""
    banco: str = ""
    detalhe: str = ""         # número que sustenta a classificação, quando existe
    categoria: str = ""       # o que a diferença é (só em exceção)
    sentido: str = ""         # o que fazer com ela
    justificativa: str = ""   # o número que sustenta a classificação

    @property
    def diferenca(self) -> Decimal:
        if self.valor_encontrado is None:
            return Decimal("0")
        return q2(self.valor_encontrado - self.valor_esperado)

    @property
    def residuo(self) -> Decimal:
        """Diferença de centavo absorvida pela tolerância, não é exceção."""
        if self.status != "conciliado" or self.valor_encontrado is None:
            return Decimal("0")
        return self.diferenca


@dataclass
class Lancamento:
    data: date
    descricao: str
    documento: str
    tipo: str  # credito / debito
    valor: Decimal
    saldo: Decimal
    categoria: str = ""
    banco: str = ""
    usado: bool = False
    origem: str = ""
    escopo: str = ""   # conciliado | excecao | fora_do_escopo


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


def categoria_do_item(item: Item) -> str:
    """Diz a que família a divergência pertence, olhando o tipo e o sinal.

    O mesmo tipo pode cair em categorias diferentes conforme o dinheiro andou:
    valor capturado acima do vendido é dinheiro que entrou sem lastro
    (recebimento indevido); capturado abaixo é dinheiro que não entrou
    (recebimento não realizado).
    """
    if abs(item.impacto) <= LIMITE_RESIDUO:
        return "RESIDUO_CENTAVOS"
    if item.tipo == "VALOR_DIVERGENTE":
        return "RECEBIMENTO_INDEVIDO" if item.impacto > 0 else "RECEBIMENTO_NAO_REALIZADO"
    return CATEGORIA_POR_TIPO.get(item.tipo, "")


def justificar(item: Item) -> str:
    """Escreve, com os números do próprio item, por que ele está nessa categoria.

    É o que o analista leria se abrisse o caso: valor, data, contraparte e o que
    fazer. Sem isso a fila chega como "não bateu" e o trabalho de investigação
    que o motor já fez é refeito à mão.
    """
    valor = brl(abs(item.impacto))
    quando = item.data.strftime("%d/%m") if item.data else "no período"
    encontrado = brl(item.valor_encontrado) if item.valor_encontrado is not None else ""
    esperado = brl(item.valor_esperado)
    adquirente = item.adquirente or "o adquirente"

    if item.tipo == "MDR_DIVERGENTE":
        taxa = f" ({item.detalhe})" if item.detalhe else ""
        return (f"{adquirente} cobrou MDR acima do contrato em {item.meio.lower()} de {esperado} "
                f"em {quando}{taxa}: {valor} acima do contratado, a recuperar.")
    if item.tipo == "DUPLICIDADE":
        return (f"Mesma venda capturada {len(item.partes) or 2}x em {quando}: "
                f"{valor} cobrados a mais, pedir o estorno da captura repetida.")
    if item.tipo == "ESTORNO_NAO_REPASSADO":
        return (f"Chargeback de {valor} registrado em {quando} sem débito compensado no extrato: "
                f"a cobrança ficou com o lojista.")
    if item.tipo == "VALOR_DIVERGENTE":
        sentido = "acima do vendido, a devolver ou estornar" if item.impacto > 0 \
            else "a menor, a cobrar do adquirente"
        return (f"Venda de {esperado} capturada por {encontrado} em {quando}: "
                f"{valor} {sentido}.")
    if item.tipo == "TRANSACAO_SEM_VENDA":
        return (f"Transação de {encontrado} capturada em {quando} sem venda no sistema: "
                f"entrou dinheiro sem lastro de venda.")
    if item.tipo == "VENDA_SEM_TRANSACAO":
        return (f"Venda aprovada em {quando} por {esperado} sem captura no arquivo do adquirente: "
                f"{valor} que não vão cair sem cobrança.")
    if item.tipo == "REPASSE_NAO_IDENTIFICADO":
        atraso = (DATA_CORTE - item.data).days if item.data else 0
        return (f"Lote de {esperado} vencido há {atraso} dias sem crédito no extrato: "
                f"{valor} a localizar com o adquirente.")
    if item.tipo == "REPASSE_VALOR_DIVERGENTE":
        return (f"Lote de {esperado} creditado por {encontrado} em {quando}: "
                f"{valor} a menor no repasse.")
    if item.tipo == "REPASSE_SEM_ORIGEM":
        return (f"Crédito de {esperado} em {quando} sem lote no arquivo do adquirente: "
                f"recebimento sem lastro.")
    if item.tipo == "PAGAMENTO_SEM_TITULO":
        return (f"Débito de {esperado} em {quando} sem título a pagar correspondente: "
                f"saiu dinheiro sem lastro.")
    if item.tipo == "PAGAMENTO_SEM_EXTRATO":
        return (f"Título {item.chave} baixado como pago ({esperado}) sem débito no extrato: "
                f"conferir antes de pagar de novo.")
    if item.tipo == "RECEBIMENTO_SEM_TITULO":
        return (f"Crédito de {esperado} em {quando} sem título a receber: "
                f"entrou dinheiro sem lastro.")
    if item.tipo == "RECEBIMENTO_SEM_EXTRATO":
        return (f"Título {item.chave} baixado como recebido ({esperado}) sem crédito no extrato: "
                f"a baixa não tem comprovante.")
    if item.tipo == "BAIXA_PARCIAL":
        return (f"Título de {esperado} recebido só em {encontrado} em {quando}: "
                f"{valor} ainda em aberto.")
    if item.tipo == "LOTE_DIVERGENTE":
        return (f"Lote de pagamento saiu por {encontrado} contra {esperado} da soma dos títulos: "
                f"{valor} pagos a mais.")
    return item.observacao


class Conciliacao:
    def __init__(self) -> None:
        self.itens: list[Item] = []
        self.lancamentos: list[Lancamento] = []
        self.vendas: list[dict] = []
        self.transacoes: list[dict] = []
        self.lotes: list[dict] = []
        self.titulos_ap: list[dict] = []
        self.titulos_ar: list[dict] = []
        self.curtos: list[tuple[Item, date, Decimal]] = []   # crédito de lote abaixo do esperado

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
                banco=linha.get("banco", ""),
            )
            lancamento.categoria = classificar(lancamento)
            if lancamento.categoria == "bancario":
                lancamento.escopo = "fora_do_escopo"
            self.lancamentos.append(lancamento)

    # ------------------------------------------------- fase 1: venda x acquirer
    def conciliar_vendas(self) -> None:
        vendas_por_id = {v["id_venda"]: v for v in self.vendas}
        por_venda: dict[str, list[dict]] = {}
        for transacao in self.transacoes:
            if dec(transacao["valor_bruto"]) < 0:
                continue  # estorno tem fase própria
            por_venda.setdefault(transacao["id_venda"], []).append(transacao)

        for venda in self.vendas:
            valor_venda = dec(venda["valor_bruto"])
            encontradas = por_venda.get(venda["id_venda"], [])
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
                item.regra = "chave_id_venda"
                item.impacto = -valor_venda
                item.observacao = "venda aprovada no sistema, sem transação no arquivo do acquirer"
                self.itens.append(item)
                continue

            item.adquirente = encontradas[0].get("adquirente", "")
            item.bandeira = encontradas[0].get("bandeira", "")
            if len(encontradas) > 1:
                estornadas = [t for t in encontradas if t["status"] == "estornada"]
                validas = [t for t in encontradas if t["status"] != "estornada"]
                item.valor_encontrado = q2(sum(dec(t["valor_bruto"]) for t in encontradas))
                item.partes = [t["nsu"] for t in encontradas]
                if len(validas) == 1 and estornadas:
                    item.status = "resolvido"
                    item.tipo = "DUPLICIDADE_ESTORNADA"
                    item.regra = "captura_repetida_com_estorno"
                    item.impacto = Decimal("0")
                    item.observacao = (f"{len(encontradas)} capturas para a mesma venda; "
                                       f"{len(estornadas)} já estornada(s) no arquivo")
                else:
                    item.status = "excecao"
                    item.tipo = "DUPLICIDADE"
                    item.regra = "captura_repetida"
                    item.impacto = q2(item.valor_encontrado - valor_venda) * -1
                    item.observacao = f"{len(encontradas)} transações para a mesma venda"
                self.itens.append(item)
                continue

            transacao = encontradas[0]
            valor_transacao = dec(transacao["valor_bruto"])
            item.valor_encontrado = valor_transacao
            item.partes = [transacao["nsu"]]
            if abs(valor_transacao - valor_venda) > TOLERANCIA_VALOR:
                item.status = "excecao"
                item.tipo = "VALOR_DIVERGENTE"
                item.regra = "valor_capturado"
                item.impacto = q2(valor_transacao - valor_venda)
                item.observacao = "valor capturado diferente do valor da venda"
                self.itens.append(item)
                continue

            if abs(valor_transacao - valor_venda) > 0:
                item.regra = "tolerancia_centavos"
                item.tipo = "AJUSTE_CENTAVOS"
                item.observacao = (f"captura R$ {valor_transacao} contra venda R$ {valor_venda}: "
                                   f"diferença dentro da tolerância")

            # MDR: a taxa efetiva tem que ser a do contrato do adquirente
            adquirente = transacao.get("adquirente") or ADQUIRENTE_PADRAO
            item.adquirente = adquirente
            item.bandeira = transacao.get("bandeira", "")
            if venda["meio"] == "boleto":
                fee_esperado = FEE_FIXO_BOLETO
            else:
                fee_esperado = q2(valor_transacao * MDR_CONTRATO[adquirente][transacao["modalidade"]])
            fee_cobrado = dec(transacao["mdr_fee"])
            diferenca_fee = q2(fee_cobrado - fee_esperado)
            if diferenca_fee > TOLERANCIA_VALOR:
                item.status = "excecao"
                item.tipo = "MDR_DIVERGENTE"
                item.regra = "mdr_contrato"
                item.impacto = q2(fee_esperado - fee_cobrado)
                item.observacao = (f"MDR cobrado R$ {fee_cobrado} contra R$ {fee_esperado} "
                                   f"do contrato {adquirente} "
                                   f"({pct_txt(dec(transacao['mdr_pct']))} x "
                                   f"{pct_txt(MDR_CONTRATO[adquirente][transacao['modalidade']])})")
                item.detalhe = (f"{pct_txt(dec(transacao['mdr_pct']))} cobrado contra "
                                f"{pct_txt(MDR_CONTRATO[adquirente][transacao['modalidade']])} "
                                f"do contrato")
            elif diferenca_fee < -TOLERANCIA_VALOR:
                item.status = "resolvido"
                item.tipo = "MDR_A_FAVOR"
                item.regra = "mdr_abaixo_do_contrato"
                item.impacto = q2(fee_esperado - fee_cobrado)
                item.observacao = (f"MDR cobrado R$ {fee_cobrado} contra R$ {fee_esperado} "
                                   f"do contrato {adquirente}: a favor do caixa")
            else:
                item.regra = item.regra or "chave_id_venda"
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
                regra="chave_id_venda",
                adquirente=transacao.get("adquirente", ""),
                bandeira=transacao.get("bandeira", ""),
                impacto=dec(transacao["valor_bruto"]),
                observacao=f"NSU {transacao['nsu']} sem venda no sistema",
                partes=[transacao["nsu"]],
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

        def fechar(item: Item, lancamento: Lancamento, tipo: str, regra: str,
                   observacao: str, status: str = "conciliado", impacto: Decimal | None = None,
                   partes: list[str] | None = None) -> None:
            lancamento.usado = True
            lancamento.origem = item.chave
            lancamento.escopo = "conciliado" if status in ("conciliado", "resolvido") else "excecao"
            item.valor_encontrado = lancamento.valor
            item.status = status
            item.tipo = tipo
            item.regra = regra
            item.observacao = observacao
            if impacto is not None:
                item.impacto = impacto
            if partes:
                item.partes = partes

        pendentes: dict[str, tuple[dict, Item]] = {}

        # passada 1: documento do lote, ou valor exato dentro da janela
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
                adquirente=lote.get("adquirente", ""),
                banco=lote.get("banco", ""),
            )
            if data_repasse > DATA_CORTE:
                item.status = "em_transito"
                item.regra = "data_prevista_pos_corte"
                item.observacao = "repasse previsto depois da data de corte"
                self.itens.append(item)
                continue

            lancamento = por_documento.get(lote["lote"])
            if lancamento is not None and lancamento.usado:
                lancamento = None
            if lancamento is None:
                lancamento = achar(data_repasse, esperado, TOLERANCIA_REPASSE, relativa=False)
            if lancamento is None:
                pendentes[lote["lote"]] = (lote, item)
                continue

            fechar(item, lancamento, "", "documento_lote" if lancamento.documento == lote["lote"]
                   else "valor_e_data", f"crédito de {lancamento.data:%d/%m}")
            if abs(lancamento.valor - esperado) > TOLERANCIA_REPASSE:
                if lancamento.valor < esperado:
                    item.status = "excecao"
                    item.tipo = "REPASSE_VALOR_DIVERGENTE"
                    item.impacto = q2(lancamento.valor - esperado)
                    item.observacao = (f"crédito de {lancamento.data:%d/%m} veio R$ "
                                       f"{q2(esperado - lancamento.valor)} abaixo do lote")
                    self.curtos.append((item, lancamento.data, q2(esperado - lancamento.valor)))
                else:
                    item.status = "excecao"
                    item.tipo = "REPASSE_VALOR_DIVERGENTE"
                    item.impacto = q2(lancamento.valor - esperado)
                    item.observacao = (f"crédito de {lancamento.data:%d/%m} veio R$ "
                                       f"{q2(lancamento.valor - esperado)} acima do lote")
            self.itens.append(item)

        # passada 2: crédito consolidado, com vários lotes do mesmo dia somados
        for lancamento in [c for c in creditos if not c.usado]:
            candidatos = []
            for lote, item in pendentes.values():
                distancia = abs((data(lote["data_repasse"]) - lancamento.data).days)
                if distancia <= JANELA_REPASSE:
                    candidatos.append(((lote, item), dec(lote["valor_liquido"])))
            grupo = subconjunto(lancamento.valor, candidatos, TOLERANCIA_REPASSE)
            if not grupo or len(grupo) < 2:
                continue
            lancamento.usado = True
            lancamento.origem = "consolidado"
            lancamento.escopo = "conciliado"
            chaves = [lote["lote"] for lote, _ in grupo]
            for lote, item in grupo:
                item.valor_encontrado = q2(sum(dec(l["valor_liquido"]) for l, _ in grupo))
                item.status = "resolvido"
                item.tipo = "REPASSE_CONSOLIDADO"
                item.regra = "soma_dos_lotes_no_credito"
                item.observacao = (f"crédito único de R$ {lancamento.valor} cobre {len(grupo)} "
                                   f"lotes de {lancamento.data:%d/%m}")
                item.partes = chaves
                pendentes.pop(lote["lote"], None)
                self.itens.append(item)

        # passada 3: lote creditado em partes
        for chave in list(pendentes):
            lote, item = pendentes[chave]
            alvo = dec(lote["valor_liquido"])
            dia = data(lote["data_repasse"])
            candidatos = [(c, c.valor) for c in creditos if not c.usado
                          and abs((c.data - dia).days) <= JANELA_REPASSE]
            grupo = subconjunto(alvo, candidatos, TOLERANCIA_REPASSE)
            if not grupo or len(grupo) < 2:
                continue
            for lancamento in grupo:
                lancamento.usado = True
                lancamento.origem = chave
                lancamento.escopo = "conciliado"
            item.valor_encontrado = q2(sum(c.valor for c in grupo))
            item.status = "resolvido"
            item.tipo = "REPASSE_FRACIONADO"
            item.regra = "soma_das_partes_no_lote"
            item.observacao = (f"lote caiu em {len(grupo)} créditos que somam R$ "
                               f"{item.valor_encontrado}")
            item.partes = [f"{c.data:%d/%m} R$ {c.valor}" for c in grupo]
            pendentes.pop(chave, None)
            self.itens.append(item)

        # passada 4: valor até 2% diferente, para não confundir com repasse que não caiu
        for chave in list(pendentes):
            lote, item = pendentes[chave]
            dia = data(lote["data_repasse"])
            esperado = dec(lote["valor_liquido"])
            lancamento = achar(dia, esperado, TOLERANCIA_REPASSE, relativa=True)
            if lancamento is None:
                continue
            lancamento.usado = True
            lancamento.origem = chave
            lancamento.escopo = "excecao"
            item.valor_encontrado = lancamento.valor
            item.status = "excecao"
            item.tipo = "REPASSE_VALOR_DIVERGENTE"
            item.regra = "valor_dentro_de_2pct"
            item.impacto = q2(lancamento.valor - esperado)
            item.observacao = (f"crédito de {lancamento.data:%d/%m} com R$ "
                               f"{q2(abs(item.impacto))} de diferença")
            if lancamento.valor < esperado:
                self.curtos.append((item, lancamento.data, q2(esperado - lancamento.valor)))
            pendentes.pop(chave, None)
            self.itens.append(item)

        for lote, item in pendentes.values():
            item.status = "excecao"
            item.tipo = "REPASSE_NAO_IDENTIFICADO"
            item.regra = "sem_credito_no_extrato"
            item.impacto = -item.valor_esperado
            item.observacao = "lote vencido sem crédito correspondente no extrato"
            self.itens.append(item)

        # crédito de repasse sem lote
        for lancamento in creditos:
            if lancamento.usado:
                continue
            lancamento.usado = True
            lancamento.origem = "sem_lote"
            lancamento.escopo = "excecao"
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
                regra="credito_sem_lote",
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
                adquirente=transacao.get("adquirente", ""),
                bandeira=transacao.get("bandeira", ""),
            )
            if data_prevista > DATA_CORTE:
                item.status = "em_transito"
                item.regra = "data_prevista_pos_corte"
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
                    if abs((lancamento.data - data_prevista).days) <= JANELA_REPASSE \
                            and abs(lancamento.valor - valor) <= TOLERANCIA_REPASSE:
                        encontrado = lancamento
                        break

            if encontrado is not None:
                encontrado.usado = True
                encontrado.origem = transacao["nsu_original"]
                encontrado.escopo = "conciliado"
                item.valor_encontrado = encontrado.valor
                item.regra = "nsu_original" if encontrado.documento == transacao["nsu_original"] \
                    else "valor_e_data"
                if abs(encontrado.valor - valor) > TOLERANCIA_REPASSE:
                    item.status = "excecao"
                    item.tipo = "VALOR_DIVERGENTE"
                    item.impacto = q2(valor - encontrado.valor) * -1
                    item.observacao = "débito de chargeback com valor diferente"
                self.itens.append(item)
                continue

            # o acquirer pode ter descontado o chargeback dentro do repasse do lote
            deduzido = None
            for posicao, (item_lote, dia_credito, diferenca) in enumerate(self.curtos):
                if abs(diferenca - valor) <= TOLERANCIA_REPASSE \
                        and abs((dia_credito - data_prevista).days) <= JANELA_CHARGEBACK:
                    deduzido = posicao
                    break
            if deduzido is not None:
                item_lote, dia_credito, diferenca = self.curtos.pop(deduzido)
                item.status = "resolvido"
                item.tipo = "CHARGEBACK_DEDUZIDO"
                item.regra = "descontado_no_repasse"
                item.valor_encontrado = valor
                item.impacto = Decimal("0")
                item.observacao = (f"descontado no crédito de {dia_credito:%d/%m} "
                                   f"(R$ {diferenca})")
                item_lote.status = "resolvido"
                item_lote.tipo = "REPASSE_COM_CHARGEBACK"
                item_lote.regra = "credito_liquido_de_chargeback"
                item_lote.impacto = Decimal("0")
                item_lote.observacao = (f"crédito veio R$ {diferenca} menor pelo chargeback "
                                        f"de {data_prevista:%d/%m}")
                item_lote.partes = item_lote.partes + [f"chargeback {transacao['nsu_original']}"]
                self.itens.append(item)
                continue

            item.status = "excecao"
            item.tipo = "ESTORNO_NAO_REPASSADO"
            item.regra = "sem_debito_compensado"
            item.impacto = -valor
            item.observacao = "chargeback sem débito compensado no extrato"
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

        # pagamento em lote declarado: um débito para vários títulos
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
                item.regra = "lote_sem_debito"
                item.impacto = -esperado
                item.observacao = f"lote {numero} de {len(titulos)} títulos sem débito no extrato"
                self.itens.append(item)
                continue
            lancamento.usado = True
            lancamento.origem = f"lote-{numero}"
            lancamento.escopo = "conciliado"
            item.banco = lancamento.banco
            item.valor_encontrado = lancamento.valor
            item.regra = "documento_lote"
            item.partes = [t["id_titulo"] for t in titulos]
            if abs(lancamento.valor - esperado) > TOLERANCIA_TITULO:
                item.status = "excecao"
                item.tipo = "LOTE_DIVERGENTE"
                item.impacto = q2(lancamento.valor - esperado)
                item.observacao = (f"lote de {len(titulos)} títulos saiu por R$ {lancamento.valor} "
                                   f"contra R$ {esperado} da soma dos títulos")
            self.itens.append(item)

        pendentes: dict[str, tuple[dict, Item]] = {}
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
                item.status = "aberto"
                item.regra = "titulo_em_aberto"
                item.impacto = -valor
                item.observacao = (f"título em aberto, vence em {vencimento:%d/%m/%Y}"
                                   if vencimento > DATA_CORTE else
                                   f"título em aberto vencido em {vencimento:%d/%m/%Y}")
                self.itens.append(item)
                continue

            lancamento = por_documento.get(titulo["id_titulo"])
            if lancamento is not None and lancamento.usado:
                lancamento = None
            if lancamento is None:
                ancora = data(titulo["data_pagamento"]) or vencimento
                lancamento = achar(ancora, valor)
            if lancamento is None:
                pendentes[titulo["id_titulo"]] = (titulo, item)
                continue
            lancamento.usado = True
            lancamento.origem = titulo["id_titulo"]
            lancamento.escopo = "conciliado"
            item.banco = lancamento.banco
            item.valor_encontrado = lancamento.valor
            item.regra = "documento_titulo" if lancamento.documento == titulo["id_titulo"] \
                else "valor_e_data"
            if abs(lancamento.valor - valor) > TOLERANCIA_TITULO:
                item.status = "excecao"
                item.tipo = "VALOR_DIVERGENTE"
                item.impacto = q2(lancamento.valor - valor)
                item.observacao = "pagamento com valor diferente do título"
            self.itens.append(item)

        # um débito pode pagar vários títulos do mesmo fornecedor, sem lote declarado
        for lancamento in [l for l in debitos if not l.usado]:
            descricao = lancamento.descricao.upper()
            candidatos = []
            for titulo, item in pendentes.values():
                if titulo["fornecedor"].upper() not in descricao:
                    continue
                if abs((data(titulo["data_pagamento"] or titulo["vencimento"])
                        - lancamento.data).days) > JANELA_BAIXA_DEPOIS:
                    continue
                candidatos.append(((titulo, item), dec(titulo["valor"])))
            grupo = subconjunto(lancamento.valor, candidatos, TOLERANCIA_TITULO)
            if not grupo or len(grupo) < 2:
                continue
            lancamento.usado = True
            lancamento.origem = "agrupado"
            lancamento.escopo = "conciliado"
            chaves = [t["id_titulo"] for t, _ in grupo]
            for titulo, item in grupo:
                item.valor_encontrado = lancamento.valor
                item.status = "resolvido"
                item.tipo = "PAGAMENTO_AGRUPADO"
                item.regra = "soma_dos_titulos_no_debito"
                item.observacao = (f"um débito de R$ {lancamento.valor} pagou {len(grupo)} "
                                   f"títulos do mesmo fornecedor")
                item.partes = chaves
                pendentes.pop(titulo["id_titulo"], None)
                self.itens.append(item)

        for titulo, item in pendentes.values():
            item.status = "excecao"
            item.tipo = "PAGAMENTO_SEM_EXTRATO"
            item.regra = "titulo_pago_sem_debito"
            item.impacto = -item.valor_esperado
            item.observacao = "título marcado como pago sem débito no extrato"
            self.itens.append(item)

        for lancamento in debitos:
            if lancamento.usado:
                continue
            lancamento.usado = True
            lancamento.origem = "sem_titulo"
            lancamento.escopo = "excecao"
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
                regra="debito_sem_titulo",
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

        pendentes: dict[str, tuple[dict, Item]] = {}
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
                item.status = "aberto"
                item.regra = "titulo_em_aberto"
                item.impacto = valor
                item.observacao = (f"título em aberto, vence em {vencimento:%d/%m/%Y}"
                                   if vencimento > DATA_CORTE else
                                   f"título em aberto vencido em {vencimento:%d/%m/%Y}")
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
                if titulo["status"] == "parcial":
                    item.status = "excecao"
                    item.tipo = "BAIXA_PARCIAL"
                    item.regra = "recebido_parcial_no_erp"
                    item.impacto = q2(valor - recebido_erp)
                    item.observacao = f"recebido R$ {recebido_erp} de R$ {valor}"
                    self.itens.append(item)
                    continue
                pendentes[titulo["id_titulo"]] = (titulo, item)
                continue

            lancamento.usado = True
            lancamento.origem = titulo["id_titulo"]
            lancamento.escopo = "conciliado"
            item.valor_encontrado = lancamento.valor
            item.regra = "documento_titulo" if lancamento.documento == titulo["id_titulo"] \
                else "valor_e_data"
            if titulo["status"] == "parcial" or abs(lancamento.valor - valor) > TOLERANCIA_TITULO:
                item.status = "excecao"
                item.tipo = "BAIXA_PARCIAL"
                item.impacto = q2(valor - lancamento.valor)
                item.observacao = f"recebido R$ {lancamento.valor} de R$ {valor}"
            self.itens.append(item)

        # título recebido em duas parcelas
        for chave in list(pendentes):
            titulo, item = pendentes[chave]
            alvo = dec(titulo["valor"])
            ancora = data(titulo["data_recebimento"]) or data(titulo["vencimento"])
            candidatos = [(c, c.valor) for c in creditos if not c.usado
                          and -JANELA_BAIXA_ANTES <= (c.data - ancora).days <= JANELA_BAIXA_DEPOIS]
            grupo = subconjunto(alvo, candidatos, TOLERANCIA_TITULO)
            if not grupo or len(grupo) < 2:
                continue
            for lancamento in grupo:
                lancamento.usado = True
                lancamento.origem = chave
                lancamento.escopo = "conciliado"
            item.valor_encontrado = q2(sum(c.valor for c in grupo))
            item.status = "resolvido"
            item.tipo = "RECEBIMENTO_FRACIONADO"
            item.regra = "soma_das_parcelas_no_titulo"
            item.observacao = (f"recebido em {len(grupo)} créditos que somam R$ "
                               f"{item.valor_encontrado}")
            item.partes = [f"{c.data:%d/%m} R$ {c.valor}" for c in grupo]
            pendentes.pop(chave, None)
            self.itens.append(item)

        # um crédito pode quitar vários títulos do mesmo cliente
        for lancamento in [c for c in creditos if not c.usado]:
            descricao = lancamento.descricao.upper()
            candidatos = []
            for titulo, item in pendentes.values():
                ancora = data(titulo["data_recebimento"]) or data(titulo["vencimento"])
                distancia = abs((lancamento.data - ancora).days)
                # o extrato que nomeia o cliente é sinal mais forte que a data: um Pix
                # pode quitar títulos emitidos em meses diferentes
                nome_cliente = titulo["cliente"].upper() in descricao
                if not nome_cliente and distancia > JANELA_BAIXA_DEPOIS:
                    continue
                if distancia > 90:
                    continue
                candidatos.append(((titulo, item), dec(titulo["valor"])))
            grupo = subconjunto(lancamento.valor, candidatos, TOLERANCIA_TITULO)
            if not grupo or len(grupo) < 2:
                continue
            lancamento.usado = True
            lancamento.origem = "agrupado"
            lancamento.escopo = "conciliado"
            chaves = [t["id_titulo"] for t, _ in grupo]
            for titulo, item in grupo:
                item.valor_encontrado = q2(sum(dec(t["valor"]) for t, _ in grupo))
                item.status = "resolvido"
                item.tipo = "RECEBIMENTO_AGRUPADO"
                item.regra = "soma_dos_titulos_no_credito"
                item.observacao = (f"um crédito de R$ {lancamento.valor} quitou {len(grupo)} "
                                   f"títulos de {titulo['cliente']}")
                item.partes = chaves
                pendentes.pop(titulo["id_titulo"], None)
                self.itens.append(item)

        for titulo, item in pendentes.values():
            item.status = "excecao"
            item.tipo = "RECEBIMENTO_SEM_EXTRATO"
            item.regra = "titulo_baixado_sem_credito"
            item.impacto = -item.valor_esperado
            item.observacao = "título baixado sem crédito no extrato"
            self.itens.append(item)

        for lancamento in creditos:
            if lancamento.usado:
                continue
            lancamento.usado = True
            lancamento.origem = "sem_titulo"
            lancamento.escopo = "excecao"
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
                regra="credito_sem_titulo",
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
        self.classificar_divergencias()

    # ------------------------------------------------- fase 6: o que sobrou
    def classificar_divergencias(self) -> None:
        """Dá nome, sentido e justificativa a cada item que não fechou.

        Roda depois de todas as fases, porque só no fim se sabe o que sobrou.
        Não mexe no estado do item: exceção continua exceção. O que muda é que
        ela deixa de chegar ao analista como "não bateu" e passa a chegar com o
        diagnóstico que o motor já tinha como fazer.
        """
        for item in self.itens:
            if item.status != "excecao":
                continue
            categoria = categoria_do_item(item)
            item.categoria = categoria
            item.sentido = SENTIDO_POR_TIPO.get(item.tipo) \
                or CATEGORIAS.get(categoria, {}).get("sentido", "")
            item.justificativa = justificar(item)

    def resumo(self) -> dict:
        itens = self.itens
        conciliaveis = [i for i in itens if i.status in ("conciliado", "resolvido", "excecao")]
        conciliados = [i for i in itens if i.status == "conciliado"]
        resolvidos = [i for i in itens if i.status == "resolvido"]
        excecoes = [i for i in itens if i.status == "excecao"]
        abertos = [i for i in itens if i.status == "aberto"]
        transito = [i for i in itens if i.status == "em_transito"]

        def pct(parte: int, total: int) -> float:
            return round(100 * parte / total, 1) if total else 0.0

        total = len(conciliaveis)
        taxa_exata = pct(len(conciliados), total)
        taxa_auto = pct(len(conciliados) + len(resolvidos), total)
        taxa_com_pendencias = pct(len(conciliados) + len(resolvidos), total + len(abertos))

        TIPOS_EM_ABERTO = ("REPASSE_NAO_IDENTIFICADO", "PAGAMENTO_SEM_EXTRATO",
                           "RECEBIMENTO_SEM_EXTRATO", "PAGAMENTO_SEM_TITULO",
                           "RECEBIMENTO_SEM_TITULO", "REPASSE_SEM_ORIGEM",
                           "VENDA_SEM_TRANSACAO")
        TIPOS_RECUPERAR = ("MDR_DIVERGENTE", "VALOR_DIVERGENTE", "REPASSE_VALOR_DIVERGENTE",
                           "LOTE_DIVERGENTE", "DUPLICIDADE", "BAIXA_PARCIAL",
                           "ESTORNO_NAO_REPASSADO")

        valor_conciliado = q2(sum(i.valor_esperado for i in conciliados))
        valor_resolvido = q2(sum(i.valor_esperado for i in resolvidos))
        valor_em_aberto = q2(sum(abs(i.impacto) for i in excecoes if i.tipo in TIPOS_EM_ABERTO))
        valor_a_recuperar = q2(sum(abs(i.impacto) for i in excecoes if i.tipo in TIPOS_RECUPERAR))
        valor_excecoes = q2(sum(abs(i.impacto) for i in excecoes))
        residuos = [i for i in conciliados if abs(i.residuo) > 0]
        valor_residuo = q2(sum(abs(i.residuo) for i in residuos))

        # --------------------------------------------------------- divergências
        divergencias = [i for i in excecoes if i.categoria]
        sem_explicacao = [i for i in excecoes if not i.categoria]
        valor_divergencias = q2(sum(abs(i.impacto) for i in divergencias))
        taxa_classificada = pct(len(divergencias), total)
        fechados = len(conciliados) + len(resolvidos) + len(divergencias)
        taxa_fechamento = round(100 * fechados / total, 2) if total else 0.0

        por_categoria = []
        for chave, meta in CATEGORIAS.items():
            if chave == "RESIDUO_CENTAVOS":
                grupo, valor_grupo = residuos, valor_residuo
            else:
                grupo = [i for i in divergencias if i.categoria == chave]
                valor_grupo = q2(sum(abs(i.impacto) for i in grupo))
            por_categoria.append({
                "categoria": chave,
                "rotulo": meta["rotulo"],
                "definicao": meta["definicao"],
                "acao": meta["acao"],
                "sentido": meta["sentido"],
                "sentido_rotulo": SENTIDOS.get(meta["sentido"], ""),
                "itens": len(grupo),
                "valor": float(valor_grupo),
                "tipos": sorted({i.tipo for i in grupo}),
            })

        por_sentido = []
        for chave, rotulo in SENTIDOS.items():
            if chave == "absorvido":
                continue
            grupo = [i for i in divergencias if i.sentido == chave]
            por_sentido.append({
                "sentido": chave, "rotulo": rotulo, "itens": len(grupo),
                "valor": float(q2(sum(abs(i.impacto) for i in grupo))),
            })

        # o valor a recuperar agora sai do sentido, não de uma lista de tipos
        valor_a_recuperar = q2(sum(abs(i.impacto) for i in divergencias
                                   if i.sentido == "a_recuperar"))

        divergencias_detalhe = [{
            "categoria": i.categoria,
            "rotulo_categoria": CATEGORIAS[i.categoria]["rotulo"],
            "sentido": i.sentido,
            "sentido_rotulo": SENTIDOS.get(i.sentido, ""),
            "tipo": i.tipo,
            "fase": i.fase,
            "chave": i.chave,
            "data": i.data.isoformat() if i.data else "",
            "valor": float(q2(i.impacto)),
            "prioridade": prioridade(i.tipo, i.impacto),
            "justificativa": i.justificativa,
            "acao": EXCECOES.get(i.tipo, ""),
        } for i in sorted(divergencias, key=lambda i: -abs(i.impacto))]

        por_fase = []
        for fase in FASES:
            do_fase = [i for i in conciliaveis if i.fase == fase]
            ok = [i for i in do_fase if i.status == "conciliado"]
            resolvido = [i for i in do_fase if i.status == "resolvido"]
            por_fase.append({
                "fase": fase,
                "itens": len(do_fase),
                "conciliados": len(ok),
                "resolvidos": len(resolvido),
                "excecoes": len(do_fase) - len(ok) - len(resolvido),
                "taxa_exata": pct(len(ok), len(do_fase)),
                "taxa": pct(len(ok) + len(resolvido), len(do_fase)),
                "divergencias": len([i for i in do_fase if i.status == "excecao" and i.categoria]),
                "taxa_fechamento": round(100 * (len(ok) + len(resolvido) + len(
                    [i for i in do_fase if i.status == "excecao" and i.categoria]))
                    / len(do_fase), 2) if do_fase else 0.0,
                "valor_conciliado": float(q2(sum(i.valor_esperado for i in ok))),
                "valor_resolvido": float(q2(sum(i.valor_esperado for i in resolvido))),
            })

        def agrupar(lista: list[Item], catalogo: dict[str, str],
                    usar_esperado: bool = False) -> list[dict]:
            registro: dict[str, dict] = {}
            for item in lista:
                atual = registro.setdefault(item.tipo, {
                    "tipo": item.tipo, "quantidade": 0, "valor": Decimal("0"),
                    "acao": catalogo.get(item.tipo, ""),
                })
                atual["quantidade"] += 1
                atual["valor"] += item.valor_esperado if usar_esperado else abs(item.impacto)
            saida = []
            for dado in registro.values():
                valor = float(q2(dado["valor"]))
                saida.append({
                    "tipo": dado["tipo"], "quantidade": dado["quantidade"], "valor": valor,
                    "acao": dado["acao"], "prioridade": prioridade(dado["tipo"], Decimal(str(valor))),
                })
            saida.sort(key=lambda x: -x["valor"])
            return saida

        excecoes_por_tipo = agrupar(excecoes, EXCECOES)
        for linha in excecoes_por_tipo:
            exemplo = next((i for i in excecoes if i.tipo == linha["tipo"]), None)
            linha["categoria"] = exemplo.categoria if exemplo else ""
            linha["rotulo_categoria"] = CATEGORIAS.get(linha["categoria"], {}).get("rotulo", "")
            linha["sentido"] = exemplo.sentido if exemplo else ""
            linha["justificativa"] = exemplo.justificativa if exemplo else ""
        resolucoes_por_tipo = agrupar(resolvidos, RESOLUCOES, usar_esperado=True)

        destaques = sorted(excecoes, key=lambda i: -abs(i.impacto))[:12]
        excecoes_destaque = [{
            "tipo": i.tipo, "chave": i.chave, "fase": i.fase,
            "data": i.data.isoformat() if i.data else "",
            "referencia": i.referencia, "valor": float(q2(i.impacto)),
            "prioridade": prioridade(i.tipo, i.impacto),
            "acao": EXCECOES.get(i.tipo, ""),
            "categoria": i.categoria,
            "rotulo_categoria": CATEGORIAS.get(i.categoria, {}).get("rotulo", ""),
            "justificativa": i.justificativa,
        } for i in destaques]

        # por meio de pagamento, com MDR contratado x efetivo
        por_meio: dict[str, dict] = {}
        for transacao in self.transacoes:
            if dec(transacao["valor_bruto"]) < 0:
                continue
            modalidade = transacao["modalidade"]
            registro = por_meio.setdefault(modalidade, {
                "modalidade": modalidade, "meio": ROTULO_MEIO[modalidade], "transacoes": 0,
                "valor_bruto": Decimal("0"), "mdr_fee": Decimal("0"), "valor_liquido": Decimal("0"),
                "mdr_contratado": Decimal("0"),
            })
            registro["transacoes"] += 1
            registro["valor_bruto"] += dec(transacao["valor_bruto"])
            registro["mdr_fee"] += dec(transacao["mdr_fee"])
            registro["valor_liquido"] += dec(transacao["valor_liquido"])
            # quanto o contrato do adquirente manda cobrar nesta modalidade
            taxa = MDR_CONTRATO.get(transacao.get("adquirente") or ADQUIRENTE_PADRAO, {}) \
                .get(modalidade)
            if taxa:
                registro["mdr_contratado"] += q2(dec(transacao["valor_bruto"]) * taxa)
        meios = []
        for registro in por_meio.values():
            bruto = registro["valor_bruto"]
            meios.append({
                "meio": registro["meio"],
                "modalidade": registro["modalidade"],
                "transacoes": registro["transacoes"],
                "valor_bruto": float(q2(bruto)),
                "valor_liquido": float(q2(registro["valor_liquido"])),
                "mdr_valor": float(q2(registro["mdr_fee"])),
                "mdr_pct": round(float(100 * registro["mdr_fee"] / bruto), 2) if bruto else 0.0,
                "contratado_pct": round(float(100 * registro["mdr_contratado"] / bruto), 2)
                if bruto and registro["mdr_contratado"] else 0.0,
            })
        meios.sort(key=lambda x: -x["valor_bruto"])

        # recortes por adquirente, bandeira e banco
        def zerar(**extra):
            base = {"itens": 0, "conciliados": 0, "resolvidos": 0, "excecoes": 0,
                    "valor_aberto": Decimal("0"), "valor_conciliado": Decimal("0")}
            base.update(extra)
            return base

        adquirentes: dict[str, dict] = {}
        for transacao in self.transacoes:
            if dec(transacao["valor_bruto"]) < 0:
                continue
            nome = transacao.get("adquirente") or ADQUIRENTE_PADRAO
            reg = adquirentes.setdefault(nome, zerar(
                transacoes=0, valor_bruto=Decimal("0"), mdr_valor=Decimal("0"),
                valor_liquido=Decimal("0"), contratos=MDR_CONTRATO.get(nome, {})))
            reg["transacoes"] += 1
            reg["valor_bruto"] += dec(transacao["valor_bruto"])
            reg["mdr_valor"] += dec(transacao["mdr_fee"])
            reg["valor_liquido"] += dec(transacao["valor_liquido"])

        bandeiras: dict[str, dict] = {}
        for transacao in self.transacoes:
            if dec(transacao["valor_bruto"]) < 0:
                continue
            nome = transacao.get("bandeira") or "-"
            if nome in ("-", ""):
                continue
            reg = bandeiras.setdefault(nome, zerar(transacoes=0, valor_bruto=Decimal("0"),
                                                   mdr_valor=Decimal("0")))
            reg["transacoes"] += 1
            reg["valor_bruto"] += dec(transacao["valor_bruto"])
            reg["mdr_valor"] += dec(transacao["mdr_fee"])

        bancos: dict[str, dict] = {}
        for lancamento in self.lancamentos:
            nome = lancamento.banco or "-"
            reg = bancos.setdefault(nome, zerar(lancamentos=0, creditos=0, debitos=0,
                                                valor_creditos=Decimal("0"),
                                                valor_debitos=Decimal("0")))
            reg["lancamentos"] += 1
            if lancamento.tipo == "credito":
                reg["creditos"] += 1
                reg["valor_creditos"] += lancamento.valor
            else:
                reg["debitos"] += 1
                reg["valor_debitos"] += lancamento.valor

        for item in conciliaveis:
            if item.adquirente:
                reg = adquirentes.setdefault(item.adquirente, zerar())
                reg["itens"] += 1
                reg["conciliados" if item.status == "conciliado" else
                    "resolvidos" if item.status == "resolvido" else "excecoes"] += 1
                if item.status == "conciliado":
                    reg["valor_conciliado"] += item.valor_esperado
                if item.status == "excecao":
                    reg["valor_aberto"] += abs(item.impacto)
            if item.bandeira and item.bandeira != "-":
                reg = bandeiras.setdefault(item.bandeira, zerar())
                reg["itens"] += 1
                reg["conciliados" if item.status == "conciliado" else
                    "resolvidos" if item.status == "resolvido" else "excecoes"] += 1
                if item.status == "excecao":
                    reg["valor_aberto"] += abs(item.impacto)
            if item.banco:
                reg = bancos.setdefault(item.banco, zerar())
                reg["itens"] += 1
                reg["conciliados" if item.status == "conciliado" else
                    "resolvidos" if item.status == "resolvido" else "excecoes"] += 1
                if item.status == "conciliado":
                    reg["valor_conciliado"] += item.valor_esperado
                if item.status == "excecao":
                    reg["valor_aberto"] += abs(item.impacto)

        def fechar(registro: dict) -> dict:
            itens = registro["itens"]
            registro["taxa"] = pct(registro["conciliados"] + registro["resolvidos"], itens)
            for chave in ("valor_aberto", "valor_conciliado", "valor_bruto", "mdr_valor",
                          "valor_liquido", "valor_creditos", "valor_debitos"):
                if chave in registro:
                    registro[chave] = float(q2(registro[chave]))
            if registro.get("valor_bruto"):
                registro["mdr_pct"] = round(100 * registro["mdr_valor"] / registro["valor_bruto"], 2)
            registro["contratos"] = {k: round(float(v * 100), 2)
                                     for k, v in (registro.get("contratos") or {}).items()}
            return registro

        por_adquirente = sorted((fechar(r) | {"adquirente": k} for k, r in adquirentes.items()),
                                key=lambda r: -r["valor_bruto"])
        por_bandeira = sorted((fechar(r) | {"bandeira": k} for k, r in bandeiras.items()),
                              key=lambda r: -r["valor_bruto"])
        por_banco = sorted((fechar(r) | {"banco": k} for k, r in bancos.items()),
                           key=lambda r: -r["lancamentos"])

        # série diária
        dias = sorted({i.data for i in conciliaveis if i.data})
        conciliado_dia = {d: Decimal("0") for d in dias}
        resolvido_dia = {d: Decimal("0") for d in dias}
        excecao_dia = {d: Decimal("0") for d in dias}
        for item in conciliaveis:
            if item.data not in conciliado_dia:
                continue
            if item.status == "conciliado":
                conciliado_dia[item.data] += item.valor_esperado
            elif item.status == "resolvido":
                resolvido_dia[item.data] += item.valor_esperado
            else:
                excecao_dia[item.data] += abs(item.impacto)

        # taxa automática por dia: mostra o dia em que a conciliação escorregou
        taxa_dia = []
        for dia in dias:
            do_dia = [i for i in conciliaveis if i.data == dia]
            fechados = len([i for i in do_dia if i.status in ("conciliado", "resolvido")])
            taxa_dia.append(pct(fechados, len(do_dia)))

        def bloco(titulos: list[dict], status_baixa: str) -> dict:
            vencidos = [t for t in titulos if t["status"] == "aberto"
                        and data(t["vencimento"]) <= DATA_CORTE]
            baixados = [t for t in titulos if t["status"] in (status_baixa, "parcial")]
            return {
                "titulos": len(titulos),
                "baixados": len(baixados),
                "vencidos": len(vencidos),
                "valor_vencido": float(q2(sum(dec(t["valor"]) for t in vencidos))),
                "valor_total": float(q2(sum(dec(t["valor"]) for t in titulos))),
            }

        ap = bloco(self.titulos_ap, "pago")
        ar = bloco(self.titulos_ar, "recebido")
        ap["baixa_automatica_pct"] = por_fase[3]["taxa"]
        ar["baixa_automatica_pct"] = por_fase[4]["taxa"]

        faixas = [("1 a 30 dias", 1, 30), ("31 a 60 dias", 31, 60), ("61 a 90 dias", 61, 90),
                  ("mais de 90 dias", 91, 10000)]
        aging = []
        for rotulo, de, ate in faixas:
            def somar(titulos: list[dict]) -> Decimal:
                total_faixa = Decimal("0")
                for titulo in titulos:
                    if titulo["status"] != "aberto" or not titulo["vencimento"]:
                        continue
                    atraso = (DATA_CORTE - data(titulo["vencimento"])).days
                    if de <= atraso <= ate:
                        total_faixa += dec(titulo["valor"])
                return total_faixa
            aging.append({"faixa": rotulo, "ap": float(q2(somar(self.titulos_ap))),
                          "ar": float(q2(somar(self.titulos_ar)))})

        # funil do caixa: do bruto vendido ao dinheiro explicado
        vendas_brutas = q2(sum(dec(v["valor_bruto"]) for v in self.vendas))
        mdr_total = q2(sum(dec(t["mdr_fee"]) for t in self.transacoes
                           if dec(t["valor_bruto"]) > 0))
        liquido = q2(vendas_brutas - mdr_total)
        repasses_fechados = q2(sum(i.valor_esperado for i in conciliaveis
                                   if i.fase == "repasse_extrato"
                                   and i.status in ("conciliado", "resolvido")))
        diferencas = q2(sum(abs(i.impacto) for i in excecoes
                            if i.fase == "repasse_extrato" and i.impacto < 0))
        funil = [
            {"etapa": "Vendas brutas", "valor": float(vendas_brutas), "tipo": "entrada",
             "detalhe": f"{len(self.vendas)} vendas aprovadas"},
            {"etapa": "MDR cobrado", "valor": float(-mdr_total), "tipo": "saida",
             "detalhe": f"{100 * float(mdr_total) / float(vendas_brutas):.2f}% do bruto"},
            {"etapa": "Líquido a receber", "valor": float(liquido), "tipo": "saldo",
             "detalhe": "bruto menos MDR"},
            {"etapa": "Repasses conciliados", "valor": float(repasses_fechados), "tipo": "entrada",
             "detalhe": f"{len([i for i in conciliaveis if i.fase == 'repasse_extrato'])} lotes no período"},
            {"etapa": "Diferenças em aberto", "valor": float(-diferencas), "tipo": "saida",
             "detalhe": "lotes divergentes ou sem crédito"},
            {"etapa": "Caixa explicado", "valor": float(q2(repasses_fechados - diferencas)),
             "tipo": "saldo", "detalhe": "o que o extrato comprova"},
        ]

        classificados = [l for l in self.lancamentos if l.escopo]
        fora_escopo = [l for l in self.lancamentos if l.escopo == "fora_do_escopo"]
        cobertura = {
            "lancamentos": len(self.lancamentos),
            "classificados": len(classificados),
            "fora_do_escopo": len(fora_escopo),
            "conciliados": len([l for l in self.lancamentos if l.escopo == "conciliado"]),
            "excecoes": len([l for l in self.lancamentos if l.escopo == "excecao"]),
            "pct": pct(len(classificados), len(self.lancamentos)),
            "valor_creditos": float(q2(sum(l.valor for l in self.lancamentos if l.tipo == "credito"))),
            "valor_debitos": float(q2(sum(l.valor for l in self.lancamentos if l.tipo == "debito"))),
        }

        return {
            "meta": {
                "periodo_inicio": min(data(v["data_venda"]) for v in self.vendas).isoformat(),
                "periodo_fim": DATA_CORTE.isoformat(),
                "data_corte": DATA_CORTE.isoformat(),
                "moeda": "BRL",
                "dados": "sintéticos",
                "versao_motor": "3.0",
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
                "vendas_brutas": float(vendas_brutas),
                "mdr_total": float(mdr_total),
                "liquido_esperado": float(liquido),
                "repasse_esperado": float(q2(sum(dec(l["valor_liquido"]) for l in self.lotes
                                                 if data(l["data_repasse"]) <= DATA_CORTE))),
            },
            "conciliacao": {
                "itens": total,
                "conciliados": len(conciliados),
                "resolvidos": len(resolvidos),
                "excecoes": len(excecoes),
                "taxa_exata_pct": taxa_exata,
                "taxa_automatica_pct": taxa_auto,
                "taxa_com_pendencias_pct": taxa_com_pendencias,
                "valor_conciliado": float(valor_conciliado),
                "valor_resolvido": float(valor_resolvido),
                "valor_em_aberto": float(valor_em_aberto),
                "valor_a_recuperar": float(valor_a_recuperar),
                "valor_excecoes": float(valor_excecoes),
                "pendencias": {
                    "quantidade": len(abertos),
                    "valor": float(q2(sum(abs(i.impacto) for i in abertos))),
                    "vencidas": len([i for i in abertos if i.data and i.data <= DATA_CORTE]),
                },
                "em_transito": {
                    "quantidade": len(transito),
                    "valor": float(q2(sum(i.valor_esperado for i in transito))),
                },
                "residuo": {"itens": len(residuos), "valor": float(valor_residuo)},
                "divergencias": len(divergencias),
                "divergencias_classificadas": len(divergencias) - len(sem_explicacao),
                "sem_explicacao": len(sem_explicacao),
                "valor_divergencias": float(valor_divergencias),
                "taxa_classificada_pct": taxa_classificada,
                "taxa_fechamento_pct": taxa_fechamento,
                "valor_a_devolver": float(q2(sum(abs(i.impacto) for i in divergencias
                                                  if i.sentido == "a_devolver"))),
                "valor_a_cobrar": float(q2(sum(abs(i.impacto) for i in divergencias
                                                if i.sentido == "a_cobrar"))),
                "valor_a_apurar": float(q2(sum(abs(i.impacto) for i in divergencias
                                                if i.sentido == "a_apurar"))),
            },
            "cobertura": cobertura,
            "por_fase": por_fase,
            "por_meio": meios,
            "por_adquirente": por_adquirente,
            "por_bandeira": por_bandeira,
            "por_banco": por_banco,
            "funil": funil,
            "excecoes_por_tipo": excecoes_por_tipo,
            "divergencias": {
                "itens": len(divergencias),
                "valor": float(valor_divergencias),
                "classificadas": len(divergencias) - len(sem_explicacao),
                "sem_explicacao": len(sem_explicacao),
                "por_categoria": por_categoria,
                "por_sentido": por_sentido,
                "itens_detalhe": divergencias_detalhe,
            },
            "resolucoes_por_tipo": resolucoes_por_tipo,
            "excecoes_destaque": excecoes_destaque,
            "serie_diaria": {
                "labels": [d.isoformat() for d in dias],
                "conciliado": [float(q2(conciliado_dia[d])) for d in dias],
                "resolvido": [float(q2(resolvido_dia[d])) for d in dias],
                "excecao": [float(q2(excecao_dia[d])) for d in dias],
                "taxa": taxa_dia,
            },
            "contas": {"ap": ap, "ar": ar, "aging": aging},
        }

    # --------------------------------------------------------------- gravação
    def gravar(self, resumo: dict) -> None:
        SAIDA.mkdir(exist_ok=True)
        campos = ["fase", "chave", "data", "referencia", "meio", "valor_esperado",
                  "valor_encontrado", "diferenca", "status", "tipo", "regra",
                  "impacto", "partes", "observacao"]
        with (SAIDA / "conciliacao.csv").open("w", encoding="utf-8", newline="") as arquivo:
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
                    "valor_encontrado": "" if item.valor_encontrado is None
                    else f"{item.valor_encontrado:.2f}",
                    "diferenca": f"{item.diferenca:.2f}" if item.valor_encontrado is not None else "",
                    "status": item.status,
                    "tipo": item.tipo,
                    "regra": item.regra,
                    "impacto": f"{item.impacto:.2f}",
                    "partes": "|".join(item.partes),
                    "observacao": item.observacao,
                })

        with (SAIDA / "excecoes.csv").open("w", encoding="utf-8", newline="") as arquivo:
            campos_excecao = ["categoria", "sentido", "tipo", "fase", "chave", "data",
                              "referencia", "valor_esperado", "valor_encontrado", "impacto",
                              "prioridade", "justificativa", "acao_sugerida", "regra", "observacao"]
            escritor = csv.DictWriter(arquivo, fieldnames=campos_excecao)
            escritor.writeheader()
            for item in sorted((i for i in self.itens if i.status == "excecao"),
                               key=lambda i: (-abs(i.impacto), i.tipo)):
                escritor.writerow({
                    "categoria": CATEGORIAS.get(item.categoria, {}).get("rotulo", item.categoria),
                    "sentido": SENTIDOS.get(item.sentido, item.sentido),
                    "tipo": item.tipo,
                    "fase": item.fase,
                    "chave": item.chave,
                    "data": item.data.isoformat() if item.data else "",
                    "referencia": item.referencia,
                    "valor_esperado": f"{item.valor_esperado:.2f}",
                    "valor_encontrado": "" if item.valor_encontrado is None
                    else f"{item.valor_encontrado:.2f}",
                    "impacto": f"{item.impacto:.2f}",
                    "prioridade": prioridade(item.tipo, item.impacto),
                    "justificativa": item.justificativa,
                    "acao_sugerida": EXCECOES.get(item.tipo, ""),
                    "regra": item.regra,
                    "observacao": item.observacao,
                })

        with (SAIDA / "resolucoes.csv").open("w", encoding="utf-8", newline="") as arquivo:
            campos_resolucao = ["tipo", "fase", "chave", "data", "valor_esperado",
                                "valor_encontrado", "regra", "partes", "observacao"]
            escritor = csv.DictWriter(arquivo, fieldnames=campos_resolucao)
            escritor.writeheader()
            for item in sorted((i for i in self.itens if i.status == "resolvido"),
                               key=lambda i: (i.fase, i.data or date.min)):
                escritor.writerow({
                    "tipo": item.tipo,
                    "fase": item.fase,
                    "chave": item.chave,
                    "data": item.data.isoformat() if item.data else "",
                    "valor_esperado": f"{item.valor_esperado:.2f}",
                    "valor_encontrado": "" if item.valor_encontrado is None
                    else f"{item.valor_encontrado:.2f}",
                    "regra": item.regra,
                    "partes": "|".join(item.partes),
                    "observacao": item.observacao,
                })

        with (SAIDA / "residuo.csv").open("w", encoding="utf-8", newline="") as arquivo:
            campos_residuo = ["fase", "chave", "data", "valor_esperado", "valor_encontrado",
                              "residuo", "regra"]
            escritor = csv.DictWriter(arquivo, fieldnames=campos_residuo)
            escritor.writeheader()
            for item in sorted((i for i in self.itens if i.status == "conciliado" and i.residuo),
                               key=lambda i: (i.fase, i.data or date.min)):
                escritor.writerow({
                    "fase": item.fase,
                    "chave": item.chave,
                    "data": item.data.isoformat() if item.data else "",
                    "valor_esperado": f"{item.valor_esperado:.2f}",
                    "valor_encontrado": f"{item.valor_encontrado:.2f}",
                    "residuo": f"{item.residuo:.2f}",
                    "regra": item.regra or "tolerancia_centavos",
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
    print(f"  resolvidos pelo motor  {inteiro(c['resolvidos'])}")
    print(f"  exceções               {inteiro(c['excecoes'])}")
    print(f"  taxa exata             {c['taxa_exata_pct']}%")
    print(f"  taxa automática        {c['taxa_automatica_pct']}%")
    print(f"  divergências           {inteiro(c['divergencias'])} "
          f"({brl(c['valor_divergencias'])})")
    print(f"  sem explicação         {inteiro(c['sem_explicacao'])}")
    print(f"  taxa de fechamento     {c['taxa_fechamento_pct']:.2f}%")
    print(f"  pendências em aberto   {inteiro(c['pendencias']['quantidade'])} "
          f"({brl(c['pendencias']['valor'])})")
    print(f"  em trânsito            {inteiro(c['em_transito']['quantidade'])} "
          f"({brl(c['em_transito']['valor'])})")
    print(f"  resíduo de centavos    {brl(c['residuo']['valor'])} em {c['residuo']['itens']} itens")
    print(f"  valor a recuperar      {brl(c['valor_a_recuperar'])}")
    print(f"  valor em aberto        {brl(c['valor_em_aberto'])}")
    print(f"  cobertura do extrato   {resumo['cobertura']['pct']}% "
          f"({resumo['cobertura']['classificados']}/{resumo['cobertura']['lancamentos']})")
    print("  divergências por categoria:")
    for linha in resumo["divergencias"]["por_categoria"]:
        print(f"    {linha['rotulo']:<28} {linha['itens']:>3}   {brl(linha['valor']):>14}"
              f"   {linha['sentido_rotulo']}")
    print("  exceções por tipo:")
    for linha in resumo["excecoes_por_tipo"]:
        print(f"    {linha['tipo']:<26} {linha['quantidade']:>3}   {brl(linha['valor']):>14}")
    print("  resolvidas pelo motor:")
    for linha in resumo["resolucoes_por_tipo"]:
        print(f"    {linha['tipo']:<26} {linha['quantidade']:>3}   {brl(linha['valor']):>14}")


if __name__ == "__main__":
    main()
