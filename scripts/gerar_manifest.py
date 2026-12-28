#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gerar_manifest.py
Escreve data/manifest.json — o catálogo legível por máquina de tudo o que este
repositório publica.

PARA QUE SERVE
--------------
Resolve quatro problemas de uma vez:

  1. Descoberta. Quem chega ao repositório não tem como enumerar os datasets
     sem abrir a pasta data/. Quatro deles — incluindo os 127 MB de
     producao-entsoe, o maior do repositório — não estão documentados em lado
     nenhum.
  2. Estado. O status.html lê este ficheiro para dizer se algum dataset parou
     de actualizar. Um fetch, em vez de doze.
  3. Divergência. O README e o index.html são catálogos paralelos mantidos à
     mão, e já divergiram. Passam a poder ser gerados daqui.
  4. Agregadores. Com um export DCAT por cima, entra em dados.gov.pt e no
     European Data Portal sem trabalho extra.

COMO ESTÁ ORGANIZADO
--------------------
Metade declarativa, metade inspeccionada.

O REGISTO abaixo tem o que não se infere do disco: título, descrição, cadência
prometida, tolerância de atraso, avisos. É conhecimento, e vive aqui.

O resto — período coberto, última data real, contagem de linhas e ficheiros,
tamanho, colunas — é lido dos ficheiros em cada corrida, para não haver dois
sítios a dizer coisas diferentes.

A ÚLTIMA DATA REAL
------------------
O campo mais importante, e o mais fácil de errar. O omie_dados_atuais.csv vai
até 01/01/2027, mas 111 desses dias são estimativas dos futuros OMIP. Um
catálogo ingénuo diria que o OMIE está actualizado até 2027 — e o status.html
mostraria "OK" para sempre, mesmo com o pipeline parado há um mês.

Por isso cada entrada declara COMO se determina a sua última data real, e o
OMIE usa a Data_Valores_OMIE, nunca o máximo do ficheiro.

A RESOLUÇÃO NATIVA
------------------
O segundo campo mais fácil de errar, pela razão oposta: não se erra, ignora-se.
Todos os ficheiros OMIE têm 96 linhas por dia desde 2010, mas o MIBEL só casa
por quartos de hora desde 01/10/2025 — antes disso são 24 preços repetidos
quatro vezes. Nada no ficheiro o diz. Ver a secção 'Resolução nativa' abaixo.

OS ÍNDICES DAS PASTAS
---------------------
Escreve também um index.html em cada pasta de um dataset de vários ficheiros
(data/agregados/erc_omie/, data/erc/isp/, ...): o 'url' do manifesto aponta para
lá, e o GitHub Pages não lista pastas. Ver 'Índices das pastas' abaixo.

USO
---
  python gerar_manifest.py
  python gerar_manifest.py --verificar   # não escreve; sai !=0 se algo falta
