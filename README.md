# Conciliação Financeira

**Motor de conciliação de meios de pagamento e de contas a pagar/receber: cruza venda, arquivo do acquirer e extrato bancário, fecha sozinho o que a planilha não fecha, aponta o que sobrou e mede a taxa de conciliação automática.**

Dashboard: **https://pablopietro-data.github.io/conciliacao-financeira/**

![Dashboard de conciliação](preview.png)

## O problema

Quem vende por Pix, cartão e boleto fecha o caixa com três fontes que nunca batem de primeira: o sistema de vendas, o arquivo do acquirer e o extrato bancário. No meio do caminho aparece MDR cobrado fora do contrato, lote que não caiu, valor capturado diferente, estorno sem débito, pagamento que saiu sem título e título baixado sem crédito.

Na planilha isso vira conferência manual linha a linha, e o erro que passa no dia 3 aparece no fechamento do mês.

## O que o motor faz

- Conciliação em três vias: venda no sistema, transação no arquivo do acquirer e crédito no extrato, lote por lote.
- Confere MDR contra o contrato em cada modalidade: Pix, débito, crédito à vista, parcelado e boleto com taxa fixa.
- Fecha sozinho os casos que não são 1:1: um Pix que quita vários títulos do mesmo cliente, um título recebido em duas parcelas, vários lotes do mesmo dia creditados num lançamento só, um lote que caiu em duas partes e o chargeback descontado dentro do repasse.
- Trata o que dá trabalho de verdade: repasse em lote, D+1 e D+30, diferença de centavos, duplicidade, chargeback e repasse em trânsito.
- Concilia contas a pagar e a receber contra o extrato, incluindo pagamento em lote que cobre vários títulos.
- Fecha cada item em um estado explícito: conciliado, resolvido pelo motor, exceção, pendência de prazo ou em trânsito.
- Gera relatório de exceções com impacto, prioridade e ação sugerida, a lista de resoluções automáticas com a regra que fechou cada uma, o extrato de resíduo de centavo e o resumo que alimenta o dashboard.

## Resultado da execução

Período de 01/10/2026 a 28/12/2026, com 3.281 vendas, 844 lotes de repasse, 978 lançamentos no extrato, 210 títulos a pagar e 260 a receber.

| Indicador | Valor |
| --- | ---: |
| Itens conciliáveis | 4.293 |
| Conciliados (casamento exato) | 4.145 |
| Resolvidos pelo motor | 67 |
| Exceções abertas | 81 |
| **Taxa de conciliação automática** | **98,1%** |
| Taxa de casamento exato | 96,6% |
| Cobertura do extrato (lançamentos classificados) | 100,0% (978 de 978) |
| Resíduo de centavo registrado | R$ 0,25 em 16 itens |
| Valor a recuperar | R$ 4.447,16 |
| Valor em aberto | R$ 59.440,51 |
| Pendências de prazo em aberto | 131 títulos, R$ 261.283,25 (22 vencidos) |
| Repasses em trânsito, com data depois do corte | R$ 114.512,58 em 167 itens |

Por fase:

| Fase | Itens | Exatos | Resolvidos | Exceções | Conciliação automática |
| --- | ---: | ---: | ---: | ---: | ---: |
| Venda x acquirer | 3.290 | 3.238 | 6 | 46 | 98,6% |
| Repasse x extrato | 680 | 633 | 33 | 14 | 97,9% |
| Chargeback | 5 | 1 | 2 | 2 | 60,0% |
| Contas a pagar | 135 | 129 | 0 | 6 | 95,6% |
| Contas a receber | 183 | 144 | 26 | 13 | 92,9% |
| **Total** | **4.293** | **4.145** | **67** | **81** | **98,1%** |

O caminho do dinheiro no período:

| Etapa | Valor |
| --- | ---: |
| Vendas brutas | R$ 489.061,63 |
| MDR cobrado (2,26% do bruto) | -R$ 11.037,12 |
| Líquido a receber | R$ 478.024,51 |
| Repasses conciliados | R$ 344.593,26 |
| Diferenças de repasse em aberto | -R$ 9.155,64 |
| **Caixa explicado pelo extrato** | **R$ 335.437,62** |

