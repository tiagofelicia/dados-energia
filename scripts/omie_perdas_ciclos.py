#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
omie_perdas_ciclos.py
Ficheiros por ano da tabela OMIE_PERDAS_CICLOS do simulador de eletricidade.

O QUE HÁ
--------
  base/OMIE_PERDAS_CICLOS_base_AAAA.csv   exportada pelo autor, uma vez por ano:
                                          o calendário (Data, Hora), os ciclos
                                          horários, os perfis BTN e as perdas
  csv/OMIE_PERDAS_CICLOS_AAAA.csv         publicada: a base + OMIE + ERC
  csv/OMIE_PERDAS_CICLOS.csv              transição: ano anterior + ano atual num
                                          só ficheiro, para as versões publicadas
                                          dos simuladores que ainda o leem
  csv/OMIE_PERDAS_CICLOS_janela.csv       janela do arranque: as linhas dos ficheiros
                                          por ano à volta de hoje, tal e qual
  csv/manifest.json → "anos"              {"2025": "fechado", "2026": "aberto"}
                    → "janela"            {"inicio": "2026-11-20", "fim": "2027-02-03"}
                    → "perdas_ano"        somas das perdas de cada ano, por ciclo e período

Um ano ABERTO é reescrito pelo bot a cada corrida a partir da base: OMIE real e
futuros, ERC real e previsão própria. Um ano FECHADO já não tem estimativas: o
OMIE fica congelado (não é revisto), mas o ERC acompanha as correções que a REN
faz meses depois e a base do ano, se for corrigida — o ficheiro só é reescrito
quando um destes muda, por isso na prática deixa de mudar cerca de um ano depois
(o coletor do ERC só revê os últimos 365 dias).

A JANELA existe para os simuladores abrirem depressa: com as datas por omissão (um mês
a partir de amanhã) só precisam dela e das somas das perdas do ano, e não dos ficheiros
de dois anos inteiros. Os anos continuam a ser lidos quando as datas os pedem. É refeita
a cada corrida e pode faltar: sem ela no manifest, os simuladores leem os anos.

Um ano PASSADO que ainda não exista (ex.: 2024) entra pela base: o bot junta-lhe o
OMIE do histórico (data/omie/historico/omie_historico_AAAA.csv) e o ERC real, e
fecha-o logo.

