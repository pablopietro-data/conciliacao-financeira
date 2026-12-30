# Conciliador

**Motor de conciliação de meios de pagamento e de contas a pagar/receber: cruza venda, arquivo do acquirer e extrato bancário, fecha sozinho o que a planilha não fecha, classifica o que sobrou e mede as duas taxas: a de casamento automático e a de fechamento.**

Dashboard: **https://pablopietro-data.github.io/conciliador/**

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
- Classifica o que sobra: toda divergência sai com categoria, sentido e a justificativa com o número que a sustenta, em vez de chegar ao analista como "não bateu".
- Gera relatório de divergências com categoria, sentido, justificativa, impacto e ação sugerida, a lista de resoluções automáticas com a regra que fechou cada uma, o extrato de resíduo de centavo e o resumo que alimenta o dashboard.

## Adquirentes, bandeiras e bancos

O lojista não vende por um adquirente só, e cada contrato tem a sua taxa:

| Adquirente | Pix | Crédito | Parcelado | Débito | Liquidação |
| --- | ---: | ---: | ---: | ---: | --- |
| Getnet | 0,99% | 3,19% | 4,29% | 1,49% | Pix D+0, débito D+1 |
| Rede | 1,29% | 3,49% | 4,69% | 1,69% | Pix D+0, débito D+1 |
| Cielo | 1,19% | 3,39% | 4,49% | 1,59% | Pix D+1, débito D+2 |

Bandeira existe em cartão (Visa, Mastercard, Elo e Amex); Pix e boleto não têm. O lote de repasse carrega o adquirente e a conta de liquidação, e o extrato carrega o banco de cada lançamento: Itaú, Bradesco, Banco do Brasil, Caixa e BTG Pactual, com a conta definida por loja e adquirente.

O dashboard tem um recorte por adquirente, bandeira e banco: escolhe a dimensão, escolhe o valor, e a taxa, as divergências e o MDR efetivo acompanham. É o que mostra, por exemplo, que a Rede cobra 2,52% no período contra 3,49% de contrato no crédito, ou que a conta do BTG fechou 100% no período.

## Resultado da execução

Período de 01/10/2026 a 28/12/2026, com 3.281 vendas, 1.623 lotes de repasse, 1.588 lançamentos no extrato, 210 títulos a pagar e 260 a receber, em três adquirentes (Getnet, Rede e Cielo), quatro bandeiras e cinco bancos.

| Indicador | Valor |
| --- | ---: |
| Itens conciliáveis | 4.903 |
| Conciliados (casamento exato) | 4.755 |
| Resolvidos pelo motor | 66 |
| Divergências classificadas | 82 |
| **Taxa de fechamento** | **100,0%** |
| Taxa de conciliação automática (casados + resolvidos) | 98,3% |
| Taxa de casamento exato | 97,0% |
| Itens sem explicação | 0 |
| Cobertura do extrato (lançamentos classificados) | 100,0% (1.588 de 1.588) |
| Resíduo de centavo registrado | R$ 0,24 em 16 itens |
| Valor das divergências | R$ 61.228,44 |
| A recuperar | R$ 9.123,57 em 17 itens |
| A devolver | R$ 32.235,45 em 25 itens |
| A cobrar | R$ 9.965,04 em 35 itens |
| A apurar | R$ 9.904,38 em 5 itens |
| Pendências de prazo em aberto | 145 títulos, R$ 288.523,30 (22 vencidos) |
| Repasses em trânsito, com data depois do corte | R$ 115.720,41 em 322 itens |

Por fase:

| Fase | Itens | Exatos | Resolvidos | Divergências | Automática | Fechamento |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Venda x acquirer | 3.290 | 3.238 | 6 | 46 | 98,6% | 100,0% |
| Repasse x extrato | 1.303 | 1.256 | 33 | 14 | 98,9% | 100,0% |
| Chargeback | 6 | 1 | 2 | 3 | 50,0% | 100,0% |
| Contas a pagar | 135 | 129 | 0 | 6 | 95,6% | 100,0% |
| Contas a receber | 169 | 131 | 25 | 13 | 92,3% | 100,0% |
| **Total** | **4.903** | **4.755** | **66** | **82** | **98,3%** | **100,0%** |

Fechamento = casados + resolvidos + divergências classificadas. A diferença entre a coluna
automática e o fechamento é exatamente o que antes chegava ao analista como "não bateu".

O caminho do dinheiro no período:

| Etapa | Valor |
| --- | ---: |
| Vendas brutas | R$ 489.061,63 |
| MDR cobrado (2,37% do bruto) | -R$ 11.614,98 |
| Líquido a receber | R$ 477.446,65 |
| Repasses conciliados | R$ 350.132,27 |
| Diferenças de repasse em aberto | -R$ 6.874,03 |
| **Caixa explicado pelo extrato** | **R$ 343.258,24** |