MDR médio efetivo por meio: Pix 1,00%, cartão de crédito 3,22%, cartão parcelado 4,36%, cartão de débito 1,49%, boleto taxa fixa de R$ 2,49 por título.

## O que o motor fecha sozinho

São os casos em que a chave 1:1 não existe, mas a soma fecha. Cada um sai em `out/resolucoes.csv` com a regra que o fechou.

| Resolução | Casos | Valor | O que é |
| --- | ---: | ---: | --- |
| `RECEBIMENTO_AGRUPADO` | 21 | R$ 29.896,79 | um crédito quitou 2 ou 3 títulos do mesmo cliente |
| `REPASSE_CONSOLIDADO` | 26 | R$ 14.402,03 | um crédito cobre vários lotes do mesmo dia |
| `RECEBIMENTO_FRACIONADO` | 5 | R$ 6.872,30 | título recebido em duas parcelas que somam o valor |
| `REPASSE_FRACIONADO` | 5 | R$ 2.738,99 | lote creditado em duas partes |
| `MDR_A_FAVOR` | 6 | R$ 2.087,81 | taxa cobrada abaixo do contrato: nada a cobrar |
| `REPASSE_COM_CHARGEBACK` | 2 | R$ 1.083,35 | crédito do lote veio menor exatamente pelo chargeback |
| `CHARGEBACK_DEDUZIDO` | 2 | R$ 716,49 | chargeback descontado no repasse, sem débito separado |

## As exceções que o motor separa

| Tipo | Casos | Valor | O que é |
| --- | ---: | ---: | --- |
| `REPASSE_SEM_ORIGEM` | 2 | R$ 15.004,85 | crédito de repasse no extrato sem lote no arquivo do acquirer |
| `RECEBIMENTO_SEM_TITULO` | 6 | R$ 12.620,39 | dinheiro entrou e não existe título a receber para dar baixa |
| `PAGAMENTO_SEM_EXTRATO` | 3 | R$ 12.378,17 | título marcado como pago sem débito no extrato: risco de pagar duas vezes |
| `REPASSE_NAO_IDENTIFICADO` | 7 | R$ 9.087,06 | lote vencido sem crédito correspondente no extrato |
| `PAGAMENTO_SEM_TITULO` | 2 | R$ 6.910,70 | débito no extrato sem título a pagar |
| `BAIXA_PARCIAL` | 5 | R$ 2.621,88 | título recebido só em parte, saldo ainda em aberto |
| `RECEBIMENTO_SEM_EXTRATO` | 2 | R$ 1.906,67 | título baixado sem crédito no extrato |
| `VENDA_SEM_TRANSACAO` | 12 | R$ 1.532,67 | venda aprovada que o acquirer não processou |
| `TRANSACAO_SEM_VENDA` | 9 | R$ 926,44 | transação no acquirer sem venda no sistema |
| `DUPLICIDADE` | 3 | R$ 746,69 | a mesma venda processada duas vezes |
| `ESTORNO_NAO_REPASSADO` | 2 | R$ 518,07 | chargeback registrado no acquirer sem débito compensado |
| `VALOR_DIVERGENTE` | 14 | R$ 195,00 | valor capturado diferente do valor da venda |
| `LOTE_DIVERGENTE` | 1 | R$ 187,40 | pagamento em lote saiu por valor diferente da soma dos títulos |
| `MDR_DIVERGENTE` | 8 | R$ 109,54 | MDR cobrado acima da taxa do contrato |
| `REPASSE_VALOR_DIVERGENTE` | 5 | R$ 68,58 | lote caiu com valor diferente do esperado |

Cada linha do `out/excecoes.csv` traz a chave do item, o valor esperado, o valor encontrado, o impacto no caixa, a prioridade e a ação que o analista toma.

## Todo centavo tem dono

Duas coisas fazem o fechamento não deixar buraco:

