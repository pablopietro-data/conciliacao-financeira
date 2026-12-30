"""Gera as bases sintéticas do projeto de conciliação.

Nada aqui é dado real. Vendas, transações do acquirer, extrato bancário e
títulos a pagar/receber são inventados por este script, com seed fixa: rodar de
novo produz exatamente os mesmos arquivos.

Os defeitos plantados de propósito (venda que o acquirer não processou, taxa
cobrada acima do contrato, repasse que não caiu, título pago sem débito no
extrato, etc.) ficam registrados em data/defeitos_plantados.json. É esse arquivo
que os testes usam para conferir se o motor encontra tudo o que foi plantado.

Uso: python src/generate_data.py
"""

from __future__ import annotations

import csv
import json
import random
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DADOS = RAIZ / "data"

SEED = 20261229
INICIO = date(2026, 10, 1)
FIM = date(2026, 12, 28)
SALDO_INICIAL = Decimal("184320.55")

CENTAVO = Decimal("0.01")
JANELA_DEDUCAO = 5  # dias em que um chargeback pode aparecer descontado do repasse

ESTABELECIMENTOS = [
    ("Loja Centro", "12.345.678/0001-10"),
    ("Loja Shopping", "12.345.678/0002-01"),
    ("Loja Online", "12.345.678/0003-92"),
]

# cada adquirente negocia taxa e prazo próprios; o lojista convive com os três
ACQUIRERS = {
    "Getnet": {
        "peso": 0.45,
        "mdr": {"pix": Decimal("0.0099"), "cartao_credito": Decimal("0.0319"),
                "cartao_parcelado": Decimal("0.0429"), "cartao_debito": Decimal("0.0149"),
                "boleto": Decimal("0")},
        "prazo": {"pix": 0, "cartao_credito": 30, "cartao_parcelado": 30, "cartao_debito": 1,
                  "boleto": 1},
    },
    "Rede": {
        "peso": 0.33,
        "mdr": {"pix": Decimal("0.0129"), "cartao_credito": Decimal("0.0349"),
                "cartao_parcelado": Decimal("0.0469"), "cartao_debito": Decimal("0.0169"),
                "boleto": Decimal("0")},
        "prazo": {"pix": 0, "cartao_credito": 30, "cartao_parcelado": 30, "cartao_debito": 1,
                  "boleto": 1},
    },
    "Cielo": {
        "peso": 0.22,
        "mdr": {"pix": Decimal("0.0119"), "cartao_credito": Decimal("0.0339"),
                "cartao_parcelado": Decimal("0.0449"), "cartao_debito": Decimal("0.0159"),
                "boleto": Decimal("0")},
        "prazo": {"pix": 1, "cartao_credito": 30, "cartao_parcelado": 30, "cartao_debito": 2,
                  "boleto": 1},
    },
}
ADQUIRENTES = list(ACQUIRERS)

# bandeira só existe em cartão: Pix e boleto não têm
BANDEIRAS = ["visa", "master", "elo", "amex"]
PESO_BANDEIRA = [0.48, 0.34, 0.13, 0.05]

# conta de liquidação por loja e adquirente: cinco bancos no total
BANCO_POR_LOJA_ADQUIRENTE = {
    ("Loja Centro", "Getnet"): "Itaú",
    ("Loja Centro", "Rede"): "Caixa",
    ("Loja Centro", "Cielo"): "Itaú",
    ("Loja Shopping", "Getnet"): "Bradesco",
    ("Loja Shopping", "Rede"): "BTG Pactual",
    ("Loja Shopping", "Cielo"): "Bradesco",
    ("Loja Online", "Getnet"): "Banco do Brasil",
    ("Loja Online", "Rede"): "Banco do Brasil",
    ("Loja Online", "Cielo"): "Caixa",
}
BANCO_PRINCIPAL = "Itaú"

# meio, peso na quantidade de vendas
MIX_MEIOS = [
    ("pix", 0.42),
    ("cartao_credito", 0.35),
    ("cartao_debito", 0.20),
    ("boleto", 0.03),
]

FEE_FIXO_BOLETO = Decimal("2.49")

CODIGO_ADQUIRENTE = {"Getnet": "GN", "Rede": "RD", "Cielo": "CL"}

CODIGO_MODALIDADE = {
    "pix": "PX",
    "cartao_credito": "CR",
    "cartao_parcelado": "CP",
    "cartao_debito": "DB",
    "boleto": "BL",
}

# parâmetros da log-normal de ticket, por meio
TICKET = {
    "pix": (4.6, 0.62),
    "cartao_credito": (5.05, 0.70),
    "cartao_debito": (4.25, 0.55),
    "boleto": (5.95, 0.55),
}

FORNECEDORES = [
    ("Distribuidora Norte Ltda", "04.881.223/0001-45"),
    ("Transportadora Rota Sul", "08.112.994/0001-02"),
    ("Aluguel Loja Shopping", "33.905.120/0001-88"),
    ("Companhia de Energia", "07.442.010/0001-31"),
    ("Sistema de gestão", "19.774.882/0001-09"),
    ("Contabilidade Almeida", "12.008.334/0001-77"),
    ("Material de escritório", "26.551.004/0001-12"),
    ("Manutenção de loja", "40.220.119/0001-56"),
    ("Agência de marketing", "15.332.887/0001-40"),
    ("Embalagens Bom Pack", "09.874.556/0001-23"),
]

DESCRICAO_REPASSE_GENERICA = {
    "pix": "CREDITO PIX",
    "cartao_credito": "PAGAMENTO CARTAO",
    "cartao_parcelado": "PAGAMENTO CARTAO",
    "cartao_debito": "PAGAMENTO CARTAO",
    "boleto": "PAGAMENTO BOLETO",
}


