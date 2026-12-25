#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
validar_dados.py
Verifica se o que este repositório publica está de facto bom para publicar.

PARA QUE SERVE
--------------
Os bots correm sozinhos e ficam todos verdes desde que o script não rebente.
Isso não chega: um ficheiro pode parar de ser escrito, uma fonte pode mudar o
nome de uma coluna, uma chave mal escolhida pode apagar linhas em silêncio.
Nada disto levanta excepção — e portanto nada disto apareceu alguma vez no
Actions.

Já aconteceu três vezes:

  * O omip_historico_<ANO>.csv esteve SETE DIAS sem ser actualizado, entre 10 e
    17/09/2026, porque o step que o escrevia ficou órfão ao reorganizar o
    workflow. Todos os workflows verdes, nenhum aviso, e o site a servir a mesma
    sessão OMIP durante uma semana.
  * O mibgas_ttf_spread.csv perdeu 684 cotações (6% do ficheiro) por a chave de
    deduplicação não incluir a entrega: os produtos de estação W e S cotam duas
    estações ao mesmo tempo e colapsavam numa linha só.
  * O preco_ultimo do mibgas_futuros.csv foi documentado como a coluna de
    referência quando está 0% preenchido antes de 2023.

O manifesto já declara a tolerância de atraso de cada dataset — o campo
tolerancia_dias, um por entrada, escolhido à mão para cada cadência. Só que até
hoje ninguém o lia. Este script é quem passa a lê-lo.

O QUE VERIFICA
--------------
  existência   os ficheiros do padrão existem e não são de zero bytes
  frescura     ultima_data + tolerancia_dias >= hoje
  colunas      as colunas de que o site depende continuam lá
  chave        a chave natural não tem duplicados (e, se declarada crescente,
               vem sempre a subir pela ordem do ficheiro)
  calendário   96 quartos por dia, 92 e 100 nos dois dias de mudança de hora
  quartos      nos mapas de preços, cada zona-dia tem os quartos do seu fuso e
               os dias de RO/PL/BG na moeda local estão convertidos para euros
  resolucao    a resolucao_nativa declarada corresponde aos dados
  cobertura    nenhuma coluna deixou de vir preenchida
  fecho        o ano que acabou está inteiro no histórico (OMIE e produção) e
               nenhum quarto de hora está também no ficheiro atual

As duas primeiras aplicam-se a TODOS os datasets, porque saem do manifesto. A
última, só aos dois históricos de FECHO_ANO. As outras seis só aos que estão
declarados em REGRAS: exigem conhecer o ficheiro, e mais vale não verificar do
que verificar mal.

FALSOS ALARMES
--------------
Um validador que grita sem razão é pior do que nenhum — deixa de se ler, e
depois não se lê no dia em que tem razão. Por isso:

  * ERRO só para o que é inequívoco: ficheiro em falta, prazo ultrapassado,
    coluna que desapareceu, chave duplicada, dia com linhas a mais. Sai !=0.
  * AVISO para o que pode ser legítimo: um dia incompleto, uma coluna a
    esvaziar-se. Fica no log e não chumba nada.
  * O último dia de cada ficheiro nunca é verificado ao calendário: está quase
    sempre a meio.
  * A cobertura compara o passado com as últimas 30 sessões, não com 100%.
    Vários índices chegam com um ou dois dias de atraso, e isso é normal.
  * A resolução exige apenas UMA hora distinta em 30 sessões para dar por
    quarto-horário: uma hora inteira de preços iguais acontece, trinta dias
    sem nenhuma não.

USO
---
  python validar_dados.py                   # tudo menos os datasets grandes
  python validar_dados.py --rapido          # só existência e frescura
  python validar_dados.py --id gas-futuros  # só um dataset (repetível)
  python validar_dados.py --lentos          # inclui histórico, ENTSO-E e mapas
  python validar_dados.py --so-avisar       # reporta tudo e sai sempre com 0