Por adquirente:

| Adquirente | Transações | Valor bruto | MDR efetivo | Itens | Divergências | Conciliação automática |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Getnet | 1.412 | R$ 209.156 | 2,27% | 1.913 | 24 | 98,7% |
| Rede | 1.147 | R$ 172.287 | 2,52% | 1.630 | 13 | 99,2% |
| Cielo | 722 | R$ 107.931 | 2,34% | 1.042 | 12 | 98,8% |

Por bandeira e por banco liquidante:

| Bandeira | Transações | Conciliação automática |
| --- | ---: | ---: |
| Visa | 900 | 99,1% |
| Mastercard | 569 | 97,5% |
| Elo | 235 | 96,6% |
| Amex | 87 | 97,7% |

| Banco | Lançamentos | Itens | Conciliação automática |
| --- | ---: | ---: | ---: |
| Itaú | 888 | 406 | 99,3% |
| Banco do Brasil | 201 | 319 | 98,1% |
| Caixa | 198 | 278 | 99,6% |
| Bradesco | 194 | 271 | 98,9% |
| BTG Pactual | 107 | 157 | 100,0% |

## O que o motor fecha sozinho

São os casos em que a chave 1:1 não existe, mas a soma fecha. Cada um sai em `out/resolucoes.csv` com a regra que o fechou.

| Resolução | Casos | Valor | O que é |
| --- | ---: | ---: | --- |
| `RECEBIMENTO_AGRUPADO` | 20 | R$ 19.073,93 | um crédito quitou 2 ou 3 títulos do mesmo cliente |
| `REPASSE_CONSOLIDADO` | 26 | R$ 5.946,87 | um crédito cobre vários lotes do mesmo dia |
| `RECEBIMENTO_FRACIONADO` | 5 | R$ 5.127,93 | título recebido em duas parcelas que somam o valor |
| `MDR_A_FAVOR` | 6 | R$ 2.087,81 | taxa cobrada abaixo do contrato do adquirente |
| `REPASSE_FRACIONADO` | 5 | R$ 1.849,24 | lote creditado em duas partes |
| `REPASSE_COM_CHARGEBACK` | 2 | R$ 642,74 | crédito do lote veio menor exatamente pelo chargeback |
| `CHARGEBACK_DEDUZIDO` | 2 | R$ 399,96 | chargeback descontado no repasse, sem débito separado |

## As divergências que o motor classifica

O que não casa não vira "não bateu". Cada item que sobra sai da fila com **categoria** (o que a
diferença é), **sentido** (o que fazer com ela) e **justificativa** (o número que sustenta a
classificação). Item que chega sem categoria é falha do motor, e o teste quebra.

| Categoria | Itens | Valor | Sentido | O que é |
| --- | ---: | ---: | --- | --- |
| Resíduo de centavos | 16 | R$ 0,24 | absorvido | diferença de centavo dentro da tolerância, registrada em `out/residuo.csv` |
| Cobrança indevida | 14 | R$ 1.089,98 | a recuperar | adquirente cobrou acima do contrato, cobrou duas vezes ou não devolveu o estorno |
| Recebimento indevido | 25 | R$ 32.235,45 | a devolver | entrou dinheiro sem venda, sem lote ou sem título que o justifique |
| Recebimento não realizado | 37 | R$ 13.289,25 | a cobrar | o dinheiro era para ter entrado e não entrou, ou entrou a menor |
| Pagamento indevido | 6 | R$ 14.613,76 | a recuperar / a apurar | saiu dinheiro sem título, saiu a maior, ou o título foi baixado sem o débito |
| **Total das divergências** | **82** | **R$ 61.228,44** | | o resíduo de centavo já está dentro dos conciliados |

Cada uma das 82 divergências, por tipo, com a ação que o analista toma em cada caso:

