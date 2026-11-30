#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gerar_origem_importacoes.py
De onde vem a eletricidade que Portugal importa (renovável, nuclear, fóssil), quanto passou por
França, e a intensidade carbónica do CONSUMO, com as importações, desde 2015.

  data/emissoes/origem_importacoes_diaria.csv     por dia (hora de Lisboa)
  data/emissoes/origem_importacoes_mensal.csv     por mês
  data/emissoes/origem_importacoes_anual.csv      por ano
  data/emissoes/origem_importacoes_horaria/AAAA-MM.csv
                                                  a mistura do que sai de Espanha, hora a hora (UTC),
                                                  para as páginas fazerem as contas a qualquer dia
  data/emissoes/origem_importacoes_fatores.csv    os fatores de emissão usados, para auditoria

Deriva de dois conjuntos já publicados:
  data/producao/entsoe-es-fr-horario/   produção de Espanha e de França e fluxos França–Espanha
                                        (ENTSO-E, por hora; atualizar_entsoe_es_fr_horario.py)
  data/producao/                        Portugal a 15 minutos (REN): produção, importação, exportação

MÉTODO
------
Em cada hora, a eletricidade que sai de Espanha leva a mistura de tudo o que entrou na rede
espanhola nessa hora:

    o que Espanha produziu, por tecnologia
  + o que entrou de França (saldo França → Espanha, quando positivo), com a mistura da produção
    francesa dessa hora

O armazenamento (bombagem e baterias) fica de fora dos dois lados, como nos balanços da REN:
devolve energia que já foi produzida antes. Até dezembro de 2022, a ENTSO-E juntava a
turbinação por bombagem de Espanha à hídrica: nesses anos conta como hídrica (perto de 1% do
que Espanha produziu). A fronteira com Marrocos não está na ENTSO-E (e Espanha quase só
exporta para lá); o que França importa dos outros vizinhos também não entra (a mistura
francesa é a da produção francesa).

Nas horas em que a ENTSO-E não tem a produção francesa (ou só tem algumas tecnologias, sem o
nuclear, que em França nunca pára), usa-se a mistura francesa da mesma hora do dia anterior ou
do seguinte (até dois dias); sem nenhuma, o que entrou de França fica de fora.

Em cada quarto de hora em que Portugal importa (importação > exportação, dados da REN), o saldo
importador leva a mistura espanhola da sua hora. Nos quartos de hora em que Portugal exporta, o
que sai leva a mistura portuguesa desse momento, e não muda a do que fica.

  importação por origem     = saldo importador × parte de cada tecnologia na mistura espanhola
  intensidade do consumo    = (emissões da produção nacional que ficou cá + emissões do que se
                               importou) ÷ (produção + saldo importador)
  mistura do consumo        = como o «Abastecimento» da REN, renovável + não renovável + saldo
                               importador, sem o armazenamento, mas com o saldo repartido pela
                               origem e, nas horas de exportação, com o que sai a levar a mistura
                               portuguesa

Os quartos de hora de importação sem dados de Espanha nessa hora (lacunas da ENTSO-E) ficam com
a mistura média das horas com dados do mesmo período (dia, mês ou ano); a energia a que isso se
aplicou está em imp_sem_origem_gwh. Um dia só sai quando a ENTSO-E já tem Espanha até ao fim
desse dia.

FATORES DE EMISSÃO
------------------
Os mesmos do gerar_intensidade_carbonica.py (IPCC AR5, medianas de ciclo de vida), mais o
nuclear (12 gCO2eq/kWh). Petróleo, resíduos e «outros» não têm valor no AR5: usam os 700 da
«Outra Térmica» portuguesa. As «outras renováveis» de Espanha (sobretudo biogás) usam o da
biomassa. Exportados para origem_importacoes_fatores.csv.

USO
---
  python gerar_origem_importacoes.py