def q2(valor) -> Decimal:
    return Decimal(valor).quantize(CENTAVO, rounding=ROUND_HALF_UP)


def q4(valor) -> Decimal:
    return Decimal(valor).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def dia_util_seguinte(d: date, dias: int) -> date:
    """Soma dias úteis (sábado e domingo não contam)."""
    atual = d
    restantes = dias
    while restantes > 0:
        atual += timedelta(days=1)
        if atual.weekday() < 5:
            restantes -= 1
    return atual


def escolher(rnd: random.Random, opcoes):
    sorteio = rnd.random()
    acumulado = 0.0
    for item, peso in opcoes:
        acumulado += peso
        if sorteio <= acumulado:
            return item
    return opcoes[-1][0]


def ticket(rnd: random.Random, meio: str) -> Decimal:
    mu, sigma = TICKET[meio]
    valor = rnd.lognormvariate(mu, sigma)
    valor = max(8.0, min(valor, 24000.0))
    return q2(valor)


def gerar_vendas(rnd: random.Random) -> list[dict]:
    vendas = []
    sequencia = 0
    dia = INICIO
    fator_semana = [0.92, 0.96, 1.00, 1.06, 1.28, 1.42, 0.38]  # seg ... dom
    while dia <= FIM:
        base = 34 * fator_semana[dia.weekday()]
        if dia.month == 12:
            base *= 1 + 0.55 * (dia.day - 1) / 27  # ramp do Natal
        quantidade = max(0, int(round(rnd.gauss(base, base * 0.12))))
        for _ in range(quantidade):
            sequencia += 1
            estabelecimento, cnpj = ESTABELECIMENTOS[rnd.choices(
                range(len(ESTABELECIMENTOS)), weights=[0.34, 0.31, 0.35])[0]][:2]
            meio = escolher(rnd, MIX_MEIOS)
            parcelas = 1
            if meio == "cartao_credito":
                parcelas = rnd.choices([1, 2, 3, 4, 6], weights=[0.62, 0.14, 0.10, 0.08, 0.06])[0]
            vendas.append({
                "id_venda": f"V{dia:%Y%m%d}-{sequencia:04d}",
                "data_venda": dia,
                "hora": f"{rnd.randint(9, 20):02d}:{rnd.randint(0, 59):02d}",
                "estabelecimento": estabelecimento,
                "cnpj": cnpj,
                "meio": meio,
                "parcelas": parcelas,
                "valor_bruto": ticket(rnd, meio),
                "status": "aprovada",
            })
        dia += timedelta(days=1)
    return vendas


def modalidade_de(venda: dict) -> str:
    if venda["meio"] == "cartao_credito" and venda["parcelas"] > 1:
        return "cartao_parcelado"
    return venda["meio"]