| Tipo | Categoria | Casos | Valor | O que é |
| --- | --- | ---: | ---: | --- |
| `REPASSE_SEM_ORIGEM` | recebimento indevido | 2 | R$ 17.472,54 | crédito de repasse no extrato sem lote no arquivo do acquirer |
| `RECEBIMENTO_SEM_TITULO` | recebimento indevido | 6 | R$ 13.478,39 | dinheiro entrou e não existe título a receber para dar baixa |
| `PAGAMENTO_SEM_TITULO` | pagamento indevido | 2 | R$ 7.846,19 | débito no extrato sem título a pagar |
| `REPASSE_NAO_IDENTIFICADO` | recebimento não realizado | 7 | R$ 6.840,34 | lote vencido sem crédito correspondente no extrato |
| `PAGAMENTO_SEM_EXTRATO` | pagamento indevido | 3 | R$ 6.580,17 | título marcado como pago sem débito no extrato: risco de pagar duas vezes |
| `RECEBIMENTO_SEM_EXTRATO` | recebimento não realizado | 2 | R$ 3.324,21 | título baixado sem crédito no extrato |
| `VENDA_SEM_TRANSACAO` | recebimento não realizado | 12 | R$ 1.532,67 | venda aprovada que o adquirente não processou |
| `BAIXA_PARCIAL` | recebimento não realizado | 5 | R$ 1.372,34 | título recebido só em parte, saldo ainda em aberto |
| `TRANSACAO_SEM_VENDA` | recebimento indevido | 9 | R$ 1.041,07 | transação no acquirer sem venda no sistema |
| `DUPLICIDADE` | cobrança indevida | 3 | R$ 746,69 | a mesma venda processada duas vezes |
| `VALOR_DIVERGENTE` | recebimento indevido (a maior) / não realizado (a menor) | 14 | R$ 429,45 | valor capturado diferente do valor da venda |
| `ESTORNO_NAO_REPASSADO` | cobrança indevida | 3 | R$ 320,88 | chargeback registrado no acquirer sem débito compensado |
| `LOTE_DIVERGENTE` | pagamento indevido | 1 | R$ 187,40 | pagamento em lote saiu por valor diferente da soma dos títulos |
| `REPASSE_VALOR_DIVERGENTE` | recebimento não realizado | 5 | R$ 33,69 | lote caiu com valor diferente do esperado |
| `MDR_DIVERGENTE` | cobrança indevida | 8 | R$ 22,41 | MDR cobrado acima da taxa do contrato do adquirente |

Cada linha do `out/excecoes.csv` traz a categoria, o sentido, a justificativa com os números, o
valor esperado, o valor encontrado, o impacto no caixa e a ação sugerida. O dashboard mostra a
mesma fila, filtrável por categoria.

### Por que a taxa sobe sem esconder nada

A conciliação automática não mudou: continua 98,3% dos itens casando sozinhos. O que mudou é que os
1,7% que sobravam deixaram de chegar como uma lista de "não bateu" e passaram a chegar com
diagnóstico. Nenhum defeito plantado foi absorvido como resíduo de centavo para o número subir: o
teste recusa item com impacto acima de R$ 0,05 na categoria de resíduo, e os 162 defeitos do
gabarito continuam sendo encontrados no estado esperado.

O que a classificação acrescenta é trabalho que o analista faria de novo: um MDR cobrado a 4,09%
contra 3,19% de contrato chega como "R$ 4,93 a recuperar na Getnet", não como "MDR divergente". Um
crédito de repasse sem lote chega como "R$ 9.361,32 em 22/12 sem lote no arquivo do adquirente:
recebimento sem lastro".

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

A camada de divergências tem teste próprio, porque é ela que sustenta o número de fechamento: toda exceção precisa sair com categoria, sentido e justificativa com valor; nenhum defeito plantado pode aparecer como resíduo de centavo; o valor capturado acima do vendido tem que cair em recebimento indevido e abaixo em recebimento não realizado; a soma das categorias tem que fechar com o total de divergências; e a taxa de fechamento tem que ficar em pelo menos 99,91% com zero itens sem explicação.

## Checagem visual antes de publicar

Dashboard quebrado no celular passa despercebido: rótulo de data amontoado no eixo, tabela que estoura a tela, texto cortado. O repositório tem um validador que renderiza o `index.html` no Chrome em várias larguras e falha quando encontra esse tipo de erro.

```bash
python3 tools/visual_check.py                          # 390, 768 e 1280 px
python3 tools/visual_check.py --widths 360,390,768,1280,1440
python3 tools/visual_check.py --screenshots out/visual  # salva um print por largura
python3 tools/visual_check.py --url https://pablopietro-data.github.io/conciliador/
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
│   ├── excecoes.csv             # divergências classificadas: categoria, sentido, justificativa e ação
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

**Divergência classificada não é exceção sem nome.** Achar a diferença é metade do trabalho; a outra metade é dizer o que ela é. Por isso todo item que não casa sai com categoria, sentido e justificativa montada com os números do próprio item: o analista abre a fila sabendo o que cobrar, de quem e quanto. Se um tipo novo de divergência aparecer e não tiver categoria, ele sai como "sem explicação" e o teste quebra, em vez de entrar calado na categoria errada.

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
- A classificação é por regra, não por modelo: tipo de divergência mais o sinal do dinheiro. Caso que não caia em nenhuma das categorias aparece como "sem explicação" na fila, e é assim que ele deve aparecer.

## Próximos passos

- Leitores de arquivo real: CNAB 240, OFX e CSV de adquirente.
- Carga incremental por data de corte, em vez de reprocessar o período inteiro.
- Alerta quando a taxa de conciliação do dia cai abaixo de um piso.
- Conciliação de antecipação de recebíveis, com o valor e a data que o contrato de antecipação define.