"""

import argparse
import csv
import glob
import html
import json
import os
import re
import sys
from datetime import date, datetime, timezone

import pandas as pd

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
sys.path.insert(0, SCRIPT_DIR)

from gerar_records_omie import ultima_data_real_omie  # noqa: E402
DATA_DIR = os.path.join(ROOT_DIR, "data")
SAIDA = os.path.join(DATA_DIR, "manifest.json")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

BASE_URL = "https://dados.tiagofelicia.pt"

# ============================================================
# Registo — o que não se infere do disco
# ============================================================
# deteccao:
#   csv_col:<coluna>       última data da coluna (DD/MM/AAAA)
#   csv_col_iso:<coluna>   idem, em AAAA-MM-DD
#   omie_real              Data_Valores_OMIE (corta os futuros OMIP)
#   meta:<chave>           chave de um metadata.json na mesma pasta
#   meta_paises            metadata.json com um dicionário por país
#   glob_max               nome do ficheiro mais recente do padrão
#   estatico               não tem data (actualização manual/anual)

# NOTA: os ficheiros de data/simuladores/ (tarifários fixos, indexados e duais)
# NÃO constam deste catálogo de propósito. São fruto de pesquisa e agregação
# manual do autor, não de recolha automática de fonte pública, e não estão sob
# a CC BY 4.0 que cobre o resto do repositório — ver a nota de licença no
# README. Não os acrescentar aqui.
#
# O precos-horarios.csv também é reservado, mas fica no catálogo: é por ele que
# o status.html vigia se está em dia. Leva o campo 'licenca', que só existe nos
# datasets que não estão sob a licença geral do manifesto.
LICENCA_RESERVADA = "Todos os direitos reservados (© Tiago Felícia)"
LICENCA_RESERVADA_URL = BASE_URL + "/data/simuladores/LICENSE.md"

# ============================================================
# Resolução nativa
# ============================================================
# A resolução a que a FONTE publicou, que não é a mesma coisa que o número de
# linhas por dia do ficheiro.
#
# O omie_historico_2015.csv tem 96 linhas por dia, como o de 2026. Só que até
# 30/09/2025 o MIBEL casava por hora, e essas 96 linhas são 24 preços repetidos
# quatro vezes cada. Quem calcule uma média não nota diferença — replicar
# preserva o peso. Quem calcule dispersão dentro da hora, volatilidade, ou conte
# preços distintos, obtém zero artificial para quinze dos dezasseis anos da série
# e conclui que o mercado se tornou subitamente volátil em Outubro de 2025.
#
# Os períodos descrevem a FONTE ao longo do tempo, não a cobertura de cada
# ficheiro: um consumidor cruza-os com o período do dataset que tem à frente.
# 'de': None significa desde o início da série; 'ate': None, até hoje.
#
# Só é declarada para séries com intervalos intra-diários. A sua ausência quer
# dizer que o dataset não é uma dessas — um índice diário, um agregado mensal,
# uma tabela de referência — e não que a informação falte.

# MIBEL: casamento horário até 30/09/2025, quarto-horário a partir de 01/10/2025.
# Verificado nos ficheiros: em 15/06/2025 os 4 quartos de cada uma das 24 horas
# são idênticos; em 01/10/2025 diferem em 24 horas de 24.
RESOLUCAO_MIBEL = [
    dict(de=None, ate="2025-09-30", intervalo_minutos=60),
    dict(de="2025-10-01", ate=None, intervalo_minutos=15),
]

# REN: quarto-horário a sério desde o início, e nunca mudou — ao contrário do
# MIBEL, não depende de nenhuma regra de mercado. A fonte é a Repartição da
# Produção (serviço 1354), telemetria da rede, potência média em MW por
# intervalo de 15 minutos.
#
# Verificado coluna a coluna em 2010, 2016 e 2024: todas as colunas que variam,
# variam ao quarto de hora. As que não variam estão estruturalmente a zero —
# Ondas (a Aguçadoura está desactivada), Carvão depois de 2021, Consumo de
# Baterias antes de haver baterias — e zero não é replicação, é uma medição.
# As únicas horas planas com valor não-nulo são solar nocturno entre 0,1 e
# 0,6 MW, onde os quatro quartos arredondam à mesma décima.
#
# NOTA para quem mexer no validar_dados.py: a resolucao_coluna tem de ser uma
# coluna que varie sempre (Consumo, Eólica). Apontá-la a Ondas ou a Carvão daria
# alarme permanente por a coluna ser zero, não por a resolução estar errada.
RESOLUCAO_REN = [
    dict(de=None, ate=None, intervalo_minutos=15),
]

# ERC: a REN só os publica desde 14/03/2024. O isp e o tipo são de 15 minutos
# desde o primeiro dia. O brp NÃO: até 30/09/2025 a repartição por agente é
# horária (24 períodos por dia), e passa a 15 minutos a 01/10/2025, com o MIBEL.
# Verificado nos ficheiros: a soma do brp numa hora de 2024 é igual à soma dos
# quatro períodos correspondentes do isp. O brp traz por isso a coluna 'minutos'.
RESOLUCAO_ERC = [
    dict(de=None, ate=None, intervalo_minutos=15),
]
RESOLUCAO_ERC_BRP = [
    dict(de=None, ate="2025-09-30", intervalo_minutos=60),
    dict(de="2025-10-01", ate=None, intervalo_minutos=15),
]

# As 9 zonas que continuavam a casar por hora em 2026-09-17, quando as outras 39
# já estavam a 15 minutos. São quase todas de fora do acoplamento SDAC, que é o
# que explica não terem acompanhado a mudança de 01/10/2025.
ZONAS_HORARIAS = ["AL", "CH", "IE(SEM)", "IT-SACODC", "ME", "MK", "NO2NSL", "RS", "XK"]

# Europa: a mudança de 01/10/2025 apanhou 39 das 48 zonas de uma só vez —
# verificado dia a dia, 2025-09-30 ainda com 48 zonas horárias e 2025-10-01 já
# com 39 a 15 minutos. As restantes 9 continuam horárias.
RESOLUCAO_MAPA_PRECOS = [
    dict(de=None, ate="2025-09-30", intervalo_minutos=60),
    dict(de="2025-10-01", ate=None, intervalo_minutos=15,
         excepcoes=[dict(zonas=ZONAS_HORARIAS, intervalo_minutos=60)]),
]

# OMIE e produção: 'dia', 'hora' e 'intervalo' são hora de Portugal; a última coluna não.
AVISO_DATA_UTC = ("A última coluna, data_utc, é o início do intervalo em UTC (AAAA-MM-DD HH:MM). "
                  "Nos dias de mudança de hora o 'intervalo' repete-se (outubro) ou salta "
                  "(março); o data_utc não.")

# Preços ao consumidor (Eurostat): os avisos comuns às quatro entradas
AVISO_EUROSTAT_MEDIAS = ("EU27_2020 (União Europeia a 27) e EA (zona euro) são médias calculadas "
                         "pelo Eurostat, pesadas pelo consumo de cada país; EL é a Grécia.")
AVISO_EUROSTAT_ESTADO = ("estado junta as marcas do Eurostat dos valores da linha: e estimado, "
                         "p provisório, d definição diferente, b quebra de série, n pouco "
                         "significativo, u pouco fiável.")


def tolerancia_co2(hoje):
    """Dias de atraso aceites nos leilões de CO2: 5, e 35 na pausa do Natal.

    A EEX faz uma pausa todos os anos: o último leilão é entre 14 e 20 de dezembro e o
    primeiro entre 7 e 15 de janeiro (21 a 28 dias depois, de 2021 a 2027). Com 5 dias o
    ano inteiro, o alarme tocava sempre no Natal sem haver nada para corrigir.
    """
    dia = (hoje.month, hoje.day)
    return 35 if dia >= (12, 15) or dia <= (1, 20) else 5


REGISTO = [
    # ---------- OMIE ----------
    dict(id="omie-atuais", grupo="omie", caminho="data/omie/omie_dados_atuais.csv",
         titulo="Preços OMIE do ano corrente",
         descricao="Preços quarto-horários do mercado diário MIBEL no ano corrente, "
                   "com classificação de período horário BTN. Inclui datas futuras "
                   "estimadas a partir dos futuros OMIP.",
         cadencia="~5x/dia útil", tolerancia_dias=1, deteccao="omie_real",
         resolucao_nativa=RESOLUCAO_MIBEL,
         avisos=["Contém blocos TABELA_ATUALIZACOES / TABELA_FUTUROS_* no fim do "
                 "ficheiro; pd.read_csv traz essas linhas como dados.",
                 "As datas posteriores a ultima_data_real são estimativas OMIP, "
                 "não preços de mercado.",
                 AVISO_DATA_UTC]),
    dict(id="omie-historico", grupo="omie", caminho="data/omie/historico/omie_historico_*.csv",
         titulo="Preços OMIE — séries anuais",
         descricao="Séries históricas anuais desde 2010, mesmo schema do ano corrente.",
         cadencia="fecho de ano", tolerancia_dias=400, deteccao="glob_max",
         resolucao_nativa=RESOLUCAO_MIBEL,
         avisos=[AVISO_DATA_UTC]),
    dict(id="omie-precos-horarios", grupo="omie", caminho="data/omie/precos-horarios.csv",
         titulo="Preços finais por tarifário indexado",
         descricao="Preço quarto-horário final por tarifário indexado e opção horária.",
         cadencia="~5x/dia útil", tolerancia_dias=1, deteccao="csv_col:dia",
         resolucao_nativa=RESOLUCAO_MIBEL,
         licenca=LICENCA_RESERVADA,
         avisos=["Direitos reservados: não está sob a CC BY 4.0 dos outros dados (ver "
                 "data/simuladores/LICENSE.md).",
                 "Não abre com pd.read_csv sem argumentos: tem tabelas concatenadas "
                 "horizontalmente (TABELA_HORARIA na coluna 11, TABELA_CONSTANTES na 19), "
                 "o que dá linhas de 10, 11, 16, 19 e 20 campos.",
                 "Na tabela quarto-horária, a 2.ª passagem pela hora que se repete em "
                 "outubro leva ' (2.ª)' no intervalo, e a última coluna, data_utc, é o "
                 "início do intervalo em UTC."]),
    dict(id="omie-futuros", grupo="omie", caminho="data/omie/futuros_omip.csv",
         titulo="Futuros OMIP — sessão em curso",
         descricao="Versão leve com as tabelas de metadados e futuros OMIP (~3 KB).",
         cadencia="~5x/dia útil", tolerancia_dias=3, deteccao="omie_real"),
    dict(id="omie-recentes", grupo="omie", caminho="data/omie/omie_recentes.csv",
         titulo="Preços OMIE — últimos 100 dias",
         descricao="Versão leve do ficheiro do ano corrente: os últimos 100 dias reais e as "
                   "estimativas OMIP até ao fim do mês do último dia real, com as mesmas "
                   "tabelas no fim (~100 KB comprimidos).",
         cadencia="~5x/dia útil", tolerancia_dias=1, deteccao="omie_real",
         resolucao_nativa=RESOLUCAO_MIBEL,
         avisos=["Contém blocos TABELA_ATUALIZACOES / TABELA_FUTUROS_* no fim do "
                 "ficheiro; pd.read_csv traz essas linhas como dados.",
                 "As datas posteriores a ultima_data_real são estimativas OMIP, "
                 "não preços de mercado.",
                 "Não passa de 1 de janeiro: nos primeiros dias do ano tem menos de 100 dias.",
                 AVISO_DATA_UTC]),
    # Coluna 'Data', não 'dia' como os restantes históricos — daí a deteção própria.
    dict(id="omip-historico", grupo="omie", caminho="data/omie/historico/omip_historico_*.csv",
         titulo="Futuros OMIP — histórico de sessões",
         descricao="Uma linha por sessão OMIP × zona × contrato.",
         cadencia="diária", tolerancia_dias=4, deteccao="csv_col:Data"),
    # O produto anual do OMIP (PT) na última sessão antes de cada ano, de 2010 a 2025: os anos antes do histórico de
    # sessões, à mão, para a /tar-vs-omie (gerar_tar_omie.py)
    dict(id="omip-anual-historico", grupo="omie", caminho="data/omie/historico/omip_anual_historico.csv",
         titulo="OMIP anual antes do histórico de sessões (2010–2025)",
         descricao="O produto anual do OMIP para Portugal (FPB YR) na última sessão antes de cada ano, de 2010 a "
                   "2025, no formato do histórico de sessões (Data, Zona, Contrato, Valor), em €/MWh.",
         cadencia="à mão", tolerancia_dias=400, deteccao="estatico"),
    dict(id="omie-records", grupo="omie", caminho="data/omie/records_omie.json",
         titulo="Recordes OMIE",
         descricao="Recordes históricos (dia/hora mais caro e mais barato, etc.) "
                   "e agregados mensais e anuais.",
         cadencia="diária", tolerancia_dias=2, deteccao="meta:geradoEm"),
    dict(id="omie-hoje", grupo="omie", caminho="data/omie/hoje.json",
         titulo="Instantâneo OMIE do dia",
         descricao="Preços de hoje e de amanhã para dashboards e widgets (~8 KB).",
         cadencia="a cada atualização", tolerancia_dias=1, deteccao="meta:_hoje_data",
         resolucao_nativa=RESOLUCAO_MIBEL),
    dict(id="mibel-acum", grupo="omie", caminho="data/omie/MIBEL_ano_atual_ACUM.csv",
         titulo="MIBEL acumulado (intermédio de pipeline)",
         descricao="Preços horários PT/ES dos últimos 12 meses. Intermédio do "
                   "pipeline; formato pode mudar sem aviso.",
         cadencia="~5x/dia útil", tolerancia_dias=2, deteccao="csv_col_iso:Data",
         resolucao_nativa=RESOLUCAO_MIBEL, intermedio=True),
    # Que tecnologias estão ao preço do mercado diário (página /quem-marca-o-preco do site). A OMIE
    # só publica as curvas com as unidades 90 dias depois do dia de mercado, um dia de cada vez: a
    # última data é sempre de há ~3 meses, e daí a tolerância de 100 dias. As três entradas leem a
    # última data do metadata.json da pasta.
    dict(id="omie-tecnologia-marginal", grupo="omie",
         caminho="data/omie/tecnologia-marginal/tecnologia_marginal_*.csv",
         titulo="Tecnologias ao preço do mercado diário (MIBEL)",
         descricao="Em cada período do mercado diário, desde 2018, as unidades com ofertas casadas "
                   "(de venda e de compra) exatamente ao preço de Portugal e ao de Espanha, e os grupos "
                   "de tecnologia a que pertencem, separados por lado: hídrica, bombagem, gás natural, carvão, "
                   "nuclear, solar, eólica, cogeração, baterias, comercializadores e consumidores, "
                   "interligações… Um ficheiro por mês. Fonte: OMIE (curvas "
                   "do mercado diário com as unidades, nomes das unidades nas ofertas e lista de unidades).",
         cadencia="1x/dia (90 dias depois do dia de mercado)", tolerancia_dias=100,
         deteccao="meta:ultima_data", resolucao_nativa=RESOLUCAO_MIBEL,
         avisos=["Estar ao preço não é o mesmo que marcar o preço: num período podem estar várias "
                 "tecnologias ao preço, e com o acoplamento europeu o preço pode vir de fora do MIBEL. "
                 "tecnologias_pt/tecnologias_es vazias = nenhuma oferta casada exatamente ao preço.",
                 "Em unidades_pt/unidades_es, /C no fim do código = a oferta ao preço era de compra; o "
                 "grupo de cada oferta depende do lado (BOMC, ARMC, PRO, INTC e OUTC são de compra).",
                 "dia_mercado e periodo são os da OMIE (hora de Espanha): o período 1 começa às 23:00 "
                 "da véspera em Portugal. data_utc é o início do período.",
                 "Os grupos de cada período são recalculados a partir de unidades.csv sempre que uma "
                 "classificação muda. Faltam os dias em que o ficheiro da OMIE veio incompleto: "
                 "metadata.json → dias_em_falta."]),
    dict(id="omie-tecnologia-marginal-unidades", grupo="omie",
         caminho="data/omie/tecnologia-marginal/unidades.csv",
         titulo="Tecnologias ao preço — classificação das unidades",
         descricao="As unidades de oferta que já estiveram ao preço do mercado diário desde 2018: "
                   "código e nome da OMIE, lado (venda/compra), tipo e tecnologia da lista da OMIE, "
                   "grupo de tecnologia, origem da classificação e o primeiro e o último dia ao preço.",
         cadencia="1x/dia", tolerancia_dias=100, deteccao="meta:ultima_data",
         avisos=["origem: lista (lista de unidades da OMIE), nome (o nome nas ofertas: C.T. = carvão, "
                 "C.C. = ciclo combinado…), codigo (padrão do código: …VDnn e …REnn = vendas de "
                 "representantes do regime especial, …RMnn e …Cnn = compras de comercializadores), "
                 "lado (só compra = comercializadores e consumidores), interligacao (ligações entre zonas) "
                 "ou sem. grupo é o da unidade; nos ficheiros mensais, o de cada oferta depende também do "
                 "lado (uma bateria a carregar é ARMC, uma interligação a exportar é INTC)."]),
    dict(id="omie-tecnologia-marginal-resumo", grupo="omie",
         caminho="data/omie/tecnologia-marginal/resumo*.json",
         titulo="Tecnologias ao preço — totais por ano e por mês (hora de Portugal e hora CET)",
         descricao="Para Portugal e Espanha, por ano, por mês e nos últimos 12 meses: horas com cada grupo "
                   "ao preço (presença), horas com alguma oferta de venda e de compra ao preço, horas "
                   "repartidas por igual pelos grupos de cada período, o preço médio "
                   "quando cada grupo está ao preço, o mesmo nos 25 % de horas mais baratas e mais caras "
                   "e, por ano, por hora do dia. É o que a página /quem-marca-o-preco lê. resumo.json conta "
                   "Portugal pelo dia e pela hora de Portugal; resumo_cet.json, pelo dia de mercado (hora CET). "
                   "Espanha conta sempre pelo dia e pela hora de Espanha.",
         cadencia="1x/dia", tolerancia_dias=100, deteccao="meta:ultima_data",
         avisos=["Em hora de Portugal (resumo.json) o último dia é a véspera do último dia de mercado "
                 "(metadata.json → ultima_data_pt): a última hora do dia português, 23h–24h, pertence ao "
                 "dia de mercado seguinte."]),

    # ---------- Produção ----------
    dict(id="producao-atuais", grupo="producao", caminho="data/producao/producao_dados_atuais.csv",
         titulo="Produção elétrica do ano corrente",
         descricao="Produção por fonte em Portugal, potência média (MW) por "
                   "intervalo de 15 minutos.",
         cadencia="cada 2h", tolerancia_dias=1, deteccao="csv_col:dia",
         resolucao_nativa=RESOLUCAO_REN,
         avisos=[AVISO_DATA_UTC]),
    dict(id="producao-historico", grupo="producao",
         caminho="data/producao/historico/producao_historico_*.csv",
         titulo="Produção elétrica — séries anuais",
         descricao="Séries históricas anuais desde 2010, mesmo schema.",
         cadencia="fecho de ano", tolerancia_dias=400, deteccao="glob_max",
         resolucao_nativa=RESOLUCAO_REN,
         avisos=[AVISO_DATA_UTC]),
    dict(id="producao-bombagem", grupo="producao",
         caminho="data/producao/producao_bombagem_diaria.csv",
         titulo="Bombagem hidroelétrica diária",
         descricao="Produção por bombagem (turbinagem de reversíveis), em GWh/dia, "
                   "desde 2010. Permite separar a parcela não renovável da hídrica.",
         cadencia="cada 2h", tolerancia_dias=2, deteccao="csv_col:dia"),
    dict(id="producao-albufeiras", grupo="producao",
         caminho="data/producao/albufeiras_semanal.csv",
         titulo="Albufeiras — energia guardada por semana",
         descricao="Energia que a água das albufeiras e das centrais de bombagem "
                   "portuguesas pode produzir (GWh), semana a semana, desde 2015. "
                   "Fonte: ENTSO-E (art. 16.1.D).",
         # tolerancia_dias=21: a última data é a SEGUNDA-FEIRA da semana, e a ENTSO-E só a
         # publica depois de ela acabar (até ao 3.º dia útil seguinte, art. 16.1.D); a corrida
         # que a apanha é a de quinta ou a de sábado, e o GitHub atrasa as agendadas várias
         # horas. Em funcionamento normal o atraso chega a 17 dias na véspera dessa corrida
         # (19 se a semana só sair na quinta); com 14 o validador chumbava todas as semanas
         # de terça a quinta.
         cadencia="3x/semana", tolerancia_dias=21, deteccao="csv_col_iso:semana_inicio"),
    dict(id="producao-albufeiras-es", grupo="producao",
         caminho="data/producao/albufeiras_semanal_es.csv",
         titulo="Albufeiras de Espanha — energia guardada por semana",
         descricao="Energia que a água das albufeiras e das centrais de bombagem "
                   "espanholas pode produzir (GWh), semana a semana, desde 2015. "
                   "Fonte: ENTSO-E (art. 16.1.D).",
         # tolerancia_dias=21: a mesma conta do producao-albufeiras (o mesmo workflow)
         cadencia="3x/semana", tolerancia_dias=21, deteccao="csv_col_iso:semana_inicio"),
    dict(id="producao-albufeiras-es-mensal", grupo="producao",
         caminho="data/producao/albufeiras_mensal_es.csv",
         titulo="Albufeiras de Espanha — reservas e enchimento por mês",
         descricao="Reservas hidroelétricas de Espanha peninsular (GWh) e enchimento "
                   "(% da capacidade), mês a mês, desde 1990: o total, as albufeiras anuais "
                   "e as hiperanuais. Fonte: Red Eléctrica (REData).",
         # tolerancia_dias=100: a última data é o dia 1 do mês, e a REE só publica o mês
         # semanas depois de ele acabar (a 06/11/2026 o último era setembro: 66 dias).
         cadencia="3x/semana (valor mensal)", tolerancia_dias=100, deteccao="csv_col_iso:mes"),
    # O balanço hidráulico diário da REN: a energia que chega às barragens, a que se produz, a que fica
    # guardada e a que se descarrega. O dia anterior sai de manhã; o workflow corre 3 vezes por dia.
    dict(id="producao-balanco-hidraulico", grupo="producao",
         caminho="data/producao/balanco_hidraulico_ren.csv",
         titulo="Balanço hidráulico — afluências, energia guardada e descarregamentos por dia",
         descricao="Energia afluente às albufeiras, aos fios de água e às mini-hídricas, a produção de "
                   "cada um, a bombagem, a energia guardada nas albufeiras (GWh e % da capacidade), a "
                   "variação do dia e os descarregamentos (GWh), dia a dia, desde 2010. "
                   "Fonte: REN (Data Hub, Balanço Hidráulico).",
         # tolerancia_dias=4: o último dia é ontem depois da corrida da manhã, anteontem antes dela;
         # os crons do GitHub chegam a atrasar horas e a REN, de vez em quando, um dia
         cadencia="3x/dia", tolerancia_dias=4, deteccao="csv_col_iso:data",
         avisos=[AVISO_DATA_UTC,
                 "GWh inteiros e % com uma casa, como a REN os publica. A energia afluente das "
                 "albufeiras sai do balanço (variação = afluente − produção − descarregamento + "
                 "bombagem) e pode ser negativa; nos fios de água e nas mini-hídricas é igual à "
                 "produção do dia. A produção inclui a da água antes bombeada.",
                 "A capacidade que conta como 100% foi subindo com as albufeiras novas (cerca de "
                 "3 080 GWh em 2015 e 3 250 GWh em 2026). A REN revê valores semanas depois de os "
                 "publicar: o workflow volta a pedir os últimos 14 dias em cada corrida e os últimos "
                 "365 ao domingo."]),
    # Para comparar com a REN (página /ren-vs-entsoe do site); os ficheiros semanais do
    # producao-entsoe só começam em 2026.
    dict(id="producao-entsoe-pt-diario", grupo="producao",
         caminho="data/producao/entsoe-pt-diario/entsoe_pt_diario_*.csv",
         titulo="Portugal segundo a ENTSO-E — totais diários",
         descricao="Produção por tipo, consumo das bombas e das baterias, consumo (Total Load) "
                   "e fluxos físicos com Espanha (GWh), dia a dia (hora de Lisboa), desde 2015, "
                   "com as horas com dados de cada grupo. Um ficheiro por ano. "
                   "Fonte: ENTSO-E (A75, A65, A11).",
         # tolerancia_dias=3: corre todos os dias às 06:40 UTC e o último dia é ontem; os crons
         # do GitHub chegam a atrasar horas
         cadencia="diária", tolerancia_dias=3, deteccao="csv_col_iso:data_iso",
         avisos=["A ENTSO-E põe em Hydro Pumped Storage (bombagem_producao_gwh) toda a produção "
                 "das centrais reversíveis, também a da água que lhes chegou pelo rio; a REN só "
                 "conta como produção por bombagem a da água antes bombeada. A hídrica que a "
                 "ENTSO-E dá como renovável é a de fio de água mais a de albufeira.",
                 "Desde julho de 2026, os fluxos físicos Portugal–Espanha da ENTSO-E (12.1.G) "
                 "ficam abaixo dos da REN.",
                 "Um tipo que não veio num dia fica vazio, e não a zero; horas_producao, "
                 "horas_consumo e horas_trocas dizem se o dia está completo."]),
    # Para saber de onde vem o que Portugal importa (gerar_origem_importacoes.py); corre no
    # mesmo workflow que o anterior
    dict(id="producao-entsoe-es-fr-horario", grupo="producao",
         caminho="data/producao/entsoe-es-fr-horario/entsoe_es_fr_horario_*.csv",
         titulo="Espanha e França segundo a ENTSO-E — hora a hora",
         descricao="Produção de Espanha e de França por tecnologia (hídrica, eólica, solar, "
                   "biomassa, outras renováveis, nuclear, gás, carvão, petróleo, resíduos, outros "
                   "e armazenamento, nos dois sentidos) e fluxos físicos França → Espanha e "
                   "Espanha → França, em MW médios de cada hora (UTC), desde 2015. Um ficheiro "
                   "por ano. Fonte: ENTSO-E (A75, A11).",
         cadencia="diária", tolerancia_dias=3, deteccao="csv_col_iso:data_utc",
         avisos=["Em Espanha, o gás inclui a cogeração e o solar junta a fotovoltaica e a solar "
                 "térmica. O consumo próprio das outras centrais não entra.",
                 "A fronteira Espanha–Marrocos não está na ENTSO-E.",
                 "Uma tecnologia sem valor numa hora fica vazia, e não a zero."]),
    # Para medir quanto falha a previsão da véspera (gerar_erro_previsao.py); corre no mesmo workflow
    # que os dois anteriores
    dict(id="producao-entsoe-pt-previsao", grupo="producao",
         caminho="data/producao/entsoe-pt-previsao/entsoe_pt_previsao_*.csv",
         titulo="Portugal: a previsão da véspera e o real — hora a hora",
         descricao="A previsão da véspera da produção eólica (em terra + no mar), da solar e do consumo de "
                   "Portugal e o que de facto aconteceu, em MW médios de cada hora (UTC), desde 2015. Um "
                   "ficheiro por ano. Fonte: ENTSO-E (A69, A75, A65).",
         cadencia="diária", tolerancia_dias=3, deteccao="csv_col_iso:data_utc",
         avisos=["A previsão sai por dia de mercado (de meia-noite a meia-noite em Madrid): a hora das "
                 "23:00 UTC de um dia vem no documento do dia seguinte.",
                 "Uma série sem valor numa hora fica vazia, e não a zero. Há dias sem a previsão do vento "
                 "e do sol (por exemplo, julho de 2018)."]),
    dict(id="producao-erro-previsao", grupo="producao",
         caminho="data/producao/erro-previsao/erro_previsao_pt_*.csv",
         titulo="Quanto falhou a previsão da véspera do vento, do sol e do consumo",
         descricao="Por dia, mês e ano desde 2015, em Portugal: as somas da previsão da véspera, do real e "
                   "do erro (Σ|previsto − real|), em GWh, e as horas, da eólica, da solar e do consumo; e, "
                   "na eólica e na solar, as mesmas somas só nas horas de OMIE PT zero ou negativo.",
         cadencia="diária", tolerancia_dias=3, deteccao="csv_col_iso:data_iso",
         avisos=["O erro de um período é erro_gwh ÷ real_gwh: o erro médio por hora, em % do real. O "
                 "real face ao previsto é (real_gwh − prev_gwh) ÷ prev_gwh, negativo quando se "
                 "produziu menos do que o previsto.",
                 "Só entram as horas com a previsão e o real; a previsão e o real somam-se sempre nas "
                 "mesmas horas.",
                 "Nas horas de preço zero ou negativo produz-se muitas vezes menos do que o previsto: "
                 "centrais que param ou reduzem quando o preço não paga.",
                 "De outubro de 2016 a março de 2018 o erro da eólica é anormalmente baixo (5 a 10% por "
                 "hora, contra 14 a 19% nos outros anos; a solar não muda): a previsão publicada nesse "
                 "período pode não ser a da véspera."]),
    dict(id="producao-erro-previsao-europa", grupo="producao",
         caminho="data/producao/erro-previsao/erro_previsao_europa_mensal.csv",
         titulo="O erro da previsão da véspera nos países da Europa — mês a mês",
         descricao="Por país e por mês, desde janeiro de 2026: as somas da previsão da véspera, do real e do "
                   "erro, em GWh, e as horas, da eólica, da solar e do consumo, a partir dos ficheiros "
                   "semanais de producao-entsoe/.",
         # o mês em curso tem o dia 1 como data: a tolerância cobre um mês inteiro mais o atraso
         cadencia="diária", tolerancia_dias=35, deteccao="csv_col_iso:mes",
         avisos=["Sem a Dinamarca, a Itália, a Noruega e a Suécia: a previsão é só de uma das zonas de "
                 "preço do país e o real soma-as todas.",
                 "Noutros países a previsão e o real podem não cobrir as mesmas centrais (nos Países "
                 "Baixos, a solar real é uma pequena parte da prevista): compare o total previsto com o "
                 "real antes de usar uma fonte."]),
    # Recolhidas num PC em Portugal (tarefa agendada), não por um workflow: o SNIRH
    # só aceita ligações de Portugal. O valor de cada dia chega na manhã seguinte.
    dict(id="producao-albufeiras-snirh", grupo="producao",
         caminho="data/producao/albufeiras_snirh_diario.csv",
         titulo="Albufeiras — água guardada em cada uma, por dia",
         descricao="Volume armazenado (hm3) em cada uma de 86 albufeiras, desde 2001: as 57 com uso para "
                   "energia (as das centrais hidroelétricas, diárias, e as de rega com central, semanais) e "
                   "29 sem central, de rega, de abastecimento e de outros usos (diárias ou semanais). "
                   "Fonte: SNIRH (Agência Portuguesa do Ambiente).",
         # Temporário (lote 181, 06/12/2026): a recolha do SNIRH está parada desde 26/11/2026, à espera de que o
         # SNIRH volte a aceitar as ligações do PC que a faz; os dias em falta têm os provisórios do InfoÁgua
         # (producao-albufeiras-provisorio). Com 5 dias, o «Validar dados» chumbava todos os dias desde 01/12.
         # 60 dias chegam até 24/01/2027 (última data 25/11); repor 5 quando a recolha voltar.
         cadencia="1x/dia (num PC em Portugal)", tolerancia_dias=60, deteccao="csv_col_iso:data"),
    dict(id="producao-albufeiras-snirh-lista", grupo="producao",
         caminho="data/producao/albufeiras_snirh.csv",
         titulo="Albufeiras — lista, capacidades e referência",
         descricao="As 86 albufeiras do producao-albufeiras-snirh (energia = sim nas 57 com uso para energia, "
                   "não nas 29 sem central) e o uso principal: código SNIRH, nome, bacia, "
                   "capacidade total (boletim semanal da APA; CNPGB nas que lá não estão), máximo registado, "
                   "o volume usado como 100%, se os valores são diários ou semanais e a localização da barragem.",
         cadencia="1x/dia (num PC em Portugal)", tolerancia_dias=400, deteccao="estatico"),
    # A ficha técnica de cada albufeira, do inventário do SNIRH; gerada à mão num PC em Portugal (gerar_fichas_albufeiras.py)
    dict(id="producao-albufeiras-fichas", grupo="producao",
         caminho="data/producao/albufeiras_fichas.json",
         titulo="Albufeiras — ficha técnica",
         descricao="Por albufeira do producao-albufeiras-snirh: capacidade total e útil, volume morto, cotas do NPA, "
                   "do NMC e do NmE, área inundada, a barragem (rio, ano, tipo, altura, coroamento, descarregador), "
                   "a localização e as entidades (dono da obra, exploração, projetista), a bacia hidrográfica (áreas, "
                   "precipitação, altitudes) e os tipos de aproveitamento. Fonte: SNIRH (inventário de albufeiras); nas "
                   "centrais que lá não estão, CNPGB (Comissão Nacional Portuguesa das Grandes Barragens, APA).",
         cadencia="à mão (num PC em Portugal)", tolerancia_dias=400, deteccao="estatico",
         avisos=["As centrais mais recentes (Baixo Sabor, Feiticeiro, Foz Tua, as três do Tâmega, Ribeiradio, Alto "
                 "Ceira, Lagoacho e Pedrógão) não estão no inventário do SNIRH e têm a ficha da CNPGB (fonte = cnpgb), "
                 "com menos campos; o ano é o de conclusão da obra (barragem.ano_conclusao).",
                 "albufeira.bacia_em_espanha diz respeito à bacia própria (a parte da bacia entre a barragem e as de "
                 "montante), não à bacia toda: o Touvedo, logo abaixo do Alto Lindoso, tem «não».",
                 "Nas albufeiras com referencial_local (Alto Rabagão, Caniçada, Paradela, Salamonde) as cotas estão num "
                 "sistema local: subtrair 9,20 m para o sistema altimétrico nacional. As cotas de tempo real do "
                 "producao-albufeiras-agora usam o mesmo referencial."]),
    # O nível «de agora»: os valores de hora a hora das últimas 48 h que a APA publica no InfoÁgua. Ao contrário
    # do SNIRH, o InfoÁgua aceita ligações de fora de Portugal: um workflow de hora a hora
    # (atualizar_albufeiras_agora.yml), que junta também cada hora ao histórico (o InfoÁgua só guarda 48 h).
    dict(id="producao-albufeiras-agora", grupo="producao",
         caminho="data/producao/albufeiras_agora.json",
         titulo="Albufeiras — as últimas 48 horas, de hora a hora",  # (algumas de 15 em 15 min)
         descricao="Volume armazenado (% da capacidade, como a APA o publica), cota (m) e caudais afluente e "
                   "efluente (m3/s), de hora a hora, nas últimas 48 horas, nas estações de albufeira do InfoÁgua que "
                   "publicaram nesse período: o InfoÁgua tem 62 (em novembro de 2026), 9 delas em Espanha, junto à "
                   "fronteira, e as que publicam mudam de dia para dia. Fonte: APA (InfoÁgua).",
         # tolerancia_dias=1: corre de hora a hora e a última data é o dia (de Lisboa) do valor mais recente
         cadencia="de hora a hora", tolerancia_dias=1, deteccao="meta:ultima_data",
         avisos=["A maioria das estações dá um valor por hora; algumas (as de Espanha, por exemplo) de 15 em 15 "
                 "minutos e as de rega do Alentejo um por dia. As horas são o início do intervalo, em UTC (data_utc). O InfoÁgua dá a hora sem fuso: é tratada "
                 "como hora de Lisboa. A chave de cada albufeira é a coluna do producao-albufeiras-snirh ou, nas "
                 "que lá não estão, o nome com a mesma regra (minúsculas, sem acentos, «_»).",
                 "Valores de tempo real, como a APA os publica no InfoÁgua: a percentagem pode diferir um pouco "
                 "da do producao-albufeiras-snirh (valor diário do SNIRH), e o caudal afluente nem sempre vem "
                 "em todas as horas."]),
    dict(id="producao-albufeiras-horario", grupo="producao",
         caminho="data/producao/albufeiras-horario/albufeiras_horario_*.csv",
         titulo="Albufeiras — histórico de hora a hora",
         descricao="Volume armazenado (%), cota (m) e caudais afluente e efluente (m3/s) de cada estação de albufeira "
                   "do InfoÁgua, de hora a hora, desde novembro de 2026: uma linha por hora e "
                   "albufeira, um ficheiro por ano. Fonte: APA (InfoÁgua).",
         # tolerancia_dias=1: o mesmo workflow do producao-albufeiras-agora
         cadencia="de hora a hora", tolerancia_dias=1, deteccao="csv_col_iso:data",
         avisos=[AVISO_DATA_UTC,
                 "Uma linha por valor publicado: na maioria das estações, um por hora; nalgumas, de 15 em 15 "
                 "minutos; nas de rega do Alentejo, um por dia.",
                 "Começa com as 48 horas antes da primeira recolha (21/11/2026): o InfoÁgua não guarda mais. "
                 "Uma hora que a APA não publicou, ou que caiu numa corrida falhada há mais de 48 h, fica em falta."]),
    # Os dias que o SNIRH ainda não publicou, com o valor do InfoÁgua: gerado pelo mesmo workflow de hora a hora
    # (gerar_albufeiras_provisorio.py). Com o SNIRH em dia fica só o cabeçalho: por isso «estatico» (sem
    # verificação de frescura; a do producao-albufeiras-snirh é que diz se o SNIRH parou).
    dict(id="producao-albufeiras-provisorio", grupo="producao",
         caminho="data/producao/albufeiras_provisorio_diario.csv",
         titulo="Albufeiras — valores provisórios dos dias que o SNIRH ainda não publicou",
         descricao="Para cada albufeira do producao-albufeiras-snirh com estação no InfoÁgua, os dias depois do "
                   "último valor do SNIRH (todos os dias, também nas que o SNIRH só dá uma vez por semana): a % das "
                   "23:00 (hora de Lisboa; se faltar, a das 00:00 do dia seguinte ou a das 22:00) do producao-albufeiras-horario convertida em hm3 com a capacidade que bate "
                   "com o SNIRH nos dias em comum (a mediana dos últimos 30). Fonte: APA (InfoÁgua; SNIRH para a "
                   "conversão).",
         cadencia="de hora a hora (só há linhas com o SNIRH atrasado)", tolerancia_dias=400, deteccao="estatico",
         avisos=["Provisório: quando o SNIRH publica um dia, esse dia sai deste ficheiro na corrida seguinte. "
                 "Com o SNIRH em dia, o ficheiro só tem o cabeçalho.",
                 "Às 23:00 os dois batem: de 19 a 25/11/2026, erro mediano de 0,003 p.p.; nas albufeiras de fio de "
                 "água pequenas (Belver, Picote, Miranda) houve dias com vários p.p. de diferença. No Alqueva, de 26 "
                 "a 28/11/2026, os provisórios ficaram a menos de 0,2 hm3 do valor que o SNIRH veio a publicar.",
                 "Basta um dia em comum com o SNIRH para calcular a capacidade (as semanais só têm um por semana): "
                 "com poucos dias, a conversão é menos segura.",
                 "Ficam de fora as albufeiras sem estação no InfoÁgua, as que o InfoÁgua só dá às 07:00 e as que "
                 "dariam uma capacidade mais de 25% longe da da lista."]),
    dict(id="producao-centrais-hidricas", grupo="producao",
         caminho="data/producao/centrais_hidricas.csv",
         titulo="Centrais hídricas de cada albufeira",
         descricao="As centrais que tiram água de cada albufeira do producao-albufeiras-snirh: "
                   "turbinas, potência e bombagem (MW) e produção de 2024 e 2025 (GWh). Fonte: APREN, "
                   "Anuário 2026; nas que lá não estão, CNPGB. Com albufeira vazia, as outras grandes centrais "
                   "hídricas do anuário (no rio Alva e na Madeira).",
         cadencia="anual (anuário da APREN)", tolerancia_dias=400, deteccao="estatico"),
    dict(id="producao-records", grupo="producao", caminho="data/producao/records_producao.json",
         titulo="Recordes de produção",
         descricao="Recordes do balanço energético e agregados mensais e anuais.",
         cadencia="cada 2h", tolerancia_dias=2, deteccao="meta:geradoEm"),
    dict(id="producao-hoje", grupo="producao", caminho="data/producao/hoje.json",
         titulo="Instantâneo de produção do dia",
         descricao="Mix quarto-horário, resumo diário e estado no último "
                   "intervalo, para dashboards (~15 KB).",
         cadencia="a cada atualização", tolerancia_dias=1, deteccao="meta:data",
         resolucao_nativa=RESOLUCAO_REN),
    dict(id="producao-entsoe", grupo="producao", caminho="data/producao/producao-entsoe/*/*.json",
         titulo="Produção europeia intra-diária (ENTSO-E)",
         descricao="Geração por tecnologia, consumo, previsões day-ahead e "
                   "intradiárias, preços e fluxos transfronteiriços, para 35 países. "
                   "Um ficheiro por país e semana ISO.",
         cadencia="cada 3h (PT/ES) · 2x/dia (todos)", tolerancia_dias=2,
         deteccao="meta_paises",
         # Sem resolucao_nativa de propósito: aqui varia por país e cada ficheiro
         # já declara a sua. Repetir no catálogo criava um segundo sítio a dizer
         # o mesmo, que é como as duas versões começam a divergir.
         avisos=["A resolução varia por país e cada ficheiro declara a sua em "
                 "interval_minutes: 15 minutos em 20 países, 60 em 13 (entre eles "
                 "Portugal, que na ENTSO-E é horário apesar de a REN publicar a 15 "
                 "minutos) e 30 em Chipre e Irlanda."]),

    # ---------- Mapas ----------
    dict(id="mapas-precos", grupo="mapas", caminho="data/mapas/precos_qh/*.json",
         titulo="Preços day-ahead europeus",
         descricao="Preços por zona de mercado europeia (48 zonas), um ficheiro "
                   "por mês desde 2018-01. Por dia e zona: média, mínimo, máximo "
                   "e a série quarto-horária do dia local (96 valores; 92 e 100 nos "
                   "dias de mudança de hora).",
         cadencia="3x/dia", tolerancia_dias=1, deteccao="meta:ultima_data",
         resolucao_nativa=RESOLUCAO_MAPA_PRECOS,
         avisos=["O campo resolution diz sempre PT15M, mesmo no histórico horário: "
                 "os valores horários são replicados pelos 4 quartos. A resolução "
                 "a que a fonte publicou está em resolucao_nativa, e varia por zona.",
                 "values pode conter null em dias parcialmente publicados.",
                 "values segue o relógio real do dia local de cada zona: 96 posições, 92 "
                 "no último domingo de março e 100 no último domingo de outubro. A posição "
                 "i é o quarto de hora que começa i×15 minutos depois da meia-noite local, "
                 "no fuso indicado em metadata.json (fusos). Nesses dias, min_hour e "
                 "max_hour levam ' (2.ª)' quando o extremo cai na 2.ª passagem pela hora "
                 "repetida.",
                 "Até 24/10/2026, os dias de mudança de hora tinham sempre 96 posições (só "
                 "a 1.ª passagem pela hora repetida; a hora que não existe preenchida com "
                 "o valor anterior). Nesse dia foram refeitos a partir das fontes; só os 6 "
                 "dias da IT-Calabria de 2018 a 2020 ficaram em 96, porque a ENTSO-E já não "
                 "os tem.",
                 "RO até 17/06/2021, PL até 19/11/2019 e BG até 21/01/2022 vinham da ENTSO-E "
                 "na moeda local (RON, PLN e BGN) e foram convertidos para euros em outubro "
                 "de 2026: BGN à taxa fixa de 1,95583; RON à taxa do BNR publicada antes do "
                 "dia do leilão (a que o OPCOM usou); PLN à taxa de referência do BCE do dia. "
                 "Esses zona-dias têm moeda_original e taxa_cambio (euros = valor original / "
                 "taxa_cambio)."]),
    dict(id="mapas-producao", grupo="mapas", caminho="data/mapas/producao/*.json",
         titulo="Mix de produção europeu diário",
         descricao="Produção diária por país e tecnologia (GWh) e quota renovável, "
                   "para 28 países, desde 2026-01.",
         cadencia="3x/dia", tolerancia_dias=1, deteccao="meta:ultima_data"),
    dict(id="mapas-captura", grupo="mapas", caminho="data/mapas/captura/*.json",
         titulo="Preço capturado solar e eólico",
         descricao="Por zona e dia: o preço day-ahead pesado pela produção solar e "
                   "pela eólica do país (preço capturado) e essa produção em GWh. Um "
                   "ficheiro por mês, desde 2026-01.",
         cadencia="cada 3h · 2x/dia", tolerancia_dias=3, deteccao="meta:ultima_data",
         avisos=["A produção é a do país (ENTSO-E, data/producao/producao-entsoe): nas "
                 "zonas de um mesmo país (Itália, Noruega, Suécia, Dinamarca) usa-se a "
                 "produção do país com o preço de cada zona.",
                 "Só entram dias com a produção real completa; eólica = onshore + "
                 "offshore.",
                 "Para somar dias: preço capturado do período = Σ(preço × GWh) / Σ GWh."]),
    # tolerancia_dias=4: o mesmo workflow do gas-reservas
    dict(id="mapas-reservas-gas", grupo="mapas", caminho="data/mapas/reservas-gas/*.json",
         titulo="Reservas de gás natural na Europa",
         descricao="Gás guardado nos armazenamentos subterrâneos de cada país europeu "
                   "coberto pela GIE AGSI e da UE, por dia de gás, desde 2011: enchimento "
                   "(%), TWh armazenados e capacidade. Um ficheiro por ano e um "
                   "metadata.json com o último dia, o mesmo dia de há um ano e o mínimo, a "
                   "média e o máximo dos cinco anos anteriores. Fonte: GIE AGSI.",
         cadencia="1x/dia", tolerancia_dias=4, deteccao="meta:ultima_data",
         avisos=["A atribuição à fonte é obrigatória: «Fonte: GIE AGSI».",
                 "Em cada ano, a posição i de cada país é o dia primeiro_dia + i; null = sem "
                 "valor. Os países sem armazenamento estão em metadata.json → sem_dados.",
                 "estado: E estimado, C confirmado, R valor da REN (só Portugal, nos dias que "
                 "a AGSI ainda não confirmou)."]),
    dict(id="mapas-consumo", grupo="mapas", caminho="data/mapas/consumo_paises.json",
         titulo="Consumo diário por país",
         descricao="Consumo de eletricidade por país europeu (GWh/dia), real e "
                   "previsto para o dia seguinte, e a quota fixa de cada país. "
                   "Pesa pelo consumo a média europeia do europe-prices. 28 países, "
                   "desde 2026-01.",
         cadencia="3x/dia", tolerancia_dias=2, deteccao="meta:ultima_data",
         avisos=["Tirado de data/mapas/producao (Energy-Charts): 'dias' tem o "
                 "consumo real, 'previsao' a previsão day-ahead onde ainda não "
                 "há real (o dia seguinte e o dia a meio).",
                 "quotas é o consumo médio diário real de cada país nos últimos "
                 "365 dias, a dividir pela soma dos países: serve os dias sem "
                 "dados (antes de 2026) e os países sem valor num dia.",
                 "AL, MK e XK não têm consumo na fonte."]),

    # ---------- Gás ----------
    dict(id="gas-mibgas", grupo="gas", caminho="data/gas/mibgas_spot.csv",
         titulo="Índices MIBGAS",
         descricao="Índices diários do mercado ibérico de gás natural (PT, ES, "
                   "VTP, PVB, GNL, armazenamento), desde 17/12/2015. Só preços "
                   "reais: sem futuros, sem preenchimento de lacunas.",
         cadencia="3x/dia", tolerancia_dias=2, deteccao="meta:ultima_data"),
    # tolerancia_dias=2 e não 1: o índice de um dia de gás só é publicado depois
    # de esse dia fechar, por isso este ficheiro está normalmente em D-1.
    dict(id="gas-hoje", grupo="gas", caminho="data/gas/hoje.json",
         titulo="Instantâneo MIBGAS do dia",
         descricao="Último índice diário PT e ES, variação face ao dia anterior, "
                   "médias e extremos de 30 dias e a série desses 30 dias, para "
                   "dashboards e widgets (~2 KB).",
         cadencia="a cada atualização", tolerancia_dias=2, deteccao="meta:data"),
    dict(id="gas-futuros", grupo="gas", caminho="data/gas/mibgas_futuros.csv",
         titulo="Curva forward do gás ibérico",
         descricao="Produtos a prazo negociados no MIBGAS em preço absoluto, "
                   "do intradiário ao ano Y+2, desde 16/12/2015. A coluna "
                   "'rotulo' traduz o código relativo (GMES_M+2) no período de "
                   "entrega a que a cotação se refere (Maio 2025).",
         cadencia="3x/dia", tolerancia_dias=4, deteccao="csv_col_iso:data_iso",
         avisos=["Os produtos de médio e longo prazo existem só para ES — a "
                 "liquidez forward está no hub espanhol.",
                 "Só há linhas em dias de sessão; nem todos os produtos "
                 "negoceiam todos os dias.",
                 "horizonte 'intradiario' entrega no próprio dia da sessão e "
                 "'dia' entrega de D+1 a D+3: ambos têm dias_entrega=1."]),
    dict(id="gas-ttf-spread", grupo="gas", caminho="data/gas/mibgas_ttf_spread.csv",
         titulo="Spread PVB-TTF",
         descricao="Prémio do gás ibérico face ao benchmark europeu TTF, para 15 "
                   "produtos de D+1 a Y+2, desde 02/01/2024.",
         cadencia="3x/dia", tolerancia_dias=4, deteccao="csv_col_iso:data_iso",
         avisos=["Só há linhas em dias de sessão (~255/ano): fins de semana e "
                 "feriados não têm cotação.",
                 "ttf_derivado é uma estimativa (±1 EUR/MWh), não o índice oficial.",
                 "A chave é (data_iso, produto, entrega_inicio): os produtos de "
                 "estação W e S cotam duas estações em simultâneo e aparecem "
                 "duas vezes na mesma sessão."]),
    # tolerancia_dias=75: a última data é o dia 1 do último mês publicado, e a REN
    # só publica um mês depois de ele acabar (o de outubro chega no início de novembro)
    dict(id="gas-consumo", grupo="gas", caminho="data/gas/consumo_gas_mensal.csv",
         titulo="Consumo mensal de gás natural em Portugal",
         descricao="Consumo de gás natural em Portugal continental por mês, em GWh, "
                   "desde janeiro de 2014: o total, o mercado convencional (consumo "
                   "doméstico e industrial) e o mercado elétrico (centrais de ciclo "
                   "combinado). Fonte: REN (Data Hub).",
         cadencia="1x/dia (valor mensal)", tolerancia_dias=75, deteccao="csv_col_iso:mes",
         avisos=["Os valores são os da REN, em GWh inteiros: o total pode diferir da "
                 "soma dos dois mercados em 1 GWh por arredondamento."]),
    # tolerancia_dias=4: a AGSI publica o dia anterior ao fim da tarde (CET) e o
    # workflow corre uma vez por dia (com o atraso dos crons do GitHub)
    dict(id="gas-reservas", grupo="gas", caminho="data/gas/reservas_gas.csv",
         titulo="Reservas de gás natural de Portugal, de Espanha e da UE",
         descricao="Gás guardado nos armazenamentos subterrâneos de Portugal, de Espanha "
                   "e da União Europeia, por dia de gás, desde 2011: TWh armazenados, "
                   "capacidade, enchimento em %, injeção e extração em GWh/dia. "
                   "Fonte: GIE AGSI (Gas Infrastructure Europe).",
         cadencia="1x/dia", tolerancia_dias=4, deteccao="csv_col_iso:data",
         avisos=["A atribuição à fonte é obrigatória: «Fonte: GIE AGSI».",
                 "Uma linha por dia e zona (PT, ES, EU); EU é o agregado da própria "
                 "AGSI. Portugal só tem valores desde 12/11/2011.",
                 "estado: E estimado, C confirmado (a AGSI revê os dias recentes), R valor "
                 "da REN — só Portugal, nos dias que a AGSI ainda não confirmou."]),

    # ---------- Derivados ----------
    dict(id="agregados-omie", grupo="agregados", caminho="data/agregados/omie_*.csv",
         titulo="Agregados OMIE (diário, mensal, anual)",
         descricao="Médias, mínimos, máximos e preço médio por período do ciclo "
                   "horário BTN. Derivado de data/omie/, com os dias futuros excluídos.",
         cadencia="1x/dia", tolerancia_dias=2, deteccao="meta:omie.ultima_data"),
    # A TAR (data/regulado/tar_btn_historico.csv, mantida à mão) e o OMIE do período: corre no gerar_agregados.yml
    dict(id="agregados-tar-omie", grupo="agregados", caminho="data/agregados/tar_omie_btn.csv",
         titulo="TAR de energia em BTN e OMIE por período da TAR",
         descricao="Em cada período em que a tarifa de acesso às redes (TAR) esteve em vigor, desde 2010: a TAR de "
                   "energia em BTN (simples, bi-horária e tri-horária) e o OMIE PT médio do período, em cada período "
                   "horário dos ciclos diário e semanal, em €/MWh, sem IVA. Também o OMIP anual de cada ano: os "
                   "futuros do ano na última sessão antes de ele começar.",
         cadencia="1x/dia", tolerancia_dias=3, deteccao="csv_col_iso:ate_omie",
         avisos=["A soma OMIE + TAR não é o preço final: faltam as perdas, a margem do comercializador, a "
                 "potência, as taxas e o IVA.",
                 "De 15/06/2022 a 31/12/2023 o mecanismo ibérico baixou o OMIE; o custo do ajuste, pago à parte "
                 "pelos consumidores, não está aqui.",
                 "As colunas omip não são histórico do OMIE: são os futuros OMIP da sessão em omip_sessao e, nos "
                 "períodos horários, uma previsão própria (o OMIP é um só preço para todas as horas). As colunas "
                 "omie são só o OMIE real."]),
    # A eólica e a solar da REN hora a hora, um ficheiro por ano: corre no gerar_agregados.yml (gerar_eolica_solar.py)
    dict(id="agregados-eolica-solar", grupo="agregados", caminho="data/agregados/eolica_solar/eolica_solar_*.csv",
         titulo="Eólica e solar hora a hora (REN)",
         descricao="A produção eólica e a solar de Portugal Continental em cada hora, desde 2010, um ficheiro por "
                   "ano (pelo dia de Portugal): data_utc (o início da hora, em UTC), eolica e solar (MW, a média "
                   "dos quatro quartos de hora). Fonte: REN.",
         cadencia="1x/dia", tolerancia_dias=3, deteccao="csv_col_iso:data_utc",
         avisos=["A solar é a que entra na rede: o autoconsumo não está aqui.",
                 "Os dias da mudança da hora têm 23 e 25 horas; o ficheiro do ano em curso vai até ao último dia "
                 "completo."]),
    dict(id="agregados-producao", grupo="agregados", caminho="data/agregados/producao_*.csv",
         titulo="Agregados de produção (diário, mensal, anual)",
         descricao="Energia por fonte, quota renovável, pico de consumo e saldo "
                   "importador. Derivado de data/producao/.",
         # tolerancia_dias=3 e não 2: é um derivado de data/producao/, que já
         # chega com atraso próprio. Com 2 este dataset ficava permanentemente
         # no limite — o validador dava alarme em dias em que nada estava mal,
         # que é a maneira mais rápida de ensinar alguém a ignorar alarmes.
         cadencia="1x/dia", tolerancia_dias=3, deteccao="meta:producao.ultima_data"),
    dict(id="agregados-erc", grupo="agregados", caminho="data/agregados/erc_resumo.json",
         titulo="Resumo do ERC e previsão própria a 14 dias",
         descricao="Encargos de regulação da REN: intervalo publicado, componentes, "
                   "intervalos dos ficheiros erc_diario/, erc_omie/ e erc_tipo/, grupos e "
                   "nomes dos tipos de encargo, e a previsão "
                   "própria para os 14 dias seguintes ao último publicado. Derivado de "
                   "data/erc/isp/.",
         avisos=["O bloco 'previsao' NÃO é real: é a previsão própria para os 14 "
                 "dias seguintes ao último publicado (erc_previsao.py) e o erro dessa "
                 "previsão em cada antecedência, medido no último ano."],
         # tolerancia_dias=6: herda os 5 do erc-isp (a REN publica com atraso e a
         # recolha é num PC) mais o dia do agregado.
         cadencia="1x/dia", tolerancia_dias=6, deteccao="meta:ultima_data"),
    dict(id="agregados-erc-diario", grupo="agregados", caminho="data/agregados/erc_diario/*.json",
         titulo="ERC por dia e por hora (um ficheiro por ano)",
         descricao="Totais por dia de mercado (MWh, EUR e EUR por componente) e, por dia "
                   "em hora de Portugal, ERC, consumo e OMIE PT de cada hora, extremos, "
                   "fator de perdas e ERC por período horário BTN pesado pelo perfil "
                   "ERSE BTN C e quota solar de cada hora, desde 14/03/2024. Derivado de "
                   "data/erc/isp/, data/omie/, data/producao/ e da tabela OMIE_PERDAS_CICLOS do simulador.",
         cadencia="1x/dia", tolerancia_dias=6, deteccao="meta:ultima_data",
         avisos=["Os totais em 'mercado' são por dia de MERCADO (das 23:00 da véspera "
                 "às 23:00, hora de Portugal); os de 'dias' são por dia em hora de Portugal.",
                 "'p' e 'c' só existem desde 2025; 'c' segue a ordem de 'ordem_c'."]),
    dict(id="agregados-erc-omie", grupo="agregados", caminho="data/agregados/erc_omie/*.json",
         titulo="OMIE PT, ERC e perdas por quarto de hora (um ficheiro por mês)",
         descricao="Por dia e quarto de hora, em hora de Portugal: o OMIE PT, o ERC e o "
                   "fator de perdas BT da ERSE (desde 2025), desde 14/03/2024. Derivado de "
                   "data/omie/, data/erc/isp/ e da tabela OMIE_PERDAS_CICLOS do simulador.",
         cadencia="1x/dia", tolerancia_dias=3, deteccao="meta:ultima_data",
         avisos=["Nos dias ainda sem ERC publicado, o ERC é previsão própria "
                 "(erc_previsao.py); 'erc_previsto' diz quantos quartos de hora do dia o são.",
                 "'slots' só aparece nos dias de mudança de hora (92 ou 100 quartos de hora)."]),
    dict(id="agregados-agentes", grupo="agregados", caminho="data/agregados/agentes/*.json",
         titulo="Consumo e ERC por agente de mercado (um ficheiro por ano)",
         descricao="Por dia de mercado, o consumo abastecido e o ERC imputado a cada agente "
                   "(BRP), e por mês o consumo de cada agente em cada hora, desde 14/03/2024. "
                   "Consumo = (ERC do agente ÷ ERC total) × consumo do mercado, período a "
                   "período. Derivado de data/erc/brp/, data/erc/isp/ e data/erc/erc_agentes.csv.",
         cadencia="1x/dia", tolerancia_dias=6, deteccao="meta:ultima_data",
         avisos=["Um agente (BRP) pode representar vários comercializadores: as quotas são "
                 "por agente de mercado, não por marca comercial.",
                 "Nos períodos com ERC total ≈ 0 usa-se a quota do agente nesse dia; o brp "
                 "foi horário até 30/09/2025."]),
    dict(id="agregados-servicos-sistema", grupo="agregados", caminho="data/agregados/servicos_sistema/*.json",
         titulo="Serviços de sistema por hora (um ficheiro por mês)",
         descricao="Por dia e hora, em hora de Portugal: OMIE PT médio e, por indicador "
                   "(redução de geração, desvios em excesso e em falta, energia de reserva "
                   "aFRR/mFRR/RR a subir e a descer, restrições técnicas e bandas de reserva), "
                   "a quantidade e o valor, desde 14/03/2024. Derivado de data/erc/tipo/, "
                   "data/erc/isp/ e data/omie/.",
         cadencia="1x/dia", tolerancia_dias=6, deteccao="meta:ultima_data",
         avisos=["Quantidades em MWh, exceto nas bandas (soma dos MW dos quartos de hora "
                 "da hora); valor em EUR, positivo = custo, negativo = receita.",
                 "Os indicadores (códigos da vista Tipo) e o OMIE PT médio de cada dia "
                 "estão em metadata.json."]),
    dict(id="agregados-erc-tipo", grupo="agregados", caminho="data/agregados/erc_tipo/*.json",
         titulo="ERC por tipo de encargo (um ficheiro por ano)",
         descricao="Por dia de mercado, o valor (EUR) e a quantidade (MWh ou MW) de cada "
                   "código da vista Tipo da REN: restrições técnicas, bandas e energia de "
                   "reserva, desvios, incumprimentos e outros serviços, desde 14/03/2024. "
                   "Derivado de data/erc/tipo/.",
         cadencia="1x/dia", tolerancia_dias=6, deteccao="meta:ultima_data",
         avisos=["Lista plana por dia: [quartos de hora, i, EUR, quantidade, …], com i = "
                 "posição do código em 'codigos'; nomes, unidades e grupos em "
                 "erc_resumo.json → tipos.",
                 "EUR positivo = custo, negativo = receita. A soma dos códigos de um dia dá a "
                 "soma das componentes; o total publicado fica abaixo dela nalguns quartos de "
                 "hora, na fonte."]),
    dict(id="agregados-mercados-trimestral", grupo="agregados",
         caminho="data/agregados/mercados_trimestral.csv",
         titulo="Mercados de energia por trimestre",
         descricao="Médias por trimestre, desde 2010: OMIE PT e ES, horas com o OMIE PT "
                   "negativo, ERC, futuros OMIP PT do trimestre e do ano seguintes, índices "
                   "MIBGAS PT e ES, futuros MIBGAS ES do trimestre e do ano seguintes e CO2 "
                   "(EUA) nos leilões da EEX. Uma linha por trimestre e indicador. Derivado de "
                   "data/agregados/, data/omie/historico/, data/gas/ e data/emissoes/.",
         cadencia="1x/dia", tolerancia_dias=3, deteccao="csv_col_iso:ate",
         avisos=["n, de e ate dizem que dias (ou leilões) entraram em cada média: no "
                 "trimestre corrente e nos primeiros trimestres de cada indicador a média "
                 "é parcial (MIBGAS ES desde 17/12/2015, futuros MIBGAS desde 2018, CO2 desde "
                 "2020, MIBGAS PT desde 2021, ERC desde 14/03/2024, OMIP desde 20/10/2025).",
                 "Os futuros são a média dos fechos diários DURANTE o trimestre, do contrato "
                 "do trimestre ou do ano SEGUINTE (escolhido pela data de entrega).",
                 "OMIE: média simples dos quartos de hora, dias em hora de Portugal. ERC: "
                 "pesado pelo consumo, por dia de mercado. CO2: pesado pelo volume de cada "
                 "leilão, só EUA."]),
    dict(id="emissoes", grupo="emissoes", caminho="data/emissoes/intensidade_*.csv",
         titulo="Intensidade carbónica da produção elétrica",
         descricao="gCO2eq/kWh da produção nacional, a 15 minutos desde 2010, "
                   "agregada por dia, mês, ano e hora do dia. Fatores IPCC AR5.",
         # tolerancia_dias=3 pela mesma razão do agregados-producao: deriva de
         # data/producao/ e herda-lhe o atraso.
         cadencia="1x/dia", tolerancia_dias=3, deteccao="meta:ultima_data",
         avisos=["São emissões de CICLO DE VIDA, não diretas: não comparáveis com "
                 "o Inventário Nacional da APA nem com o indicador da EEA.",
                 "Cobre a produção nacional, não o consumo: as importações de "
                 "Espanha (25% do consumo em 2024) não estão incluídas. A intensidade do "
                 "consumo, com as importações, está em origem_importacoes_*.csv (desde 2015)."]),
    dict(id="emissoes-origem-importacoes", grupo="emissoes",
         caminho="data/emissoes/origem_importacoes_*.csv",
         titulo="De onde vem a eletricidade importada, e a intensidade do consumo",
         descricao="Por dia, mês e ano desde 2015: a eletricidade que Portugal importou, "
                   "repartida em renovável, nuclear, fóssil e outros (e quanto passou por "
                   "França), a intensidade carbónica da importação, da produção e do consumo, e "
                   "a mistura do consumo. Fatores IPCC AR5 (mais o nuclear) em "
                   "origem_importacoes_fatores.csv.",
         # corre no workflow da ENTSO-E de Portugal (o último dia é ontem) e herda-lhe o atraso
         cadencia="diária", tolerancia_dias=3, deteccao="csv_col_iso:data_iso",
         avisos=["Em cada hora, o que sai de Espanha leva a mistura do que lá se produziu mais "
                 "o que entrou de França (com a mistura francesa). O armazenamento fica de fora, "
                 "como no Abastecimento da REN; Marrocos não está na ENTSO-E.",
                 "O saldo importador é o da REN, quarto de hora a quarto de hora. Quando Portugal "
                 "exporta, o que sai leva a mistura portuguesa desse momento.",
                 "Emissões de CICLO DE VIDA, como em intensidade_*.csv."]),
    dict(id="emissoes-origem-importacoes-horaria", grupo="emissoes",
         caminho="data/emissoes/origem_importacoes_horaria/*.csv",
         titulo="A mistura do que sai de Espanha, hora a hora",
         descricao="Em cada hora (UTC) desde 2015, a parte renovável, nuclear, fóssil e outros "
                   "da eletricidade que sai de Espanha, a parte que veio de França (e a nuclear "
                   "francesa) e a intensidade carbónica (gCO2eq/kWh). Um ficheiro por mês, para "
                   "as páginas repartirem a importação de qualquer dia.",
         cadencia="diária", tolerancia_dias=3, deteccao="csv_col_iso:data_utc"),
    dict(id="emissoes-eua", grupo="emissoes", caminho="data/emissoes/eua_co2.csv",
         titulo="Leilões de licenças de CO2 (EU ETS)",
         descricao="Resultados dos leilões primários de licenças de emissão da "
                   "União Europeia, desde 07/01/2020: preço de fecho em EUR/tCO2, "
                   "volume, rácio de cobertura, receita total e a parte que cabe "
                   "a Portugal. Fonte: EEX, plataforma comum de leilões da UE.",
         cadencia="1x/dia", tolerancia_dias=tolerancia_co2(date.today()),
         deteccao="csv_col_iso:data_iso",
         avisos=["É o preço do mercado PRIMÁRIO (fecho do leilão), não o spot do "
                 "mercado secundário; diferem tipicamente algumas dezenas de cêntimos.",
                 "A chave é (data_iso, leilao, contrato): há dias com dois leilões, "
                 "com preços diferentes.",
                 "Filtre por tipo='EUA' para as licenças gerais; 'EUAA' são de "
                 "aviação e são outro instrumento.",
                 "Só há leilões em dias úteis, e nem todos: cerca de 220 por ano, com uma "
                 "pausa de três a quatro semanas no Natal."]),

    # ---------- Preços ao consumidor (Eurostat) ----------
    # A última data é o último dia do último período publicado (30/06 ou 31/12), lida
    # do metadata.json da pasta. O Eurostat publica o 1.º semestre em outubro e o 2.º em
    # abril ou maio do ano seguinte: a 2026-S2 sai 300 a 330 dias depois de 30/06/2026, e
    # daí a tolerância de 340. Os componentes de um ano saem em outubro do ano seguinte:
    # os de 2026 sairão ~660 dias depois de 31/12/2025.
    dict(id="precos-consumidor-eletricidade", grupo="precos-consumidor",
         caminho="data/precos-consumidor/eletricidade_precos_*.csv",
         titulo="Preços da eletricidade nas famílias e nas empresas, por país",
         descricao="Preço médio da eletricidade pago pelas famílias e pelas empresas em cada "
                   "país europeu, por semestre desde 2007 e por faixa de consumo anual: sem "
                   "impostos, sem IVA e com todos os impostos, em €/kWh e em paridade de poder "
                   "de compra (PPS/kWh). Fonte: Eurostat (nrg_pc_204, nrg_pc_205).",
         cadencia="semestral (verificada 1x/semana)", tolerancia_dias=340,
         deteccao="meta:grupos.eletricidade_precos.data_fim",
         avisos=[AVISO_EUROSTAT_MEDIAS, AVISO_EUROSTAT_ESTADO,
                 "Uma faixa que um país não publica (confidencial ou sem consumidores) não "
                 "tem linha; TOT é a média de todas as faixas.",
                 "O sem_iva das empresas exclui também os outros impostos recuperáveis."]),
    dict(id="precos-consumidor-gas", grupo="precos-consumidor",
         caminho="data/precos-consumidor/gas_precos_*.csv",
         titulo="Preços do gás natural nas famílias e nas empresas, por país",
         descricao="Preço médio do gás natural pago pelas famílias e pelas empresas em cada "
                   "país europeu, por semestre desde 2007 e por faixa de consumo anual: sem "
                   "impostos, sem IVA e com todos os impostos, em €/kWh (poder calorífico "
                   "superior) e em PPS/kWh. Fonte: Eurostat (nrg_pc_202, nrg_pc_203).",
         cadencia="semestral (verificada 1x/semana)", tolerancia_dias=340,
         deteccao="meta:grupos.gas_precos.data_fim",
         avisos=[AVISO_EUROSTAT_MEDIAS, AVISO_EUROSTAT_ESTADO,
                 "As faixas do gás estão em GJ por ano no Eurostat: D1 < 20 GJ (~5 600 kWh), "
                 "D2 20–199 GJ, D3 ≥ 200 GJ; I1 < 1 000 GJ … I6 ≥ 4 000 000 GJ."]),
    dict(id="precos-consumidor-eletricidade-componentes", grupo="precos-consumidor",
         caminho="data/precos-consumidor/eletricidade_componentes_*.csv",
         titulo="De que é feito o preço da eletricidade, por país",
         descricao="O preço médio anual da eletricidade das famílias e das empresas em cada país "
                   "europeu, desde 2017, dividido em energia e fornecimento, redes e impostos e "
                   "taxas (renováveis, capacidade, ambientais, nuclear, outros e IVA), em €/kWh. "
                   "Fonte: Eurostat (nrg_pc_204_c, nrg_pc_205_c).",
         cadencia="anual (verificada 1x/semana)", tolerancia_dias=700,
         deteccao="meta:grupos.eletricidade_componentes.data_fim",
         avisos=[AVISO_EUROSTAT_MEDIAS, AVISO_EUROSTAT_ESTADO,
                 "impostos_taxas inclui o IVA: o preço sem IVA é energia_fornecimento + redes + "
                 "impostos_taxas − iva.",
                 "As colunas reducoes_* são as reduções e isenções declaradas à parte, já "
                 "descontadas nos impostos; o sinal varia de país para país."]),
    dict(id="precos-consumidor-gas-componentes", grupo="precos-consumidor",
         caminho="data/precos-consumidor/gas_componentes_*.csv",
         titulo="De que é feito o preço do gás natural, por país",
         descricao="O preço médio anual do gás natural das famílias e das empresas em cada país "
                   "europeu, desde 2017, dividido em energia e fornecimento, redes e impostos e "
                   "taxas, em €/kWh. Fonte: Eurostat (nrg_pc_202_c, nrg_pc_203_c).",
         cadencia="anual (verificada 1x/semana)", tolerancia_dias=700,
         deteccao="meta:grupos.gas_componentes.data_fim",
         avisos=[AVISO_EUROSTAT_MEDIAS, AVISO_EUROSTAT_ESTADO,
                 "impostos_taxas inclui o IVA: o preço sem IVA é energia_fornecimento + redes + "
                 "impostos_taxas − iva."]),

    # ---------- Renováveis e metas 2030 (Eurostat, PNEC 2030) ----------
    # A última data é o fim do último ano de Portugal (o metadata.json da pasta). O Eurostat publica as
    # quotas de um ano no ano seguinte (2025 saiu em 2026) e a potência instalada ~22 meses depois do fim
    # do ano (a de 2025 ainda não saiu a 30/11/2026): daí as tolerâncias.
    dict(id="renovaveis-quotas", grupo="renovaveis",
         caminho="data/renovaveis/quota_renovaveis.csv",
         titulo="Quota de renováveis por país (como a conta a meta)",
         descricao="Por ano desde 2004 e por país europeu: a percentagem de renováveis no consumo "
                   "final bruto de energia, na eletricidade, nos transportes e no aquecimento e "
                   "arrefecimento, na conta da Diretiva das Renováveis (hídrica e eólica "
                   "normalizadas). Fonte: Eurostat (nrg_ind_ren).",
         cadencia="anual (verificada 1x/semana)", tolerancia_dias=700,
         deteccao="meta:grupos.quotas.data_fim",
         avisos=[AVISO_EUROSTAT_MEDIAS, AVISO_EUROSTAT_ESTADO,
                 "Não é a percentagem da produção: a eletricidade conta a hídrica e a eólica de um "
                 "ano médio, sobre o consumo bruto com as importações, e sem a bombagem.",
                 "O último ano sai primeiro só com o total e a eletricidade (provisórios)."]),
    dict(id="renovaveis-potencia", grupo="renovaveis",
         caminho="data/renovaveis/potencia_renovavel.csv",
         titulo="Potência renovável instalada por país",
         descricao="Por ano desde 1995 e por país europeu: a potência elétrica instalada no fim do "
                   "ano (MW) da hídrica (pura, mista e bombagem pura), da eólica (em terra e no mar), "
                   "da solar fotovoltaica e térmica, da geotérmica, das ondas, da biomassa sólida, do "
                   "biogás e dos resíduos urbanos. Fonte: Eurostat (nrg_inf_epcrw).",
         cadencia="anual (verificada 1x/semana)", tolerancia_dias=760,
         deteccao="meta:grupos.potencia.data_fim",
         avisos=[AVISO_EUROSTAT_MEDIAS, AVISO_EUROSTAT_ESTADO,
                 "As baterias não estão nesta série."]),
    dict(id="renovaveis-producao-eletricidade", grupo="renovaveis",
         caminho="data/renovaveis/producao_eletricidade.csv",
         titulo="Produção bruta de eletricidade por fonte, por país",
         descricao="Por ano desde 1995 e por país europeu: a produção bruta de eletricidade (GWh), "
                   "a parte renovável, a hídrica sem a bombagem, a de bombagem, a eólica e a solar "
                   "fotovoltaica. Fonte: Eurostat (nrg_bal_peh).",
         cadencia="anual (verificada 1x/semana)", tolerancia_dias=760,
         deteccao="meta:grupos.producao.data_fim",
         avisos=[AVISO_EUROSTAT_MEDIAS, AVISO_EUROSTAT_ESTADO,
                 "Produção BRUTA: com o consumo das próprias centrais e o solar em autoconsumo; "
                 "não bate com a produção da REN (líquida, só a que entra na rede)."]),
    dict(id="renovaveis-balanco-eletricidade", grupo="renovaveis",
         caminho="data/renovaveis/balanco_eletricidade.csv",
         titulo="Produção bruta, importação e exportação de eletricidade, por país",
         descricao="Por ano desde 1995 e por país europeu: a produção bruta, a importação e a "
                   "exportação de eletricidade (GWh). O consumo bruto da meta das renováveis é "
                   "producao_bruta + importacao − exportacao. Fonte: Eurostat (nrg_cb_e).",
         cadencia="anual (verificada 1x/semana)", tolerancia_dias=700,
         deteccao="meta:grupos.balanco.data_fim",
         avisos=[AVISO_EUROSTAT_MEDIAS, AVISO_EUROSTAT_ESTADO]),
    dict(id="renovaveis-estimativa-eletricidade", grupo="renovaveis",
         caminho="data/renovaveis/estimativa_eletricidade.csv",
         titulo="Estimativa própria da eletricidade renovável na conta da meta",
         descricao="Por ano desde 2014: a percentagem de eletricidade renovável de Portugal na conta "
                   "da Diretiva das Renováveis (hídrica e eólica normalizadas), estimada com os dados "
                   "diários da REN para o ano em curso e para os anos que o Eurostat ainda não "
                   "publicou; ao lado, a conta da REN sem normalização e, nos anos já publicados, o "
                   "valor oficial e o erro da estimativa.",
         # corre no gerar_agregados.yml (1x/dia, com a REN de ontem)
         cadencia="diária", tolerancia_dias=3, deteccao="csv_col_iso:ate",
         avisos=["É uma previsão própria, não o valor oficial: de 2014 a 2025, com o ano anterior "
                 "como base, falhou o oficial em 0,7 pontos em média (no máximo 1,5).",
                 "Num ano a meio, só é fiável a partir de 30 de setembro (coluna fiavel): o inverno "
                 "pesa muito, e até março falha 13 pontos em média."]),
    dict(id="renovaveis-metas-pnec2030", grupo="renovaveis",
         caminho="data/renovaveis/metas_pnec2030.json",
         titulo="Metas de Portugal para 2030 (PNEC 2030)",
         descricao="As metas do Plano Nacional de Energia e Clima 2030 revisto: renováveis na "
                   "eletricidade (93%), no consumo final de energia (51%), no aquecimento e "
                   "arrefecimento (63%) e nos transportes (29%), potência solar, eólica, de baterias, "
                   "de bombagem e de eletrolisadores, interligações e emissões, com a meta anterior, "
                   "o que o plano previa para os anos intermédios, a série que mede cada uma e a "
                   "tabela e a página do plano.",
         cadencia="quando o plano muda", tolerancia_dias=400, deteccao="estatico"),

    # ---------- ERC (REN) ----------
    # Em cada período, Σ brp = erc_total_eur do isp, e Σ tipo = soma das
    # componentes do isp. As duas coincidem em todos os períodos menos 137 (ver
    # o aviso do erc-isp): é uma inconsistência da fonte, não da recolha.
    # Recolhidos num PC em Portugal (tarefa agendada), não por um workflow: o
    # servidor da REN não aceita ligações dos runners do GitHub. A REN publica
    # com ~2 dias de atraso; a tolerância de 5 deixa o PC estar desligado um
    # fim de semana sem alarme.
    dict(id="erc-isp", grupo="erc", caminho="data/erc/isp/erc_isp_*.csv",
         titulo="Encargos de regulação (ERC) — por período",
         descricao="Encargos de Regulação Imputados ao Consumo, por período de "
                   "15 minutos, desde 14/03/2024: total em EUR e em EUR/MWh, as "
                   "componentes (restrições técnicas, banda de aFRR e mFRR, outros) "
                   "e o consumo de mercado. Um ficheiro por mês. Fonte: REN (SIME).",
         cadencia="2x/dia (num PC em Portugal)", tolerancia_dias=5, deteccao="csv_col_iso:data_iso",
         resolucao_nativa=RESOLUCAO_ERC,
         avisos=["Os dias são dias de MERCADO (hora de Espanha): o período 1 começa "
                 "às 23:00 do dia anterior em hora de Portugal.",
                 "A chave é (data_iso, periodo). Nos dias de mudança de hora o "
                 "'intervalo' repete-se ou salta; o 'data_utc' não.",
                 "Em 137 períodos de 18 dias (fevereiro de 2026 e 09/05/2026) o "
                 "erc_total_eur publicado pela REN fica abaixo da soma das "
                 "componentes (241 371 EUR no conjunto). Os valores são guardados "
                 "como a fonte os dá; nos restantes períodos a diferença é de "
                 "arredondamento (< 0,01 EUR)."]),
    dict(id="erc-brp", grupo="erc", caminho="data/erc/brp/erc_brp_*.csv",
         titulo="Encargos de regulação (ERC) — por agente",
         descricao="O ERC de cada período repartido por agente de mercado (BRP / "
                   "unidade de liquidação). Formato longo, só linhas com valor.",
         cadencia="2x/dia (num PC em Portugal)", tolerancia_dias=5, deteccao="csv_col_iso:data_iso",
         resolucao_nativa=RESOLUCAO_ERC_BRP,
         avisos=["HORÁRIO até 30/09/2025 (periodo 1-24, minutos=60) e de 15 "
                 "minutos desde 01/10/2025 (periodo 1-96, minutos=15). Antes de "
                 "juntar com o erc-isp por (data_iso, periodo), filtre ou agregue "
                 "pela coluna 'minutos'."]),
    dict(id="erc-tipo", grupo="erc", caminho="data/erc/tipo/erc_tipo_*.csv",
         titulo="Encargos de regulação (ERC) — por tipo de encargo",
         descricao="O ERC de cada período repartido por tipo de encargo (desvios, "
                   "energia de aFRR/mFRR/RR, restrições técnicas, bandas…), com "
                   "quantidade e valorização. Formato longo, só linhas com valor; "
                   "os códigos estão em erc_tipo_codigos.csv.",
         cadencia="2x/dia (num PC em Portugal)", tolerancia_dias=5, deteccao="csv_col_iso:data_iso",
         resolucao_nativa=RESOLUCAO_ERC,
         avisos=["A unidade da quantidade varia com o código (MWh para energia, MW "
                 "para banda): ver a coluna 'unidade' do dicionário."]),
    dict(id="erc-codigos", grupo="erc", caminho="data/erc/erc_tipo_codigos.csv",
         titulo="Encargos de regulação (ERC) — códigos dos tipos de encargo",
         descricao="Dicionário dos códigos do erc-tipo: tipo, subtipo (PT e EN) e "
                   "unidade da quantidade. Cresce quando a REN cria tipos novos.",
         cadencia="quando há tipos novos", tolerancia_dias=400, deteccao="estatico"),
    dict(id="erc-agentes", grupo="erc", caminho="data/erc/erc_agentes.csv",
         titulo="Encargos de regulação (ERC) — nomes dos agentes",
         descricao="Nome oficial de cada agente (BRP) do erc-brp, da lista de unidades de "
                   "programação da REN. Cresce quando aparecem agentes novos; os nomes são "
                   "revistos todas as semanas.",
         cadencia="quando há agentes novos", tolerancia_dias=400, deteccao="estatico"),

    # ---------- Resumo do dia ----------
    dict(id="resumo-dia", grupo="resumo", caminho="data/resumo/resumo_dia.json",
         titulo="Resumo do dia dos mercados de energia",
         descricao="Para a página Resumo do dia do site, tudo já calculado num só "
                   "ficheiro (~20 KB): o OMIE PT de hoje, de amanhã e dos últimos 14 "
                   "dias em hora de Portugal e em hora de mercado (CET), com o OMIE ES "
                   "do dia de mercado, o contexto desde 2010 e os novos máximos e mínimos "
                   "quarto-horários; o preço final nos tarifários "
                   "indexados (mediana e intervalo); Portugal entre as zonas de preço "
                   "europeias; o índice MIBGAS PT e ES; os futuros OMIP PT e "
                   "MIBGAS ES do mês, do trimestre e do ano seguintes, com a variação "
                   "face à sessão anterior e a uma semana; o ERC (último dia, 7 dias, "
                   "mês e a previsão própria); a produção por fonte do último dia completo "
                   "da REN (com o perfil quarto-horário, os picos, os recordes desde 2010 e "
                   "as comparações), as emissões de CO2 e a de hoje até agora, o consumo e o "
                   "abastecimento; a água nas albufeiras (SNIRH e InfoÁgua); as reservas "
                   "de gás PT, ES e UE; e os leilões de CO2.",
         cadencia="a cada atualização", tolerancia_dias=1, deteccao="meta:dia",
         avisos=["Deriva dos outros ficheiros deste repositório: não há nada de novo, "
                 "só as contas feitas.",
                 "No OMIE, um quarto de hora conta se o seu dia de mercado já foi "
                 "leiloado: em hora de Portugal, o último dia publicado acaba às 23:00.",
                 "Os blocos que falharam vêm a null e são listados em 'erros'."]),
    dict(id="resumo-dia-arquivo", grupo="resumo", caminho="data/resumo/*/resumo_*.json",
         titulo="Resumo do dia — arquivo",
         descricao="O resumo de cada dia, como ficou na última atualização desse dia, "
                   "num ficheiro por dia (resumo_AAAA-MM-DD.json), numa pasta por ano, desde "
                   "23/10/2026. O mesmo formato do resumo_dia.json.",
         cadencia="1 ficheiro por dia", tolerancia_dias=1, deteccao="nome_data",
         avisos=["Os dias de 23/10 a 29/11/2026, antes da página, foram reconstruídos com o "
                 "estado deste repositório no fim de cada dia (o último commit antes da "
                 "meia-noite de Lisboa). Antes de 23/10/2026 os ficheiros ainda não tinham "
                 "data_utc e não dá para os reconstruir.",
                 "Nesses dias faltam as albufeiras até 30/10 e as reservas de gás até 22/11 "
                 "(o bloco vem a null e o motivo em 'erros')."]),

    # ---------- Referência ----------
    dict(id="referencia-tecnologias", grupo="referencia",
         caminho="data/referencia/tecnologias.json",
         titulo="Tabela de tecnologias de geração",
         descricao="Traduz entre os três vocabulários de tecnologias usados "
                   "neste repositório (REN, Energy-Charts, ENTSO-E), com "
                   "categoria, fator de emissão e notas de agregação.",
         cadencia="quando as fontes mudam", tolerancia_dias=400,
         deteccao="estatico"),

    # ---------- Regulado ----------
    dict(id="regulado-perfis", grupo="regulado", caminho="data/regulado/perfis_erse_9.json",
         titulo="Perfis de consumo ERSE",
         descricao="Perfis de consumo BTN publicados pela ERSE.",
         cadencia="anual", tolerancia_dias=400, deteccao="estatico"),
    dict(id="regulado-perdas", grupo="regulado",
         caminho="data/regulado/Perdas_calculadas_*_TF.csv",
         titulo="Fatores de perdas BT e MT",
         descricao="Fatores (1+perdas) calculados a partir dos perfis de perdas da E-Redes, "
                   "um ficheiro por ano desde 2026.",
         cadencia="anual", tolerancia_dias=400, deteccao="estatico",
         avisos=["Formato fora da convenção do repositório: separador ';', vírgula "
                 "decimal, data '1/jan/2026', e 3 linhas decorativas antes do cabeçalho."]),
    dict(id="regulado-tos", grupo="regulado", caminho="data/regulado/tos_municipios.json",
         titulo="Taxa de Ocupação do Subsolo por município",
         descricao="TOS por município e respetivo ORD/CUR de gás natural.",
         cadencia="quando há alterações", tolerancia_dias=400, deteccao="estatico"),
    # Dos Excel «Quadros de Tarifas e Preços» da ERSE; atualizam-se à mão quando a ERSE publica (dezembro e nas
    # alterações a meio do ano). A última data é o início do último período
    dict(id="regulado-tarifas-historico", grupo="regulado", caminho="data/regulado/*_historico.csv",
         titulo="Tarifas de eletricidade desde 2009: TAR, tarifa regulada e tarifa social",
         descricao="As tarifas de acesso às redes em BTN e em BTE, MT, AT e MAT, a tarifa regulada de venda em BTN "
                   "(desde 2009) e a tarifa social (desde 2011), um período por cada alteração: tabela, secção, "
                   "opção, escalão de potência ou período horário, unidade e valor. Só o Continente. Fonte: ERSE.",
         cadencia="quando a ERSE publica", tolerancia_dias=400, deteccao="csv_col_iso:de",
         avisos=["A estrutura das tabelas muda ao longo dos anos (por exemplo, até 2014 a BTN até 2,3 kVA "
                 "tinha uma tabela à parte, e até 2015 a tarifa social ia só até 4,6 kVA).",
                 "A potência vem por dia; até 2021 a ERSE publicava também o valor mensal, que fica de fora."]),

]

GRUPOS = {
    "omie": "Preços de mercado (OMIE / OMIP)",
    "producao": "Produção elétrica",
    "mapas": "Europa",
    "gas": "Mercado de gás natural",
    "agregados": "Séries pré-calculadas",
    "resumo": "Resumo do dia",
    "emissoes": "Emissões",
    "precos-consumidor": "Preços ao consumidor na Europa (Eurostat)",
    "renovaveis": "Renováveis e metas 2030 (Eurostat, PNEC 2030)",
    "erc": "Encargos de regulação (REN)",
    "referencia": "Tabelas de referência",
    "regulado": "Dados regulados (ERSE / E-Redes)",
}


# ============================================================
# Inspeção
# ============================================================

def ficheiros_de(caminho):
    padrao = os.path.join(ROOT_DIR, caminho.replace("/", os.sep))
    return sorted(glob.glob(padrao)) if "*" in caminho else (
        [padrao] if os.path.exists(padrao) else [])


def _de_csv(ficheiros, coluna, iso):
    melhor = None
    for f in ficheiros:
        try:
            d = pd.read_csv(f, encoding="utf-8-sig", usecols=[coluna], dtype=str)
            s = pd.to_datetime(d[coluna], errors="coerce",
                               format=None if iso else "%d/%m/%Y").dropna()
            if len(s):
                m = s.max().date()
                melhor = m if melhor is None or m > melhor else melhor
        except Exception:
            continue
    return melhor.isoformat() if melhor else None


def _de_meta(caminho, chave):
    pasta = os.path.dirname(os.path.join(ROOT_DIR, caminho.replace("/", os.sep)))
    # Ficheiros que são eles próprios o metadata (records, hoje)
    alvo = os.path.join(ROOT_DIR, caminho.replace("/", os.sep))
    candidatos = ([alvo] if alvo.endswith(".json") and os.path.exists(alvo) else []) + \
                 [os.path.join(pasta, "metadata.json")]
    for p in candidatos:
        if not os.path.exists(p):
            continue
        try:
            j = json.load(open(p, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        no = j
        for parte in chave.split("."):
            if isinstance(no, dict) and parte in no:
                no = no[parte]
            else:
                no = None
                break
        if isinstance(no, str) and no:
            return no[:10]
    return None


def _de_meta_paises(caminho):
    pasta = os.path.dirname(os.path.join(ROOT_DIR, caminho.replace("/", os.sep).split("*")[0]))
    p = os.path.join(pasta, "metadata.json")
    if not os.path.exists(p):
        return None
    try:
        j = json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return None
    # O dataset está tão actualizado quanto o país mais atrasado.
    datas = [v["actualizado_em"][:10] for v in j.values()
             if isinstance(v, dict) and v.get("actualizado_em")]
    return min(datas) if datas else None


def ultima_data(entrada, ficheiros):
    d = entrada["deteccao"]
    if d == "omie_real":
        ts = ultima_data_real_omie()
        return ts.date().isoformat() if ts is not None else None
    if d == "meta_paises":
        return _de_meta_paises(entrada["caminho"])
    if d == "glob_max":
        if not ficheiros:
            return None
        return _de_csv([ficheiros[-1]], "dia", iso=False)
    if d == "nome_data":   # um ficheiro por dia, com a data no nome (o arquivo do resumo)
        datas = [m.group(0) for f in ficheiros
                 for m in [re.search(r"\d{4}-\d{2}-\d{2}", os.path.basename(f))] if m]
        return max(datas) if datas else None
    if d.startswith("csv_col_iso:"):
        return _de_csv(ficheiros, d.split(":", 1)[1], iso=True)
    if d.startswith("csv_col:"):
        return _de_csv(ficheiros, d.split(":", 1)[1], iso=False)
    if d.startswith("meta:"):
        chave = d.split(":", 1)[1]
        if chave == "_hoje_data":   # omie/hoje.json guarda a data dentro de "hoje"
            return _de_meta(entrada["caminho"], "hoje.data")
        return _de_meta(entrada["caminho"], chave)
    return None


def inspecionar(entrada):
    ficheiros = ficheiros_de(entrada["caminho"])
    total = sum(os.path.getsize(f) for f in ficheiros)

    linhas = None
    if len(ficheiros) == 1 and ficheiros[0].endswith(".csv"):
        try:
            with open(ficheiros[0], "r", encoding="utf-8-sig") as f:
                linhas = sum(1 for _ in f) - 1
        except OSError:
            pass

    colunas = None
    csvs = [f for f in ficheiros if f.endswith(".csv")]
    if csvs:
        try:
            colunas = list(pd.read_csv(csvs[0], encoding="utf-8-sig", nrows=0).columns)
        except Exception:
            pass

    # Para um dataset de vários ficheiros, 'caminho' é um padrão e não um URL
    # descarregável. O 'url' aponta então à pasta, e o padrão fica em 'padrao'
    # para quem quiser enumerar — senão um cliente tentaria descarregar um URL
    # com '*' lá dentro.
    # A pasta que contém o padrão: último '/' ANTES do primeiro '*'. Cortar no
    # último '/' do caminho inteiro deixaria um '*' no URL (o producao-entsoe
    # tem glob em dois níveis, .../*/*.json); cortar no '*' deixaria um prefixo
    # de nome de ficheiro, que também não é um URL.
    tem_glob = "*" in entrada["caminho"]
    base_rel = (entrada["caminho"].split("*", 1)[0].rsplit("/", 1)[0] + "/"
                if tem_glob else entrada["caminho"])

    out = {
        "id": entrada["id"],
        "titulo": entrada["titulo"],
        "descricao": entrada["descricao"],
        "grupo": entrada["grupo"],
        "caminho": base_rel,
        "url": f"{BASE_URL}/{base_rel}",
        "formato": "json" if entrada["caminho"].endswith(".json") else "csv",
        "cadencia": entrada["cadencia"],
        "tolerancia_dias": entrada["tolerancia_dias"],
        "ultima_data": ultima_data(entrada, ficheiros),
        "ficheiros": len(ficheiros),
        "bytes": total,
    }
    if tem_glob:
        out["padrao"] = entrada["caminho"]
    if linhas is not None:
        out["linhas"] = linhas
    if colunas:
        out["colunas"] = colunas
    if entrada.get("resolucao_nativa"):
        out["resolucao_nativa"] = entrada["resolucao_nativa"]
    if entrada.get("avisos"):
        out["avisos"] = entrada["avisos"]
    if entrada.get("licenca"):
        out["licenca"] = entrada["licenca"]
        out["licenca_url"] = LICENCA_RESERVADA_URL
    if entrada.get("intermedio"):
        out["intermedio"] = True
    return out


# ============================================================
# Índices das pastas
# ============================================================
# Num dataset de vários ficheiros, o 'url' aponta à pasta (ver inspecionar), e o
# GitHub Pages não lista pastas: sem um index.html lá dentro, esse URL dava 404
# — no manifesto, nas ligações do index.html e nos dados estruturados (JSON-LD)
# das páginas do site. Cada pasta ganha uma página com os ficheiros dos datasets
# que lá vivem e as ligações para as pastas de baixo que também têm índice.
#
# A página não leva tamanhos nem datas: só muda quando aparece ou desaparece um
# ficheiro, e não em cada corrida. O estado de cada dataset fica no manifesto.
#
# noindex: são listas de ficheiros, sem texto próprio; o 'follow' deixa os
# motores de busca chegar aos ficheiros a partir delas.

INDICE = "index.html"
# Um dataset com mais ficheiros do que isto tem os nomes em linha (os 108 meses
# do precos_qh, as semanas do producao-entsoe), e não um por linha
LISTA_EM_LINHA = 24

_INDICE_CSS = """:root {
  --bg: #f4f6f8; --card: #ffffff; --texto: #2c3e50; --texto-2: #5a6a7a;
  --acento: #2563eb; --borda: #dde4ea;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0f172a; --card: #1e293b; --texto: #e2e8f0; --texto-2: #94a3b8;
    --acento: #60a5fa; --borda: #334155;
  }
}
* { box-sizing: border-box; }
body { margin: 0; font-family: -apple-system, "Segoe UI", Roboto, Arial, sans-serif; background: var(--bg); color: var(--texto); line-height: 1.6; }
a { color: var(--acento); }
main { max-width: 980px; margin: 0 auto; padding: 20px 16px 60px; }
h1 { font-size: 1.35rem; margin: 6px 0 4px; overflow-wrap: anywhere; }
section { background: var(--card); border: 1px solid var(--borda); border-radius: 10px; padding: 18px 20px; margin: 16px 0; }
h2 { font-size: 1.1rem; margin: 0 0 8px; }
h3 { font-size: .95rem; margin: 14px 0 2px; color: var(--texto-2); }
p, li { font-size: .92rem; }
.nota { color: var(--texto-2); }
code { font-family: ui-monospace, Consolas, monospace; font-size: .9em; overflow-wrap: anywhere; }
ul.ficheiros { list-style: none; padding: 0; margin: 6px 0 0; }
ul.ficheiros.em-linha { display: flex; flex-wrap: wrap; gap: 2px 16px; }
"""


def _lista_ficheiros(nomes, em_linha):
    classe = "ficheiros em-linha" if em_linha else "ficheiros"
    itens = "".join(f'<li><a href="{html.escape(rel)}">{html.escape(nome)}</a></li>'
                    for rel, nome in nomes)
    return f'<ul class="{classe}">{itens}</ul>'


def _indice_html(pasta, conteudo, subpastas):
    """pasta: 'data/erc/isp/'; conteudo: [(entrada do REGISTO, ficheiros)];
    subpastas: [(caminho relativo, [títulos])]."""
    e = html.escape
    titulos = [ent["titulo"] for ent, _ in conteudo]
    seccoes = []
    for ent, ficheiros in conteudo:
        base = os.path.join(ROOT_DIR, pasta.replace("/", os.sep))
        rels = [os.path.relpath(f, base).replace(os.sep, "/") for f in ficheiros]
        # Ficheiros em subpastas (o producao-entsoe tem uma por país): um
        # bloco por subpasta, com o nome curto
        grupos = {}
        for r in rels:
            sub, _, nome = r.rpartition("/")
            grupos.setdefault(sub, []).append((r, nome))
        em_linha = len(rels) > LISTA_EM_LINHA
        if list(grupos) == [""]:
            lista = _lista_ficheiros(grupos[""], em_linha)
        else:
            lista = "".join(f"<h3>{e(sub + '/' if sub else pasta)}</h3>" + _lista_ficheiros(g, em_linha)
                            for sub, g in grupos.items())
        avisos = "".join(f"<li>{e(a)}</li>" for a in ent.get("avisos", []))
        seccoes.append(
            f'<section id="{e(ent["id"])}">\n'
            f'<h2>{e(ent["titulo"])}</h2>\n'
            f'<p>{e(ent["descricao"])}</p>\n'
            + (f'<ul>{avisos}</ul>\n' if avisos else "")
            + f'<p class="nota">{len(ficheiros)} ficheiro{"" if len(ficheiros) == 1 else "s"} · <code>{e(ent["caminho"])}</code> · '
              f'{e(ent["cadencia"])}</p>\n'
            f'{lista}\n'
            f'</section>')
    if subpastas:
        itens = "".join(f'<li><a href="{e(rel)}">{e(rel)}</a> — {e("; ".join(t))}</li>'
                        for rel, t in subpastas)
        seccoes.append(f'<section>\n<h2>Pastas dentro desta</h2>\n<ul>{itens}</ul>\n</section>')
    descricao = "Ficheiros de " + "; ".join(titulos) + ". Licença CC BY 4.0."
    return f"""<!DOCTYPE html>
