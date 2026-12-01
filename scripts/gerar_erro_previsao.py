#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gerar_erro_previsao.py
Quanto falhou a previsão da véspera do vento, do sol e do consumo: em Portugal desde 2015, dia a
dia, mês a mês e ano a ano; e nos países da Europa desde 2026, mês a mês. Para a página
/previsao-vento-sol e para o Resumo do dia do site.

ENTRADA
-------
  data/producao/entsoe-pt-previsao/entsoe_pt_previsao_AAAA.csv   Portugal hora a hora, desde 2015
                                                                 (atualizar_entsoe_pt_previsao.py)
  data/omie/historico/omie_historico_AAAA.csv e
  data/omie/omie_dados_atuais.csv                                o OMIE PT, para as horas de preço
                                                                 zero ou negativo (sem os dias
                                                                 estimados com os futuros OMIP)
  data/producao/producao-entsoe/<país>/AAAA-Wss.json             os países da Europa, desde 2026
                                                                 (atualizar_producao_entsoe.py)

O ERRO
------
Em cada hora com a previsão e o real, o erro é |previsto − real|. O erro de um período é a soma
dos erros das horas a dividir pela soma do real, em %: Σ|p − r| ÷ Σr. É o erro médio por hora em
proporção do que se produziu (ou consumiu), a conta da secção «O que se previa na véspera» do
Balanço Diário. O real face ao previsto é (Σr − Σp) ÷ Σp: negativo quando se produziu (ou
consumiu) menos do que o previsto.

Os ficheiros guardam as somas, em GWh, para se poderem juntar períodos; as percentagens fazem-se
depois (a página faz). Só entram as horas com os dois valores (a previsão e o real), e as somas
da previsão e do real são sempre das mesmas horas: a coluna <fonte>_horas diz quantas. Na Europa,
uma série ao quarto de hora conta como a média de cada hora, como em Portugal.

HORAS DE PREÇO ZERO OU NEGATIVO (só Portugal)
---------------------------------------------
As colunas *_p0 repetem as somas da eólica e da solar só nas horas em que o OMIE PT (média da
hora) foi zero ou negativo. Nessas horas produz-se muitas vezes bem menos do que o previsto: as
centrais param ou reduzem quando o preço não paga. Separá-las mostra que parte do erro não vem
do tempo. Antes de outubro de 2025 o OMIE era horário; depois, a hora é a média dos quatro
quartos de hora.

SAÍDA (data/producao/erro-previsao/)
------------------------------------
  erro_previsao_pt_diario.csv    dia (DD/MM/AAAA) e data_iso (AAAA-MM-DD), o dia de Lisboa
  erro_previsao_pt_mensal.csv    mes (AAAA-MM) e dias
  erro_previsao_pt_anual.csv     ano e dias
    e, nos três, para cada fonte (eolica, solar, consumo):
      <fonte>_prev_gwh        soma da previsão da véspera
      <fonte>_real_gwh        soma do real, nas mesmas horas
      <fonte>_erro_gwh        soma de |previsto − real|
      <fonte>_horas           horas com os dois valores
    e, para a eólica e a solar, o mesmo só nas horas de preço zero ou negativo:
      <fonte>_prev_p0_gwh, <fonte>_real_p0_gwh, <fonte>_erro_p0_gwh, <fonte>_horas_p0
  erro_previsao_europa_mensal.csv
    pais (código de duas letras do site: pt, es, de…), mes (AAAA-MM, no fuso do país) e, para
    cada fonte, <fonte>_prev_gwh, <fonte>_real_gwh, <fonte>_erro_gwh, <fonte>_horas. Um país sem
    a previsão de uma fonte fica com essas colunas vazias.
    Ficam de fora os países com várias zonas de preço (Dinamarca, Itália, Noruega e Suécia): nos
    semanais, a produção real soma as zonas todas, mas a previsão é só a de uma zona.
    Noutros países a previsão e o real também podem não cobrir as mesmas centrais (nos Países
    Baixos, a solar real é uma pequena parte da prevista): o ficheiro guarda o que a ENTSO-E
    publica, e a página deixa de fora as fontes com o total previsto e o real muito diferentes.

USO
---
  python gerar_erro_previsao.py                  # Portugal todo; Europa só os meses recentes
  python gerar_erro_previsao.py --europa-tudo    # refaz a Europa desde 2026