def gerar_transacoes(rnd: random.Random, vendas: list[dict]) -> tuple[list[dict], list[dict]]:
    transacoes = []
    defeitos = []
    indice_estab = {nome: i for i, (nome, _cnpj) in enumerate(ESTABELECIMENTOS)}

    # sorteia quais vendas vão virar defeito antes de montar a base
    sorteadas = rnd.sample(vendas, len(vendas))
    sem_transacao = sorteadas[:12]
    valor_divergente = sorteadas[12:26]
    ja_marcadas = {v["id_venda"] for v in sem_transacao + valor_divergente}
    elegiveis_mdr = [v for v in sorteadas if v["valor_bruto"] >= Decimal("380")
                     and v["meio"] in ("pix", "cartao_debito", "cartao_credito")
                     and v["id_venda"] not in ja_marcadas]
    mdr_errado = elegiveis_mdr[:8]
    usados = {v["id_venda"] for v in sem_transacao + valor_divergente + mdr_errado}
    duplicadas = [v for v in sorteadas if v["id_venda"] not in usados][:3]
    ids_sem_transacao = {v["id_venda"] for v in sem_transacao}
    ids_valor_divergente = {v["id_venda"] for v in valor_divergente}
    ids_mdr_errado = {v["id_venda"] for v in mdr_errado}
    ids_duplicadas = {v["id_venda"] for v in duplicadas}

    # dois cenários que o motor tem que fechar sozinho: taxa cobrada abaixo do
    # contrato e arredondamento de centavo na captura
    reservados = usados | ids_duplicadas
    mdr_a_favor = [v for v in sorteadas if v["id_venda"] not in reservados
                   and v["meio"] in ("pix", "cartao_debito", "cartao_credito")
                   and v["valor_bruto"] >= Decimal("300")][:6]
    reservados |= {v["id_venda"] for v in mdr_a_favor}
    centavos = [v for v in sorteadas if v["id_venda"] not in reservados][:16]
    ids_mdr_a_favor = {v["id_venda"] for v in mdr_a_favor}
    ids_centavos = {v["id_venda"] for v in centavos}

    for venda in vendas:
        if venda["id_venda"] in ids_sem_transacao:
            defeitos.append({
                "tipo": "VENDA_SEM_TRANSACAO",
                "chave": venda["id_venda"],
                "detalhe": "venda aprovada no sistema, sem transação no arquivo do acquirer",
            })
            continue

        modalidade = modalidade_de(venda)
        adquirente = rnd.choices(ADQUIRENTES, weights=[ACQUIRERS[a]["peso"] for a in ADQUIRENTES])[0]
        valor_bruto = venda["valor_bruto"]
        if venda["id_venda"] in ids_valor_divergente:
            ajuste = rnd.choice([Decimal("-18.50"), Decimal("-0.90"), Decimal("24.00"),
                                 Decimal("-112.00"), Decimal("0.75"), Decimal("-3.20"),
                                 Decimal("-45.90"), Decimal("6.40")])
            # a captura não pode virar negativa: venda de R$ 12 não vira -R$ 100
            if valor_bruto + ajuste <= Decimal("1.00"):
                ajuste = -ajuste
            valor_bruto = q2(valor_bruto + ajuste)
            defeitos.append({
                "tipo": "VALOR_DIVERGENTE",
                "chave": venda["id_venda"],
                "detalhe": f"venda {venda['valor_bruto']} x captura {valor_bruto} no acquirer",
            })

        if modalidade == "boleto":
            mdr_pct = Decimal("0")
            mdr_fee = FEE_FIXO_BOLETO
        else:
            mdr_pct = ACQUIRERS[adquirente]["mdr"][modalidade]
            mdr_fee = q2(valor_bruto * mdr_pct)

        if venda["id_venda"] in ids_mdr_errado:
            # acquirer aplicou a taxa de outra modalidade (parcelado em venda à vista, por exemplo)
            # a taxa que aparece é a de outro adquirente: é assim que o erro chega
            outro = [a for a in ADQUIRENTES if a != adquirente][0]
            taxa_errada = ACQUIRERS[outro]["mdr"][modalidade] + Decimal("0.0060")
            mdr_pct = taxa_errada
            mdr_fee = q2(valor_bruto * mdr_pct)
            defeitos.append({
                "tipo": "MDR_DIVERGENTE",
                "chave": venda["id_venda"],
                "detalhe": f"MDR aplicado {mdr_pct:.2%} na modalidade {modalidade}",
            })

        if venda["id_venda"] in ids_mdr_a_favor:
            # acquirer cobrou 0,20 ponto percentual abaixo do contrato: não há o que
            # cobrar, mas a diferença tem que aparecer no extrato da conciliação
            mdr_pct = q4(ACQUIRERS[adquirente]["mdr"][modalidade] - Decimal("0.0020"))
            mdr_fee = q2(valor_bruto * mdr_pct)
            defeitos.append({
                "tipo": "MDR_A_FAVOR",
                "esperado": "resolvido",
                "chave": venda["id_venda"],
                "detalhe": f"MDR aplicado {mdr_pct:.2%} contra {ACQUIRERS[adquirente]['mdr'][modalidade]:.2%} do contrato",
            })

        if venda["id_venda"] in ids_centavos:
            # arredondamento de centavo entre a venda e a captura: abaixo da tolerância
            ajuste = rnd.choice([Decimal("0.01"), Decimal("-0.01"),
                                 Decimal("0.02"), Decimal("-0.02")])
            valor_bruto = q2(valor_bruto + ajuste)
            mdr_fee = FEE_FIXO_BOLETO if modalidade == "boleto" else q2(valor_bruto * mdr_pct)
            defeitos.append({
                "tipo": "AJUSTE_CENTAVOS",
                "esperado": "conciliado",
                "chave": venda["id_venda"],
                "detalhe": f"captura {valor_bruto} contra venda {venda['valor_bruto']}",
            })

        data_prevista = dia_util_seguinte(venda["data_venda"],
                                          ACQUIRERS[adquirente]["prazo"][venda["meio"]])
        lote = (f"LOTE-{data_prevista:%Y%m%d}-{indice_estab[venda['estabelecimento']] + 1:02d}"
                f"{CODIGO_MODALIDADE[modalidade]}{CODIGO_ADQUIRENTE[adquirente]}")

        transacoes.append({
            "nsu": f"{rnd.randint(100000000, 999999999)}",
            "id_venda": venda["id_venda"],
            "adquirente": adquirente,
            "estabelecimento": venda["estabelecimento"],
            "meio": venda["meio"],
            "modalidade": modalidade,
            "bandeira": "-" if modalidade in ("pix", "boleto")
            else rnd.choices(BANDEIRAS, weights=PESO_BANDEIRA)[0],
            "data_transacao": venda["data_venda"],
            "data_prevista": data_prevista,
            "valor_bruto": valor_bruto,
            "mdr_pct": mdr_pct,
            "mdr_fee": mdr_fee,
            "valor_liquido": q2(valor_bruto - mdr_fee),
            "parcelas": venda["parcelas"],
            "status": "aprovada",
            "lote": lote,
        })

        if venda["id_venda"] in ids_duplicadas:
            # a mesma venda aparece duas vezes no arquivo, com NSU diferente
            transacoes.append({
                **transacoes[-1],
                "nsu": f"{rnd.randint(100000000, 999999999)}",
            })
            defeitos.append({
                "tipo": "DUPLICIDADE",
                "chave": venda["id_venda"],
                "detalhe": "venda processada duas vezes pelo acquirer",
            })

    # transações que existem no acquirer e não existem no sistema de vendas
    for _ in range(9):
        dia = INICIO + timedelta(days=rnd.randint(0, (FIM - INICIO).days))
        estabelecimento = ESTABELECIMENTOS[rnd.randint(0, 2)][0]
        adquirente = rnd.choices(ADQUIRENTES, weights=[ACQUIRERS[a]["peso"] for a in ADQUIRENTES])[0]
        modalidade = rnd.choice(["cartao_credito", "cartao_debito", "pix"])
        meio = modalidade if modalidade != "cartao_parcelado" else "cartao_credito"
        valor_bruto = ticket(rnd, meio)
        mdr_pct = ACQUIRERS[adquirente]["mdr"][modalidade]
        mdr_fee = q2(valor_bruto * mdr_pct)
        data_prevista = dia_util_seguinte(dia, ACQUIRERS[adquirente]["prazo"][meio])
        lote = (f"LOTE-{data_prevista:%Y%m%d}-{indice_estab[estabelecimento] + 1:02d}"
                f"{CODIGO_MODALIDADE[modalidade]}{CODIGO_ADQUIRENTE[adquirente]}")
        chave = f"V{dia:%Y%m%d}-9{rnd.randint(100, 999)}"
        transacoes.append({
            "nsu": f"{rnd.randint(100000000, 999999999)}",
            "id_venda": chave,
            "adquirente": adquirente,
            "estabelecimento": estabelecimento,
            "meio": meio,
            "modalidade": modalidade,
            "bandeira": rnd.choices(BANDEIRAS, weights=PESO_BANDEIRA)[0],
            "data_transacao": dia,
            "data_prevista": data_prevista,
            "valor_bruto": valor_bruto,
            "mdr_pct": mdr_pct,
            "mdr_fee": mdr_fee,
            "valor_liquido": q2(valor_bruto - mdr_fee),
            "parcelas": 1,
            "status": "aprovada",
            "lote": lote,
        })
        defeitos.append({
            "tipo": "TRANSACAO_SEM_VENDA",
            "chave": chave,
            "detalhe": "transação no acquirer sem venda correspondente no sistema",
        })

    return transacoes, defeitos


