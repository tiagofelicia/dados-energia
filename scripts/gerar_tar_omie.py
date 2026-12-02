#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gerar_tar_omie.py
O preço do mercado (OMIE PT) e a tarifa de acesso às redes (TAR) de energia em BTN, lado a lado, em cada
período em que a TAR esteve em vigor, desde 2010, e o OMIP anual de cada ano (o preço esperado para o ano
antes de ele começar). Para a página /tar-vs-omie do site.

ENTRADA
-------
  data/regulado/tar_btn_historico.csv          as TAR em BTN de cada período (lote 154; mantido à mão quando
                                               a ERSE publica)
  data/omie/historico/omie_historico_AAAA.csv  o OMIE PT quarto de hora a quarto de hora, com o período
  data/omie/omie_dados_atuais.csv              horário de cada ciclo (colunas BD, BS, TD, TS), sem os dias
                                               estimados com os futuros OMIP
  data/omie/historico/omip_historico_AAAA.csv  os futuros OMIP de cada sessão (Portugal: FPB), desde 20/10/2025
  data/omie/historico/omip_anual_historico.csv o produto anual (FPB YR) na última sessão antes de cada ano, de 2010
                                               a 2025 (antes do histórico de sessões; mesmo formato, à mão)

SAÍDA
-----
  data/agregados/tar_omie_btn.csv   uma linha por período da TAR, tudo em €/MWh, sem IVA:
    de, ate              o período em que a TAR esteve (ou está) em vigor
    ate_omie, dias       o último dia com OMIE real no período e quantos dias entram (o período em curso
                         vai até ontem ou hoje; vazio e 0 num período que ainda não começou)
    tar_simples          TAR de energia da tarifa simples
    tar_bi_fv, tar_bi_v  bi-horária: fora de vazio e vazio
    tar_tri_p, tar_tri_c, tar_tri_v   tri-horária: ponta, cheias e vazio
    omie                 OMIE PT médio do período (média dos quartos de hora), só com os dias já leiloados
    omie_bd_fv, omie_bd_v                       nos períodos do ciclo bi-horário diário
    omie_bs_fv, omie_bs_v                       ... semanal
    omie_td_p, omie_td_c, omie_td_v             tri-horário diário
    omie_ts_p, omie_ts_c, omie_ts_v             tri-horário semanal
    omip_sessao          a sessão do OMIP usada: a última antes de 1 de janeiro do ano do período (fica fixa
                         o ano todo; num ano que ainda não começou, é a mais recente)
    omip                 o OMIP PT do período nessa sessão: o produto anual (YR) se o período for o ano
                         inteiro; senão, a média dos produtos mais curtos que cobrem cada dia
    omip_bd_fv … omip_ts_v   o mesmo em cada período horário. O OMIP é um só preço para todas as horas: cada
                         dia leva o OMIP do produto mais curto que o cobre (dia, semana, mês, trimestre, ano)
                         mais a diferença entre o OMIE desse período horário e o OMIE médio do mesmo mês nos 12
                         meses completos antes da sessão, e o conjunto é acertado ao produto anual (previsão
                         própria)
  As colunas omip só estão preenchidas nos anos com o produto anual (desde 2010). De 2010 a 2025 só há o produto
  anual, sem os mensais e os trimestrais da sessão: todos os dias levam o anual, o que muda a previsão de cada
  período horário menos de 0,1 €/MWh.
  A TAR é a da BTN até 20,7 kVA (até 2014, a de mais de 2,3 kVA: até 2,3 kVA havia uma tarifa simples
  à parte). Não é o preço que se paga: faltam a margem do comercializador, as perdas, a potência e os
  impostos. É a mesma TAR nos ciclos diário e semanal; o OMIE de cada período horário é que muda.

USO
---
  python gerar_tar_omie.py