"""

import argparse
import calendar
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
sys.path.insert(0, SCRIPT_DIR)

# Reutiliza o registo e a deteção de data do manifesto em vez de os repetir.
# Saber qual é a "última data real" de cada dataset é a parte difícil — o
# omie_dados_atuais.csv vai até 2027, mas 111 desses dias são estimativas dos
# futuros OMIP e não contam para efeitos de frescura — e essa inteligência já
# vive no gerar_manifest.py. Duplicá-la aqui garantiria apenas que um dia as
# duas cópias diriam coisas diferentes.
from gerar_manifest import REGISTO, ficheiros_de, ultima_data  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

TZ_PT = ZoneInfo("Europe/Lisbon")
RE_DIA = re.compile(r"^\d{2}/\d{2}/\d{4}$")


# ============================================================
# Regras — o que não se infere do manifesto
# ============================================================
# colunas     as que o site e os consumidores usam. Não é o cabeçalho todo de
#             propósito: uma coluna nova é bem-vinda, uma coluna a menos não.
# chave       a chave natural. Lista, ou dicionário {ficheiro: chave} quando o
#             dataset é um padrão com ficheiros de grão diferente.
# crescente   a chave (de uma coluna) vem sempre a subir pela ordem do ficheiro.
#             É o que apanha a hora repetida de outubro fora de ordem: na
#             produção de 2024 e 2025 as duas passagens ficaram intercaladas.
# calendario  coluna de dia em DD/MM/AAAA a que se aplica a regra dos 96 quartos.
# cobertura   coluna de data ISO que define a janela recente.
# resolucao_coluna  coluna de valores com que se confere a resolucao_nativa
#             declarada no manifesto (uma qualquer que varie ao longo do dia).
# tolerante   o ficheiro tem blocos concatenados no fim e precisa do parser lento.
# quartos_por_fuso  (JSON dos mapas) cada zona-dia tem tantos valores quantos os
#             quartos do dia local da zona, com o fuso do metadata.json.
# lacunas_recentes  (JSON dos mapas) dias em falta nos últimos 60 dias, nas zonas
#             que já tinham dados antes. Corre sempre, também sem --lentos.

REGRAS = {
    # Os dois "atuais" trazem blocos TABELA_* no fim, com outro número de
    # campos; sem tolerante=True o pandas rebenta a meio.
    # A chave dos ficheiros quarto-horários é o data_utc: o 'intervalo' repete-se
    # no último domingo de outubro.
    "omie-atuais": dict(
        colunas=["dia", "hora", "intervalo", "preco_pt", "preco_es", "data_utc"],
        chave=["data_utc"], crescente=True,
        calendario="dia", resolucao_coluna="preco_pt", tolerante=True),
    "producao-atuais": dict(
        colunas=["dia", "hora", "intervalo", "Consumo", "data_utc"],
        chave=["data_utc"], crescente=True,
        calendario="dia", resolucao_coluna="Consumo", tolerante=True),
    "producao-bombagem": dict(
        colunas=["dia", "producao_bombagem_gwh"], chave=["dia"]),
    "producao-albufeiras": dict(
        colunas=["semana_inicio", "energia_gwh", "data_utc"], chave=["semana_inicio"], crescente=True),
    "producao-albufeiras-es": dict(
        colunas=["semana_inicio", "energia_gwh", "data_utc"], chave=["semana_inicio"], crescente=True),
    # O histórico de hora a hora do InfoÁgua: uma linha por hora e albufeira
    "producao-albufeiras-horario": dict(
        colunas=["data", "albufeira", "volume_pct", "cota_m", "caudal_afluente_m3s", "caudal_efluente_m3s",
                 "data_utc"],
        chave=["data_utc", "albufeira"]),
    # Os valores provisórios do InfoÁgua (pode ter só o cabeçalho, com o SNIRH em dia)
    "producao-albufeiras-provisorio": dict(
        colunas=["data", "albufeira", "volume_hm3", "volume_pct", "capacidade_hm3"],
        chave=["data", "albufeira"]),
    "producao-balanco-hidraulico": dict(
        colunas=["data", "afluente_albufeiras_gwh", "afluente_total_gwh", "afluente_util_albufeiras_gwh",
                 "producao_albufeiras_gwh", "producao_total_gwh", "bombagem_gwh", "armazenamento_gwh",
                 "armazenamento_pct", "variacao_gwh", "descarregamento_albufeiras_gwh",
                 "descarregamento_fios_agua_gwh", "descarregamento_total_gwh",
                 "descarregamento_turbinavel_gwh", "data_utc"],
        chave=["data"], crescente=True),
    "producao-albufeiras-es-mensal": dict(
        colunas=["mes", "total_gwh", "total_pct", "anuais_gwh", "anuais_pct",
                 "hiperanuais_gwh", "hiperanuais_pct"], chave=["mes"], crescente=True),
    "producao-entsoe-pt-diario": dict(
        colunas=["dia", "data_iso", "hidrica_fio_gwh", "hidrica_albufeira_gwh", "bombagem_producao_gwh",
                 "bombagem_consumo_gwh", "eolica_terra_gwh", "solar_gwh", "gas_gwh", "consumo_gwh",
                 "importacao_gwh", "exportacao_gwh", "horas_producao", "horas_consumo", "horas_trocas"],
        chave=["data_iso"], crescente=True),

    # Os históricos são ficheiros fechados: já não mudam, e por isso não vale a
    # pena relê-los a cada corrida do CI. Mas é neles que a verificação de
    # calendário rende mais numa auditoria pontual — 16 anos de cada vez, com a
    # mudança de hora a cair em dias diferentes todos os anos. Daí o --lentos.
    "omie-historico": dict(
        colunas=["dia", "hora", "intervalo", "preco_pt", "preco_es", "data_utc"],
        chave=["data_utc"], crescente=True,
        calendario="dia", resolucao_coluna="preco_pt"),
    "producao-historico": dict(
        colunas=["dia", "hora", "intervalo", "Hídrica", "Eólica", "Solar", "data_utc"],
        chave=["data_utc"], crescente=True,
        calendario="dia", resolucao_coluna="Eólica"),
    "omip-historico": dict(
        colunas=["Data", "Zona", "Contrato", "Valor"],
        chave=["Data", "Zona", "Contrato"]),

    "gas-mibgas": dict(
        colunas=["dia", "data_iso", "mibgas_pt", "mibgas_es"],
        chave=["data_iso"], cobertura="data_iso"),
    "gas-futuros": dict(
        colunas=["dia", "data_iso", "produto", "horizonte", "rotulo",
                 "entrega_inicio", "preco_ultimo", "preco_referencia"],
        # Sem entrega_inicio na chave perdiam-se as cotações de estação: os
        # produtos W e S cotam o inverno que vem e o seguinte na mesma sessão.
        chave=["data_iso", "produto", "entrega_inicio"], cobertura="data_iso"),
    "gas-ttf-spread": dict(
        colunas=["data_iso", "produto", "entrega_inicio", "spread"],
        chave=["data_iso", "produto", "entrega_inicio"], cobertura="data_iso"),

    "emissoes-eua": dict(
        colunas=["data_iso", "leilao", "contrato", "tipo", "preco_eur_t", "volume_tco2"],
        # Há dias com dois leilões e preços diferentes: a chave tem de os separar.
        chave=["data_iso", "leilao", "contrato"], cobertura="data_iso"),

    # As tecnologias ao preço: as colunas e a chave de cada período. Sem 'cobertura': as
    # tecnologias ficam vazias nos períodos sem nenhuma oferta exatamente ao preço.
    "omie-tecnologia-marginal": dict(
        colunas=["dia_mercado", "periodo", "minutos", "preco_pt", "preco_es", "tecnologias_pt",
                 "tecnologias_es", "unidades_pt", "unidades_es", "data_utc"],
        chave=["data_utc"], crescente=True),
    "omie-tecnologia-marginal-unidades": dict(
        colunas=["codigo", "nome", "lado", "grupo", "origem", "primeira", "ultima"],
        chave=["codigo"]),

    # Os preços do Eurostat: as colunas que a página /europe-consumer-prices lê. Sem
    # 'cobertura': um país pode deixar de publicar uma faixa (fica confidencial).
    "precos-consumidor-eletricidade": dict(
        colunas=["periodo", "pais", "banda", "sem_impostos", "sem_iva", "pps_sem_impostos", "pps_sem_iva", "estado"],
        chave=["periodo", "pais", "banda"]),
    "precos-consumidor-gas": dict(
        colunas=["periodo", "pais", "banda", "sem_impostos", "sem_iva", "pps_sem_impostos", "pps_sem_iva", "estado"],
        chave=["periodo", "pais", "banda"]),
    "precos-consumidor-eletricidade-componentes": dict(
        colunas=["ano", "pais", "banda", "energia_fornecimento", "redes", "impostos_taxas", "iva",
                 "impostos_renovaveis", "impostos_capacidade", "impostos_ambientais",
                 "impostos_nuclear", "impostos_outros", "estado"],
        chave=["ano", "pais", "banda"]),
    "precos-consumidor-gas-componentes": dict(
        colunas=["ano", "pais", "banda", "energia_fornecimento", "redes", "impostos_taxas", "iva",
                 "impostos_renovaveis", "impostos_capacidade", "impostos_ambientais",
                 "impostos_nuclear", "impostos_outros", "estado"],
        chave=["ano", "pais", "banda"]),

    # Sem 'cobertura' de propósito: as componentes do isp (rt_phf_eur, por
    # exemplo) passam semanas vazias por razões legítimas, e o alarme de
    # "coluna morta" dispararia sem haver defeito.
    # O 'dia' do isp é o dia de MERCADO, mas a regra dos 92/96/100 quartos vale
    # na mesma: a mudança de hora cai no mesmo domingo em Portugal e em Espanha.
    "erc-isp": dict(
        colunas=["dia", "data_iso", "periodo", "data_utc", "consumo_mwh",
                 "erc_total_eur", "erc_total_eur_mwh"],
        chave=["data_iso", "periodo"], calendario="dia"),
    "erc-brp": dict(
        colunas=["data_iso", "periodo", "minutos", "brp", "unidade_liquidacao", "erc_eur"],
        chave=["data_iso", "periodo", "brp", "unidade_liquidacao"]),
    "erc-tipo": dict(
        colunas=["data_iso", "periodo", "codigo", "quantidade", "valor_eur"],
        chave=["data_iso", "periodo", "codigo"]),
    "erc-codigos": dict(
        colunas=["codigo", "tipo", "subtipo", "unidade"], chave=["codigo"]),
    "erc-agentes": dict(
        colunas=["codigo", "nome", "unidade_programacao", "tipo_unidade"], chave=["codigo"]),

    # Até 24/10/2026 os mapas tinham sempre 96 valores, também nos dias de mudança
    # de hora. Um dia escrito outra vez à maneira antiga, ou uma zona com o fuso
    # errado, volta a dar 96 onde devia dar 92 ou 100.
    "mapas-precos": dict(quartos_por_fuso=True, lacunas_recentes=True),

    # Padrões cujos ficheiros têm grão diferente: cada um com a sua chave.
    "agregados-omie": dict(
        chave={"omie_diario.csv": ["data_iso"], "omie_mensal.csv": ["mes"],
               "omie_anual.csv": ["ano"]}),
    "agregados-producao": dict(
        chave={"producao_diario.csv": ["data_iso"], "producao_mensal.csv": ["mes"],
               "producao_anual.csv": ["ano"]}),
    "emissoes": dict(
        chave={"intensidade_diaria.csv": ["data_iso"], "intensidade_mensal.csv": ["mes"],
               "intensidade_anual.csv": ["ano"],
               "intensidade_perfil_horario.csv": ["ano", "hora"]}),
}

# Datasets pesados, verificados a fundo só com --lentos. O histórico são 33 MB
# de OMIE e 127 MB de ENTSO-E: relê-los a cada corrida do CI não paga o que dá,
# porque são ficheiros fechados que já não mudam. A frescura desses continua a
# ser verificada sempre — é barata e é a que interessa.
LENTOS = {"omie-historico", "producao-historico", "producao-entsoe",
          "mapas-precos", "mapas-producao", "erc-brp", "erc-tipo"}

# Os históricos com um ficheiro por ano, e o ficheiro atual de onde cada ano sai quando acaba
FECHO_ANO = {"omie-historico": "omie-atuais", "producao-historico": "producao-atuais"}

# Zonas-dias que ficaram com os 96 valores antigos quando se refizeram os dias de
# mudança de hora, a 24/10/2026: a ENTSO-E já não tem estes dias da IT-Calabria.
MAPA_96_ANTIGOS = {("IT-Calabria", d) for d in (
    "2018-03-25", "2018-10-28", "2019-03-31", "2019-10-27", "2020-03-29", "2020-10-25")}

# Zonas que a ENTSO-E entregava na moeda local até estas datas. O
# corrigir_moeda_precos_qh.py converteu-as para euros e marcou cada zona-dia com
# moeda_original e taxa_cambio: sem a marca, o dia ainda está em RON/PLN/BGN.
MAPA_MOEDA_LOCAL = {"RO": ("RON", "2021-06-17"), "PL": ("PLN", "2019-11-19"),
                    "BG": ("BGN", "2022-01-21")}


class Relatorio:
    """Acumula o que se encontrou. ERRO chumba a corrida, AVISO não."""

    def __init__(self):
        self.erros = []
        self.avisos = []
        self._atual = None

    def dataset(self, ident):
        self._atual = ident

    def erro(self, msg):
        self.erros.append((self._atual, msg))
        print(f"  ERRO   {msg}")

    def aviso(self, msg):
        self.avisos.append((self._atual, msg))
        print(f"  aviso  {msg}")


# ============================================================
# Auxiliares
# ============================================================

def quartos_esperados(d, tz=TZ_PT):
    """
    Quartos-de-hora de um dia civil (português, se não se der outro fuso): 96,
    ou 92/100 nos dias em que o relógio muda. Calculado com o fuso e não fixado
    a 96 justamente para que um dia de 100 linhas em Junho continue a contar
    como erro.
    """
    ini = datetime(d.year, d.month, d.day, tzinfo=tz)
    fim = datetime(d.year, d.month, d.day, tzinfo=tz) + timedelta(days=1)
    horas = (fim.astimezone(timezone.utc) - ini.astimezone(timezone.utc)).total_seconds() / 3600
    return int(horas * 4)


def ler_csv(caminho, colunas=None, tolerante=False):
    kw = dict(encoding="utf-8-sig", dtype=str)
    if colunas:
        kw["usecols"] = colunas
    if tolerante:
        kw.update(engine="python", on_bad_lines="skip")
    return pd.read_csv(caminho, **kw)


def amostra(valores, n=3):
    v = list(valores)
    resto = f" (+{len(v) - n})" if len(v) > n else ""
    return ", ".join(str(x) for x in v[:n]) + resto


def csvs(ficheiros):
    return [f for f in ficheiros if f.endswith(".csv")]


# ============================================================
# Verificações
# ============================================================

def ver_existencia(entrada, ficheiros, rel):
    if not ficheiros:
        rel.erro(f"nenhum ficheiro em {entrada['caminho']}")
        return False
    vazios = [os.path.basename(f) for f in ficheiros if os.path.getsize(f) == 0]
    if vazios:
        rel.erro(f"ficheiro(s) de 0 bytes: {amostra(vazios)}")
        return False
    return True


def ver_frescura(entrada, ficheiros, hoje, rel):
    """O coração do script: é isto que teria apanhado o OMIP parado 7 dias."""
    if entrada["deteccao"] == "estatico":
        return None
    try:
        ud = ultima_data(entrada, ficheiros)
    except Exception as e:
        rel.erro(f"falhou a determinar a última data: {type(e).__name__}: {e}")
        return None
    if not ud:
        rel.erro("não foi possível determinar a última data")
        return None

    atraso = (hoje - date.fromisoformat(ud)).days
    tol = entrada["tolerancia_dias"]

    # Um catálogo que se adianta cega a verificação de frescura: enquanto a data
    # declarada estiver no futuro, o atraso é negativo e nada dispara, mesmo que
    # a recolha tenha parado. Tolera-se um dia — vários datasets publicam
    # legitimamente o day-ahead de amanhã — e avisa-se a partir daí.
    #
    # Foi assim que se apanhou o mapas-producao a declarar-se actualizado até
    # depois de amanhã: os países em EET publicam alguns slots iniciais desse
    # dia e o máximo do ficheiro subia com eles. Três dias de cegueira para um
    # dataset com tolerância declarada de um.
    if atraso < -1:
        rel.aviso(f"última data {ud} está {-atraso} dias no futuro — "
                  f"a frescura deste dataset não está a ser verificada")
        return ud

    if atraso > tol:
        rel.erro(f"parado há {atraso} dias — última data {ud}, "
                 f"tolerância {tol} ({entrada['cadencia']})")
    elif atraso == tol:
        rel.aviso(f"no limite: {atraso} dias desde {ud}, tolerância {tol}")
    return ud


def ver_colunas(regra, ficheiros, rel):
    exigidas = regra.get("colunas")
    if not exigidas:
        return
    for f in csvs(ficheiros):
        nome = os.path.basename(f)
        try:
            presentes = list(pd.read_csv(f, encoding="utf-8-sig", nrows=0).columns)
        except Exception as e:
            rel.erro(f"{nome}: cabeçalho ilegível ({type(e).__name__})")
            continue
        em_falta = [c for c in exigidas if c not in presentes]
        if em_falta:
            rel.erro(f"{nome}: colunas em falta: {', '.join(em_falta)}")


def ver_chave(regra, ficheiros, rel):
    chave = regra.get("chave")
    if not chave:
        return
    for f in csvs(ficheiros):
        nome = os.path.basename(f)
        cols = chave.get(nome) if isinstance(chave, dict) else chave
        if not cols:
            continue
        try:
            d = ler_csv(f, colunas=cols, tolerante=regra.get("tolerante", False))
        except Exception as e:
            rel.erro(f"{nome}: não abriu para verificar a chave "
                     f"({type(e).__name__}: {e})")
            continue
        if regra.get("tolerante"):
            # As linhas dos blocos TABELA_* do fim não têm a chave
            d = d.dropna(subset=cols, how="all")
        dup = d[d.duplicated(subset=cols, keep=False)]
        if len(dup):
            exemplos = [" | ".join(r) for r in dup[cols].head(3).astype(str).values]
            rel.erro(f"{nome}: {len(dup)} linhas com chave "
                     f"({', '.join(cols)}) repetida — exemplos: {amostra(exemplos)}")
        if regra.get("crescente"):
            v = d[cols[0]].astype(str).to_numpy()
            fora = (v[1:] <= v[:-1]).nonzero()[0]
            if len(fora):
                i = fora[0]
                rel.erro(f"{nome}: {len(fora)} linhas fora de ordem pela {cols[0]} "
                         f"— a 1.ª: {v[i]} seguida de {v[i + 1]}")


def ver_calendario(regra, ficheiros, ultima, rel):
    """
    96 quartos por dia, 92 e 100 nos dois dias de mudança de hora.

    Não verifica o último dia do ficheiro (está a meio) nem os dias posteriores
    à última data real — no OMIE esses são estimativas dos futuros OMIP, com
    dias completos que nada têm a ver com publicação de mercado.
    """
    col = regra.get("calendario")
    if not col:
        return
    limite = date.fromisoformat(ultima) if ultima else None
    for f in csvs(ficheiros):
        nome = os.path.basename(f)
        try:
            d = ler_csv(f, colunas=[col], tolerante=regra.get("tolerante", False))
        except Exception as e:
            rel.erro(f"{nome}: não abriu para verificar o calendário "
                     f"({type(e).__name__})")
            continue
        # Os blocos TABELA_* trazem lixo nesta coluna ("Contrato", "FPB Wk39-26"):
        # só passam as linhas com uma data DD/MM/AAAA a sério.
        dias = d[d[col].fillna("").str.match(RE_DIA)][col]
        if dias.empty:
            rel.aviso(f"{nome}: nenhuma data válida na coluna '{col}'")
            continue
        contagem = dias.value_counts()
        datas = {s: datetime.strptime(s, "%d/%m/%Y").date() for s in contagem.index}
        ultimo_no_ficheiro = max(datas.values())

        curtos, longos = [], []
        for texto, n in contagem.items():
            dia = datas[texto]
            # Saltar só o dia vivo — o da última data real, que está a meio — e
            # o que vem depois dele. O 31/12 de um ficheiro histórico fechado
            # está completo e tem de ser verificado como qualquer outro; saltar
            # o último dia de CADA ficheiro deixava 32 dias por verificar.
            if limite is not None:
                if dia >= limite:
                    continue
            elif dia == ultimo_no_ficheiro:
                continue
            esperado = quartos_esperados(dia)
            if n < esperado:
                curtos.append(f"{texto} ({n}/{esperado})")
            elif n > esperado:
                longos.append(f"{texto} ({n}/{esperado})")

        # A mais é sempre erro: são linhas duplicadas ou de outro dia.
        if longos:
            rel.erro(f"{nome}: {len(longos)} dia(s) com linhas a mais: "
                     f"{amostra(sorted(longos))}")
        # A menos pode ser uma falha de publicação da fonte, que se recupera
        # sozinha na corrida seguinte. Avisa, não chumba.
        if curtos:
            rel.aviso(f"{nome}: {len(curtos)} dia(s) incompleto(s): "
                      f"{amostra(sorted(curtos))}")


def ver_resolucao(entrada, regra, ficheiros, ultima, rel, janela=30):
    """
    Confirma que a resolucao_nativa declarada no manifesto corresponde ao que
    está no ficheiro. Uma declaração que ninguém confere apodrece: se uma das
    zonas ou mercados ainda horários passar a 15 minutos, ou o contrário, o
    catálogo passa a mentir sem que nada falhe.

    O teste é grosseiro de propósito. Declarado 15 minutos, basta UMA hora nas
    últimas 30 sessões com quartos diferentes: preços planos durante uma hora
    inteira acontecem (mínimos, máximos, horas a zero), mas trinta dias sem um
    único quarto distinto não acontecem se a fonte publicar mesmo a 15 minutos.
    Declarado 60, o simétrico: nenhuma hora pode variar.
    """
    col = regra.get("resolucao_coluna")
    periodos = entrada.get("resolucao_nativa")
    if not col or not periodos or not ultima:
        return

    def periodo_de(dia_iso):
        """O período que se aplica a uma data. None se nenhum, ou se tiver
        excepções por zona — essas esta verificação simples não sabe resolver."""
        for p in periodos:
            if ((p["de"] is None or p["de"] <= dia_iso)
                    and (p["ate"] is None or dia_iso <= p["ate"])):
                return None if p.get("excepcoes") else p
        return None

    for f in csvs(ficheiros):
        nome = os.path.basename(f)
        try:
            d = ler_csv(f, colunas=["dia", "intervalo", col],
                        tolerante=regra.get("tolerante", False))
        except Exception:
            continue
        d = d[d["dia"].fillna("").str.match(RE_DIA)]
        dias = [x for x in d["dia"].unique()
                if datetime.strptime(x, "%d/%m/%Y").date() < date.fromisoformat(ultima)]
        if not dias:
            continue
        dias = sorted(dias, key=lambda s: datetime.strptime(s, "%d/%m/%Y").date())[-janela:]

        # O período tem de sair das datas DESTE ficheiro, não da última data do
        # dataset: num padrão como omie_historico_*.csv o ficheiro de 2010 e o de
        # 2025 estão em lados opostos da mudança de 01/10/2025.
        ref = max(datetime.strptime(x, "%d/%m/%Y").date() for x in dias).isoformat()
        aplicavel = periodo_de(ref)
        if not aplicavel:
            continue
        esperado = aplicavel["intervalo_minutos"]
        if esperado not in (15, 60):
            continue

        recente = d[d["dia"].isin(dias)]

        grupos = recente.groupby(["dia", recente["intervalo"].str[1:3]])[col]
        horas_que_variam = int((grupos.nunique(dropna=False) > 1).sum())
        total_horas = int(grupos.ngroups)

        if esperado == 15 and horas_que_variam == 0:
            rel.aviso(f"{nome}: resolucao_nativa declara 15 min, mas nenhuma das "
                      f"{total_horas} horas das últimas {len(dias)} sessões tem "
                      f"quartos distintos — parece horário replicado")
        elif esperado == 60 and horas_que_variam:
            rel.aviso(f"{nome}: resolucao_nativa declara 60 min, mas "
                      f"{horas_que_variam} de {total_horas} horas têm quartos "
                      f"distintos — a fonte parece já publicar a 15 min")


def ver_cobertura(regra, ficheiros, rel, janela=30):
    """
    Uma coluna que estava preenchida e deixou de vir. É o sintoma de a fonte ter
    mudado sem avisar, e não levanta excepção nenhuma: o ficheiro continua a ser
    escrito, só que com uma coluna vazia.

    Compara com as últimas sessões e não com o ficheiro todo porque várias
    destas colunas têm cobertura histórica baixa por razões legítimas — o
    preco_ultimo do MIBGAS só existe a partir de 2023, e isso não é defeito.
    """
    col_data = regra.get("cobertura")
    if not col_data:
        return
    for f in csvs(ficheiros):
        nome = os.path.basename(f)
        try:
            d = ler_csv(f, tolerante=regra.get("tolerante", False))
        except Exception:
            continue  # ver_chave e ver_colunas já terão reportado
        if col_data not in d.columns:
            continue
        sessoes = sorted(x for x in d[col_data].dropna().unique())[-janela:]
        if not sessoes:
            continue
        recente = d[d[col_data].isin(sessoes)]
        mortas = [c for c in d.columns
                  if d[c].notna().any() and not recente[c].notna().any()]
        if mortas:
            rel.aviso(f"{nome}: coluna(s) preenchidas no passado e vazias nas "
                      f"últimas {len(sessoes)} sessões: {', '.join(mortas)}")


def ver_quartos_mapa(regra, ficheiros, rel):
    """
    Nos mapas de preços, cada zona-dia tem os quartos do seu dia local: 96, ou
    92/100 nos dias de mudança de hora. O fuso de cada zona é o do metadata.json
    (fusos), o mesmo que o site usa para pôr os valores no relógio.

    Ao contrário do calendário dos CSV, verifica também o último dia: aqui o
    número de valores não depende do que já foi publicado, porque um dia a meio
    tem os quartos todos, com null nos que faltam.

    Confere também a moeda: os dias de RO, PL e BG que vinham em RON, PLN e BGN
    têm de estar convertidos (moeda_original e taxa_cambio), e nenhum outro dia
    pode ter essa marca.
    """
    if not regra.get("quartos_por_fuso"):
        return
    meses = [f for f in ficheiros if re.search(r"\d{4}-\d{2}\.json$", f)]
    if not meses:
        return
    try:
        with open(os.path.join(os.path.dirname(meses[0]), "metadata.json"),
                  encoding="utf-8") as fh:
            fusos = json.load(fh)["fusos"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        rel.erro(f"metadata.json sem fusos ({type(e).__name__}): não há com que "
                 f"verificar os quartos de cada zona")
        return
    errados, sem_fuso, por_converter, fora = [], set(), [], []
    for f in meses:
        nome = os.path.basename(f)
        try:
            with open(f, encoding="utf-8") as fh:
                mes = json.load(fh)
        except (OSError, ValueError) as e:
            rel.erro(f"{nome}: ilegível ({type(e).__name__})")
            continue
        for dia, zonas in mes.items():
            for zona, s in zonas.items():
                if zona not in fusos:
                    sem_fuso.add(zona)
                    continue
                n = len(s.get("values") or [])
                esperado = quartos_esperados(date.fromisoformat(dia), ZoneInfo(fusos[zona]))
                if n != esperado and (zona, dia) not in MAPA_96_ANTIGOS:
                    errados.append(f"{zona} {dia} ({n}/{esperado})")
                local = MAPA_MOEDA_LOCAL.get(zona)
                if local and dia <= local[1]:
                    if s.get("moeda_original") != local[0] or not s.get("taxa_cambio"):
                        por_converter.append(f"{zona} {dia}")
                elif "moeda_original" in s:
                    fora.append(f"{zona} {dia} ({s['moeda_original']})")
    if sem_fuso:
        rel.erro(f"zona(s) sem fuso no metadata.json: {amostra(sorted(sem_fuso))}")
    if errados:
        rel.erro(f"{len(errados)} zona-dia(s) com um número de valores diferente dos "
                 f"quartos do dia local: {amostra(errados)}")
    if por_converter:
        rel.erro(f"{len(por_converter)} zona-dia(s) ainda na moeda local (sem moeda_original): "
                 f"{amostra(por_converter)}")
    if fora:
        rel.erro(f"{len(fora)} zona-dia(s) com moeda_original fora dos períodos conhecidos: "
                 f"{amostra(fora)}")


def ver_lacunas_mapa(regra, ficheiros, ultima, rel, janela=60):
    """
    Dias em falta nos últimos 'janela' dias, nas zonas que já tinham dados antes.
    É o sintoma de uma corrida em que o ENTSO-E falhou numa zona: a recolha diária
    volta a tentar os últimos 30 dias, e o que sobrar aparece aqui. Aviso, não
    erro: há zonas em que a fonte falha de vez (XK, por exemplo). Os dois últimos
    dias ficam de fora, porque ainda podem estar a ser publicados.
    """
    if not regra.get("lacunas_recentes") or not ultima:
        return
    fim = date.fromisoformat(ultima) - timedelta(days=2)
    ini = fim - timedelta(days=janela - 1)
    pasta = os.path.dirname(ficheiros[0])
    meses = sorted({(ini - timedelta(days=31)).isoformat()[:7], ini.isoformat()[:7],
                    (ini + timedelta(days=31)).isoformat()[:7], fim.isoformat()[:7]})
    presentes, antes = {}, set()
    for ym in meses:
        f = os.path.join(pasta, f"{ym}.json")
        if not os.path.exists(f):
            continue
        with open(f, encoding="utf-8") as fh:
            for dia, zonas in json.load(fh).items():
                for z in zonas:
                    if dia < ini.isoformat():
                        antes.add(z)
                    else:
                        presentes.setdefault(z, set()).add(dia)
    falta = []
    for z in sorted(antes):
        d = ini
        while d <= fim:
            if d.isoformat() not in presentes.get(z, set()):
                falta.append(f"{z} {d.isoformat()}")
            d += timedelta(days=1)
    if falta:
        rel.aviso(f"{len(falta)} zona-dia(s) em falta entre {ini} e {fim} (a recolha diária "
                  f"volta a tentar os últimos 30 dias; o resto com refazer=lacunas): {amostra(falta, 6)}")


def ver_fecho_ano(ident, ficheiros, hoje, rel):
    """O ano que acabou passou inteiro para o histórico e não ficou também no ficheiro atual.

    Quem o fecha são os bots do OMIE e da REN, nas primeiras corridas de janeiro. Se
    falharem, o ano desaparece do site, e a tolerância de 400 dias dos históricos não o
    deixa ver. Corre sempre, também sem --lentos. Só conta a partir de 2 de janeiro, para
    dar o dia 1 inteiro a essas corridas.
    """
    if ident not in FECHO_ANO:
        return
    ano = (hoje - timedelta(days=1)).year - 1
    esperados = 96 * (366 if calendar.isleap(ano) else 365)
    do_ano = [f for f in ficheiros if f.endswith(f"_{ano}.csv")]
    if not do_ano:
        rel.erro(f"falta o ficheiro de {ano}: o ano não foi fechado")
    else:
        n = ler_csv(do_ano[0], ["data_utc"])["data_utc"].nunique()
        if n != esperados:
            rel.erro(f"{os.path.basename(do_ano[0])}: {n} quartos de hora distintos, esperados {esperados}")

    atual = next(e for e in REGISTO if e["id"] == FECHO_ANO[ident])
    no_atual = {u for f in ficheiros_de(atual["caminho"])
                for u in ler_csv(f, ["data_utc"], tolerante=True)["data_utc"].dropna()}
    repetidos = no_atual & set(ler_csv(ficheiros[-1], ["data_utc"])["data_utc"].dropna())
    if repetidos:
        rel.erro(f"{len(repetidos)} quarto(s) de hora de {os.path.basename(ficheiros[-1])} estão também no "
                 f"ficheiro atual e contam a dobrar nos agregados: {amostra(sorted(repetidos))}")


# ============================================================

def main():
    p = argparse.ArgumentParser(
        description="Valida os datasets publicados contra o que o manifesto promete.")
    p.add_argument("--rapido", action="store_true",
                   help="só existência e frescura; salta chave, calendário e cobertura")
    p.add_argument("--id", action="append", metavar="ID",
                   help="validar só este dataset (repetível)")
    p.add_argument("--lentos", action="store_true",
                   help="verificar a fundo também os datasets grandes")
    p.add_argument("--so-avisar", dest="so_avisar", action="store_true",
                   help="reportar tudo mas sair sempre com 0")
    args = p.parse_args()

    if args.id:
        desconhecidos = set(args.id) - {e["id"] for e in REGISTO}
        if desconhecidos:
            print(f"id(s) desconhecido(s): {', '.join(sorted(desconhecidos))}",
                  file=sys.stderr)
            return 2

    hoje = datetime.now(timezone.utc).date()
    rel = Relatorio()
    entradas = [e for e in REGISTO if not args.id or e["id"] in args.id]

    print(f"validar_dados — {len(entradas)} datasets · hoje {hoje.isoformat()} (UTC)")
    print()

    for entrada in entradas:
        ident = entrada["id"]
        rel.dataset(ident)
        antes = len(rel.erros) + len(rel.avisos)
        print(ident)

        ficheiros = ficheiros_de(entrada["caminho"])
        if not ver_existencia(entrada, ficheiros, rel):
            continue
        ultima = ver_frescura(entrada, ficheiros, hoje, rel)

        regra = REGRAS.get(ident)
        if not args.rapido:
            ver_fecho_ano(ident, ficheiros, hoje, rel)
        if regra and not args.rapido:
            ver_lacunas_mapa(regra, ficheiros, ultima, rel)
        if regra and not args.rapido and (args.lentos or ident not in LENTOS):
            ver_colunas(regra, ficheiros, rel)
            ver_chave(regra, ficheiros, rel)
            ver_calendario(regra, ficheiros, ultima, rel)
            ver_resolucao(entrada, regra, ficheiros, ultima, rel)
            ver_cobertura(regra, ficheiros, rel)
            ver_quartos_mapa(regra, ficheiros, rel)

        if len(rel.erros) + len(rel.avisos) == antes:
            n = len(ficheiros)
            detalhe = f"{n} ficheiros" if n > 1 else os.path.basename(ficheiros[0])
            print(f"  ok     {detalhe}" + (f" · até {ultima}" if ultima else ""))

    print()
    print("=" * 66)
    print(f"{len(entradas)} datasets · {len(rel.erros)} erro(s) · {len(rel.avisos)} aviso(s)")
    if rel.erros:
        print()
        print("ERROS:")
        for ident, msg in rel.erros:
            print(f"  {ident}: {msg}")

    if rel.erros and not args.so_avisar:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