def gerar_estornos(rnd: random.Random, transacoes: list[dict]) -> tuple[list[dict], list[dict]]:
    """Cria estornos (chargebacks) sobre transações já aprovadas.

    O estorno aparece no arquivo do acquirer como transação negativa, ligada
    ao NSU original, e deve ser compensado por um débito no extrato. Em cinco
    dos seis casos o débito não acontece.
    """
    candidatas = [t for t in transacoes
                  if t["status"] == "aprovada" and t["meio"] in ("cartao_credito", "cartao_debito")]
    escolhidas = rnd.sample(candidatas, 6)
    estornos = []
    defeitos = []
    for posicao, original in enumerate(escolhidas):
        dia = original["data_transacao"] + timedelta(days=rnd.randint(12, 40))
        if dia > FIM:
            dia = FIM - timedelta(days=rnd.randint(1, 5))
        data_prevista = dia_util_seguinte(dia, 1)
        lote = f"LOTE-{data_prevista:%Y%m%d}-EST"
        estornos.append({
            "nsu": f"{rnd.randint(100000000, 999999999)}",
            "id_venda": original["id_venda"],
            "adquirente": original["adquirente"],
            "estabelecimento": original["estabelecimento"],
            "meio": original["meio"],
            "modalidade": original["modalidade"],
            "bandeira": original["bandeira"],
            "data_transacao": dia,
            "data_prevista": data_prevista,
            "valor_bruto": -original["valor_bruto"],
            "mdr_pct": Decimal("0"),
            "mdr_fee": Decimal("0"),
            "valor_liquido": -original["valor_bruto"],
            "parcelas": original["parcelas"],
            "status": "estornada",
            "lote": lote,
            "nsu_original": original["nsu"],
        })
        original["status"] = "estornada"
    # até dois estornos dentro do corte podem ser descontados dentro do repasse;
    # quem não for deduzido vira exceção na hora de montar o extrato
    elegiveis = [e for posicao, e in enumerate(estornos)
                 if posicao >= 1 and e["data_prevista"] <= FIM]
    for estorno in elegiveis[:2]:
        estorno["candidato_deducao"] = True
    return estornos, defeitos


def montar_lotes(transacoes: list[dict]) -> dict[str, dict]:
    lotes: dict[str, dict] = {}
    for t in transacoes:
        if t["status"] == "estornada" or t["valor_bruto"] < 0:
            continue
        lote = lotes.setdefault(t["lote"], {
            "lote": t["lote"],
            "data_repasse": t["data_prevista"],
            "adquirente": t["adquirente"],
            "banco": BANCO_POR_LOJA_ADQUIRENTE[(t["estabelecimento"], t["adquirente"])],
            "estabelecimento": t["estabelecimento"],
            "modalidade": t["modalidade"],
            "valor_bruto": Decimal("0"),
            "mdr_fee": Decimal("0"),
            "valor_liquido": Decimal("0"),
            "transacoes": 0,
        })
        lote["valor_bruto"] += t["valor_bruto"]
        lote["mdr_fee"] += t["mdr_fee"]
        lote["valor_liquido"] += t["valor_liquido"]
        lote["transacoes"] += 1
    for lote in lotes.values():
        lote["valor_bruto"] = q2(lote["valor_bruto"])
        lote["mdr_fee"] = q2(lote["mdr_fee"])
        lote["valor_liquido"] = q2(lote["valor_liquido"])
    return lotes