<html lang="pt-PT">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{e(pasta)} — Dados Abertos de Energia | Tiago Felícia</title>
<meta name="description" content="{e(descricao)}">
<meta name="robots" content="noindex, follow">
<link rel="icon" type="image/svg+xml" href="https://www.tiagofelicia.pt/images/favicon.svg">
<style>
{_INDICE_CSS}</style>
</head>
<body>
<main>
<p><a href="/">← Catálogo dos dados</a></p>
<h1><code>{e(pasta)}</code></h1>
<p class="nota">Os ficheiros desta pasta, sob licença <a href="https://creativecommons.org/licenses/by/4.0/deed.pt">CC BY 4.0</a> (atribuição: Tiago Felícia — www.tiagofelicia.pt). A última data de cada dataset está no <a href="/data/manifest.json">manifest.json</a> e no <a href="/status.html">estado dos dados</a>.</p>
{chr(10).join(seccoes)}
</main>
</body>
</html>
"""


# Pastas de ficheiros soltos (um dataset por ficheiro) para onde as páginas do site ligam
PASTAS_COM_INDICE = ("data/gas/", "data/renovaveis/")


def escrever_indices():
    """Escreve (ou deixa como está) o index.html de cada pasta de um dataset de
    vários ficheiros e das PASTAS_COM_INDICE. Devolve (pastas, escritas)."""
    pastas = {}
    for ent in REGISTO:
        if "*" not in ent["caminho"] and os.path.dirname(ent["caminho"]) + "/" not in PASTAS_COM_INDICE:
            continue
        ficheiros = ficheiros_de(ent["caminho"])
        if not ficheiros:
            continue
        pasta = ent["caminho"].split("*", 1)[0].rsplit("/", 1)[0] + "/"
        pastas.setdefault(pasta, []).append((ent, ficheiros))
    escritas = 0
    for pasta, conteudo in sorted(pastas.items()):
        subpastas = [(p[len(pasta):], [ent["titulo"] for ent, _ in c])
                     for p, c in sorted(pastas.items()) if p != pasta and p.startswith(pasta)]
        novo = _indice_html(pasta, conteudo, subpastas)
        alvo = os.path.join(ROOT_DIR, pasta.replace("/", os.sep), INDICE)
        try:
            igual = open(alvo, encoding="utf-8", newline="").read() == novo
        except OSError:
            igual = False
        if not igual:
            with open(alvo, "w", encoding="utf-8", newline="") as f:
                f.write(novo)
            escritas += 1
    return len(pastas), escritas


def main():
    p = argparse.ArgumentParser(description="Gera data/manifest.json.")
    p.add_argument("--verificar", action="store_true",
                   help="não escreve; sai !=0 se faltarem ficheiros ou datas")
    args = p.parse_args()

    print(f"📋 Manifesto — {len(REGISTO)} datasets registados\n")
    datasets, problemas = [], []
    for entrada in REGISTO:
        d = inspecionar(entrada)
        datasets.append(d)
        if d["ficheiros"] == 0:
            problemas.append(f"{d['id']}: nenhum ficheiro em {d['caminho']}")
            estado = "AUSENTE"
        elif d["ultima_data"] is None and entrada["deteccao"] != "estatico":
            problemas.append(f"{d['id']}: não foi possível determinar a última data")
            estado = "SEM DATA"
        else:
            estado = d["ultima_data"] or "estático"
        mb = d["bytes"] / 1e6
        print(f"  {d['id']:24s} {d['ficheiros']:5d} fich. {mb:8.2f} MB  {estado}")

    manifesto = {
        "gerado_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "repositorio": "https://github.com/tiagofelicia/dados-energia",
        "base_url": BASE_URL,
        "licenca": "CC BY 4.0",
        "licenca_url": "https://creativecommons.org/licenses/by/4.0/",
        "atribuicao": "Dados: Tiago Felícia — www.tiagofelicia.pt "
                      "(fontes originais: OMIE, REN, ENTSO-E, MIBGAS, GIE AGSI), "
                      "via dados.tiagofelicia.pt",
        # Fora da CC BY 4.0 (ver a NOTA no topo)
        "licenca_excecoes": [{
            "caminho": "data/simuladores/",
            "licenca": LICENCA_RESERVADA,
            "url": LICENCA_RESERVADA_URL,
        }, {
            "caminho": "data/omie/precos-horarios.csv",
            "licenca": LICENCA_RESERVADA,
            "url": LICENCA_RESERVADA_URL,
            "nota": "As versões publicadas antes desta exceção (dezembro de 2026) "
                    "continuam sob a CC BY 4.0.",
        }],
        "grupos": GRUPOS,
        "datasets": datasets,
        "totais": {
            "datasets": len(datasets),
            "ficheiros": sum(d["ficheiros"] for d in datasets),
            "bytes": sum(d["bytes"] for d in datasets),
        },
    }

    if problemas:
        print(f"\n⚠️  {len(problemas)} problema(s):")
        for x in problemas:
            print(f"     {x}")

    if args.verificar:
        print("\n(--verificar: nada foi escrito)")
        sys.exit(1 if problemas else 0)

    novo = json.dumps(manifesto, ensure_ascii=False, indent=1, sort_keys=True)
    antigo = None
    if os.path.exists(SAIDA):
        try:
            a = json.load(open(SAIDA, encoding="utf-8"))
            b = json.loads(novo)
            a.pop("gerado_em", None)
            b.pop("gerado_em", None)
            antigo = a == b
        except (OSError, ValueError):
            antigo = False
    if antigo is True:
        print(f"\n= data/manifest.json (sem alterações)")
    else:
        with open(SAIDA, "w", encoding="utf-8", newline="") as f:
            f.write(novo + "\n")
        t = manifesto["totais"]
        print(f"\n✓ data/manifest.json — {t['datasets']} datasets · "
              f"{t['ficheiros']} ficheiros · {t['bytes'] / 1e6:.0f} MB")

    n, escritas = escrever_indices()
    print(f"✓ {n} índices de pastas ({INDICE}): "
          + (f"{escritas} reescrito(s)" if escritas else "sem alterações"))

    if problemas:
        sys.exit(1)


if __name__ == "__main__":
    main()
