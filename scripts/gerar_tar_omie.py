#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gerar_tar_omie.py
O preço do mercado (OMIE PT) e a tarifa de acesso às redes (TAR) de energia em BTN, lado a lado, em cada
período em que a TAR esteve em vigor, desde 2010. Para a página /tar-vs-omie do site.

ENTRADA
-------
  data/regulado/tar_btn_historico.csv          as TAR em BTN de cada período (lote 154; mantido à mão quando
                                               a ERSE publica)
  data/omie/historico/omie_historico_AAAA.csv  o OMIE PT quarto de hora a quarto de hora, com o período
  data/omie/omie_dados_atuais.csv              horário de cada ciclo (colunas BD, BS, TD, TS), sem os dias
                                               estimados com os futuros OMIP

SAÍDA
-----
  data/agregados/tar_omie_btn.csv   uma linha por período da TAR (com OMIE), tudo em €/MWh, sem IVA:
    de, ate              o período em que a TAR esteve (ou está) em vigor
    ate_omie, dias       o último dia com OMIE real no período e quantos dias entram (o período em curso
                         vai até ontem ou hoje)
    tar_simples          TAR de energia da tarifa simples
    tar_bi_fv, tar_bi_v  bi-horária: fora de vazio e vazio
    tar_tri_p, tar_tri_c, tar_tri_v   tri-horária: ponta, cheias e vazio
    omie                 OMIE PT médio do período (média dos quartos de hora)
    omie_bd_fv, omie_bd_v                       nos períodos do ciclo bi-horário diário
    omie_bs_fv, omie_bs_v                       ... semanal
    omie_td_p, omie_td_c, omie_td_v             tri-horário diário
    omie_ts_p, omie_ts_c, omie_ts_v             tri-horário semanal
  A TAR é a da BTN até 20,7 kVA (até 2014, a de mais de 2,3 kVA: até 2,3 kVA havia uma tarifa simples
  à parte). Não é o preço que se paga: faltam a margem do comercializador, as perdas, a potência e os
  impostos. É a mesma TAR nos ciclos diário e semanal; o OMIE de cada período horário é que muda.

USO
---
  python gerar_tar_omie.py
Só se reescreve o ficheiro se alguma coisa mudou.
"""

import csv
import io
import os
import re
import sys

import pandas as pd

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
sys.path.insert(0, SCRIPT_DIR)

from gerar_agregados import carregar_omie  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

TAR = os.path.join(ROOT_DIR, "data", "regulado", "tar_btn_historico.csv")
SAIDA = os.path.join(ROOT_DIR, "data", "agregados", "tar_omie_btn.csv")
INICIO = "2010-01-01"          # o OMIE do repositório começa aqui

COL_TAR = ["tar_simples", "tar_bi_fv", "tar_bi_v", "tar_tri_p", "tar_tri_c", "tar_tri_v"]
# (coluna, ciclo no CSV do OMIE, código do período)
COL_OMIE = [("omie_bd_fv", "BD", "F"), ("omie_bd_v", "BD", "V"), ("omie_bs_fv", "BS", "F"), ("omie_bs_v", "BS", "V"),
            ("omie_td_p", "TD", "P"), ("omie_td_c", "TD", "C"), ("omie_td_v", "TD", "V"),
            ("omie_ts_p", "TS", "P"), ("omie_ts_c", "TS", "C"), ("omie_ts_v", "TS", "V")]
COLUNAS = ["de", "ate", "ate_omie", "dias"] + COL_TAR + ["omie"] + [c for c, _, _ in COL_OMIE]


def tar_por_periodo():
    """{(de, ate): {coluna: €/MWh}} da TAR de energia em BTN até 20,7 kVA (até 2014, a de mais de 2,3 kVA)."""
    t = pd.read_csv(TAR, dtype=str)
    t = t[(t["secao"].str.startswith("Energia ativa"))
          & t["tabela"].str.contains("≤20,7")            # a de ≤20,7 kVA (ou ≤20,7 e >2,3 kVA)
          & ~t["tabela"].str.contains(">20,7")]
    out = {}
    for (de, ate), g in t.groupby(["de", "ate"]):
        v = {}
        for _, r in g.iterrows():
            op, sub = (r["opcao"] or "").lower(), (r["escalao_kva_ou_periodo"] if isinstance(r["escalao_kva_ou_periodo"], str) else "").lower()
            x = float(r["valor"]) * 1000
            if op.startswith("tarifa simples"):
                v["tar_simples"] = x
            elif "bi-hor" in op:
                v["tar_bi_v" if re.search(r"\bvazio\b", sub) and "fora" not in sub else "tar_bi_fv"] = x
            elif "tri-hor" in op:
                v["tar_tri_p" if "ponta" in sub else "tar_tri_c" if "cheia" in sub else "tar_tri_v"] = x
        falta = [c for c in COL_TAR if c not in v]
        if falta:
            print(f"  Aviso: TAR de {de} sem {', '.join(falta)}")
        out[(de, ate)] = v
    return out


def fmt(v):
    return "" if v is None or pd.isna(v) else f"{v:.2f}"


def main():
    print("TAR e OMIE por período da TAR (BTN)")
    tar = tar_por_periodo()
    om = carregar_omie()
    om = om[om["data"] >= INICIO]
    om["iso"] = om["data"].dt.strftime("%Y-%m-%d")
    linhas = []
    for (de, ate), v in sorted(tar.items()):
        fim = ate if isinstance(ate, str) and ate else "9999-12-31"
        if fim < INICIO:
            continue
        g = om[(om["iso"] >= de) & (om["iso"] <= fim)]
        if g.empty:
            continue       # um período ainda sem OMIE (a TAR do ano seguinte, publicada em dezembro)
        r = {"de": de, "ate": ate if isinstance(ate, str) else "", "ate_omie": g["iso"].max(),
             "dias": str(g["iso"].nunique())}
        r.update({c: fmt(v.get(c)) for c in COL_TAR})
        r["omie"] = fmt(g["preco_pt"].mean())
        for c, ciclo, cod in COL_OMIE:
            r[c] = fmt(g.loc[g[ciclo] == cod, "preco_pt"].mean())
        linhas.append(r)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUNAS, lineterminator="\n")
    w.writeheader()
    w.writerows(linhas)
    novo = buf.getvalue()
    rel = os.path.relpath(SAIDA, ROOT_DIR).replace(os.sep, "/")
    if os.path.exists(SAIDA) and open(SAIDA, encoding="utf-8", newline="").read() == novo:
        print(f"= {rel} sem alterações ({len(linhas)} períodos)")
        return
    os.makedirs(os.path.dirname(SAIDA), exist_ok=True)
    with open(SAIDA, "w", encoding="utf-8", newline="") as f:
        f.write(novo)
    print(f"✓ {rel}: {len(linhas)} períodos, de {linhas[0]['de']} a {linhas[-1]['ate_omie']}")


if __name__ == "__main__":
    main()