def gerar_extrato_repasses(rnd: random.Random, lotes: dict[str, dict],
                           estornos: list[dict]) -> tuple[list[dict], list[dict]]:
    linhas = []
    defeitos = []
    # os defeitos de repasse caem em lotes de porte médio para cima: são os que doem
    chaves = [c for c in sorted(lotes, key=lambda c: -lotes[c]["valor_liquido"])[18:130]
              if lotes[c]["data_repasse"] <= FIM]
    rnd.shuffle(chaves)
    sem_credito = set(chaves[:7])
    divergentes = set(chaves[7:12])

    for chave in sorted(lotes):
        lote = lotes[chave]
        if lote["data_repasse"] > FIM:
            continue  # ainda em trânsito
        if chave in sem_credito:
            defeitos.append({
                "tipo": "REPASSE_NAO_IDENTIFICADO",
                "chave": chave,
                "detalhe": f"lote de {lote['data_repasse']} não apareceu no extrato",
            })
            continue
        valor = lote["valor_liquido"]
        if chave in divergentes:
            diferenca = -q2(valor * Decimal(f"{rnd.uniform(0.002, 0.012):.4f}"))
            valor = q2(valor + diferenca)
            defeitos.append({
                "tipo": "REPASSE_VALOR_DIVERGENTE",
                "chave": chave,
                "detalhe": f"extrato creditou {valor} para um lote de {lote['valor_liquido']}",
            })
        if rnd.random() < 0.72:
            descricao = f"REPASSE {chave}"
            documento = chave
        else:
            descricao = DESCRICAO_REPASSE_GENERICA[lote["modalidade"]]
            documento = ""
        linhas.append({
            "data": lote["data_repasse"],
            "descricao": descricao,
            "documento": documento,
            "tipo": "credito",
            "valor": valor,
        })

    # estornos compensados no extrato: só o primeiro caso vira débito
    for posicao, estorno in enumerate(estornos):
        if estorno["data_prevista"] > FIM:
            continue
        if posicao == 0:
            linhas.append({
                "data": estorno["data_prevista"],
                "descricao": f"ESTORNO CHARGEBACK NSU {estorno['nsu_original']}",
                "documento": estorno["nsu_original"],
                "tipo": "debito",
                "valor": abs(estorno["valor_bruto"]),
            })

    # dois créditos de repasse que não existem no arquivo do acquirer
    for _ in range(2):
        dia = INICIO + timedelta(days=rnd.randint(20, (FIM - INICIO).days))
        linhas.append({
            "data": dia,
            "descricao": "PAGAMENTO CARTAO",
            "documento": "",
            "tipo": "credito",
            "valor": q2(rnd.uniform(1800, 9400)),
        })
        defeitos.append({
            "tipo": "REPASSE_SEM_ORIGEM",
            "chave": f"extrato {dia}",
            "detalhe": "crédito de repasse no extrato sem lote correspondente",
        })

    # o acquirer consolida vários lotes do mesmo dia num crédito só, sem documento
    por_dia: dict[date, list[dict]] = {}
    for linha in linhas:
        if linha["tipo"] == "credito" and linha["documento"] \
                and linha["descricao"].startswith("REPASSE"):
            por_dia.setdefault(linha["data"], []).append(linha)
    grupos = [ls for ls in por_dia.values() if 2 <= len(ls) <= 3]
    rnd.shuffle(grupos)
    for grupo in grupos[:10]:
        total = q2(sum(l["valor"] for l in grupo))
        for linha in grupo:
            linhas[:] = [l for l in linhas if l is not linha]
            defeitos.append({
                "tipo": "REPASSE_CONSOLIDADO",
                "esperado": "resolvido",
                "chave": linha["documento"],
                "detalhe": f"{len(grupo)} lotes do dia {linha['data']} creditados num lançamento de {total}",
            })
        linhas.append({
            "data": grupo[0]["data"],
            "descricao": "PAGAMENTO CARTAO",
            "documento": "",
            "tipo": "credito",
            "valor": total,
        })

    # e um lote pode cair em duas partes
    individuais = [l for l in linhas
                   if l["tipo"] == "credito" and l["documento"]
                   and l["descricao"].startswith("REPASSE")]
    rnd.shuffle(individuais)
    for linha in individuais[:5]:
        primeira = q2(linha["valor"] * Decimal("0.6"))
        segunda = q2(linha["valor"] - primeira)
        lote = linha["documento"]
        dia = linha["data"]
        valor_lote = linha["valor"]
        linhas[:] = [l for l in linhas if l is not linha]
        for valor, atraso in ((primeira, 0), (segunda, rnd.randint(1, 2))):
            linhas.append({
                "data": dia + timedelta(days=atraso),
                "descricao": "PAGAMENTO CARTAO",
                "documento": "",
                "tipo": "credito",
                "valor": valor,
            })
        defeitos.append({
            "tipo": "REPASSE_FRACIONADO",
            "esperado": "resolvido",
            "chave": lote,
            "detalhe": f"lote de {valor_lote} creditado em duas partes",
        })

    # o acquirer desconta o chargeback do próprio repasse, sem lançamento separado
    usados_deducao: set[int] = set()
    deduzidos: set[str] = set()
    for estorno in [e for e in estornos if e.get("candidato_deducao")]:
        dia_estorno = estorno["data_prevista"]
        # o desconto só pode cair em crédito que traz o número do lote no documento:
        # é assim que a conciliação consegue ligar o lote ao crédito menor
        candidatas = [l for l in linhas
                      if l["tipo"] == "credito" and l["documento"] in lotes
                      and l["valor"] > abs(estorno["valor_bruto"])
                      and abs((l["data"] - dia_estorno).days) <= JANELA_DEDUCAO
                      and id(l) not in usados_deducao]
        if not candidatas:
            defeitos.append({
                "tipo": "ESTORNO_NAO_REPASSADO",
                "chave": estorno["id_venda"],
                "detalhe": "estorno registrado no acquirer sem débito correspondente no extrato",
            })
            continue
        candidatas.sort(key=lambda l: abs((l["data"] - dia_estorno).days))
        alvo = candidatas[0]
        deduzidos.add(estorno["id_venda"])
        defeitos.append({
            "tipo": "CHARGEBACK_DEDUZIDO",
            "esperado": "resolvido",
            "chave": estorno["id_venda"],
            "detalhe": "chargeback descontado dentro do repasse do lote, sem débito separado",
        })
        usados_deducao.add(id(alvo))
        alvo["valor"] = q2(alvo["valor"] - abs(estorno["valor_bruto"]))

    for posicao, estorno in enumerate(estornos):
        if posicao == 0 or estorno["data_prevista"] > FIM or estorno["id_venda"] in deduzidos:
            continue
        defeitos.append({
            "tipo": "ESTORNO_NAO_REPASSADO",
            "chave": estorno["id_venda"],
            "detalhe": "estorno registrado no acquirer sem débito correspondente no extrato",
        })


    return linhas, defeitos