- **Cobertura do extrato.** Todo lançamento termina classificado: conciliado, em exceção ou fora do escopo (tarifa de pacote, IOF e rendimento). O resumo publica a conta; lançamento sem classificação é falha do motor, e o teste falha se aparecer um.
- **Extrato de resíduo.** Toda diferença absorvida pela tolerância fica em `out/residuo.csv` com chave, valor esperado, valor encontrado e a regra. No período são R$ 0,25 em 16 itens: pouco, mas com nome e origem, não perdido no arredondamento.

## Como rodar

```bash
python3 src/generate_data.py     # cria as bases sintéticas em data/
python3 src/reconcile.py         # concilia e grava out/conciliacao.csv, excecoes.csv, resolucoes.csv, residuo.csv e resumo.json
python3 src/build_dashboard.py   # monta o index.html a partir do resumo
```

Sem dependências: só a biblioteca padrão do Python 3.10 ou mais novo. Nada de `pip install`.

Testes:

```bash
python3 -m unittest discover -s tests
```

Os testes conferem que o motor encontra todos os 162 defeitos plantados na geração, no estado certo (exceção ou resolvido), que nenhum lançamento do extrato fica sem classificação, que nenhuma divergência abaixo da tolerância virou exceção, que a soma de cada lote fecha com as transações, que o saldo do extrato fecha e que o resíduo de centavo registrado bate com o resumo.

## Checagem visual antes de publicar

Dashboard quebrado no celular passa despercebido: rótulo de data amontoado no eixo, tabela que estoura a tela, texto cortado. O repositório tem um validador que renderiza o `index.html` no Chrome em várias larguras e falha quando encontra esse tipo de erro.

```bash
python3 tools/visual_check.py                          # 390, 768 e 1280 px
python3 tools/visual_check.py --widths 360,390,768,1280,1440
python3 tools/visual_check.py --screenshots out/visual  # salva um print por largura
python3 tools/visual_check.py --url https://pablopietro-data.github.io/conciliacao-financeira/
```

O que ele acusa: rolagem lateral, elemento vazando da viewport, texto cortado, rótulo de eixo sobreposto ou maior que a área do gráfico, canvas estreito demais e texto abaixo de 10 px. Sai com código 1 quando encontra erro, então serve de portão em pipeline.

