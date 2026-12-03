#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gerar_eolica_solar.py
A produção eólica e a solar de Portugal Continental (REN), hora a hora, um ficheiro por ano. Para a página
/eolica-solar do site.

ENTRADA
-------
  data/producao/historico/producao_historico_AAAA.csv  a produção da REN ao quarto de hora (MW), com data_utc
  data/producao/producao_dados_atuais.csv              o ano em curso; o último dia sai se ainda estiver incompleto

SAÍDA
-----
  data/agregados/eolica_solar/eolica_solar_AAAA.csv   uma linha por hora, pelo dia de Portugal:
    data_utc   o início da hora, em UTC (AAAA-MM-DD HH:MM); em Portugal é a mesma hora no inverno e mais uma no
               verão, e os dias da mudança da hora têm 23 e 25 horas
    eolica     a produção eólica média da hora (MW, arredondada)
    solar      a produção solar média da hora (MW, arredondada): só a que entra na rede, sem o autoconsumo
  Uma hora sem valores fica vazia. Só se reescreve um ficheiro se alguma coisa mudou.

USO
---
  python gerar_eolica_solar.py
"""

import csv
import io
import os
import sys

import pandas as pd

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
sys.path.insert(0, SCRIPT_DIR)

from gerar_records_producao import cortar_dia_incompleto, ler_csv_producao  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

PASTA_PROD = os.path.join(ROOT_DIR, "data", "producao")
PASTA_SAIDA = os.path.join(ROOT_DIR, "data", "agregados", "eolica_solar")
COLUNAS = {"Eólica": "eolica", "Solar": "solar"}


def carregar():
    """Os quartos de hora de todos os anos (dia de Portugal, data_utc, eólica e solar), sem o dia em curso se ainda
    estiver incompleto."""
    partes = []
    hist = os.path.join(PASTA_PROD, "historico")
    for nome in sorted(os.listdir(hist)) if os.path.isdir(hist) else []:
        if nome.startswith("producao_historico_") and nome.endswith(".csv"):
            partes.append(ler_csv_producao(os.path.join(hist, nome)))
    atuais = os.path.join(PASTA_PROD, "producao_dados_atuais.csv")
    if os.path.exists(atuais):
        partes.append(ler_csv_producao(atuais))
    if not partes:
        raise FileNotFoundError("nenhum CSV de produção em data/producao/")
    df = cortar_dia_incompleto(pd.concat(partes, ignore_index=True))
    df = df[["dia", "data_utc"] + list(COLUNAS)].rename(columns=COLUNAS)
    df["utc"] = pd.to_datetime(df["data_utc"], format="%Y-%m-%d %H:%M", errors="coerce")
    df["ano"] = pd.to_datetime(df["dia"], format="%d/%m/%Y", errors="coerce").dt.year
    df = df.dropna(subset=["utc", "ano"]).drop_duplicates(subset=["utc"], keep="last")
    for c in COLUNAS.values():
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def fmt(v):
    return "" if pd.isna(v) else f"{v:.0f}"


def main():
    print("Eólica e solar hora a hora (REN)")
    df = carregar()
    df["hora"] = df["utc"].dt.floor("h")
    os.makedirs(PASTA_SAIDA, exist_ok=True)
    escritos = iguais = 0
    for ano, g in df.groupby("ano"):
        h = g.groupby("hora", sort=True)[list(COLUNAS.values())].mean()
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(["data_utc"] + list(COLUNAS.values()))
        for hora, r in h.iterrows():
            w.writerow([hora.strftime("%Y-%m-%d %H:%M")] + [fmt(r[c]) for c in COLUNAS.values()])
        novo = buf.getvalue()
        caminho = os.path.join(PASTA_SAIDA, f"eolica_solar_{int(ano)}.csv")
        if os.path.exists(caminho) and open(caminho, encoding="utf-8", newline="").read() == novo:
            iguais += 1
            continue
        with open(caminho, "w", encoding="utf-8", newline="") as f:
            f.write(novo)
        escritos += 1
        print(f"  ✓ eolica_solar_{int(ano)}.csv: {len(h)} horas, até {h.index.max():%Y-%m-%d %H:%M} UTC")
    print(f"{escritos} ficheiro(s) escrito(s), {iguais} sem alterações")


if __name__ == "__main__":
    main()