def gerar_titulos_ap(rnd: random.Random) -> list[dict]:
    titulos = []
    for posicao in range(210):
        fornecedor, cnpj = FORNECEDORES[rnd.choices(range(len(FORNECEDORES)),
                                                    weights=[16, 14, 3, 6, 4, 3, 9, 8, 5, 12])[0]]
        emissao = INICIO - timedelta(days=rnd.randint(0, 20)) + timedelta(days=rnd.randint(0, 88))
        vencimento = emissao + timedelta(days=rnd.choice([7, 15, 21, 30, 30, 45]))
        valor = q2(rnd.lognormvariate(7.6, 0.75))
        valor = max(Decimal("120.00"), min(valor, Decimal("48000.00")))
        titulos.append({
            "id_titulo": f"AP-2026-{posicao + 1:04d}",
            "fornecedor": fornecedor,
            "documento_fornecedor": cnpj,
            "emissao": emissao,
            "vencimento": vencimento,
            "valor": valor,
            "status": "aberto",
            "data_pagamento": "",
            "lote_pagamento": "",
        })
    return titulos


def gerar_pagamentos_ap(rnd: random.Random, titulos: list[dict]) -> tuple[list[dict], list[dict]]:
    """Marca os títulos como pagos e devolve os débitos correspondentes no extrato."""
    linhas = []
    defeitos = []
    candidatos = [t for t in titulos if t["vencimento"] <= FIM]
    rnd.shuffle(candidatos)
    em_lote = candidatos[:30]
    individuais = candidatos[30:]
    abertos_vencidos = individuais[:12]
    sem_debito = individuais[12:15]
    pagos = individuais[15:]

    for titulo in abertos_vencidos:
        titulo["status"] = "aberto"  # vencido e não pago

    for titulo in em_lote:
        titulo["status"] = "pago"
        titulo["lote_pagamento"] = "4471"

    for titulo in sem_debito:
        titulo["status"] = "pago"
        titulo["data_pagamento"] = titulo["vencimento"] + timedelta(days=rnd.randint(0, 2))
        defeitos.append({
            "tipo": "PAGAMENTO_SEM_EXTRATO",
            "chave": titulo["id_titulo"],
            "detalhe": "título marcado como pago no ERP sem débito no extrato",
        })

    for titulo in pagos:
        titulo["status"] = "pago"
        data_pagamento = titulo["vencimento"] + timedelta(days=rnd.choice([-2, -1, 0, 0, 0, 1, 2, 4]))
        titulo["data_pagamento"] = data_pagamento
        if rnd.random() < 0.6:
            descricao = f"PAGTO {titulo['id_titulo']}"
            documento = titulo["id_titulo"]
        else:
            descricao = f"TED {titulo['fornecedor'].upper()}"
            documento = ""
        linhas.append({
            "data": data_pagamento,
            "descricao": descricao,
            "documento": documento,
            "tipo": "debito",
            "valor": titulo["valor"],
        })

    # pagamento em lote: um único débito para 30 títulos
    total_lote = q2(sum(t["valor"] for t in em_lote))
    data_lote = max(t["vencimento"] for t in em_lote)
    linhas.append({
        "data": data_lote,
        "descricao": "LOTE 4471 PAGAMENTO FORNECEDORES",
        "documento": "4471",
        "tipo": "debito",
        "valor": total_lote,
    })
    defeitos.append({
        "tipo": "LOTE_DIVERGENTE",
        "chave": "4471",
        "detalhe": f"lote de pagamento saiu com valor diferente da soma dos títulos ({total_lote})",
    })
    # o lote sai com 187,40 a mais do que a soma dos títulos
    linhas[-1]["valor"] = q2(total_lote + Decimal("187.40"))

    # dois débitos sem título correspondente
    for posicao in range(2):
        dia = INICIO + timedelta(days=rnd.randint(10, (FIM - INICIO).days))
        linhas.append({
            "data": dia,
            "descricao": f"TED FORNECEDOR NOVO {posicao + 1}",
            "documento": "",
            "tipo": "debito",
            "valor": q2(rnd.uniform(900, 7800)),
        })
        defeitos.append({
            "tipo": "PAGAMENTO_SEM_TITULO",
            "chave": f"extrato {dia}",
            "detalhe": "débito no extrato sem título a pagar correspondente",
        })

    return linhas, defeitos


def gerar_titulos_ar(rnd: random.Random) -> list[dict]:
    titulos = []
    for posicao in range(260):
        cliente = f"Cliente {rnd.randint(1, 180):03d}"
        emissao = INICIO - timedelta(days=rnd.randint(0, 15)) + timedelta(days=rnd.randint(0, 88))
        vencimento = emissao + timedelta(days=rnd.choice([15, 21, 30, 30, 45, 60]))
        valor = q2(rnd.lognormvariate(6.9, 0.8))
        valor = max(Decimal("80.00"), min(valor, Decimal("32000.00")))
        titulos.append({
            "id_titulo": f"AR-2026-{posicao + 1:04d}",
            "cliente": cliente,
            "emissao": emissao,
            "vencimento": vencimento,
            "valor": valor,
            "status": "aberto",
            "data_recebimento": "",
            "valor_recebido": "",
        })
    return titulos


