#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gerar_resumo_dia.py
O resumo do dia dos mercados de energia, para a página /resumo-do-dia do site:
um só ficheiro leve (~20 KB) com tudo já calculado.

  data/resumo/resumo_dia.json                 o resumo de hoje (o mais recente)
  data/resumo/AAAA/resumo_AAAA-MM-DD.json     o arquivo: o resumo de cada dia,
                                              como ficou na última corrida desse dia

PORQUÊ
------
A página junta oito mercados. Lidos dos ficheiros de origem seriam mais de 5 MB
(só os futuros do MIBGAS têm 3,4 MB); aqui são as poucas dezenas de números que
a página mostra. Como os hoje.json, não há nada de novo: deriva dos ficheiros
já publicados neste repositório.

O QUE TEM
---------
  omie        o OMIE PT de hoje e de amanhã, dos últimos 14 dias, da semana e do
              mês, em DOIS fusos:
                pt   o dia de Portugal (00:00–24:00 em Lisboa)
                cet  o dia de mercado (00:00–24:00 em Madrid, das 23:00 da
                     véspera às 23:00 em Portugal), o que o OMIE publica
              Um quarto de hora é real se o seu dia de mercado já foi leiloado
              (até à Data_Valores_OMIE); os outros (as estimativas OMIP) vêm a
              null e ficam fora das médias. Por isso, no fuso pt, o último dia
              publicado acaba às 23:00 (reais = 92), e no fuso cet está inteiro.
              O OMIE ES é sempre o do dia de mercado, como no omie-diario.
              Em cada fuso, o contexto: há quanto tempo não havia um dia tão caro
              (ou tão barato), com os agregados desde 2010; os novos máximos e
              mínimos quarto-horários de hoje e de amanhã (o quarto de hora mais
              caro ou mais barato do dia, quando passaram 30 dias ou mais desde um
              preço tão alto ou tão baixo); e as horas com o OMIE PT negativo no ano.
  indexados   o preço final nos tarifários indexados (precos-horarios.csv: a
              energia com a TAR de energia, sem IVA) de amanhã, ou de hoje se
              amanhã ainda não saiu: na opção simples, a média do dia e os blocos
              de 2 horas mais barato e mais caro; no bi-horário (ciclo diário), o
              vazio e o fora de vazio. Sempre o intervalo entre tarifários (mín.,
              máx. e mediana), sem nomes
  europa      Portugal entre as zonas de preço europeias (mapas/precos_qh) hoje e
              amanhã: a posição, a média europeia pesada pelo consumo de cada
              país (consumo_paises.json), a zona mais barata e a mais cara, com as
              contas da página do mapa de preços (sem as zonas virtuais)
  gas         o último índice MIBGAS PT e ES (normalmente o de ontem) e a série
              de 30 dias do PT (a mesma conta do gas/hoje.json)
  futuros     OMIP PT (carga base) e MIBGAS ES (PVB: Portugal não tem produtos a
              prazo) do mês, do trimestre e do ano seguintes, com a variação face
              à sessão anterior e à de uma semana antes, comparando sempre a
              mesma entrega
  erc         o último dia publicado pela REN, as médias de 7 dias e do mês
              (Σ€ ÷ ΣMWh, por dia de mercado, como a REN) e a previsão própria
              dos dias seguintes (a do erc_resumo.json), com a margem
  reservas    o enchimento das reservas de gás de PT, ES e UE (GIE AGSI), com a
              variação numa semana e face ao mesmo dia do ano anterior
  co2         o último leilão de licenças EUA da EEX e a média dos leilões dos
              últimos 7 dias, pesada pelo volume
  producao    o último dia completo da REN: a produção nacional fonte a fonte
              (a hídrica sem a de bombagem, que conta à parte com as baterias,
              como no Balanço Energético Diário), o perfil quarto-horário de cada
              fonte e do consumo (MW), os picos, os recordes (de sempre e do mesmo
              mês do ano, desde 2010, nos agregados), o consumo e o abastecimento
              como nos balanços da REN (renovável, fóssil e saldo importador, que
              somam 100%), tudo face ao mesmo dia da semana anterior e ao mesmo
              dia do ano anterior; e o dia de hoje até ao último quarto de hora
              publicado (a conta do producao/hoje.json); e as emissões de CO2 de
              ciclo de vida da produção (a conta do gerar_intensidade_carbonica.py);
              e de onde veio a eletricidade importada (renovável, nuclear, fóssil,
              quanto passou por França) e a intensidade do consumo, do
              emissoes/origem_importacoes_diaria.csv (chega na manhã seguinte, com a
              ENTSO-E de Espanha e de França; até lá vem "pendente": true); e a
              meta de 2030 (meta_2030): as renováveis no consumo desde 1 de janeiro
              (a conta do abastecimento, nos agregados) e no mesmo período do ano
              anterior, o último valor oficial do Eurostat (critério da meta, do
              renovaveis/quota_renovaveis.csv), a estimativa própria na mesma conta
              (renovaveis/estimativa_eletricidade.csv: a do ano em curso a partir de
              30 de setembro; antes, a do ano anterior, enquanto não há o oficial) e a
              meta do PNEC 2030 (renovaveis/metas_pnec2030.json); e quanto falhou a
              previsão da véspera do vento, do sol e do consumo nesse dia e desde o
              início do mês (previsao: a conta Σ|previsto − real| ÷ Σreal do
              producao/erro-previsao/erro_previsao_pt_diario.csv, com as horas de
              preço zero ou negativo à parte; chega na manhã seguinte, com a ENTSO-E;
              até lá vem "pendente": true)
  albufeiras  a água guardada nas albufeiras do SNIRH no último dia (com os
              provisórios do InfoÁgua), com as contas da página /albufeiras
  erros       os blocos que falharam (cada bloco é independente: um ficheiro em
              falta não apaga os outros)

USO
---
  python gerar_resumo_dia.py                 # hoje (Lisboa)
  python gerar_resumo_dia.py --data AAAA-MM-DD --sem-gravar   # testes: imprime, não grava