O mesmo validador roda no GitHub Actions a cada push (`.github/workflows/visual-check.yml`) e guarda os prints como artefato. O script é o mesmo nos outros projetos do perfil: `pix-em-numeros`, `focus-em-numeros` e `flamengo-em-numeros`.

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
│   ├── conciliacao.csv          # um item por objeto conciliado, com estado e regra
│   ├── excecoes.csv             # só o que não fechou, com impacto e ação
│   ├── resolucoes.csv           # o que o motor fechou sozinho, com a regra
│   ├── residuo.csv              # diferença de centavo absorvida pela tolerância
│   └── resumo.json              # números do dashboard
├── tools/visual_check.py        # validador de layout em várias larguras
├── tests/test_reconcile.py
├── assets/chart.umd.min.js      # Chart.js local, sem CDN
├── preview.png
└── index.html                   # dashboard
```

## Regras de conciliação

Todas as regras e tolerâncias estão no topo de `src/reconcile.py`, em constantes nomeadas, para não ficarem espalhadas pelo código.

| Etapa | Chave | Tolerância | Vira exceção quando | O motor fecha sozinho quando |
| --- | --- | --- | --- | --- |
| Venda x acquirer | `id_venda` | R$ 0,02 | falta transação, sobra transação, valor diferente, captura repetida sem estorno | diferença dentro de 2 centavos (vai para o resíduo) |
| MDR | taxa do contrato por modalidade | R$ 0,02 | taxa cobrada acima do contrato | taxa cobrada abaixo do contrato |
| Repasse x extrato | número do lote no documento | R$ 0,05, e até 2% na segunda passada | lote sem crédito, crédito com valor diferente, crédito sem lote | crédito consolidado, lote em partes, crédito líquido de chargeback |
| Chargeback | NSU original | R$ 0,05 | estorno sem débito e sem dedução no repasse | chargeback descontado dentro do repasse |
| Contas a pagar | `id_titulo` ou número do lote | R$ 0,01, janela de 3 dias antes a 6 depois | pago sem débito, débito sem título, lote com valor diferente | um débito pagando vários títulos do mesmo fornecedor |
| Contas a receber | `id_titulo` | R$ 0,01, mesma janela | recebido sem crédito, crédito sem título, baixa parcial | crédito que quita vários títulos, título recebido em partes |

## Dados sintéticos

Nenhum dado real de empresa ou de pessoa está neste repositório. As bases são geradas por `src/generate_data.py`, com seed fixa (`20261229`), e a mesma execução produz exatamente os mesmos arquivos.

O gerador planta defeitos de propósito, do jeito que eles aparecem na operação: venda que o acquirer não processou, captura com valor diferente, MDR com a taxa de outra modalidade, duplicidade, chargeback sem débito, lote que não caiu, repasse a menor, crédito sem origem, título pago sem débito, pagamento sem título, baixa parcial e título vencido. Também planta os casos que o motor tem que resolver sozinho: crédito agrupado, título em partes, lote consolidado, lote fracionado, chargeback deduzido, MDR a favor e ajuste de centavo. Cada defeito fica registrado em `data/defeitos_plantados.json`, com a fase e o desfecho esperado, que é o que os testes usam como gabarito.

O extrato também tem ruído de extrato de verdade: tarifa de pacote de serviços, IOF e rendimento de aplicação, que não fazem parte da conciliação e não podem virar exceção.

## Decisões de projeto

**Decimal em todo valor monetário.** Float em conciliação gera diferença de centavo que ninguém consegue explicar depois, e a tolerância de R$ 0,02 deixa de significar alguma coisa.

**Cinco estados, não dois.** Um item não é só conciliado ou exceção. Título vencido é pendência de prazo, repasse com data depois do corte é trânsito, e o que o motor fechou sozinho é resolução. Misturar os quatro na mesma pilha de exceção é o caminho para o analista desconfiar da lista.

**Toda resolução tem regra registrada.** Fechar sozinho sem dizer como é o mesmo que esconder. `out/resolucoes.csv` guarda a regra e as partes que compuseram a soma, e o teste recusa resolução sem regra.

**Busca de subconjunto limitada.** O casamento N:N é uma busca em profundidade com poda por valor decrescente e teto de nós visitados. Resolve o caso real, que é 2 ou 3 itens, sem virar problema de performance no fechamento.

**Duas passadas no repasse.** Primeiro casa valor exato, depois valor até 2% diferente. Sem a segunda passada, repasse que caiu a menor vira "não caiu", e o analista cobra do acquirer um dinheiro que já está na conta.

**Trânsito não é exceção.** Venda no crédito feita em dezembro cai em janeiro. Se isso entrar na fila de exceções, a fila nasce com centenas de falso positivo.

**Chave por documento, com fallback por valor e data.** Extrato real não traz o número do lote em todo lançamento: parte vem como "PAGAMENTO CARTAO", parte como "REPASSE LOTE-...". O motor tenta o documento, depois o valor dentro de uma janela de dias.

**Sem dependências.** O motor roda com o Python que já está na máquina. Para um script que precisa rodar no fechamento, isso vale mais do que a conveniência de uma biblioteca.

## Limitações

- Bases sintéticas. Não é integração com acquirer, banco ou ERP real.
- Parcelado é tratado como repasse único em D+30. Na prática o acquirer repassa parcela por parcela.
- Não trata antecipação de recebíveis, que muda data e valor do repasse.
- O casamento N:N vai até 4 itens de cada lado, que é o que aparece na prática; combinações maiores ficam para a conferência manual.
- Feriados: o cálculo de dia útil considera só sábado e domingo, sem calendário bancário.
- Sem carga incremental: o motor processa o período inteiro a cada execução.

## Próximos passos

- Leitores de arquivo real: CNAB 240, OFX e CSV de adquirente.
- Carga incremental por data de corte, em vez de reprocessar o período inteiro.
- Alerta quando a taxa de conciliação do dia cai abaixo de um piso.
- Conciliação de antecipação de recebíveis, com o valor e a data que o contrato de antecipação define.
