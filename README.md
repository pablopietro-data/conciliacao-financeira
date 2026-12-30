# Conciliação Financeira

**Motor de conciliação de meios de pagamento e de contas a pagar/receber: cruza venda, arquivo do acquirer e extrato bancário, aponta o que não fechou e mede a taxa de conciliação automática.**

Dashboard: **https://pablopietro-data.github.io/conciliacao-financeira/**

![Dashboard de conciliação](preview.png)

## O problema

Quem vende por Pix, cartão e boleto fecha o caixa com três fontes que nunca batem de primeira: o sistema de vendas, o arquivo do acquirer e o extrato bancário. No meio do caminho aparece MDR cobrado fora do contrato, lote que não caiu, valor capturado diferente, estorno sem débito, pagamento que saiu sem título e título baixado sem crédito.

Na planilha isso vira conferência manual linha a linha, e o erro que passa no dia 3 aparece no fechamento do mês.

## O que o motor faz

- Conciliação em três vias: venda no sistema, transação no arquivo do acquirer e crédito no extrato, lote por lote.
- Confere MDR contra o contrato em cada modalidade: Pix, débito, crédito à vista, parcelado e boleto com taxa fixa.
- Trata o que dá trabalho de verdade: repasse em lote, D+1 e D+30, diferença de centavos, duplicidade, chargeback e repasse em trânsito.
- Concilia contas a pagar e a receber contra o extrato, incluindo pagamento em lote que cobre vários títulos.
- Gera relatório de exceções com impacto, prioridade e ação sugerida, além do resumo que alimenta o dashboard.

## Resultado da execução

Período de 01/10/2026 a 28/12/2026, com 3.281 vendas, 844 lotes de repasse, 998 lançamentos no extrato, 210 títulos a pagar e 260 a receber.

| Fase | Itens | Exceções | Conciliação automática |
| --- | ---: | ---: | ---: |
| Venda x acquirer | 3.290 | 46 | 98,6% |
| Repasse x extrato | 680 | 14 | 97,9% |
| Chargeback | 6 | 5 | 16,7% |
| Contas a pagar | 149 | 18 | 87,9% |
| Contas a receber | 193 | 23 | 88,1% |
| **Total** | **4.318** | **106** | **97,5%** |

O que ficou aberto:

| Métrica | Valor |
| --- | ---: |
| Valor a recuperar (MDR acima do contrato, divergências, baixas parciais) | R$ 7.252,19 |
| Valor em aberto (repasse não identificado, título vencido, baixa sem extrato) | R$ 102.326,62 |
| Repasses em trânsito, com data prevista depois do corte | R$ 114.250,93 em 166 lotes |

MDR médio efetivo por meio: Pix 1,00%, cartão de crédito 3,22%, cartão parcelado 4,36%, cartão de débito 1,49%, boleto 0,54%.

## As exceções que o motor separa

| Tipo | Casos | Valor | O que é |
| --- | ---: | ---: | --- |
| `TITULO_VENCIDO` | 22 | R$ 46.064,00 | título em aberto depois do vencimento, dos dois lados |
| `REPASSE_SEM_ORIGEM` | 2 | R$ 17.679,70 | crédito de repasse no extrato sem lote no arquivo do acquirer |
| `RECEBIMENTO_SEM_TITULO` | 6 | R$ 17.447,90 | dinheiro entrou e não existe título a receber para dar baixa |
| `REPASSE_NAO_IDENTIFICADO` | 7 | R$ 8.631,22 | lote vencido sem crédito correspondente no extrato |
| `PAGAMENTO_SEM_TITULO` | 2 | R$ 5.125,35 | débito no extrato sem título a pagar |
| `BAIXA_PARCIAL` | 5 | R$ 4.820,28 | título recebido só em parte, saldo ainda em aberto |
| `PAGAMENTO_SEM_EXTRATO` | 3 | R$ 3.754,66 | título marcado como pago sem débito no extrato: risco de pagar duas vezes |
| `RECEBIMENTO_SEM_EXTRATO` | 2 | R$ 2.091,12 | título baixado sem crédito no extrato |
| `VENDA_SEM_TRANSACAO` | 12 | R$ 1.532,67 | venda aprovada que o acquirer não processou |
| `ESTORNO_NAO_REPASSADO` | 5 | R$ 963,54 | chargeback registrado no acquirer sem débito compensado |
| `TRANSACAO_SEM_VENDA` | 9 | R$ 883,57 | transação no acquirer sem venda no sistema |
| `DUPLICIDADE` | 3 | R$ 746,69 | a mesma venda processada duas vezes |
| `VALOR_DIVERGENTE` | 14 | R$ 379,85 | valor capturado diferente do valor da venda |
| `LOTE_DIVERGENTE` | 1 | R$ 187,40 | pagamento em lote saiu por valor diferente da soma dos títulos |
| `MDR_DIVERGENTE` | 8 | R$ 109,54 | MDR cobrado acima da taxa do contrato |
| `REPASSE_VALOR_DIVERGENTE` | 5 | R$ 44,89 | lote caiu com valor diferente do esperado |

Cada linha do `out/excecoes.csv` traz a chave do item, o valor esperado, o valor encontrado, o impacto no caixa, a prioridade e a ação que o analista toma.

## Como rodar

```bash
python3 src/generate_data.py     # cria as bases sintéticas em data/
python3 src/reconcile.py         # concilia e grava out/conciliacao.csv, out/excecoes.csv e out/resumo.json
python3 src/build_dashboard.py   # monta o index.html a partir do resumo
```