Só se reescreve o ficheiro se alguma coisa mudou.
"""

import csv
import glob
import io
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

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
OMIP_HIST = os.path.join(ROOT_DIR, "data", "omie", "historico", "omip_historico_*.csv")
OMIP_ANUAL = os.path.join(ROOT_DIR, "data", "omie", "historico", "omip_anual_historico.csv")
SAIDA = os.path.join(ROOT_DIR, "data", "agregados", "tar_omie_btn.csv")
INICIO = "2010-01-01"          # o OMIE do repositório começa aqui
FUSO = ZoneInfo("Europe/Lisbon")
MESES_EN = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                                        "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}

COL_TAR = ["tar_simples", "tar_bi_fv", "tar_bi_v", "tar_tri_p", "tar_tri_c", "tar_tri_v"]
# (coluna, ciclo no CSV do OMIE, código do período)
COL_OMIE = [("omie_bd_fv", "BD", "F"), ("omie_bd_v", "BD", "V"), ("omie_bs_fv", "BS", "F"), ("omie_bs_v", "BS", "V"),
            ("omie_td_p", "TD", "P"), ("omie_td_c", "TD", "C"), ("omie_td_v", "TD", "V"),
            ("omie_ts_p", "TS", "P"), ("omie_ts_c", "TS", "C"), ("omie_ts_v", "TS", "V")]
# O OMIP de cada coluna do OMIE: omie -> omip, omie_bd_fv -> omip_bd_fv, ...
COL_OMIP = ["omip"] + ["omip" + c[4:] for c, _, _ in COL_OMIE]
COLUNAS = (["de", "ate", "ate_omie", "dias"] + COL_TAR + ["omie"] + [c for c, _, _ in COL_OMIE]
           + ["omip_sessao"] + COL_OMIP)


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


def ler_omip():
    """{sessão AAAA-MM-DD: {contrato: €/MWh}} dos futuros OMIP de Portugal (FPB) de todo o histórico, mais o
    produto anual dos anos antes dele (omip_anual_historico.csv; não substitui o que o histórico já tenha)."""
    sessoes = {}
    for caminho in sorted(glob.glob(OMIP_HIST)) + ([OMIP_ANUAL] if os.path.exists(OMIP_ANUAL) else []):
        with open(caminho, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if r.get("Zona") != "PT" or not (r.get("Contrato") or "").startswith("FPB"):
                    continue
                try:
                    dia = datetime.strptime(r["Data"].strip(), "%d/%m/%Y").date().isoformat()
                    sessoes.setdefault(dia, {}).setdefault(r["Contrato"].strip(), float(r["Valor"]))
                except (KeyError, ValueError):
                    continue
    return sessoes


def curva(produtos):
    """Função dia -> €/MWh com o produto mais curto que cobre o dia: dia, semana (ISO), mês, trimestre, ano."""
    prod = {"D": {}, "Wk": {}, "M": {}, "Q": {}, "YR": {}}
    for nome, v in produtos.items():
        if m := re.fullmatch(r"FPB D [A-Za-z]{2}(\d{2})([A-Za-z]{3})-(\d{2})", nome):
            prod["D"][date(2000 + int(m[3]), MESES_EN[m[2]], int(m[1]))] = v
        elif m := re.fullmatch(r"FPB Wk(\d{1,2})-(\d{2})", nome):
            prod["Wk"][(2000 + int(m[2]), int(m[1]))] = v
        elif m := re.fullmatch(r"FPB M ([A-Za-z]{3})-(\d{2})", nome):
            prod["M"][(2000 + int(m[2]), MESES_EN[m[1]])] = v
        elif m := re.fullmatch(r"FPB Q([1-4])-(\d{2})", nome):
            prod["Q"][(2000 + int(m[2]), int(m[1]))] = v
        elif m := re.fullmatch(r"FPB YR-(\d{2})", nome):
            prod["YR"][2000 + int(m[1])] = v

    def do_dia(d):
        for chave, tipo in ((d, "D"), (tuple(d.isocalendar())[:2], "Wk"), ((d.year, d.month), "M"),
                            ((d.year, (d.month - 1) // 3 + 1), "Q"), (d.year, "YR")):
            if chave in prod[tipo]:
                return prod[tipo][chave]
        return None
    return do_dia


def perfil(om, sessao):
    """{mês do ano: {coluna: (diferença para a média do mês em €/MWh, fração dos quartos de hora do mês)}}
    nos 12 meses completos antes do mês da sessão. Um mês que aí não tenha OMIE (nas sessões de 2009 e 2010: o OMIE
    do repositório começa em 2010) vem do mesmo mês mais próximo que exista."""
    fim = pd.Timestamp(sessao[:7] + "-01")
    g = om[(om["data"] >= fim - pd.DateOffset(months=12)) & (om["data"] < fim)]
    esperado = {p.month: p for p in pd.period_range(fim - pd.DateOffset(months=12), periods=12, freq="M")}
    presentes = set(g["data"].dt.month.unique())
    if len(presentes) < 12:
        per = om["data"].dt.to_period("M")
        disponiveis = list(per.unique())
        for m in sorted(set(esperado) - presentes):
            cand = [p for p in disponiveis if p.month == m]
            if cand:
                g = pd.concat([g, om[per == min(cand, key=lambda p: abs(p.ordinal - esperado[m].ordinal))]])
    out = {}
    for mes, gm in g.groupby(g["data"].dt.month):
        media = gm["preco_pt"].mean()
        d = {"omie": (0.0, 1.0)}
        for c, ciclo, cod in COL_OMIE:
            sel = gm.loc[gm[ciclo] == cod, "preco_pt"]
            d[c] = (sel.mean() - media, len(sel) / len(gm)) if len(sel) else (None, 0.0)
        out[mes] = d
    return out


def quartos(d):
    """Quartos de hora do dia d em Portugal (92 e 100 nos dias de mudança de hora)."""
    a = datetime(d.year, d.month, d.day, tzinfo=FUSO)
    b = datetime.combine(d + timedelta(days=1), datetime.min.time(), tzinfo=FUSO)
    return round((b.astimezone(timezone.utc) - a.astimezone(timezone.utc)).total_seconds() / 900)


def omip_do_periodo(de, fim, sessoes, om):
    """(sessão, {coluna omip: €/MWh}) do período de..fim com a última sessão antes de 1 de janeiro do ano do
    período que tenha o produto anual; (None, None) se não houver."""
    ano = int(de[:4])
    anual = f"FPB YR-{ano % 100:02d}"
    cand = [s for s in sessoes if s < f"{ano}-01-01" and anual in sessoes[s]]
    if not cand:
        return None, None
    sessao = max(cand)
    do_dia, prof = curva(sessoes[sessao]), perfil(om, sessao)
    dias, d = [], date.fromisoformat(de)
    while d <= date.fromisoformat(fim):
        p = do_dia(d)
        if p is None or d.month not in prof:
            print(f"  Aviso: sem OMIP (sessão de {sessao}) para {d.isoformat()}: o período de {de} fica sem OMIP")
            return None, None
        dias.append((d.month, quartos(d), p))
        d += timedelta(days=1)
    out = {}
    for c in ["omie"] + [c for c, _, _ in COL_OMIE]:
        soma = n = 0.0
        for mes, nq, p in dias:
            dif, frac = prof[mes][c]
            if frac:
                soma += nq * frac * (p + dif)
                n += nq * frac
        out["omip" + c[4:]] = soma / n if n else None
    # O ano inteiro: o produto anual; os períodos horários acertados à mesma diferença
    if de[5:] == "01-01" and fim[5:] == "12-31":
        acerto = sessoes[sessao][anual] - out["omip"]
        out = {c: (v + acerto if v is not None else None) for c, v in out.items()}
    return sessao, out


def fmt(v):
    return "" if v is None or pd.isna(v) else f"{v:.2f}"


def main():
    print("TAR e OMIE por período da TAR (BTN)")
    tar = tar_por_periodo()
    om = carregar_omie()
    om = om[om["data"] >= INICIO]
    om["iso"] = om["data"].dt.strftime("%Y-%m-%d")
    sessoes = ler_omip()
    linhas = []
    for (de, ate), v in sorted(tar.items()):
        ate = ate if isinstance(ate, str) and ate else ""
        fim = ate or "9999-12-31"
        if fim < INICIO:
            continue
        g = om[(om["iso"] >= de) & (om["iso"] <= fim)]
        sessao, omip = omip_do_periodo(de, ate or f"{de[:4]}-12-31", sessoes, om)
        if g.empty and not omip:
            continue       # um período ainda sem OMIE e sem OMIP
        r = {"de": de, "ate": ate, "ate_omie": g["iso"].max() if not g.empty else "",
             "dias": str(g["iso"].nunique())}
        r.update({c: fmt(v.get(c)) for c in COL_TAR})
        r["omie"] = fmt(g["preco_pt"].mean()) if not g.empty else ""
        for c, ciclo, cod in COL_OMIE:
            r[c] = fmt(g.loc[g[ciclo] == cod, "preco_pt"].mean()) if not g.empty else ""
        r["omip_sessao"] = sessao or ""
        r.update({c: fmt(omip.get(c)) if omip else "" for c in COL_OMIP})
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
    com_omip = list(dict.fromkeys(f"{r['de'][:4]} (sessão de {r['omip_sessao']})" for r in linhas if r["omip_sessao"]))
    print(f"✓ {rel}: {len(linhas)} períodos, de {linhas[0]['de']} a {om['iso'].max()} (OMIE)"
          + (f"; OMIP anual: {', '.join(com_omip)}" if com_omip else ""))


if __name__ == "__main__":
    main()