A Europa refaz os meses dos últimos 45 dias (os semanais ainda mudam) e mantém os anteriores,
para não ler centenas de ficheiros semanais em cada corrida. Sem o ficheiro, refaz tudo.
Só se reescreve um ficheiro se alguma coisa mudou.
"""

import argparse
import csv
import glob
import io
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
sys.path.insert(0, SCRIPT_DIR)

from gerar_agregados import carregar_omie  # noqa: E402
from entsoe_client import EIC_ZONAS_GERACAO  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

DATA = os.path.join(ROOT_DIR, "data")
PASTA_PT = os.path.join(DATA, "producao", "entsoe-pt-previsao")
PASTA_SEMANAIS = os.path.join(DATA, "producao", "producao-entsoe")
PASTA_OUT = os.path.join(DATA, "producao", "erro-previsao")
TZ_PT = ZoneInfo("Europe/Lisbon")
DIAS_EUROPA = 45
LIMITE_A03 = 18 * 3600              # segundos: vazio máximo que se preenche com o valor anterior
INICIO_EUROPA = date(2026, 1, 1)    # os semanais começam na semana 1 de 2026 (com 3 dias de dezembro, que ficam de fora)

FONTES = ["eolica", "solar", "consumo"]
FONTES_P0 = ["eolica", "solar"]
# Colunas do recolector de Portugal: fonte → (previsão, real)
COL_PT = {"eolica": ("eolica_prevista", "eolica"), "solar": ("solar_prevista", "solar"),
          "consumo": ("consumo_previsto", "consumo")}
# Nomes da ENTSO-E nos semanais: fonte → tipos que somam
TIPOS_SEMANAIS = {"eolica": ["Wind onshore", "Wind offshore"], "solar": ["Solar"], "consumo": ["Load"]}

SOMAS = [f"{f}_{s}" for f in FONTES for s in ("prev_gwh", "real_gwh", "erro_gwh", "horas")]
SOMAS_P0 = [f"{f}_{s}" for f in FONTES_P0 for s in ("prev_p0_gwh", "real_p0_gwh", "erro_p0_gwh", "horas_p0")]
COLUNAS = SOMAS + SOMAS_P0
COL_EUROPA = ["pais", "mes"] + SOMAS


def fmt(v, horas=False):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    return f"{v:.0f}" if horas else f"{v:.3f}"


def escrever(nome, cabecalho, linhas):
    """Escreve o CSV só se mudou. linhas: listas já formatadas."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(cabecalho)
    w.writerows(linhas)
    novo = buf.getvalue()
    caminho = os.path.join(PASTA_OUT, nome)
    rel = os.path.relpath(caminho, ROOT_DIR).replace(os.sep, "/")
    if os.path.exists(caminho) and open(caminho, encoding="utf-8", newline="").read() == novo:
        print(f"= {rel} sem alterações ({len(linhas)} linhas)")
        return
    os.makedirs(PASTA_OUT, exist_ok=True)
    with open(caminho, "w", encoding="utf-8", newline="") as f:
        f.write(novo)
    print(f"✓ {rel}: {len(linhas)} linhas")


# ---------- Portugal ----------

def ler_portugal():
    partes = [pd.read_csv(c, dtype=str) for c in sorted(glob.glob(os.path.join(PASTA_PT, "entsoe_pt_previsao_*.csv")))]
    if not partes:
        raise FileNotFoundError(os.path.join(PASTA_PT, "entsoe_pt_previsao_AAAA.csv"))
    df = pd.concat(partes, ignore_index=True).drop_duplicates("data_utc", keep="last")
    for c in df.columns:
        if c != "data_utc":
            df[c] = pd.to_numeric(df[c], errors="coerce")
    utc = pd.to_datetime(df["data_utc"], format="%Y-%m-%d %H:%M", utc=True)
    df["data_iso"] = utc.dt.tz_convert(TZ_PT).dt.strftime("%Y-%m-%d")
    return df


def precos_horarios():
    """{AAAA-MM-DD HH (UTC): OMIE PT médio da hora}, só os dias reais (sem os futuros OMIP)."""
    om = carregar_omie()
    om = om.dropna(subset=["data_utc"])
    return om.groupby(om["data_utc"].astype(str).str[:13])["preco_pt"].mean()


def somas_por_hora(df, preco):
    """Acrescenta, hora a hora, as parcelas das somas (vazias onde falta a previsão ou o real)."""
    out = pd.DataFrame({"data_iso": df["data_iso"]})
    p0 = df["data_utc"].str[:13].map(preco) <= 0
    for f in FONTES:
        cp, cr = COL_PT[f]
        ok = df[cp].notna() & df[cr].notna()
        prev = df[cp].where(ok) / 1000
        real = df[cr].where(ok) / 1000
        erro = (df[cp] - df[cr]).abs().where(ok) / 1000
        out[f"{f}_prev_gwh"], out[f"{f}_real_gwh"], out[f"{f}_erro_gwh"] = prev, real, erro
        out[f"{f}_horas"] = ok.astype(int)
        if f in FONTES_P0:
            ok0 = ok & p0
            out[f"{f}_prev_p0_gwh"] = prev.where(ok0, 0.0)
            out[f"{f}_real_p0_gwh"] = real.where(ok0, 0.0)
            out[f"{f}_erro_p0_gwh"] = erro.where(ok0, 0.0)
            out[f"{f}_horas_p0"] = ok0.astype(int)
    return out