"""

import csv
import glob
import io
import os
import sys

import pandas as pd

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
sys.path.insert(0, SCRIPT_DIR)

from gerar_intensidade_carbonica import carregar, calcular  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

PASTA_ES_FR = os.path.join(ROOT_DIR, "data", "producao", "entsoe-es-fr-horario")
PASTA_OUT = os.path.join(ROOT_DIR, "data", "emissoes")
PASTA_HORARIA = os.path.join(PASTA_OUT, "origem_importacoes_horaria")

# tecnologia → (categoria, gCO2eq/kWh, proveniência)
FATORES = {
    "hidrica":      ("renovavel", 24,  "IPCC AR5 — Hydropower"),
    "eolica":       ("renovavel", 11,  "IPCC AR5 — Wind onshore"),
    "solar":        ("renovavel", 48,  "IPCC AR5 — Solar PV utility"),
    "biomassa":     ("renovavel", 230, "IPCC AR5 — Biomass dedicated"),
    "outras_renov": ("renovavel", 230, "Assunção: como a biomassa (em Espanha, sobretudo biogás)"),
    "nuclear":      ("nuclear",   12,  "IPCC AR5 — Nuclear"),
    "gas":          ("fossil",    490, "IPCC AR5 — Gas combined cycle"),
    "carvao":       ("fossil",    820, "IPCC AR5 — Coal PC"),
    "petroleo":     ("fossil",    700, "Assunção: como a Outra Térmica portuguesa"),
    "residuos":     ("outros",    700, "Assunção: como a Outra Térmica portuguesa"),
    "outros":       ("outros",    700, "Assunção: como a Outra Térmica portuguesa"),
}
TECNOLOGIAS = list(FATORES)
CATEGORIAS = ["renovavel", "nuclear", "fossil", "outros"]

# Portugal (REN), como no «Abastecimento» do Balanço Diário
REN_RENOVAVEL = ["Hídrica", "Eólica", "Solar", "Biomassa", "Ondas"]
REN_FOSSIL = ["Gás Natural - Ciclo Combinado", "Gás natural - Cogeração", "Carvão", "Outra Térmica"]
QH = 0.25   # horas de um quarto de hora


# ---------- A mistura do que sai de Espanha, hora a hora ----------

def ler_es_fr():
    ficheiros = sorted(glob.glob(os.path.join(PASTA_ES_FR, "entsoe_es_fr_horario_*.csv")))
    if not ficheiros:
        raise FileNotFoundError("sem data/producao/entsoe-es-fr-horario/ (corre o atualizar_entsoe_es_fr_horario.py)")
    df = pd.concat([pd.read_csv(f, encoding="utf-8-sig") for f in ficheiros], ignore_index=True)
    df["_h"] = pd.to_datetime(df["data_utc"], format="%Y-%m-%d %H:%M", utc=True)
    return df.drop_duplicates("_h", keep="last").set_index("_h").sort_index()


def mistura_espanha(es_fr):
    """Por hora UTC: a parte de cada tecnologia no que sai de Espanha, a parte vinda de França
    (e a nuclear francesa) e a intensidade. Horas sem produção de Espanha ficam de fora."""
    es = es_fr[[f"es_{t}" for t in TECNOLOGIAS]].set_axis(TECNOLOGIAS, axis=1)
    fr = es_fr[[f"fr_{t}" for t in TECNOLOGIAS]].set_axis(TECNOLOGIAS, axis=1)
    tem_es = es.notna().any(axis=1)
    es = es.fillna(0).clip(lower=0)
    tot_es = es.sum(axis=1)

    fr = fr.fillna(0).clip(lower=0)
    fr_tot = fr.sum(axis=1)
    # França sem dados nessa hora, ou só com algumas tecnologias (sem o nuclear, que lá nunca pára) ...
    fr_ok = (fr["nuclear"] > 0) & (fr_tot > 0)
    partes_fr = fr.div(fr_tot.where(fr_ok), axis=0)
    # ... fica com a mistura francesa da mesma hora do dia anterior ou do seguinte (até dois dias)
    base_fr = partes_fr.copy()
    for k in (24, -24, 48, -48):
        partes_fr = partes_fr.fillna(base_fr.shift(freq=pd.Timedelta(hours=k)).reindex(partes_fr.index))
    tem_fr = partes_fr.notna().all(axis=1)
    partes_fr = partes_fr.fillna(0)
    saldo_fr = (pd.to_numeric(es_fr["fluxo_fr_es"], errors="coerce")
                - pd.to_numeric(es_fr["fluxo_es_fr"], errors="coerce")).clip(lower=0).fillna(0)
    # Sem mistura francesa nem nos dias ao lado, o que entrou de França fica de fora
    entra_fr = saldo_fr.where(tem_fr, 0.0)

    pool = es + partes_fr.mul(entra_fr, axis=0)
    total = tot_es + entra_fr
    ok = tem_es & (total > 0)
    partes = pool[ok].div(total[ok], axis=0)

    out = pd.DataFrame(index=partes.index)
    for cat in CATEGORIAS:
        out[cat] = partes[[t for t in TECNOLOGIAS if FATORES[t][0] == cat]].sum(axis=1)
    out["via_franca"] = (entra_fr[ok] / total[ok])
    out["nuclear_franca"] = (partes_fr["nuclear"][ok] * entra_fr[ok] / total[ok])
    out["intensidade"] = sum(partes[t] * FATORES[t][1] for t in TECNOLOGIAS)
    out.attrs["horas_sem_franca"] = int(((saldo_fr > 0) & ~tem_fr & tem_es).sum())
    out.attrs["horas_franca_vizinha"] = int(((saldo_fr > 0) & ~fr_ok & tem_fr & tem_es).sum())
    return out


# ---------- Portugal, a 15 minutos ----------

def portugal(mistura):
    """Quartos de hora da REN desde a 1.ª hora com Espanha, com a origem do saldo importador."""
    bruto = carregar()
    bruto = bruto[bruto["_dt"] >= pd.Timestamp(mistura.index.min().date())]
    df = calcular(bruto)   # _prod_mw (MW) e _emis (MW × gCO2eq/kWh), como na intensidade da produção
    num = lambda c: pd.to_numeric(df[c], errors="coerce").fillna(0).clip(lower=0) if c in df.columns else 0.0
    h = pd.to_datetime(df["data_utc"], format="%Y-%m-%d %H:%M", utc=True).dt.floor("h")
    saldo = num("Importação") - num("Exportação")
    ren = sum(num(c) for c in REN_RENOVAVEL)
    fos = sum(num(c) for c in REN_FOSSIL)
    prod, emis = df["_prod_mw"], df["_emis"]

    m = mistura.reindex(pd.DatetimeIndex(h))
    m.index = df.index
    conhecida = m["intensidade"].notna()
    imp = saldo.clip(lower=0)
    exp = (-saldo).clip(lower=0)

    q = pd.DataFrame({"dia": df["dia"], "_dt": df["_dt"]})
    q["imp"] = imp * QH                                     # MWh
    q["imp_k"] = (imp * QH).where(conhecida, 0.0)          # com origem conhecida
    for cat in CATEGORIAS + ["via_franca", "nuclear_franca"]:
        q[f"imp_{cat}_k"] = (imp * QH * m[cat]).where(conhecida, 0.0)
    q["emis_imp_k"] = (imp * QH * m["intensidade"]).where(conhecida, 0.0)   # kg CO2eq
    q["n_imp"] = (imp > 0).astype(int)

    # A produção que ficou cá: nos quartos de hora de exportação, o que sai leva a mistura portuguesa
    fica = ((prod - exp) / prod.where(prod > 0)).clip(lower=0).fillna(0)
    q["prod"] = prod * QH
    q["emis_prod"] = emis * QH                              # kg CO2eq
    q["emis_fica"] = emis * QH * fica
    q["cons"] = (prod + saldo).clip(lower=0) * QH          # produção + saldo importador
    base = ren + fos
    fica_rf = ((base - exp) / base.where(base > 0)).clip(lower=0).fillna(0)
    q["den"] = (base + saldo).clip(lower=0) * QH            # renovável + fóssil + saldo (REN)
    q["ren_fica"] = ren * QH * fica_rf
    q["fos_fica"] = fos * QH * fica_rf
    return q


# ---------- Agregação ----------

SOMAS = (["imp", "imp_k"] + [f"imp_{c}_k" for c in CATEGORIAS + ["via_franca", "nuclear_franca"]]
         + ["emis_imp_k", "n_imp", "prod", "emis_prod", "emis_fica", "cons", "den", "ren_fica", "fos_fica"])


def agregar(q, chave, rotulo):
    g = q.groupby(chave, sort=False)[SOMAS].sum()
    if rotulo != "dia":
        g.insert(0, "dias", q.groupby(chave, sort=False)["dia"].nunique())
    # Os quartos de hora de importação sem origem ficam com a mistura média dos que a têm
    f = (g["imp"] / g["imp_k"]).where(g["imp_k"] > 0)
    imp_cat = {c: g[f"imp_{c}_k"] * f for c in CATEGORIAS + ["via_franca", "nuclear_franca"]}
    emis_imp = g["emis_imp_k"] * f
    sem_imp = g["imp"] <= 0
    for c in imp_cat:
        imp_cat[c] = imp_cat[c].where(~sem_imp, 0.0)
    emis_imp = emis_imp.where(~sem_imp, 0.0)

    gwh = lambda s: (s / 1000).round(2)
    out = pd.DataFrame(index=g.index)
    if "dias" in g:
        out["dias"] = g["dias"]
    out["importacao_gwh"] = gwh(g["imp"])
    out["imp_renovavel_gwh"] = gwh(imp_cat["renovavel"])
    out["imp_nuclear_gwh"] = gwh(imp_cat["nuclear"])
    out["imp_fossil_gwh"] = gwh(imp_cat["fossil"])
    out["imp_outros_gwh"] = gwh(imp_cat["outros"])
    out["imp_via_franca_gwh"] = gwh(imp_cat["via_franca"])
    out["imp_nuclear_franca_gwh"] = gwh(imp_cat["nuclear_franca"])
    out["imp_sem_origem_gwh"] = gwh(g["imp"] - g["imp_k"])
    out["horas_importacao"] = g["n_imp"] / 4
    # Os pesos, para somar dias em meses ou em qualquer período: a intensidade do consumo pesa pela energia do
    # consumo (produção + saldo importador) e a mistura do consumo pelo abastecimento (renovável + fóssil + saldo)
    out["energia_consumo_gwh"] = gwh(g["cons"])
    out["abastecimento_gwh"] = gwh(g["den"])
    out["intensidade_importacao"] = (emis_imp / g["imp"]).where(~sem_imp).round(1)
    out["intensidade_producao"] = (g["emis_prod"] / g["prod"].where(g["prod"] > 0)).round(1)
    out["intensidade_consumo"] = ((g["emis_fica"] + emis_imp) / g["cons"].where(g["cons"] > 0)).round(1)
    den = g["den"].where(g["den"] > 0)
    out["consumo_renovavel_perc"] = (100 * (g["ren_fica"] + imp_cat["renovavel"]) / den).round(2)
    out["consumo_nuclear_perc"] = (100 * imp_cat["nuclear"] / den).round(2)
    out["consumo_fossil_perc"] = (100 * (g["fos_fica"] + imp_cat["fossil"]) / den).round(2)
    out["consumo_outros_perc"] = (100 * imp_cat["outros"] / den).round(2)
    # Importou sem nenhuma hora com origem: não há o que dizer
    sem_origem = (g["imp"] > 0) & (g["imp_k"] <= 0)
    cols_origem = [c for c in out.columns if c.startswith(("imp_", "intensidade_importacao", "intensidade_consumo", "consumo_"))
                   and c not in ("imp_sem_origem_gwh",)]
    out.loc[sem_origem, cols_origem] = None
    out = out.reset_index().rename(columns={chave if isinstance(chave, str) else "index": rotulo})
    return out


# ---------- Ficheiros ----------

def gravar(df_ou_texto, caminho):
    novo = df_ou_texto if isinstance(df_ou_texto, str) else df_ou_texto.to_csv(index=False, lineterminator="\n")
    antigo = None
    if os.path.exists(caminho):
        with open(caminho, "r", encoding="utf-8", newline="") as f:
            antigo = f.read()
    if novo == antigo:
        return False
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, "w", encoding="utf-8", newline="") as f:
        f.write(novo)
    return True


def main():
    print("🔌 Origem das importações e intensidade do consumo")
    es_fr = ler_es_fr()
    mistura = mistura_espanha(es_fr)
    ultima_h = mistura.index.max()
    print(f"  Espanha e França: {len(es_fr):,} horas · com mistura {len(mistura):,} · "
          f"{mistura.index.min():%Y-%m-%d %H:%M} → {ultima_h:%Y-%m-%d %H:%M} UTC")
    if mistura.attrs.get("horas_franca_vizinha"):
        print(f"  {mistura.attrs['horas_franca_vizinha']} hora(s) com entrada de França sem produção francesa "
              "completa: usou-se a mistura francesa da mesma hora num dia ao lado")
    if mistura.attrs.get("horas_sem_franca"):
        print(f"  Aviso: {mistura.attrs['horas_sem_franca']} hora(s) com entrada de França sem produção "
              "francesa nem nos dias ao lado: essa entrada ficou de fora")

    q = portugal(mistura)
    # Só dias que a ENTSO-E já cobre até ao fim (dia de Lisboa)
    fim_dia = (q["_dt"].dt.tz_localize("Europe/Lisbon", ambiguous="NaT", nonexistent="shift_forward")
               + pd.Timedelta(days=1)).dt.tz_convert("UTC")
    q = q[fim_dia <= ultima_h + pd.Timedelta(hours=1)]
    if q.empty:
        print("  Nenhum dia completo com dados de Espanha.")
        sys.exit(1)

    diaria = agregar(q, "dia", "dia")
    diaria.insert(1, "data_iso", pd.to_datetime(diaria["dia"], format="%d/%m/%Y").dt.strftime("%Y-%m-%d"))
    diaria = diaria.sort_values("data_iso").reset_index(drop=True)
    q["_mes"] = q["_dt"].dt.strftime("%m/%Y")
    q["_ano"] = q["_dt"].dt.year
    mensal = agregar(q, "_mes", "mes").sort_values("mes", key=lambda s: pd.to_datetime(s, format="%m/%Y")).reset_index(drop=True)
    anual = agregar(q, "_ano", "ano").sort_values("ano").reset_index(drop=True)

    print(f"  Portugal: {diaria['data_iso'].iloc[0]} → {diaria['data_iso'].iloc[-1]} ({len(diaria):,} dias)")
    sem = diaria["imp_sem_origem_gwh"].fillna(0)
    if (sem > 0).any():
        print(f"  {int((sem > 0).sum())} dia(s) com importação em horas sem Espanha "
              f"({sem.sum():.1f} GWh de {diaria['importacao_gwh'].sum():,.0f}); o pior: "
              f"{diaria.loc[sem.idxmax(), 'data_iso']} ({sem.max():.1f} GWh)")

    mudou = []
    for df, nome in ((diaria, "origem_importacoes_diaria.csv"), (mensal, "origem_importacoes_mensal.csv"),
                     (anual, "origem_importacoes_anual.csv")):
        if gravar(df, os.path.join(PASTA_OUT, nome)):
            mudou.append(nome)
    fat = pd.DataFrame([{"tecnologia": t, "categoria": c, "gco2eq_kwh": f, "proveniencia": p}
                        for t, (c, f, p) in FATORES.items()])
    if gravar(fat, os.path.join(PASTA_OUT, "origem_importacoes_fatores.csv")):
        mudou.append("origem_importacoes_fatores.csv")

    # A mistura de Espanha por hora, um ficheiro por mês (UTC)
    h = mistura.copy()
    h.insert(0, "data_utc", h.index.strftime("%Y-%m-%d %H:00"))
    for c in CATEGORIAS + ["via_franca", "nuclear_franca"]:
        h[c] = (100 * h[c]).round(1)
    h["intensidade"] = h["intensidade"].round(0).astype(int)
    h = h.rename(columns={"intensidade": "intensidade_gco2_kwh"})
    n_meses = 0
    for mes, g in h.groupby(h.index.strftime("%Y-%m")):
        if gravar(g.to_csv(index=False, lineterminator="\n"), os.path.join(PASTA_HORARIA, f"{mes}.csv")):
            n_meses += 1
    if n_meses:
        mudou.append(f"{n_meses} mês(es) em origem_importacoes_horaria/")

    a = anual.iloc[-1]
    print(f"  {int(a['ano'])}: importação {a['importacao_gwh']:,.0f} GWh — renovável "
          f"{100 * a['imp_renovavel_gwh'] / a['importacao_gwh']:.1f}%, nuclear "
          f"{100 * a['imp_nuclear_gwh'] / a['importacao_gwh']:.1f}%, fóssil "
          f"{100 * a['imp_fossil_gwh'] / a['importacao_gwh']:.1f}%; via França "
          f"{100 * a['imp_via_franca_gwh'] / a['importacao_gwh']:.1f}%")
    print(f"  intensidade: produção {a['intensidade_producao']} · consumo {a['intensidade_consumo']} gCO2eq/kWh")
    print(("✓ " + ", ".join(mudou)) if mudou else "= sem alterações")


if __name__ == "__main__":
    main()