def gerar_recebimentos_ar(rnd: random.Random, titulos: list[dict]) -> tuple[list[dict], list[dict]]:
    linhas = []
    defeitos = []
    candidatos = [t for t in titulos if t["vencimento"] <= FIM]
    rnd.shuffle(candidatos)
    vencidos = candidatos[:10]
    sem_credito = candidatos[10:12]
    parciais = candidatos[12:17]
    recebidos = candidatos[17:]
    credito_de: dict[str, dict] = {}

    for titulo in vencidos:
        titulo["status"] = "aberto"

    for titulo in sem_credito:
        titulo["status"] = "recebido"
        titulo["data_recebimento"] = titulo["vencimento"] + timedelta(days=1)
        titulo["valor_recebido"] = titulo["valor"]
        defeitos.append({
            "tipo": "RECEBIMENTO_SEM_EXTRATO",
            "chave": titulo["id_titulo"],
            "detalhe": "título baixado no ERP sem crédito no extrato",
        })

    for titulo in parciais:
        recebido = q2(titulo["valor"] * Decimal("0.60"))
        titulo["status"] = "parcial"
        titulo["data_recebimento"] = titulo["vencimento"] + timedelta(days=1)
        titulo["valor_recebido"] = recebido
        linhas.append({
            "data": titulo["data_recebimento"],
            "descricao": f"RECEB {titulo['id_titulo']}",
            "documento": titulo["id_titulo"],
            "tipo": "credito",
            "valor": recebido,
        })
        defeitos.append({
            "tipo": "BAIXA_PARCIAL",
            "chave": titulo["id_titulo"],
            "detalhe": f"título de {titulo['valor']} recebido parcialmente ({recebido})",
        })

    for titulo in recebidos:
        titulo["status"] = "recebido"
        data_recebimento = titulo["vencimento"] + timedelta(days=rnd.choice([-1, 0, 0, 0, 1, 2, 6]))
        titulo["data_recebimento"] = data_recebimento
        titulo["valor_recebido"] = titulo["valor"]
        if rnd.random() < 0.6:
            descricao = f"RECEB {titulo['id_titulo']}"
            documento = titulo["id_titulo"]
        else:
            descricao = f"PIX RECEBIDO {titulo['cliente'].upper()}"
            documento = ""
        linhas.append({
            "data": data_recebimento,
            "descricao": descricao,
            "documento": documento,
            "tipo": "credito",
            "valor": titulo["valor"],
        })
        credito_de[titulo["id_titulo"]] = linhas[-1]

    # um Pix só pode quitar vários títulos do mesmo cliente: o extrato traz um
    # crédito somado, sem documento, e o motor tem que abrir o grupo
    por_cliente: dict[str, list[dict]] = {}
    for titulo in recebidos:
        por_cliente.setdefault(titulo["cliente"], []).append(titulo)
    grupos = [ts for ts in por_cliente.values() if 2 <= len(ts) <= 3]
    rnd.shuffle(grupos)
    for grupo in grupos[:9]:
        total = q2(sum(t["valor"] for t in grupo))
        dia = max(t["data_recebimento"] for t in grupo)
        for titulo in grupo:
            linha = credito_de.pop(titulo["id_titulo"], None)
            linhas[:] = [l for l in linhas if l is not linha]
            defeitos.append({
                "tipo": "RECEBIMENTO_AGRUPADO",
                "esperado": "resolvido",
                "chave": titulo["id_titulo"],
                "detalhe": f"{len(grupo)} títulos do cliente quitados num crédito único de {total}",
            })
        linhas.append({
            "data": dia,
            "descricao": f"PIX RECEBIDO {grupo[0]['cliente'].upper()}",
            "documento": "",
            "tipo": "credito",
            "valor": total,
        })

    # e um título pode ser pago em duas vezes: dois créditos somam o valor do título
    restantes = [t for t in recebidos if t["id_titulo"] in credito_de]
    for titulo in restantes[:5]:
        linha = credito_de.pop(titulo["id_titulo"], None)
        linhas[:] = [l for l in linhas if l is not linha]
        primeira = q2(titulo["valor"] * Decimal("0.55"))
        segunda = q2(titulo["valor"] - primeira)
        dia = titulo["data_recebimento"]
        if isinstance(dia, str):
            dia = date.fromisoformat(dia)
        for valor, atraso in ((primeira, 0), (segunda, rnd.randint(1, 4))):
            linhas.append({
                "data": dia + timedelta(days=atraso),
                "descricao": f"PIX RECEBIDO {titulo['cliente'].upper()}",
                "documento": "",
                "tipo": "credito",
                "valor": valor,
            })
        defeitos.append({
            "tipo": "RECEBIMENTO_FRACIONADO",
            "esperado": "resolvido",
            "chave": titulo["id_titulo"],
            "detalhe": f"título de {titulo['valor']} recebido em duas parcelas",
        })

    # seis créditos sem título correspondente
    for posicao in range(6):
        dia = INICIO + timedelta(days=rnd.randint(5, (FIM - INICIO).days))
        linhas.append({
            "data": dia,
            "descricao": f"PIX RECEBIDO CLIENTE {rnd.randint(181, 320):03d}",
            "documento": "",
            "tipo": "credito",
            "valor": q2(rnd.uniform(150, 5200)),
        })
        defeitos.append({
            "tipo": "RECEBIMENTO_SEM_TITULO",
            "chave": f"extrato {dia}",
            "detalhe": "crédito no extrato sem título a receber correspondente",
        })

    return linhas, defeitos


def gerar_ruido(rnd: random.Random) -> list[dict]:
    """Lançamentos que não fazem parte da conciliação, só para o extrato parecer extrato."""
    linhas = []
    for mes in (10, 11, 12):
        linhas.append({
            "data": date(2026, mes, 5),
            "descricao": "TARIFA PACOTE DE SERVICOS",
            "documento": "",
            "tipo": "debito",
            "valor": Decimal("129.90"),
        })
    for mes in (10, 11, 12):
        linhas.append({
            "data": date(2026, mes, 28),
            "descricao": "RENDIMENTO APLICACAO AUTOMATICA",
            "documento": "",
            "tipo": "credito",
            "valor": q2(rnd.uniform(380, 1150)),
        })
    for mes in (10, 11, 12):
        linhas.append({
            "data": date(2026, mes, 15),
            "descricao": "IOF SOBRE APLICACAO",
            "documento": "",
            "tipo": "debito",
            "valor": q2(rnd.uniform(12, 60)),
        })
    return linhas