def agregar(horas, chave):
    """Somas por período. Uma fonte sem nenhuma hora com os dois valores fica vazia."""
    g = horas.groupby(chave)
    s = g[COLUNAS].sum(min_count=1)
    dias = g["data_iso"].nunique()
    for f in FONTES:
        sem = s[f"{f}_horas"].fillna(0) == 0
        for c in [c for c in COLUNAS if c.startswith(f + "_")]:
            s.loc[sem, c] = None
    return s, dias


def linhas_periodo(s, dias, rotulo, com_dias=True):
    linhas = []
    for k in s.index:
        x = s.loc[k]
        r = rotulo(k) + ([str(int(dias.loc[k]))] if com_dias else [])
        r += [fmt(x[c], horas=c.endswith("horas") or c.endswith("horas_p0")) for c in COLUNAS]
        linhas.append(r)
    return linhas


def portugal():
    df = ler_portugal()
    try:
        preco = precos_horarios()
    except Exception as e:      # sem o OMIE, as colunas p0 ficam a zero, mas o resto sai
        print(f"  Aviso: sem o OMIE ({type(e).__name__}: {e}); as horas de preço ≤ 0 não se separam")
        preco = pd.Series(dtype=float)
    horas = somas_por_hora(df, preco)
    # Só dias que já acabaram em Lisboa (o recolector pára em ontem; isto protege corridas à mão)
    hoje = datetime.now(TZ_PT).date().isoformat()
    horas = horas[horas["data_iso"] < hoje]

    d, nd = agregar(horas, "data_iso")
    escrever("erro_previsao_pt_diario.csv", ["dia", "data_iso"] + COLUNAS,
             [[f"{k[8:10]}/{k[5:7]}/{k[:4]}", k] + l[1:] for k, l in zip(d.index, linhas_periodo(d, nd, lambda k: [k], False))])
    horas = horas.assign(mes=horas["data_iso"].str[:7], ano=horas["data_iso"].str[:4])
    m, nm = agregar(horas, "mes")
    escrever("erro_previsao_pt_mensal.csv", ["mes", "dias"] + COLUNAS, linhas_periodo(m, nm, lambda k: [k]))
    a, na = agregar(horas, "ano")
    escrever("erro_previsao_pt_anual.csv", ["ano", "dias"] + COLUNAS, linhas_periodo(a, na, lambda k: [k]))

    # Resumo no log: os últimos anos
    for k in a.index[-3:]:
        x = a.loc[k]
        partes = []
        for f in FONTES:
            if pd.notna(x[f"{f}_real_gwh"]) and x[f"{f}_real_gwh"] > 0:
                partes.append(f"{f} {100 * x[f'{f}_erro_gwh'] / x[f'{f}_real_gwh']:.1f}%")
        print(f"  {k} ({int(na.loc[k])} dias): erro médio por hora " + ", ".join(partes))


# ---------- Europa (semanais, desde 2026) ----------

def _preencher_interior(ts, valores):
    """Curva A03 nos semanais: o ponto que repete o anterior vem null. Preenche os vazios entre dois
    valores com o anterior, mas só se o vazio durar menos de LIMITE_A03 (a solar repete o zero da
    noite até ~16 h; um vazio mais longo é um dia sem dados, por exemplo uma previsão que não saiu).
    Os vazios do fim ficam (são horas ainda sem dados)."""
    v = list(valores)
    idx = [i for i, x in enumerate(v) if x is not None]
    for a, b in zip(idx, idx[1:]):
        if b - a > 1 and ts[b] - ts[a] <= LIMITE_A03:
            for i in range(a + 1, b):
                v[i] = v[a]
    return v


def _horario(ts, valores):
    """[(unix, MW)] → {hora (unix UTC): MW médio}."""
    somas = {}
    for t, x in zip(ts, _preencher_interior(ts, valores)):
        if x is None:
            continue
        h = t - t % 3600
        s = somas.setdefault(h, [0.0, 0])
        s[0] += x
        s[1] += 1
    return {h: s / n for h, (s, n) in somas.items()}


def _serie_fonte(por_nome, ts, fonte):
    """Soma dos tipos da fonte, hora a hora (uma hora conta se algum tipo tiver valor)."""
    out = {}
    for nome in TIPOS_SEMANAIS[fonte]:
        if nome not in por_nome:
            continue
        for h, mw in _horario(ts, por_nome[nome]).items():
            out[h] = out.get(h, 0.0) + max(0.0, mw)
    return out