"""

import argparse
import csv
import glob
import json
import math
import os
import re
import sys
import traceback
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
sys.path.insert(0, SCRIPT_DIR)

from gerar_records_omie import ler_csv_omie, ultima_data_real_omie  # noqa: E402
from gerar_records_producao import (  # noqa: E402
    ler_csv_producao, ler_bombagem, agregar_diario, intervalos_reportados,
)
from gerar_hoje import gerar_gas, gerar_producao  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

TZ_PT = ZoneInfo("Europe/Lisbon")
TZ_MERCADO = ZoneInfo("Europe/Madrid")
DATA = os.path.join(ROOT_DIR, "data")
PASTA_RESUMO = os.path.join(DATA, "resumo")

DIAS_OMIE = 14          # dias para trás na lista do OMIE (o gráfico e as médias de 7 dias)
LIMIAR_EXTREMOS = 30    # dias sem um preço tão alto (ou tão baixo) para dar um novo máximo (ou mínimo)
MESES_OMIP = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MESES_PT = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
            "setembro", "outubro", "novembro", "dezembro"]
# Albufeiras: as mesmas regras da página /albufeiras
ALB_TOL = 7             # se faltar o valor do dia, conta o último dos 7 dias anteriores
ALB_ARRASTO = 31        # nas médias de cada ano, um valor conta até 31 dias para a frente
ALB_ANO_COMP = 2011     # a média é a dos anos completos desde 2011


def hoje_lisboa():
    return datetime.now(TZ_PT).date()


def agora_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def num(v):
    """float arredondado a 4 casas (a página arredonda uma vez só, como as outras), ou None."""
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else round(f, 4)


def pct(a, b):
    """Variação de b para a, em %; None se b for 0 ou faltar."""
    if a is None or b is None or b == 0:
        return None
    return num((a - b) / abs(b) * 100)


def ler_csv(rel, **kw):
    return pd.read_csv(os.path.join(DATA, rel), encoding="utf-8-sig", **kw)


# ============================================================
# OMIE (dois fusos)
# ============================================================

def omie(alvo):
    ultimo_real = ultima_data_real_omie()
    if ultimo_real is None:
        raise RuntimeError("Data_Valores_OMIE não encontrada")
    ultimo_real = ultimo_real.date()

    partes = []
    ant = os.path.join(DATA, "omie", "historico", f"omie_historico_{alvo.year - 1}.csv")
    if alvo.month == 1 and os.path.exists(ant):      # em janeiro, os 14 dias e o mês anterior
        partes.append(ler_csv_omie(ant))
    partes.append(ler_csv_omie(os.path.join(DATA, "omie", "omie_dados_atuais.csv")))
    df = pd.concat(partes, ignore_index=True)
    df = df[df["data_utc"].notna()].copy()
    df["utc"] = pd.to_datetime(df["data_utc"], format="%Y-%m-%d %H:%M", utc=True)
    df = df.drop_duplicates("utc").sort_values("utc")
    df["pt"] = pd.to_numeric(df["preco_pt"], errors="coerce")
    df["es"] = pd.to_numeric(df["preco_es"], errors="coerce")
    loc = {"pt": df["utc"].dt.tz_convert(TZ_PT), "cet": df["utc"].dt.tz_convert(TZ_MERCADO)}
    df["d_cet"] = loc["cet"].dt.date
    df["real"] = df["d_cet"] <= ultimo_real
    # O OMIE ES é sempre o do dia de mercado
    es_dia = df[df["real"]].groupby("d_cet")["es"].mean()

    inicio = alvo - timedelta(days=DIAS_OMIE + 7)
    out = {"ultimo_real": ultimo_real.isoformat()}
    try:
        hist_ext = _historico_extremos(df, loc)
    except Exception as e:     # os extremos são um extra
        hist_ext = None
        print(f"   ⚠️  OMIE, histórico dos extremos: {type(e).__name__}: {e}")
    for fuso in ("pt", "cet"):
        d = df.assign(dia=loc[fuso].dt.date, hora=loc[fuso].dt.strftime("%H:%M"))
        d = d[d["dia"] >= inicio]
        dias = []
        por_dia = {}
        for dia, g in d.groupby("dia", sort=True):
            if dia > alvo + timedelta(days=1):
                break
            reais = g[g["real"]]
            if reais.empty or reais["pt"].notna().sum() == 0:
                continue
            s = reais["pt"]
            i_min, i_max = s.idxmin(), s.idxmax()
            linha = {
                "data": dia.isoformat(),
                "medio": num(s.mean()),
                "min": num(s.min()), "min_hora": g.loc[i_min, "hora"],
                "max": num(s.max()), "max_hora": g.loc[i_max, "hora"],
                "es_medio": num(es_dia.get(dia)),
                "quartos": int(len(g)), "reais": int(len(reais)),
                "negativos": int((s < 0).sum()),
            }
            por_dia[dia] = (g, linha)
            if dia >= alvo - timedelta(days=DIAS_OMIE - 1):
                dias.append(linha)

        def serie(dia):
            if dia not in por_dia:
                return None
            g, linha = por_dia[dia]
            return {"data": dia.isoformat(), "horas": list(g["hora"]),
                    "valores": [num(v) if real else None for v, real in zip(g["pt"], g["real"])]}

        def media_dias(de, ate):
            q = d[(d["dia"] >= de) & (d["dia"] <= ate) & d["real"]]["pt"].dropna()
            return num(q.mean()) if len(q) else None

        mes_ini = alvo.replace(day=1)
        out[fuso] = {
            "dias": dias,
            "hoje": serie(alvo),
            "amanha": serie(alvo + timedelta(days=1)),
            "semana": {"de": (alvo - timedelta(days=6)).isoformat(), "ate": alvo.isoformat(),
                       "medio": media_dias(alvo - timedelta(days=6), alvo),
                       "anterior": media_dias(alvo - timedelta(days=13), alvo - timedelta(days=7))},
            "mes": {"mes": alvo.strftime("%Y-%m"), "ate": alvo.isoformat(),
                    "medio": media_dias(mes_ini, alvo)},
        }
        try:
            out[fuso]["contexto"] = _contexto_omie(fuso, {d: l["medio"] for d, (_, l) in por_dia.items()}, alvo)
        except Exception as e:     # o contexto é um extra
            print(f"   ⚠️  OMIE, contexto ({fuso}): {type(e).__name__}: {e}")
        if hist_ext is not None:
            try:
                out[fuso]["extremos"] = _extremos_qh(d, alvo, hist_ext)
            except Exception as e:
                print(f"   ⚠️  OMIE, extremos ({fuso}): {type(e).__name__}: {e}")

    # As horas com o OMIE PT negativo no ano: horas de Portugal com a média dos seus quartos de hora
    # abaixo de zero, a definição dos agregados e dos recordes (gerar_agregados.py)
    d_pt = loc["pt"].dt.date
    ano = df[(loc["pt"].dt.year == alvo.year) & df["real"] & (d_pt <= alvo + timedelta(days=1))]
    if len(ano):
        chave = loc["pt"][ano.index].dt.strftime("%Y-%m-%d %H")
        out["negativos_ano"] = {"ano": alvo.year, "horas": int((ano["pt"].groupby(chave).mean() < 0).sum()),
                                "ate": max(d_pt[ano.index]).isoformat()}
    return out


def _historico_extremos(df, loc):
    """{dia de Portugal: (máx, data_utc do máx, mín, data_utc do mín)} desde 2010: os agregados
    (omie_diario.csv; até 30/09/2025 o mercado era horário) e, por cima, os dias reais do ficheiro atual.
    O data_utc é o do primeiro quarto de hora com esse preço, como nos agregados."""
    hist = {}
    try:
        h = ler_csv("agregados/omie_diario.csv", usecols=["data_iso", "pt_max", "pt_max_utc", "pt_min", "pt_min_utc"], dtype=str)
        for r in h.itertuples(index=False):
            try:
                hist[date.fromisoformat(r.data_iso)] = (float(r.pt_max), str(r.pt_max_utc).strip(),
                                                        float(r.pt_min), str(r.pt_min_utc).strip())
            except (TypeError, ValueError):
                continue
    except Exception as e:
        print(f"   ⚠️  OMIE, agregados para os extremos: {type(e).__name__}: {e}")
    reais = df[df["real"] & df["pt"].notna()]
    dias_pt = loc["pt"][reais.index].dt.date
    utc_txt = reais["utc"].dt.strftime("%Y-%m-%d %H:%M")
    for dia, g in reais.groupby(dias_pt):
        i_max, i_min = g["pt"].idxmax(), g["pt"].idxmin()
        hist[dia] = (float(g.loc[i_max, "pt"]), utc_txt[i_max], float(g.loc[i_min, "pt"]), utc_txt[i_min])
    return hist


def _extremos_qh(d, alvo, hist):
    """Os novos máximos e mínimos quarto-horários de hoje e de amanhã (no fuso de d): o quarto de hora
    mais caro (ou mais barato) do dia, quando passaram LIMIAR_EXTREMOS dias ou mais desde a última vez
    que houve um preço tão alto (ou tão baixo); sem nenhum, desde que há registos (2010). A procura
    começa no próprio dia de Portugal (em hora CET o dia de mercado começa na véspera) e salta o mesmo
    quarto de hora."""
    out = []
    for dia in (alvo, alvo + timedelta(days=1)):
        g = d[(d["dia"] == dia) & d["real"] & d["pt"].notna()]
        if g.empty:
            continue
        for tipo, sinal in (("max", 1), ("min", -1)):
            i = g["pt"].idxmax() if sinal > 0 else g["pt"].idxmin()
            v = float(g.loc[i, "pt"])
            utc = g.loc[i, "utc"].strftime("%Y-%m-%d %H:%M")
            desde, k = None, dia
            while k >= date(2010, 1, 1):
                x = hist.get(k)
                if x:
                    vv, uu = (x[0], x[1]) if sinal > 0 else (x[2], x[3])
                    if uu != utc and sinal * vv >= sinal * v:
                        desde = k
                        break
                k -= timedelta(days=1)
            dias = (dia - desde).days if desde else None
            if (desde and dias >= LIMIAR_EXTREMOS) or (not desde and dia.year >= 2011):
                out.append({"dia": dia.isoformat(), "tipo": tipo, "valor": num(v), "hora": g.loc[i, "hora"],
                            "utc": utc, "desde": desde.isoformat() if desde else None, "dias": dias})
    return out


def _contexto_omie(fuso, recentes, alvo):
    """Há quanto tempo não havia um dia tão caro, ou tão barato, como o último publicado (amanhã, ou
    hoje se amanhã ainda não saiu). O histórico vem dos agregados desde 2010 (dia de Portugal no
    omie_diario.csv, dia de mercado no omie_es_diario.csv); os últimos dias, das contas acima."""
    nome = "omie_diario.csv" if fuso == "pt" else "omie_es_diario.csv"
    serie = {}
    try:
        h = ler_csv(f"agregados/{nome}", usecols=["data_iso", "pt_medio"])
        serie = {date.fromisoformat(d): float(v) for d, v in zip(h["data_iso"], h["pt_medio"]) if pd.notna(v)}
    except Exception as e:
        print(f"   ⚠️  OMIE, histórico ({nome}): {type(e).__name__}: {e}")
    serie.update({d: v for d, v in recentes.items() if v is not None})
    amanha = alvo + timedelta(days=1)
    alvo_ctx = amanha if amanha in recentes else alvo
    if alvo_ctx not in serie:
        return None
    v = serie[alvo_ctx]
    antes = sorted(d for d in serie if d < alvo_ctx)
    caro = next((d for d in reversed(antes) if serie[d] >= v), None)
    barato = next((d for d in reversed(antes) if serie[d] <= v), None)
    return {"dia": alvo_ctx.isoformat(), "medio": num(v),
            "caro_desde": caro.isoformat() if caro else None,
            "barato_desde": barato.isoformat() if barato else None,
            "inicio": antes[0].isoformat() if antes else None}


# ============================================================
# Futuros
# ============================================================

def _proximos(sessao):
    """(id, contrato OMIP, rótulo) do mês, do trimestre e do ano seguintes à sessão."""
    m = sessao.month % 12 + 1
    a_m = sessao.year + (1 if sessao.month == 12 else 0)
    q = (sessao.month - 1) // 3 + 2
    a_q = sessao.year + (1 if q == 5 else 0)
    q = 1 if q == 5 else q
    a = sessao.year + 1
    yy = lambda x: f"{x % 100:02d}"
    return [
        ("mes", f"FPB M {MESES_OMIP[m - 1]}-{yy(a_m)}", f"{MESES_PT[m - 1].capitalize()} {a_m}"),
        ("trimestre", f"FPB Q{q}-{yy(a_q)}", f"{q}.º trimestre {a_q}"),
        ("ano", f"FPB YR-{yy(a)}", f"Ano {a}"),
    ]


def _variacoes(serie, sessao):
    """serie: {data: preço} de uma entrega. Preço na sessão e variações face à sessão
    anterior e à última sessão até 7 dias antes."""
    v = serie.get(sessao)
    if v is None:
        return None
    antes = sorted(d for d in serie if d < sessao)
    semana = [d for d in antes if d <= sessao - timedelta(days=7)]
    out = {"preco": num(v)}
    if antes:
        p = serie[antes[-1]]
        out.update(sessao_anterior=antes[-1].isoformat(), var_sessao=num(v - p), var_sessao_pct=pct(v, p))
    if semana:
        p = serie[semana[-1]]
        out.update(sessao_semana=semana[-1].isoformat(), var_semana=num(v - p), var_semana_pct=pct(v, p))
    return out


def futuros(alvo):
    out = {}
    # OMIP PT, carga base
    partes = []
    for ano in (alvo.year - 1, alvo.year):
        p = os.path.join(DATA, "omie", "historico", f"omip_historico_{ano}.csv")
        if os.path.exists(p):
            partes.append(pd.read_csv(p, encoding="utf-8-sig", dtype=str))
    if partes:
        h = pd.concat(partes, ignore_index=True)
        h = h[h["Zona"] == "PT"].copy()
        h["d"] = pd.to_datetime(h["Data"], format="%d/%m/%Y", errors="coerce").dt.date
        h["v"] = pd.to_numeric(h["Valor"], errors="coerce")
        h = h.dropna(subset=["d", "v"])
        h = h[h["d"] <= alvo]
        if len(h):
            sessao = h["d"].max()
            produtos = []
            for ident, contrato, rotulo in _proximos(sessao):
                s = h[h["Contrato"] == contrato]
                var = _variacoes(dict(zip(s["d"], s["v"])), sessao)
                if var:
                    produtos.append({"id": ident, "rotulo": rotulo, **var})
            out["omip"] = {"sessao": sessao.isoformat(), "zona": "PT", "produtos": produtos}

    # MIBGAS ES (PVB): a mesma entrega pelo rótulo, como na página /mibgas-futuros
    f = ler_csv("gas/mibgas_futuros.csv", dtype=str)
    f = f[(f["area"] == "ES") & f["horizonte"].isin(["mes", "trimestre", "ano"])].copy()
    f["d"] = pd.to_datetime(f["data_iso"], format="%Y-%m-%d", errors="coerce").dt.date
    f = f[(f["d"] <= alvo) & (f["d"] >= alvo - timedelta(days=40))]
    f["v"] = pd.to_numeric(f["preco_ultimo"], errors="coerce").fillna(
        pd.to_numeric(f["preco_referencia"], errors="coerce"))
    f = f.dropna(subset=["d", "v"])
    if len(f):
        sessao = f["d"].max()
        produtos = []
        for ident, produto in (("mes", "GMAES"), ("trimestre", "GQES_Q+1"), ("ano", "GYES_Y+1")):
            linha = f[(f["d"] == sessao) & (f["produto"] == produto)]
            if linha.empty:
                continue
            rotulo = linha["rotulo"].iloc[0]
            s = f[(f["horizonte"] == ident) & (f["rotulo"] == rotulo)]
            var = _variacoes(dict(zip(s["d"], s["v"])), sessao)
            if var:
                produtos.append({"id": ident, "rotulo": rotulo, **var})
        out["mibgas"] = {"sessao": sessao.isoformat(), "zona": "ES", "produtos": produtos}
    return out


# ============================================================
# ERC
# ============================================================

def erc(alvo):
    resumo = json.load(open(os.path.join(DATA, "agregados", "erc_resumo.json"), encoding="utf-8"))
    comps = [c["id"] for c in resumo["componentes"]]
    nomes = {c["id"]: c["nome"] for c in resumo["componentes"]}
    mercado = {}
    for ano in (alvo.year - 1, alvo.year):
        p = os.path.join(DATA, "agregados", "erc_diario", f"{ano}.json")
        if os.path.exists(p):
            j = json.load(open(p, encoding="utf-8"))
            for d, v in j.get("mercado", {}).items():
                mercado[date.fromisoformat(d)] = v
    dias = sorted(d for d in mercado if d <= alvo)
    if not dias:
        raise RuntimeError("erc_diario sem dias")

    def somar(lista):
        lista = [d for d in lista if d in mercado and mercado[d][0]]
        if not lista:
            return None
        mwh = sum(mercado[d][0] for d in lista)
        eur = sum(mercado[d][1] for d in lista)
        out = {"de": lista[0].isoformat(), "ate": lista[-1].isoformat(), "dias": len(lista),
               "total": num(eur / mwh), "componentes": {}}
        for k, c in enumerate(comps):
            out["componentes"][c] = num(sum(mercado[d][2 + k] for d in lista) / mwh)
        return out

    ult = dias[-1]
    sete = [ult - timedelta(days=i) for i in range(6, -1, -1)]
    antes = [ult - timedelta(days=i) for i in range(13, 6, -1)]
    out = {
        "nomes": nomes,
        "ultimo": somar([ult]),
        "semana": somar(sete),
        "semana_anterior": somar(antes),
        "mes": somar([d for d in dias if d.year == ult.year and d.month == ult.month]),
        "previsao": None,
    }
    p = resumo.get("previsao") or {}
    if p.get("dias") and not p.get("desatualizado") and p.get("base") and date.fromisoformat(p["base"]) <= alvo:
        erro = (p.get("erro") or {}).get("dia") or []
        lista = []
        for d in p["dias"]:
            dia = date.fromisoformat(d["dia"])
            if dia < alvo or len(lista) >= 7:
                continue
            q = [x for x in d.get("qh", []) if x is not None]
            if not q:
                continue
            h = int(d.get("h") or 0)
            lista.append({"dia": d["dia"], "media": num(sum(q) / len(q)),
                          "margem": num(erro[h - 1]) if 0 < h <= len(erro) else None})
        if lista:
            out["previsao"] = {"base": p["base"], "dias": lista}
    return out


# ============================================================
# Reservas de gás e CO2
# ============================================================

def reservas(alvo):
    df = ler_csv("gas/reservas_gas.csv", dtype={"zona": str})
    df["d"] = pd.to_datetime(df["data"], format="%Y-%m-%d", errors="coerce").dt.date
    df["p"] = pd.to_numeric(df["cheio_pct"], errors="coerce")
    df["twh"] = pd.to_numeric(df["armazenado_twh"], errors="coerce")
    df = df.dropna(subset=["d", "p"])
    df = df[df["d"] <= alvo]
    out = {}
    for zona in ("PT", "ES", "EU"):
        z = df[df["zona"] == zona].set_index("d").sort_index()
        if z.empty:
            continue
        dia = z.index.max()
        def em(d):
            antes = z[z.index <= d]
            return antes.iloc[-1] if len(antes) else None
        sem, ano = em(dia - timedelta(days=7)), None
        try:
            ano = em(dia.replace(year=dia.year - 1))
        except ValueError:   # 29/02
            ano = em(dia.replace(year=dia.year - 1, day=28))
        out[zona] = {"dia": dia.isoformat(), "cheio_pct": num(z.loc[dia, "p"]), "twh": num(z.loc[dia, "twh"]),
                     "var_semana_pp": num(z.loc[dia, "p"] - sem["p"]) if sem is not None else None,
                     "ano_anterior_pct": num(ano["p"]) if ano is not None else None}
    if not out:
        raise RuntimeError("reservas_gas.csv sem dias")
    return out


def co2(alvo):
    df = ler_csv("emissoes/eua_co2.csv", dtype=str)
    df = df[(df["tipo"] == "EUA") & (df["estado"] == "successful")].copy()
    df["d"] = pd.to_datetime(df["data_iso"], format="%Y-%m-%d", errors="coerce").dt.date
    df["p"] = pd.to_numeric(df["preco_eur_t"], errors="coerce")
    df["vol"] = pd.to_numeric(df["volume_tco2"], errors="coerce")
    df = df.dropna(subset=["d", "p"])
    df = df[df["d"] <= alvo].sort_values("d", kind="stable")
    if df.empty:
        raise RuntimeError("eua_co2.csv sem leilões")
    u = df.iloc[-1]
    out = {"ultimo": {"dia": u["d"].isoformat(), "preco": num(u["p"]), "zona": u.get("zona") or ""}}
    if len(df) > 1:
        out["ultimo"]["var_leilao"] = num(u["p"] - df.iloc[-2]["p"])

    def pesada(de, ate):
        s = df[(df["d"] > de) & (df["d"] <= ate) & df["vol"].notna() & (df["vol"] > 0)]
        return (num((s["p"] * s["vol"]).sum() / s["vol"].sum()), int(len(s))) if len(s) else (None, 0)

    fim = u["d"]
    m, n = pesada(fim - timedelta(days=7), fim)
    ma, na = pesada(fim - timedelta(days=14), fim - timedelta(days=7))
    out["semana"] = {"de": (fim - timedelta(days=6)).isoformat(), "ate": fim.isoformat(),
                     "media": m, "leiloes": n, "anterior": ma, "leiloes_anterior": na}
    return out


# ============================================================
# Produção (REN) — o último dia completo
# ============================================================

def _abastecimento(renov, fosseis, saldo):
    base = renov + fosseis + saldo
    if base <= 0:
        return None
    return {"renovavel_pct": num(renov / base * 100), "fossil_pct": num(fosseis / base * 100),
            "saldo_pct": num(saldo / base * 100)}


# Fontes da produção nacional, pela ordem dos gráficos (as cores estão na página), e as colunas da REN
# (do producao_dados_atuais.csv) que entram no perfil de cada uma
PERFIL = [
    ("hidrica", ["Hídrica"]), ("eolica", ["Eólica"]), ("solar", ["Solar"]),
    ("biomassa", ["Biomassa", "Ondas"]),
    ("gas_natural", ["Gás Natural - Ciclo Combinado", "Gás natural - Cogeração"]),
    ("outros_fosseis", ["Carvão", "Outra Térmica"]), ("baterias", ["Injeção de Baterias"]),
]
RENOV_QH = ["Hídrica", "Eólica", "Solar", "Biomassa", "Ondas"]
NAO_RENOV_QH = ["Gás Natural - Ciclo Combinado", "Gás natural - Cogeração", "Carvão", "Outra Térmica",
                "Injeção de Baterias"]
# Recordes: (id, coluna dos agregados, a mesma conta no dia de ontem, máximo (1) ou mínimo (-1))
RECORDES = [
    ("solar", "solar_gwh", "solarGwh", 1), ("eolica", "eolica_gwh", "eolicaGwh", 1),
    ("hidrica", "hidrica_gwh", "hidricaGwh", 1), ("renovavel_pct", "perc_renovavel", "percRenov", 1),
    ("consumo", "consumo_gwh", "consumoGwh", 1), ("pico_consumo", "pico_consumo_mw", "Consumo_p", 1),
    ("importador", "saldo_importador_gwh", "saldoImpGwh", 1), ("exportador", "saldo_importador_gwh", "saldoImpGwh", -1),
]


def _mix_ag(x):
    """O mix de um dia dos agregados (producao_diario.csv), em GWh."""
    f = lambda c: float(x[c]) if c in x and pd.notna(x[c]) else 0.0
    return {"hidrica": num(f("hidrica_renov_gwh")), "eolica": num(f("eolica_gwh")), "solar": num(f("solar_gwh")),
            "biomassa": num(f("biomassa_gwh")), "gas_natural": num(f("gas_natural_gwh")),
            "outros_fosseis": num(f("carvao_gwh") + f("outra_termica_gwh")),
            "bombagem": num(f("hidrica_gwh") - f("hidrica_renov_gwh")), "baterias": num(f("baterias_inj_gwh"))}


def producao(alvo):
    partes = []
    ant = os.path.join(DATA, "producao", "historico", f"producao_historico_{alvo.year - 1}.csv")
    if alvo.month == 1 and os.path.exists(ant):      # a 1 de janeiro, «ontem» já está no histórico
        partes.append(ler_csv_producao(ant))
    partes.append(ler_csv_producao(os.path.join(DATA, "producao", "producao_dados_atuais.csv")))
    bruto = pd.concat(partes, ignore_index=True)
    bruto["_d"] = pd.to_datetime(bruto["dia"], format="%d/%m/%Y", errors="coerce").dt.date
    bruto = bruto.dropna(subset=["_d"])
    linha, dia, g = None, None, None
    for d in sorted((x for x in bruto["_d"].unique() if x < alvo), reverse=True)[:4]:
        gd = bruto[bruto["_d"] == d]
        if len(gd) >= 92 and intervalos_reportados(gd) >= len(gd):
            daily = agregar_diario(gd.copy(), ler_bombagem())
            if len(daily):
                linha, dia, g = daily.iloc[0], d, gd
                break
    if linha is None:
        raise RuntimeError("nenhum dia completo nos últimos 4 dias")

    fosseis = float(linha["gasNaturalGwh"] + linha["carvaoGwh"] + linha["outraGwh"])
    renov = float(linha["renovavelGwh"])
    saldo = float(linha["saldoImpGwh"])
    bomb = float(linha["hidricaGwh"] - linha["hidricaRenovGwh"])
    out = {
        "dia": dia.isoformat(),
        "consumo_gwh": num(linha["consumoGwh"]),
        "pico_mw": num(linha.get("Consumo_p")), "pico_hora": linha.get("picoConsumoHora"),
        "producao_nac_gwh": num(linha["producaoNacGwh"]),
        "renovavel_producao_pct": num(linha["percRenov"]),
        "fontes_gwh": {
            "hidrica": num(linha["hidricaRenovGwh"]), "eolica": num(linha["eolicaGwh"]),
            "solar": num(linha["solarGwh"]), "biomassa": num(linha["biomassaGwh"]),
            "gas_natural": num(linha["gasNaturalGwh"]),
            "outros_fosseis": num(linha["carvaoGwh"] + linha["outraGwh"]),
            "saldo_importador": num(saldo),
        },
        # A produção nacional por fonte: a hídrica sem a que veio de bombagem, que conta à parte
        # (com as baterias), como no Balanço Energético Diário
        "mix_gwh": {
            "hidrica": num(linha["hidricaRenovGwh"]), "eolica": num(linha["eolicaGwh"]),
            "solar": num(linha["solarGwh"]), "biomassa": num(linha["biomassaGwh"]),
            "gas_natural": num(linha["gasNaturalGwh"]),
            "outros_fosseis": num(linha["carvaoGwh"] + linha["outraGwh"]),
            "bombagem": num(bomb), "baterias": num(linha["baterIngGwh"]),
        },
        "abastecimento": _abastecimento(renov, fosseis, saldo),
    }

    # O perfil do dia (MW, inteiros) e os picos, quarto de hora a quarto de hora. No perfil a hídrica
    # inclui a que veio de bombagem: a REN não a separa por quarto de hora.
    zero = pd.Series(0.0, index=g.index)
    c = lambda col: pd.to_numeric(g[col], errors="coerce").fillna(0) if col in g.columns else zero
    soma = lambda cols: sum((c(x) for x in cols), zero)
    horas = [str(x).strip().lstrip("[").split("-")[0] for x in g["intervalo"]]
    perfil = {"horas": horas, "consumo": [int(round(v)) for v in c("Consumo")]}
    for chave, cols in PERFIL:
        perfil[chave] = [int(round(v)) for v in soma(cols)]
    out["perfil"] = perfil
    renov_qh = soma(RENOV_QH)
    nac_qh = renov_qh + soma(NAO_RENOV_QH)
    pct_qh = renov_qh / nac_qh.where(nac_qh > 0) * 100

    def pico(s):
        s = s.reset_index(drop=True)
        if s.notna().sum() == 0:
            return None
        i = int(s.idxmax())
        return {"valor": num(s.iloc[i]), "hora": horas[i]}
    out["picos"] = {"solar": pico(c("Solar")), "eolica": pico(c("Eólica")), "renovavel_pct": pico(pct_qh)}

    # As comparações e os recordes vêm dos agregados (desde 2010; o ano anterior já não está no ficheiro atual)
    ag = ler_csv("agregados/producao_diario.csv")
    ag["d"] = pd.to_datetime(ag["data_iso"], format="%Y-%m-%d", errors="coerce").dt.date
    ag = ag.dropna(subset=["d"]).set_index("d")

    def comparar(d):
        if d not in ag.index:
            return None
        x = ag.loc[d]
        ab = _abastecimento(float(x["renovavel_gwh"]),
                            float(x["gas_natural_gwh"] + x["carvao_gwh"] + x["outra_termica_gwh"]),
                            float(x["saldo_importador_gwh"]))
        return {"dia": d.isoformat(), "consumo_gwh": num(x["consumo_gwh"]),
                "renovavel_pct": ab["renovavel_pct"] if ab else None,
                "producao_nac_gwh": num(x["producao_nac_gwh"]),
                "renovavel_producao_pct": num(x["perc_renovavel"]), "mix_gwh": _mix_ag(x)}

    try:
        um_ano = dia.replace(year=dia.year - 1)
    except ValueError:
        um_ano = dia.replace(year=dia.year - 1, day=28)
    out["semana_anterior"] = comparar(dia - timedelta(days=7))
    out["ano_anterior"] = comparar(um_ano)

    # Emissões de CO2 de ciclo de vida da produção, com a conta do gerar_intensidade_carbonica.py
    # (pesada pela produção); as comparações vêm do intensidade_diaria.csv
    try:
        from gerar_intensidade_carbonica import calcular
        e = calcular(g.copy())
        prod_mwh = float(e["_prod_mw"].sum()) * 0.25
        emis_t = float(e["_emis"].sum()) * 0.25 / 1000
        inten = (e["_emis"] / e["_prod_mw"].where(e["_prod_mw"] > 0)).reset_index(drop=True)
        hist = ler_csv("emissoes/intensidade_diaria.csv")
        hist["d"] = pd.to_datetime(hist["data_iso"], format="%Y-%m-%d", errors="coerce").dt.date
        hist = hist.dropna(subset=["d"]).set_index("d")

        def dia_hist(d):
            if d not in hist.index:
                return None
            return {"dia": d.isoformat(), "intensidade": num(hist.loc[d, "intensidade_gco2_kwh"]),
                    "emissoes_kt": num(hist.loc[d, "emissoes_kt"])}

        def extremo(sinal):
            if inten.notna().sum() == 0:
                return None
            i = int(inten.idxmax() if sinal > 0 else inten.idxmin())
            return {"valor": num(inten.iloc[i]), "hora": horas[i]}

        out["emissoes"] = {"intensidade": num(emis_t * 1000 / prod_mwh) if prod_mwh > 0 else None,
                           "emissoes_kt": num(emis_t / 1000), "min": extremo(-1), "max": extremo(1),
                           "semana_anterior": dia_hist(dia - timedelta(days=7)), "ano_anterior": dia_hist(um_ano)}
    except Exception as e:     # as emissões são um extra
        print(f"   ⚠️  emissões: {type(e).__name__}: {e}")

    # De onde veio a eletricidade importada, e a intensidade do consumo (gerar_origem_importacoes.py,
    # que corre no workflow da ENTSO-E de Portugal: o dia chega na manhã seguinte)
    try:
        out["origem_importacoes"] = _origem_importacoes(dia, um_ano)
    except Exception as e:     # é um extra
        print(f"   ⚠️  origem das importações: {type(e).__name__}: {e}")

    # Quanto falhou a previsão da véspera do vento, do sol e do consumo (gerar_erro_previsao.py, que corre no
    # workflow da ENTSO-E de Portugal: o dia chega na manhã seguinte)
    try:
        out["previsao"] = _previsao(dia)
    except Exception as e:     # é um extra
        print(f"   ⚠️  previsão do vento e do sol: {type(e).__name__}: {e}")

    # A meta de 2030: as renováveis no consumo desde 1 de janeiro, face ao valor oficial e à meta do PNEC
    try:
        out["meta_2030"] = _meta_2030(dia, ag)
    except Exception as e:     # é um extra
        print(f"   ⚠️  meta 2030: {type(e).__name__}: {e}")

    # Recordes: o dia bate todos os dias anteriores (de sempre) ou todos os do mesmo mês do ano, desde 2010
    antes = ag[ag.index < dia]
    mesmo_mes = antes[[d.month == dia.month for d in antes.index]]
    recordes = []
    for ident, col, chave, sinal in RECORDES:
        v = linha.get(chave)
        if v is None or pd.isna(v) or col not in ag.columns:
            continue
        v = float(v)
        if (ident == "exportador" and v >= 0) or (ident == "importador" and v <= 0):
            continue
        for ambito, base in (("sempre", antes), ("mes", mesmo_mes)):
            s = pd.to_numeric(base[col], errors="coerce").dropna()
            if s.empty:
                continue
            i = s.idxmax() if sinal > 0 else s.idxmin()
            if sinal * v > sinal * float(s.loc[i]):
                recordes.append({"id": ident, "ambito": ambito, "valor": num(v),
                                 "anterior": {"dia": i.isoformat(), "valor": num(s.loc[i])}})
                break     # o de sempre já inclui o do mês
    out["recordes"] = recordes

    # Hoje até agora: a mesma conta do producao/hoje.json (o painel da página inicial)
    try:
        h = gerar_producao(alvo)
        if h and h.get("data") == alvo.isoformat() and h.get("resumo"):
            r, a = h["resumo"], h.get("agora") or {}
            out["hoje"] = {"dia": h["data"], "hora": a.get("hora"), "intervalos": h.get("intervalos"),
                           "producao_nac_gwh": num(r.get("producao_nac_gwh")), "consumo_gwh": num(r.get("consumo_gwh")),
                           "renovavel_producao_pct": num(r.get("perc_renovavel")),
                           "agora_renovavel_pct": num(a.get("perc_renovavel"))}
    except Exception as e:     # o dia de hoje é um extra: sem ele, o bloco fica com o de ontem
        print(f"   ⚠️  produção de hoje: {type(e).__name__}: {e}")
    return out


def _meta_2030(dia, ag):
    """As renováveis no consumo desde 1 de janeiro até ao dia (a conta do abastecimento da REN, como no quadro do
    consumo) e no mesmo período do ano anterior; o último valor oficial de Portugal (Eurostat, na conta da meta,
    com a hídrica e a eólica normalizadas); e a meta do PNEC 2030 para a eletricidade."""
    fim = min(dia, max(ag.index))

    def desde_janeiro(ate):
        x = ag[(ag.index >= ate.replace(month=1, day=1)) & (ag.index <= ate)]
        if x.empty:
            return None, 0
        ab = _abastecimento(float(x["renovavel_gwh"].sum()),
                            float((x["gas_natural_gwh"] + x["carvao_gwh"] + x["outra_termica_gwh"]).sum()),
                            float(x["saldo_importador_gwh"].sum()))
        return (ab["renovavel_pct"] if ab else None), len(x)

    pct_ano, dias = desde_janeiro(fim)
    try:
        um_ano = fim.replace(year=fim.year - 1)
    except ValueError:
        um_ano = fim.replace(year=fim.year - 1, day=28)
    pct_ant, _ = desde_janeiro(um_ano)
    out = {"ano": fim.year, "ate": fim.isoformat(), "dias": dias, "renovavel_pct": pct_ano,
           "ano_anterior_pct": pct_ant, "oficial": None, "estimativa": None, "meta_pct": None}
    q = ler_csv("renovaveis/quota_renovaveis.csv", dtype={"ano": str, "pais": str, "estado": str})
    q = q[(q["pais"] == "PT") & q["eletricidade"].notna()].sort_values("ano")
    if len(q):
        u = q.iloc[-1]
        out["oficial"] = {"ano": u["ano"], "pct": num(u["eletricidade"]),
                          "provisorio": "p" in (u["estado"] if isinstance(u["estado"], str) else ""),
                          "previsto_pct": None}
    # A estimativa própria na conta da meta: a do ano em curso quando já é fiável (período até 30/09 ou
    # mais); senão, a do ano anterior completo, enquanto o Eurostat não publica o oficial
    try:
        est = ler_csv("renovaveis/estimativa_eletricidade.csv", dtype={"ate": str, "oficial": str})
        est = est.set_index("ano")
        escolha = None
        if fim.year in est.index and int(est.loc[fim.year, "fiavel"]) == 1:
            escolha = fim.year
        elif (fim.year - 1) in est.index and str(est.loc[fim.year - 1, "oficial"]).strip() in ("", "nan"):
            escolha = fim.year - 1
        if escolha is not None:
            e = est.loc[escolha]
            out["estimativa"] = {"ano": int(escolha), "ate": e["ate"], "pct": num(e["estimativa"]),
                                 "ano_completo": int(e["ano_completo"]) == 1}
    except (OSError, KeyError, ValueError) as e:
        print(f"   ⚠️  estimativa da meta 2030: {type(e).__name__}: {e}")
    with open(os.path.join(DATA, "renovaveis", "metas_pnec2030.json"), encoding="utf-8") as f:
        metas = json.load(f)
    m = next((x for x in metas.get("metas", []) if x.get("id") == "renovaveis_eletricidade"), None)
    if m:
        out["meta_pct"] = num(m.get("meta_2030"))
        # O que o plano previa para o ano do último valor oficial (a trajetória do PNEC), se previa
        if out["oficial"] and str(out["oficial"]["ano"]) in (m.get("trajetoria") or {}):
            out["oficial"]["previsto_pct"] = num(m["trajetoria"][str(out["oficial"]["ano"])])
    return out


PREVISAO_HORAS_MIN = 12    # com menos horas com a previsão e o real, o dia não tem percentagem


def _previsao(dia):
    """Quanto falhou a previsão da véspera de cada fonte no dia e no mês até ao dia: o erro médio por hora em % do
    real (Σ|previsto − real| ÷ Σreal) e o real face ao previsto ((Σreal − Σprevisto) ÷ Σprevisto, negativo quando se
    produziu menos do que o previsto), as somas em GWh e as horas; e, na eólica e na solar, o real face ao previsto
    nas horas de preço zero ou negativo."""
    d = ler_csv("producao/erro-previsao/erro_previsao_pt_diario.csv", dtype={"data_iso": str}).set_index("data_iso")
    k = dia.isoformat()
    if k not in d.index:
        # Ainda não chegou (a ENTSO-E de Portugal corre de manhã): a página diz que vem depois
        return {"dia": k, "pendente": True, "ultimo_dia": d.index.max() if len(d) else None}
    mes = d[(d.index >= dia.replace(day=1).isoformat()) & (d.index <= k)]

    def conta(x, f, suf=""):
        h = x[f"{f}_horas{suf}"] if f"{f}_horas{suf}" in x else None
        p, r, e = (x.get(f"{f}_{c}{suf}_gwh") for c in ("prev", "real", "erro"))
        ok = not (h is None or pd.isna(h) or pd.isna(r) or pd.isna(p))
        return {"horas": num(h), "prevista_gwh": num(p), "real_gwh": num(r),
                "erro_pct": num(100 * float(e) / float(r)) if ok and float(r) > 0 else None,
                "real_vs_prevista_pct": num(100 * (float(r) - float(p)) / float(p)) if ok and float(p) > 0 else None}

    out = {"dia": k, "fontes": {}}
    soma_mes = mes.sum(numeric_only=True)
    for f in ("eolica", "solar", "consumo"):
        o = conta(d.loc[k], f)
        if (o["horas"] or 0) < PREVISAO_HORAS_MIN:
            o["erro_pct"] = o["real_vs_prevista_pct"] = None
        m = conta(soma_mes, f)
        o["mes"] = {"dias": int(mes[f"{f}_horas"].fillna(0).gt(0).sum()), "erro_pct": m["erro_pct"],
                    "real_vs_prevista_pct": m["real_vs_prevista_pct"]}
        if f != "consumo":
            z = conta(d.loc[k], f, "_p0")
            o["preco0"] = {"horas": z["horas"], "prevista_gwh": z["prevista_gwh"], "real_gwh": z["real_gwh"],
                           "real_vs_prevista_pct": z["real_vs_prevista_pct"]}
        out["fontes"][f] = o
    return out


def _origem_importacoes(dia, um_ano):
    oi = ler_csv("emissoes/origem_importacoes_diaria.csv").set_index("data_iso")
    k = dia.isoformat()
    if k not in oi.index:
        # Ainda não chegou (ou a ENTSO-E falhou nesse dia): a página diz que vem depois
        return {"dia": k, "pendente": True, "ultimo_dia": oi.index.max() if len(oi) else None}

    def linha(d, completa):
        if d.isoformat() not in oi.index:
            return None
        x = oi.loc[d.isoformat()]
        f = lambda c: num(x[c]) if c in x and pd.notna(x[c]) else None
        r = {"dia": d.isoformat(), "importacao_gwh": f("importacao_gwh"),
             "intensidade_consumo": f("intensidade_consumo"), "consumo_renovavel_pct": f("consumo_renovavel_perc")}
        if completa:
            r.update({"horas_importacao": f("horas_importacao"),
                      "renovavel_gwh": f("imp_renovavel_gwh"), "nuclear_gwh": f("imp_nuclear_gwh"),
                      "fossil_gwh": f("imp_fossil_gwh"), "outros_gwh": f("imp_outros_gwh"),
                      "via_franca_gwh": f("imp_via_franca_gwh"), "nuclear_franca_gwh": f("imp_nuclear_franca_gwh"),
                      "sem_origem_gwh": f("imp_sem_origem_gwh"),
                      "intensidade_importacao": f("intensidade_importacao"),
                      "intensidade_producao": f("intensidade_producao"),
                      "consumo_nuclear_pct": f("consumo_nuclear_perc"), "consumo_fossil_pct": f("consumo_fossil_perc"),
                      "consumo_outros_pct": f("consumo_outros_perc")})
        else:
            imp = f("importacao_gwh")
            r["renovavel_pct"] = num(100 * f("imp_renovavel_gwh") / imp) if imp and f("imp_renovavel_gwh") is not None else None
        return r

    out = linha(dia, True)
    out["semana_anterior"] = linha(dia - timedelta(days=7), False)
    out["ano_anterior"] = linha(um_ano, False)
    return out


# ============================================================
# Preço final nos tarifários indexados (data/omie/precos-horarios.csv)
# ============================================================
# A coluna 'col' é o preço final de cada tarifário em cada quarto de hora, em €/kWh: a energia com a
# TAR de energia, sem IVA (o que a página Preços Horários mostra). No último dia publicado a última
# hora vem vazia (ainda não foi leiloada): fica de fora, como no OMIE.

def _faixa(s):
    s = s.dropna()
    return {"min": num(s.min()), "max": num(s.max()), "mediana": num(s.median())} if len(s) else None


def _periodo_bd():
    """{data_utc: 'V'|'F'}: o período do bi-horário (ciclo diário) de cada quarto de hora."""
    df = ler_csv_omie(os.path.join(DATA, "omie", "omie_dados_atuais.csv"))
    df = df[df["data_utc"].notna() & df["BD"].notna()]
    return dict(zip(df["data_utc"].astype(str).str.strip(), df["BD"].astype(str).str.strip()))


def indexados(alvo):
    caminho = os.path.join(DATA, "omie", "precos-horarios.csv")
    linhas = []
    with open(caminho, encoding="utf-8-sig", newline="") as f:
        r = csv.reader(f)
        cab = next(r)[:10]
        for x in r:     # o ficheiro tem mais duas tabelas ao lado e por baixo: só as linhas com dia
            if len(x) >= 10 and re.match(r"\d{2}/\d{2}/\d{4}$", x[0] or ""):
                linhas.append(x[:10])
    df = pd.DataFrame(linhas, columns=cab)
    df["d"] = pd.to_datetime(df["dia"], format="%d/%m/%Y").dt.date
    df["v"] = pd.to_numeric(df["col"], errors="coerce")
    df["data_utc"] = df["data_utc"].str.strip()
    com = set(df[df["v"].notna()]["d"])
    base = alvo + timedelta(days=1) if alvo + timedelta(days=1) in com else (alvo if alvo in com else None)
    if base is None:
        raise RuntimeError(f"precos-horarios.csv sem {alvo} nem o dia seguinte")
    g = df[df["d"] == base]
    out = {"dia": base.isoformat()}

    s = g[g["opcao"] == "Simples"].copy()
    out["simples"] = _faixa(s.groupby("tarifario")["v"].mean())
    # Os blocos de 2 horas mais barato e mais caro, na média dos tarifários; em cada um, o intervalo
    # entre tarifários
    pq = s.groupby("data_utc", sort=False).agg(v=("v", "mean"), intervalo=("intervalo", "first"))
    v = list(pq["v"])
    horas = [str(x).strip().lstrip("[").split("-")[0] for x in pq["intervalo"]]
    utcs = list(pq.index)

    def bloco(sinal):
        melhor = None
        for i in range(0, len(v) - 7):
            jan = v[i:i + 8]
            if any(pd.isna(x) for x in jan):
                continue
            m = sum(jan) / 8
            if melhor is None or sinal * m < sinal * melhor[1]:
                melhor = (i, m)
        if melhor is None:
            return None
        i = melhor[0]
        por_tar = s[s["data_utc"].isin(utcs[i:i + 8])].groupby("tarifario")["v"].mean()
        return {"inicio": horas[i], "fim": horas[i + 8] if i + 8 < len(horas) else "24:00", **_faixa(por_tar)}

    out["simples_barata"], out["simples_cara"] = bloco(1), bloco(-1)
    out["quartos_reais"] = int(sum(1 for x in v if not pd.isna(x)))
    out["quartos"] = len(v)

    # Bi-horário, ciclo diário: a média em vazio e fora de vazio de cada tarifário
    try:
        per = _periodo_bd()
        b = g[g["opcao"] == "Bi-horário - Ciclo Diário"].copy()
        b["per"] = b["data_utc"].map(per)
        out["bi_diario"] = {nome: _faixa(b[b["per"] == p].groupby("tarifario")["v"].mean())
                            for p, nome in (("V", "vazio"), ("F", "fora_vazio"))}
    except Exception as e:
        print(f"   ⚠️  indexados, bi-horário: {type(e).__name__}: {e}")
    # Os tarifários que somam o ERC ao quarto de hora usam a previsão própria nos dias sem valor real
    out["erc_previsto"] = bool((g["erc"].str.strip() != "").any())
    return out


# ============================================================
# Portugal na Europa (data/mapas/precos_qh/), com as contas da página do mapa de preços
# ============================================================
ZONAS_NOMES = {"AT": "Áustria", "BE": "Bélgica", "BG": "Bulgária", "CH": "Suíça", "CZ": "Chéquia", "DE-LU": "Alemanha",
               "DK1": "Dinamarca Oeste (DK1)", "DK2": "Dinamarca Este (DK2)", "EE": "Estónia", "ES": "Espanha",
               "FI": "Finlândia", "FR": "França", "GR": "Grécia", "HR": "Croácia", "HU": "Hungria",
               "IT-North": "Itália Norte", "IT-Centre-North": "Itália Centro-Norte", "IT-Centre-South": "Itália Centro-Sul",
               "IT-South": "Itália Sul", "IT-Sicily": "Itália Sicília", "IT-Sardinia": "Itália Sardenha",
               "IT-Calabria": "Itália Calábria", "AL": "Albânia", "XK": "Kosovo", "LT": "Lituânia", "LV": "Letónia",
               "ME": "Montenegro", "MK": "Macedónia do Norte", "NL": "Países Baixos", "NO1": "Noruega Leste (NO1)",
               "NO2": "Noruega Sul (NO2)", "NO3": "Noruega Central (NO3)", "NO4": "Noruega Norte (NO4)",
               "NO5": "Noruega Oeste (NO5)", "PL": "Polónia", "PT": "Portugal", "RO": "Roménia", "RS": "Sérvia",
               "SE1": "Suécia Norte (SE1)", "SE2": "Suécia Centro-Norte (SE2)", "SE3": "Suécia Centro-Sul (SE3)",
               "SE4": "Suécia Sul (SE4)", "SI": "Eslovénia", "SK": "Eslováquia", "IE": "Irlanda", "IE(SEM)": "Irlanda",
               "GB-NIR": "Irlanda do Norte (SEM)", "LU": "Luxemburgo", "FR-COR": "Córsega (FR)"}
ZONA_PAIS = {"AT": "at", "BE": "be", "BG": "bg", "CH": "ch", "CZ": "cz", "DE-LU": "de", "DK1": "dk", "DK2": "dk",
             "EE": "ee", "ES": "es", "FI": "fi", "FR": "fr", "GR": "gr", "HR": "hr", "HU": "hu",
             "IT-North": "it", "IT-Centre-North": "it", "IT-Centre-South": "it", "IT-South": "it", "IT-Sicily": "it",
             "IT-Sardinia": "it", "IT-Calabria": "it", "IT-SACOAC": "it", "IT-SACODC": "it", "FR-COR": "fr",
             "AL": "al", "XK": "xk", "LT": "lt", "LV": "lv", "ME": "me", "MK": "mk", "NL": "nl",
             "NO1": "no", "NO2": "no", "NO3": "no", "NO4": "no", "NO5": "no", "PL": "pl", "PT": "pt", "RO": "ro",
             "RS": "rs", "SE1": "se", "SE2": "se", "SE3": "se", "SE4": "se", "SI": "si", "SK": "sk",
             "IE": "ie", "IE(SEM)": "ie", "GB-NIR": "gb-nir", "LU": "lu"}
# Zonas de interligação sem consumidores: ficam fora da média, da posição e do mais barato/mais caro
ZONAS_VIRTUAIS = {"IT-SACOAC", "IT-SACODC", "NO2NSL"}
ZONAS_VIRTUAIS_ATE = {"IT-Calabria": date(2020, 12, 31)}


def _media_europeia(entradas, dia, consumo):
    """A média europeia do mapa de preços: as zonas de cada país pela média delas, cada país pesado
    pelo seu consumo nesse dia (real ou previsto; sem nenhum, a quota fixa escalada). Sem o ficheiro
    do consumo, a média simples das zonas. Devolve (valor, pesada)."""
    por_pais = {}
    for z, v in entradas:
        c = ZONA_PAIS.get(z)
        if c:
            por_pais.setdefault(c, []).append(v)
    q = (consumo or {}).get("quotas") or {}
    if q:
        ds = dia.isoformat()
        real = (consumo.get("dias") or {}).get(ds) or {}
        prev = (consumo.get("previsao") or {}).get(ds) or {}
        val, soma_v, soma_q = {}, 0.0, 0.0
        for c in por_pais:
            x = real.get(c) if real.get(c) is not None else prev.get(c)
            if x is not None and q.get(c):
                val[c] = x; soma_v += x; soma_q += q[c]
        escala = soma_v / soma_q if soma_q > 0 else 1
        peso = {c: (val[c] if c in val else q[c] * escala) for c in por_pais if q.get(c)}
        tot = sum(peso.values())
        if tot > 0:
            sp = sum(sum(por_pais[c]) / len(por_pais[c]) * peso[c] / tot for c in peso)
            sw = sum(peso[c] / tot for c in peso)
            if sw > 0:
                return sp / sw, True
    return sum(v for _, v in entradas) / len(entradas), False


def europa(alvo):
    try:
        consumo = json.load(open(os.path.join(DATA, "mapas", "consumo_paises.json"), encoding="utf-8"))
    except (OSError, ValueError):
        consumo = None
    out = {}
    for nome, d in (("hoje", alvo), ("amanha", alvo + timedelta(days=1))):
        p = os.path.join(DATA, "mapas", "precos_qh", f"{d:%Y-%m}.json")
        if not os.path.exists(p):
            continue
        dia = json.load(open(p, encoding="utf-8")).get(d.isoformat()) or {}
        ent = [(z, float(x["avg"])) for z, x in dia.items()
               if isinstance(x, dict) and x.get("avg") is not None and z not in ZONAS_VIRTUAIS
               and not (z in ZONAS_VIRTUAIS_ATE and d <= ZONAS_VIRTUAIS_ATE[z])]
        if len(ent) < 2 or "PT" not in dict(ent):
            continue
        ent.sort(key=lambda x: x[1])
        media, pesada = _media_europeia(ent, d, consumo)
        zonas = [z for z, _ in ent]
        val = dict(ent)
        out[nome] = {
            "dia": d.isoformat(), "pt": num(val["PT"]), "es": num(val.get("ES")),
            "posicao": zonas.index("PT") + 1, "zonas": len(ent), "media": num(media), "media_pesada": pesada,
            "barata": {"zona": ent[0][0], "nome": ZONAS_NOMES.get(ent[0][0], ent[0][0]), "valor": num(ent[0][1])},
            "cara": {"zona": ent[-1][0], "nome": ZONAS_NOMES.get(ent[-1][0], ent[-1][0]), "valor": num(ent[-1][1])},
            "lista": [[z, ZONAS_NOMES.get(z, z), num(v)] for z, v in ent],
        }
    if not out:
        raise RuntimeError("precos_qh sem hoje nem amanhã com Portugal")
    return out


# ============================================================
# Albufeiras (SNIRH + provisórios do InfoÁgua) — as contas da /albufeiras
# ============================================================

def albufeiras(alvo):
    lista = ler_csv("producao/albufeiras_snirh.csv", dtype=str)
    lista["ref"] = pd.to_numeric(lista["referencia_hm3"], errors="coerce")
    lista = lista[lista["coluna"].notna() & (lista["ref"] > 0)]
    cols = list(lista["coluna"])
    ref = dict(zip(lista["coluna"], lista["ref"]))

    d = ler_csv("producao/albufeiras_snirh_diario.csv")
    d.index = pd.to_datetime(d.iloc[:, 0], format="%Y-%m-%d").dt.date
    d = d.reindex(columns=cols).apply(pd.to_numeric, errors="coerce")
    prov_n = {}
    p_path = os.path.join(DATA, "producao", "albufeiras_provisorio_diario.csv")
    if os.path.exists(p_path):
        p = pd.read_csv(p_path, encoding="utf-8-sig")
        p = p[p["albufeira"].isin(cols)]
        p["d"] = pd.to_datetime(p["data"], format="%Y-%m-%d", errors="coerce").dt.date
        p["v"] = pd.to_numeric(p["volume_hm3"], errors="coerce")
        for _, x in p.dropna(subset=["d", "v"]).iterrows():
            if x["d"] not in d.index:
                d.loc[x["d"]] = math.nan
            if pd.isna(d.at[x["d"], x["albufeira"]]):
                d.at[x["d"], x["albufeira"]] = x["v"]
                prov_n.setdefault(x["d"], set()).add(x["albufeira"])
    d = d.sort_index()
    d = d.reindex(pd.date_range(d.index.min(), d.index.max(), freq="D").date)
    d = d[d.index <= alvo]
    ult = d.index.max()
    bruto = d
    cheio = d.ffill(limit=ALB_ARRASTO)

    def valor(col, dia, t=ALB_TOL):
        s = bruto[col].loc[dia - timedelta(days=t):dia].dropna()
        return (s.index[-1], float(s.iloc[-1])) if len(s) else None

    def estado(dia):
        v = r = rt = 0.0
        n = nprov = 0
        for c in cols:
            rt += ref[c]
            x = valor(c, dia)
            if x:
                v += x[1]; r += ref[c]; n += 1
                if c in prov_n.get(x[0], ()):
                    nprov += 1
        return {"hm3": v, "pct": v / r * 100, "n": n, "cob": r / rt * 100, "provisorios": nprov} if n else None

    def comparar(d0, d1):
        v1 = v0 = r = 0.0
        n = 0
        for c in cols:
            x, y = valor(c, d1), valor(c, d0)
            if not x or not y:
                continue
            v1 += x[1]; v0 += y[1]; r += ref[c]; n += 1
        return {"agora": num(v1 / r * 100), "antes": num(v0 / r * 100), "d_hm3": num(v1 - v0)} if n else None

    def menos_um_ano(dia):
        return dia.replace(year=dia.year - 1, day=28) if (dia.month, dia.day) == (2, 29) else dia.replace(year=dia.year - 1)

    def soma_dia(dia):
        if dia not in cheio.index:
            return None
        row = cheio.loc[dia]
        ok = row.notna()
        if not ok.any():
            return None
        return float(row[ok].sum()) / sum(ref[c] for c in row[ok].index) * 100

    agora = estado(ult)
    if not agora:
        raise RuntimeError("sem valores no último dia")
    md = "02-28" if ult.strftime("%m-%d") == "02-29" else ult.strftime("%m-%d")
    anos = []
    for y in range(ALB_ANO_COMP, ult.year):
        s = soma_dia(date.fromisoformat(f"{y}-{md}"))
        if s is not None:
            anos.append((y, s))
    hist = None
    if len(anos) >= 3:
        mn, mx = min(anos, key=lambda x: x[1]), max(anos, key=lambda x: x[1])
        hist = {"media": num(sum(x[1] for x in anos) / len(anos)), "de": anos[0][0], "ate": anos[-1][0],
                "min": {"ano": mn[0], "pct": num(mn[1])}, "max": {"ano": mx[0], "pct": num(mx[1])}}
    return {
        "dia": ult.isoformat(), "total": len(cols),
        "n": agora["n"], "cob": num(agora["cob"]), "provisorios": agora["provisorios"],
        "hm3": num(agora["hm3"]), "pct": num(agora["pct"]),
        "semana": comparar(ult - timedelta(days=7), ult),
        "ano": comparar(menos_um_ano(ult), ult),
        "historico": hist,
    }


# ============================================================
# Escrita
# ============================================================

def gravar(dados, caminho):
    """Escreve só se o conteúdo mudou, ignorando o carimbo gerado_em (sem commits vazios)."""
    novo = json.dumps(dados, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    if os.path.exists(caminho):
        try:
            antigo = json.load(open(caminho, encoding="utf-8"))
            a, b = dict(antigo), dict(dados)
            a.pop("gerado_em", None)
            b.pop("gerado_em", None)
            if a == b:
                print(f"   = {os.path.relpath(caminho, ROOT_DIR)} (sem alterações)")
                return False
        except (OSError, ValueError):
            pass
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, "w", encoding="utf-8", newline="") as f:
        f.write(novo + "\n")
    print(f"   ✓ {os.path.relpath(caminho, ROOT_DIR)} {len(novo.encode('utf-8')) / 1024:.1f} KB")
    return True


def _erro(e):
    """A mensagem de um bloco que falhou, para a lista 'erros' do ficheiro publicado: sem os caminhos
    do disco onde o script correu (um ficheiro em falta diz só qual, relativo à raiz do repositório)."""
    if isinstance(e, FileNotFoundError) and getattr(e, "filename", None):
        return "falta " + os.path.relpath(str(e.filename), ROOT_DIR).replace(os.sep, "/")
    return f"{type(e).__name__}: " + str(e).replace(ROOT_DIR + os.sep, "").replace(ROOT_DIR, "")


def primeiro_dia(alvo):
    datas = [m.group(1) for f in glob.glob(os.path.join(PASTA_RESUMO, "*", "resumo_*.json"))
             for m in [re.search(r"resumo_(\d{4}-\d{2}-\d{2})\.json$", f)] if m]
    return min(datas + [alvo.isoformat()])


def main():
    ap = argparse.ArgumentParser(description="O resumo do dia dos mercados de energia.")
    ap.add_argument("--data", help="dia específico, AAAA-MM-DD (testes)")
    ap.add_argument("--sem-gravar", action="store_true", help="não grava; imprime o JSON")
    args = ap.parse_args()
    alvo = date.fromisoformat(args.data) if args.data else hoje_lisboa()
    print(f"📰 Resumo do dia {alvo}")

    out = {"gerado_em": agora_iso(), "dia": alvo.isoformat(), "primeiro_dia": primeiro_dia(alvo),
           "erros": []}
    blocos = [("omie", omie), ("indexados", indexados), ("europa", europa), ("gas", None), ("futuros", futuros), ("erc", erc),
              ("reservas", reservas), ("co2", co2), ("producao", producao), ("albufeiras", albufeiras)]
    for nome, fn in blocos:
        try:
            if nome == "gas":
                g = gerar_gas(alvo)
                out["gas"] = None if not g else {
                    "dia": g["data"],
                    "pt": {k: (g.get("pt") or {}).get(k) for k in ("preco", "var_dia", "var_dia_pct", "media_7d", "media_30d")},
                    "es": {k: (g.get("es") or {}).get(k) for k in ("preco", "var_dia", "var_dia_pct")},
                    "serie_30d": {"dias": g["serie_30d"]["dias"], "pt": g["serie_30d"]["pt"]},
                }
            else:
                out[nome] = fn(alvo)
            print(f"   ok  {nome}")
        except Exception as e:    # um bloco que falha não apaga os outros
            out[nome] = None
            out["erros"].append(f"{nome}: {_erro(e)}")
            print(f"   ⚠️  {nome}: {type(e).__name__}: {e}")
            traceback.print_exc()

    if len(out["erros"]) == len(blocos):
        print("Todos os blocos falharam: não grava nada.")
        return 1
    if args.sem_gravar:
        print(json.dumps(out, ensure_ascii=False, indent=1)[:6000])
        return 0
    gravar(out, os.path.join(PASTA_RESUMO, str(alvo.year), f"resumo_{alvo.isoformat()}.json"))
    if alvo == hoje_lisboa():
        gravar(out, os.path.join(PASTA_RESUMO, "resumo_dia.json"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