Sem dependências: só a biblioteca padrão do Python 3.10 ou mais novo. Nada de `pip install`.

Testes:

```bash
python3 -m unittest discover -s tests
```

Os testes conferem que o motor encontra todos os defeitos plantados na geração, que a soma de cada lote fecha com as transações, que o saldo do extrato fecha e que nenhuma divergência abaixo da tolerância virou exceção.

## Estrutura

```
.
├── data/                        # bases sintéticas, versionadas para o resultado ser reproduzível
│   ├── vendas_operadora.csv
│   ├── transacoes_acquirer.csv
│   ├── lotes_repasse.csv
│   ├── extrato_bancario.csv
│   ├── contas_pagar.csv
│   ├── contas_receber.csv
│   └── defeitos_plantados.json
├── src/
│   ├── generate_data.py         # gera as bases com seed fixa
│   ├── reconcile.py             # motor de conciliação e regras
│   ├── build_dashboard.py       # monta o index.html
│   └── dashboard_template.html  # template do dashboard
├── out/
│   ├── conciliacao.csv          # um item por objeto conciliado
│   ├── excecoes.csv             # só o que não fechou
│   └── resumo.json              # números do dashboard
├── tests/test_reconcile.py
├── assets/chart.umd.min.js      # Chart.js local, sem CDN
├── preview.png
└── index.html                   # dashboard
```

## Regras de conciliação

Todas as regras e tolerâncias estão no topo de `src/reconcile.py`, em constantes nomeadas, para não ficarem espalhadas pelo código.

| Etapa | Chave | Tolerância | Vira exceção quando |
| --- | --- | --- | --- |
| Venda x acquirer | `id_venda` | R$ 0,02 | falta transação, sobra transação, valor diferente, transação repetida |
| MDR | taxa do contrato por modalidade | R$ 0,02 | taxa cobrada diferente da contratada |
| Repasse x extrato | número do lote no documento do lançamento | R$ 0,05 na primeira passada, até 2% na segunda | lote sem crédito, crédito com valor diferente, crédito sem lote |
| Chargeback | NSU original | R$ 0,05 | estorno sem débito compensado no extrato |
| Contas a pagar | `id_titulo` ou número do lote de pagamento | R$ 0,01, janela de 3 dias antes a 6 depois | pago sem débito, débito sem título, lote com valor diferente |
| Contas a receber | `id_titulo` | R$ 0,01, mesma janela | recebido sem crédito, crédito sem título, baixa parcial |

## Dados sintéticos

Nenhum dado real de empresa ou de pessoa está neste repositório. As bases são geradas por `src/generate_data.py`, com seed fixa (`20261229`), e a mesma execução produz exatamente os mesmos arquivos.

O gerador planta defeitos de propósito, do jeito que eles aparecem na operação: venda que o acquirer não processou, captura com valor diferente, MDR com a taxa de outra modalidade, duplicidade, chargeback sem débito, lote que não caiu, repasse a menor, crédito sem origem, título pago sem débito, pagamento sem título, baixa parcial e título vencido. Cada defeito fica registrado em `data/defeitos_plantados.json`, que é o que os testes usam como gabarito.

O extrato também tem ruído de extrato de verdade: tarifa de pacote de serviços, IOF e rendimento de aplicação, que não fazem parte da conciliação e não podem virar exceção.

## Decisões de projeto

**Decimal em todo valor monetário.** Float em conciliação gera diferença de centavo que ninguém consegue explicar depois, e a tolerância de R$ 0,02 deixa de significar alguma coisa.

**Tolerância explícita por etapa.** É o primeiro número que se discute com o time financeiro. Deixar isso enterrado no código é o caminho para a conciliação virar discussão.

**Duas passadas no repasse.** Primeiro casa valor exato, depois valor até 2% diferente. Sem a segunda passada, repasse que caiu a menor vira "não caiu", e o analista cobra do acquirer um dinheiro que já está na conta.

**Trânsito não é exceção.** Venda no crédito feita em dezembro cai em janeiro. Se isso entrar na fila de exceções, a fila nasce com centenas de falso positivo e o analista perde a confiança na lista.

**Chave por documento, com fallback por valor e data.** Extrato real não traz o número do lote em todo lançamento: parte vem como "PAGAMENTO CARTAO", parte como "REPASSE LOTE-...". O motor tenta o documento, depois o valor dentro de uma janela de dias.

**Sem dependências.** O motor roda com o Python que já está na máquina. Para um script que precisa rodar no fechamento, isso vale mais do que a conveniência de uma biblioteca.

## Limitações

- Bases sintéticas. Não é integração com acquirer, banco ou ERP real.
- Parcelado é tratado como repasse único em D+30. Na prática o acquirer repassa parcela por parcela.
- Não trata antecipação de recebíveis, que muda data e valor do repasse.
- Conciliação de título é 1:1, ou 1:N no lote de pagamento. Não faz matching combinatório de N recibos para N títulos.
- Feriados: o cálculo de dia útil considera só sábado e domingo, sem calendário bancário.
- Sem carga incremental: o motor processa o período inteiro a cada execução.

## Próximos passos

- Leitores de arquivo real: CNAB 240, OFX e CSV de adquirente.
- Matching N:N nos recebimentos, para o caso de um depósito que cobre vários títulos.
- Alerta quando a taxa de conciliação do dia cai abaixo de um piso.
- Carga incremental por data de corte, em vez de reprocessar o período inteiro.