def semana_europa(d):
    """Um semanal → {fonte: {hora: (previsto, real)}}."""
    reais = {p["name"]: p["data"] for p in d.get("production_types", [])}
    fc = d.get("forecast") or {}
    out = {}
    for f in FONTES:
        prev = _serie_fonte(fc.get("by_name", {}), fc.get("unix_seconds", []), f)
        real = _serie_fonte(reais, d.get("unix_seconds", []), f)
        out[f] = {h: (prev[h], real[h]) for h in prev.keys() & real.keys()}
    return out


def europa(tudo):
    caminho = os.path.join(PASTA_OUT, "erro_previsao_europa_mensal.csv")
    existentes = {}
    if os.path.exists(caminho) and not tudo:
        with open(caminho, encoding="utf-8", newline="") as f:
            existentes = {(r["pais"], r["mes"]): r for r in csv.DictReader(f)}
    else:
        tudo = True
    # Os meses a refazer: os dos últimos 45 dias (ou todos)
    desde = INICIO_EUROPA if tudo else max(INICIO_EUROPA, (datetime.now(timezone.utc).date()
                                                           - timedelta(days=DIAS_EUROPA)).replace(day=1))
    desde_ts = datetime(desde.year, desde.month, desde.day, tzinfo=timezone.utc).timestamp() - 2 * 86400

    acum = {}    # (pais, AAAA-MM) → {coluna: valor}
    lidos = 0
    for pasta in sorted(glob.glob(os.path.join(PASTA_SEMANAIS, "*", ""))):
        pais = os.path.basename(os.path.dirname(pasta))
        if pais in EIC_ZONAS_GERACAO:
            continue     # a previsão é só de uma das zonas de preço do país; o real soma-as todas
        for c in sorted(glob.glob(os.path.join(pasta, "*-W*.json"))):
            try:
                with open(c, encoding="utf-8") as fh:
                    d = json.load(fh)
            except (OSError, ValueError) as e:
                print(f"  Aviso: {os.path.relpath(c, ROOT_DIR)} ilegível ({type(e).__name__})")
                continue
            ts = d.get("unix_seconds") or []
            if not ts or ts[-1] < desde_ts:
                continue
            lidos += 1
            tz = ZoneInfo(d.get("timezone") or "UTC")
            for f, horas in semana_europa(d).items():
                for h, (p, r) in horas.items():
                    loc = datetime.fromtimestamp(h, timezone.utc).astimezone(tz)
                    if loc.date() < desde:
                        continue
                    a = acum.setdefault((pais, loc.strftime("%Y-%m")), {})
                    a[f"{f}_prev_gwh"] = a.get(f"{f}_prev_gwh", 0.0) + p / 1000
                    a[f"{f}_real_gwh"] = a.get(f"{f}_real_gwh", 0.0) + r / 1000
                    a[f"{f}_erro_gwh"] = a.get(f"{f}_erro_gwh", 0.0) + abs(p - r) / 1000
                    a[f"{f}_horas"] = a.get(f"{f}_horas", 0) + 1
    print(f"  Europa: {lidos} ficheiros semanais lidos ({'tudo' if tudo else 'desde ' + desde.isoformat()})")

    linhas = {}
    for (pais, mes), r in existentes.items():
        if date(int(mes[:4]), int(mes[5:7]), 1) < desde:
            linhas[(pais, mes)] = [r.get(c, "") for c in COL_EUROPA]
    for (pais, ym), a in acum.items():
        linhas[(pais, ym)] = [pais, ym] + [fmt(a.get(c), horas=c.endswith("horas")) for c in SOMAS]
    # Por mês e depois por país: o ficheiro cresce no fim
    escrever("erro_previsao_europa_mensal.csv", COL_EUROPA, [linhas[k] for k in sorted(linhas, key=lambda k: (k[1], k[0]))])


def main():
    ap = argparse.ArgumentParser(description="O erro da previsão da véspera do vento, do sol e do consumo.")
    ap.add_argument("--europa-tudo", action="store_true", help="refaz a Europa desde 2026")
    args = ap.parse_args()
    print("Erro da previsão da véspera (vento, sol e consumo)")
    falhou = False
    try:
        portugal()
    except FileNotFoundError as e:
        print(f"  Portugal: ainda sem {os.path.relpath(str(e.filename or e), ROOT_DIR)} (falta o backfill_previsao)")
    except Exception as e:
        print(f"ERRO em Portugal: {type(e).__name__}: {e}")
        falhou = True
    try:
        europa(args.europa_tudo)
    except Exception as e:
        print(f"ERRO na Europa: {type(e).__name__}: {e}")
        falhou = True
    return 1 if falhou else 0


if __name__ == "__main__":
    sys.exit(main())