def gravar_csv(nome: str, colunas: list[str], linhas: list[dict]) -> None:
    caminho = DADOS / nome
    with caminho.open("w", encoding="utf-8", newline="") as arquivo:
        escritor = csv.DictWriter(arquivo, fieldnames=colunas)
        escritor.writeheader()
        for linha in linhas:
            registro = {}
            for coluna in colunas:
                valor = linha.get(coluna, "")
                # a taxa contratada precisa de 4 casas: 0,99% não pode virar 0,01
                registro[coluna] = f"{valor:.4f}" if coluna == "mdr_pct" and isinstance(valor, Decimal) \
                    else formatar(valor)
            escritor.writerow(registro)
    print(f"  {nome}: {len(linhas)} linhas")


def formatar(valor):
    if isinstance(valor, Decimal):
        return f"{valor:.2f}"
    if isinstance(valor, date):
        return valor.isoformat()
    return valor


def main() -> None:
    DADOS.mkdir(exist_ok=True)
    rnd = random.Random(SEED)
    print("Gerando bases sintéticas")

    vendas = gerar_vendas(rnd)
    transacoes, defeitos_vendas = gerar_transacoes(rnd, vendas)
    estornos, defeitos_estornos = gerar_estornos(rnd, transacoes)
    transacoes.extend(estornos)
    lotes = montar_lotes(transacoes)
    extrato_repasse, defeitos_repasse = gerar_extrato_repasses(rnd, lotes, estornos)

    titulos_ap = gerar_titulos_ap(rnd)
    debitos_ap, defeitos_ap = gerar_pagamentos_ap(rnd, titulos_ap)
    titulos_ar = gerar_titulos_ar(rnd)
    creditos_ar, defeitos_ar = gerar_recebimentos_ar(rnd, titulos_ar)

    extrato = extrato_repasse + debitos_ap + creditos_ar + gerar_ruido(rnd)

    # cada lançamento pertence a uma conta: repasse cai na conta da loja,
    # pagamento e recebimento saem da conta principal
    banco_do_estorno = {e["nsu_original"]: BANCO_POR_LOJA_ADQUIRENTE[(e["estabelecimento"],
                                                                     e["adquirente"])]
                        for e in estornos}
    for linha in extrato:
        documento = linha.get("documento") or ""
        if documento in lotes:
            linha["banco"] = lotes[documento]["banco"]
        elif linha["descricao"].startswith("ESTORNO"):
            nsu = documento or linha["descricao"].split()[-1]
            linha["banco"] = banco_do_estorno.get(nsu, BANCO_PRINCIPAL)
        else:
            linha["banco"] = BANCO_PRINCIPAL
    extrato.sort(key=lambda linha: (linha["data"], linha["descricao"]))
    saldo = SALDO_INICIAL
    for linha in extrato:
        saldo = q2(saldo + linha["valor"] if linha["tipo"] == "credito" else saldo - linha["valor"])
        linha["saldo"] = saldo

    gravar_csv("vendas_operadora.csv",
               ["id_venda", "data_venda", "hora", "estabelecimento", "cnpj", "meio",
                "parcelas", "valor_bruto", "status"], vendas)
    gravar_csv("transacoes_acquirer.csv",
               ["nsu", "id_venda", "adquirente", "estabelecimento", "meio", "modalidade", "bandeira",
                "data_transacao", "data_prevista", "valor_bruto", "mdr_pct", "mdr_fee",
                "valor_liquido", "parcelas", "status", "lote", "nsu_original"], transacoes)
    gravar_csv("lotes_repasse.csv",
               ["lote", "data_repasse", "adquirente", "banco", "estabelecimento", "modalidade", "transacoes",
                "valor_bruto", "mdr_fee", "valor_liquido"], sorted(
                   lotes.values(), key=lambda x: (x["data_repasse"], x["lote"])))
    gravar_csv("extrato_bancario.csv",
               ["data", "descricao", "documento", "banco", "tipo", "valor", "saldo"], extrato)
    gravar_csv("contas_pagar.csv",
               ["id_titulo", "fornecedor", "documento_fornecedor", "emissao", "vencimento",
                "valor", "status", "data_pagamento", "lote_pagamento"], titulos_ap)
    gravar_csv("contas_receber.csv",
               ["id_titulo", "cliente", "emissao", "vencimento", "valor", "status",
                "data_recebimento", "valor_recebido"], titulos_ar)

    defeitos = (defeitos_vendas + defeitos_estornos + defeitos_repasse
                + defeitos_ap + defeitos_ar)
    for defeito in defeitos:
        # o padrão é virar exceção; os cenários que o motor fecha sozinho dizem "resolvido"
        defeito.setdefault("esperado", "excecao")
    with (DADOS / "defeitos_plantados.json").open("w", encoding="utf-8") as arquivo:
        json.dump({
            "seed": SEED,
            "periodo": {"inicio": INICIO.isoformat(), "fim": FIM.isoformat()},
            "defeitos": defeitos,
        }, arquivo, ensure_ascii=False, indent=2, default=str)

    por_tipo: dict[str, int] = {}
    for defeito in defeitos:
        por_tipo[defeito["tipo"]] = por_tipo.get(defeito["tipo"], 0) + 1
    print(f"  defeitos plantados: {len(defeitos)}")
    for tipo, quantidade in sorted(por_tipo.items()):
        print(f"    {tipo}: {quantidade}")
    print(f"  extrato: {len(extrato)} lançamentos · saldo final R$ {saldo:,.2f}".replace(",", "X")
          .replace(".", ",").replace("X", "."))


if __name__ == "__main__":
    main()