Partilhado pelo atualizar_tarifarios_eletricidade.py (que escreve os ficheiros),
pelo validar_tarifarios_eletricidade.py, pelo atualizar_precos-horarios_csv.py e
pelo gerar_erc_resumo.py (que leem os períodos horários e as perdas).
"""

import glob
import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
PASTA_SIMULADOR = os.path.join(ROOT_DIR, "data", "simuladores", "simulador-tarifarios-eletricidade")
PASTA_CSV = os.path.join(PASTA_SIMULADOR, "csv")
PASTA_BASE = os.path.join(PASTA_SIMULADOR, "base")

NOME = "OMIE_PERDAS_CICLOS"
FICHEIRO_COMBINADO = NOME + ".csv"

# Ordem das colunas igual à da antiga folha do xlsx (os simuladores não dependem
# dela, mas assim os ficheiros por ano são fatias exatas do combinado)
COLUNAS_BASE = ["Data", "Hora", "Simp", "BD", "BS", "TD", "TS", "BTN_A", "BTN_B", "BTN_C", "Perdas"]
COLUNAS_ANO = ["Data", "Hora", "Simp", "BD", "BS", "TD", "TS", "BTN_A", "BTN_B", "BTN_C", "OMIE", "Perdas", "ERC"]
COLUNAS_TEXTO = ["Data", "Hora", "Simp", "BD", "BS", "TD", "TS"]

FECHADO, ABERTO = "fechado", "aberto"

# Janela do arranque: dias antes e depois de hoje. Os simuladores precisam dos 31 dias
# antes de hoje (as médias dos ciclos dos 30 dias até ao último OMIE real) e de um mês a
# partir de amanhã; a folga é para continuar a servir se o bot parar uma semana.
NOME_JANELA = NOME + "_janela"
JANELA_ANTES, JANELA_DEPOIS = 35, 40
PERIODOS_CICLO = {"BD": ("V", "F"), "BS": ("V", "F"), "TD": ("V", "C", "P"), "TS": ("V", "C", "P")}
FUSO = "Europe/Lisbon"
# 1.º dia com ERC da REN (atualizar_erc_ren.DATA_INICIAL): antes, um ano fechado
# fica sem ERC e os simuladores usam a constante, como em qualquer dia sem ERC
ERC_DESDE = date(2024, 3, 14)
PASTA_HISTORICO_OMIE = os.path.join(ROOT_DIR, "data", "omie", "historico")
# Etiqueta da hora como a dos anos que os simuladores já usam: "00:15" … "23:59"
# (o simulador procura o OMIE por "data_HH:MM"; "24:00" ou "01:00a" não batiam)
RE_HORA = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def caminho_historico(ano):
    return os.path.join(PASTA_HISTORICO_OMIE, f"omie_historico_{ano}.csv")


def caminho_ano(ano, pasta=None):
    return os.path.join(pasta or PASTA_CSV, f"{NOME}_{ano}.csv")


def caminho_base(ano, pasta=None):
    return os.path.join(pasta or PASTA_BASE, f"{NOME}_base_{ano}.csv")


def _anos_no_padrao(padrao, regex):
    anos = []
    for f in glob.glob(padrao):
        m = re.search(regex, os.path.basename(f))
        if m:
            anos.append(int(m.group(1)))
    return sorted(anos)


def anos_publicados(pasta=None):
    return _anos_no_padrao(os.path.join(pasta or PASTA_CSV, f"{NOME}_*.csv"), rf"^{NOME}_(\d{{4}})\.csv$")


def anos_com_base(pasta=None):
    return _anos_no_padrao(os.path.join(pasta or PASTA_BASE, f"{NOME}_base_*.csv"), rf"^{NOME}_base_(\d{{4}})\.csv$")


def ler(caminho):
    """CSV de base ou de ano: as colunas de texto ficam texto (a Data é MM/DD/AAAA,
    a Hora é uma etiqueta) e os números são lidos ao bit (round_trip), para voltarem
    a ser escritos exatamente com os mesmos dígitos."""
    df = pd.read_csv(caminho, encoding="utf-8-sig", float_precision="round_trip",
                     dtype={c: str for c in COLUNAS_TEXTO})
    df = df.dropna(how="all").reset_index(drop=True)
    for c in COLUNAS_TEXTO:
        if c in df.columns:
            df[c] = df[c].str.strip()
    return df


def ler_manifest(pasta=None):
    try:
        with open(os.path.join(pasta or PASTA_CSV, "manifest.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def estado_dos_anos(pasta_csv=None, pasta_base=None):
    """Que anos há e em que estado estão.

    Quem decide se um ano está fechado é o "anos" do manifest publicado — o bot
    escreve-o quando fecha um ano. Na 1.ª corrida (manifest ainda sem "anos"), um
    ano ANTERIOR ao atual publicado sem base conta como fechado (o ano atual nunca:
    sem base, é um erro, para não deixar de ser atualizado sem ninguém dar por
    isso). Um ano está aberto se tem base e não está fechado; um ano passado com
    base mas ainda sem ficheiro é para importar do histórico (e fecha logo).
    """
    manifest = ler_manifest(pasta_csv)
    publicados = set(anos_publicados(pasta_csv))
    bases = set(anos_com_base(pasta_base))
    no_manifest = manifest.get("anos")
    if isinstance(no_manifest, dict):
        fechados_manifest = {int(a) for a, e in no_manifest.items() if e == FECHADO}
        abertos_manifest = {int(a) for a, e in no_manifest.items() if e == ABERTO}
        fechados = fechados_manifest & publicados
    else:
        fechados_manifest, abertos_manifest = set(), set()
        fechados = {a for a in publicados - bases if a < hoje_pt().year}
    importar = {a for a in bases - publicados - fechados if a < hoje_pt().year}
    return {
        "publicados": publicados,
        "bases": bases,
        "fechados": fechados,
        "fechados_manifest": fechados_manifest,
        "abertos_manifest": abertos_manifest,
        "abertos": sorted(bases - fechados - importar),
        "importar": sorted(importar),
    }


def hoje_pt():
    return datetime.now(timezone.utc).astimezone(ZoneInfo(FUSO)).date()


def quartos_do_dia(d):
    """Quartos de hora de um dia civil em Portugal: 96, ou 92/100 nos dias em que o
    relógio muda."""
    tz = ZoneInfo(FUSO)
    ini = datetime(d.year, d.month, d.day, tzinfo=tz)
    seg = datetime(d.year, d.month, d.day, tzinfo=tz) + timedelta(days=1)
    horas = (seg.astimezone(timezone.utc) - ini.astimezone(timezone.utc)).total_seconds() / 3600
    return int(round(horas * 4))


def ficheiros_para_leitura(pasta=None):
    """Os ficheiros por ano publicados, do mais recente para o mais antigo (a ordem
    do antigo ficheiro único); se ainda não houver nenhum, o ficheiro único."""
    pasta = pasta or PASTA_CSV
    anos = anos_publicados(pasta)
    if anos:
        return [caminho_ano(a, pasta) for a in sorted(anos, reverse=True)]
    combinado = os.path.join(pasta, FICHEIRO_COMBINADO)
    return [combinado] if os.path.exists(combinado) else []


def limites_janela(anos, hoje=None):
    """(início, fim) da janela do arranque, sem sair dos anos publicados."""
    hoje = hoje or hoje_pt()
    return (max(hoje - timedelta(days=JANELA_ANTES), date(min(anos), 1, 1)),
            min(hoje + timedelta(days=JANELA_DEPOIS), date(max(anos), 12, 31)))


def montar_janela(ficheiros, inicio, fim):
    """Janela do arranque e somas das perdas, a partir dos ficheiros por ano.

    ficheiros: {ano: caminho do CSV}. Devolve (texto, perdas_ano):

      texto       o cabeçalho e as linhas de [inicio, fim], copiadas tal e qual;
      perdas_ano  {"2026": {"S": [soma, n], "BD_V": [soma, n], ...}, ...}: é com isto que
                  os simuladores fazem as médias anuais das perdas sem lerem o ano. A soma
                  é feita linha a linha, pela ordem do ficheiro e só com valores > 0, como
                  eles a fazem, para dar o mesmo número até à última casa.

    Lança ValueError se os ficheiros não forem o que se espera; quem chama publica sem
    janela, em vez de publicar uma incompleta.
    """
    cabecalho, saida, perdas_ano, por_dia = None, [], {}, {}
    for ano in sorted(ficheiros):
        with open(ficheiros[ano], encoding="utf-8-sig", newline="") as f:
            linhas = f.read().splitlines()
        if not linhas or '"' in linhas[0]:
            raise ValueError(f"{os.path.basename(ficheiros[ano])}: sem cabeçalho")
        if cabecalho is None:
            cabecalho = linhas[0]
        elif linhas[0] != cabecalho:
            raise ValueError(f"{os.path.basename(ficheiros[ano])}: colunas diferentes das dos outros anos")
        col = {c: i for i, c in enumerate(cabecalho.split(","))}
        somas = {"S": [0.0, 0]}
        for ciclo, periodos in PERIODOS_CICLO.items():
            for p in periodos:
                somas[f"{ciclo}_{p}"] = [0.0, 0]
        for linha in linhas[1:]:
            if not linha:
                continue
            campos = linha.split(",")
            if len(campos) != len(col):
                raise ValueError(f"{os.path.basename(ficheiros[ano])}: linha com {len(campos)} campos: {linha[:60]}")
            mes, dia, a = (int(x) for x in campos[col["Data"]].split("/"))
            if a != ano:
                raise ValueError(f"{os.path.basename(ficheiros[ano])}: linha de {a}")
            valor = float(campos[col["Perdas"]] or 0)
            if valor > 0:
                chaves = ["S"] + [f"{c}_{campos[col[c]]}" for c in PERIODOS_CICLO]
                for k in chaves:
                    if k in somas:
                        somas[k][0] += valor
                        somas[k][1] += 1
            d = date(a, mes, dia)
            if inicio <= d <= fim:
                saida.append(linha)
                por_dia[d] = por_dia.get(d, 0) + 1
        perdas_ano[str(ano)] = somas
    d = inicio
    while d <= fim:
        if por_dia.get(d, 0) != quartos_do_dia(d):
            raise ValueError(f"{d}: {por_dia.get(d, 0)} quartos de hora, em vez de {quartos_do_dia(d)}")
        d += timedelta(days=1)
    return "\n".join([cabecalho] + saida) + "\n", perdas_ano
