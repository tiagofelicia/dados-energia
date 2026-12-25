#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
atualizar_renovaveis_eurostat.py
As renováveis de cada país europeu, como as conta a meta: a quota de renováveis
(no consumo final de energia, na eletricidade, nos transportes e no aquecimento)
e a potência instalada por tecnologia, por ano. E as metas de Portugal para 2030
(PNEC 2030), para comparar.

Fonte: Eurostat (API de disseminação, sem chave):

  nrg_ind_ren     quotas de renováveis segundo a Diretiva das Renováveis (SHARES):
                  a eletricidade renovável conta a hídrica e a eólica normalizadas
                  (de um ano médio), sobre o consumo bruto de eletricidade, com as
                  importações; a bombagem a partir de água bombeada fica de fora
  nrg_inf_epcrw   potência elétrica instalada das renováveis e dos resíduos (MW)
  nrg_bal_peh     produção bruta de eletricidade por fonte (GWh)
  nrg_cb_e        o balanço da eletricidade: produção bruta, importação e exportação (GWh)

As duas últimas são a base da estimativa própria do ano em curso, na conta da meta
(gerar_estimativa_renovaveis.py).

O Eurostat publica as quotas de um ano no início do ano seguinte (provisórias,
marca «p») e revê-as mais tarde; a potência instalada sai cerca de dez meses
depois do fim do ano. Pelo meio, só revisões: chega uma corrida por semana.

USO
---
  python atualizar_renovaveis_eurostat.py

SAÍDA
-----
  data/renovaveis/quota_renovaveis.csv
    ano, pais          código do Eurostat (PT, ES, EL = Grécia, EU27_2020 = UE a 27)
    total              % de renováveis no consumo final bruto de energia
    eletricidade       % na eletricidade (RES-E)
    transportes        % nos transportes (RES-T)
    aquecimento_arrefecimento
                       % no aquecimento e arrefecimento (RES-H&C)
    estado             as marcas do Eurostat nos valores da linha, juntas:
                       e estimado, p provisório, d definição diferente, b quebra de série

  data/renovaveis/potencia_renovavel.csv   (desde 1995: a hídrica normalizada usa 15 anos)
    ano, pais          como acima
    hidrica            hídrica (pura + mista + bombagem pura), MW
    hidrica_pura, hidrica_mista, hidrica_bombagem_pura
                       as três partes (a mista tem bombagem e afluência natural)
    eolica, eolica_terra, eolica_mar
    solar_fv, solar_termica
    geotermica, ondas, biomassa_solida, biogas, residuos_urbanos
    estado             como acima

  data/renovaveis/producao_eletricidade.csv
    ano, pais          como acima
    total              produção bruta de eletricidade, GWh
    renovavel          a parte renovável (sem a bombagem)
    hidrica            hídrica sem a bombagem (a de água natural, também nas centrais mistas)
    hidrica_bombagem   a produzida com água antes bombeada
    eolica, solar_fv
    estado

  data/renovaveis/balanco_eletricidade.csv
    ano, pais          como acima
    producao_bruta, importacao, exportacao   GWh; o consumo bruto de eletricidade da
                       meta é producao_bruta + importacao − exportacao
    estado

  data/renovaveis/metas_pnec2030.json
    as metas de Portugal para 2030, o que o plano previa para os anos intermédios
    (2025, e na energia também 2022 e 2027) e a tabela e a página do plano de onde
    vem cada uma; escrito a partir da tabela METAS_PNEC deste script

  data/renovaveis/metadata.json
    a data da última atualização do Eurostat, o primeiro e o último ano e o
    número de linhas de cada ficheiro, e, por grupo, o último ano e o dia em que
    acaba (o manifesto lê-o para a última data)

Cada ficheiro só se reescreve se mudou, e nunca com menos anos ou muito menos
linhas do que tinha, sem Portugal ou sem a UE no último ano (se o Eurostat retirar o
total da UE de um ano já publicado, fica o que lá estava), ou com valores fora
do possível. Um ficheiro com problemas fica como estava e o script sai com erro;
os outros escrevem-se na mesma.
"""

import csv
import io
import json
import os
import re
import sys
import time

import requests

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
PASTA = os.path.join(ROOT_DIR, "data", "renovaveis")
META = os.path.join(PASTA, "metadata.json")
METAS = os.path.join(PASTA, "metas_pnec2030.json")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

API = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data"
NAVEGADOR = "https://ec.europa.eu/eurostat/databrowser/view/{codigo}/default/table?lang=en"
TENTATIVAS = 3
UE = "EU27_2020"
OBRIGATORIOS = ("PT", UE)
MINIMO_LINHAS = 0.9

# Código do Eurostat → coluna, pela ordem do ficheiro
QUOTAS = {"REN": "total", "REN_ELC": "eletricidade", "REN_TRA": "transportes",
          "REN_HEAT_CL": "aquecimento_arrefecimento"}
POTENCIAS = {"RA100": "hidrica", "RA110": "hidrica_pura", "RA120": "hidrica_mista",
             "RA130": "hidrica_bombagem_pura", "RA300": "eolica", "RA310": "eolica_terra",
             "RA320": "eolica_mar", "RA420": "solar_fv", "RA410": "solar_termica",
             "RA200": "geotermica", "RA500": "ondas", "R5100": "biomassa_solida",
             "R5300": "biogas", "W6200": "residuos_urbanos"}

PRODUCAO = {"TOTAL": "total", "RA000": "renovavel", "RA100": "hidrica", "RA130": "hidrica_bombagem",
            "RA300": "eolica", "RA420": "solar_fv"}
BALANCO = {"GEP": "producao_bruta", "IMP": "importacao", "EXP": "exportacao"}

# principal: a coluna que dá o último ano de Portugal (o que as páginas mostram)
SERIES = [
    dict(ficheiro="quota_renovaveis.csv", codigo="nrg_ind_ren", grupo="quotas", principal="eletricidade",
         params=[("unit", "PC")] + [("nrg_bal", c) for c in QUOTAS],
         dimensao="nrg_bal", colunas=QUOTAS, limites=(0.0, 200.0), desde="2004"),
    dict(ficheiro="potencia_renovavel.csv", codigo="nrg_inf_epcrw", grupo="potencia", principal="solar_fv",
         params=[("unit", "MW"), ("plant_tec", "CAP_NET_ELC")] + [("siec", c) for c in POTENCIAS],
         dimensao="siec", colunas=POTENCIAS, limites=(0.0, 1_000_000.0), desde="1995"),
    dict(ficheiro="producao_eletricidade.csv", codigo="nrg_bal_peh", grupo="producao", principal="renovavel",
         params=[("unit", "GWH"), ("nrg_bal", "GEP")] + [("siec", c) for c in PRODUCAO],
         dimensao="siec", colunas=PRODUCAO, limites=(0.0, 10_000_000.0), desde="1995"),
    dict(ficheiro="balanco_eletricidade.csv", codigo="nrg_cb_e", grupo="balanco", principal="importacao",
         params=[("unit", "GWH"), ("siec", "E7000")] + [("nrg_bal", c) for c in BALANCO],
         dimensao="nrg_bal", colunas=BALANCO, limites=(0.0, 10_000_000.0), desde="1995"),
]

# As metas de Portugal para 2030, do PNEC 2030 revisto (versão para aprovação na Assembleia da República, de 18/11/2024,
# aprovada pela Resolução da AR n.º 127/2025, de 10 de abril). «trajetoria»: os valores do plano para os anos
# intermédios (Tabelas 9 e 10); «previsto_2025»: o do plano para 2025; «anterior»: a meta do PNEC 2030 de 2020, como o
# plano revisto a cita; «fonte»: a tabela e a página do plano.
METAS_PNEC = {
    "plano": "Plano Nacional de Energia e Clima 2030 (PNEC 2030), revisto",
    "aprovacao": "Resolução da Assembleia da República n.º 127/2025, de 10 de abril",
    "url": "https://apambiente.pt/sites/default/files/_Clima/20241118_pnec2030_para_aprov_ar.pdf",
    "metas": [
        {"id": "renovaveis_eletricidade", "nome": "Renováveis na eletricidade", "unidade": "%",
         "meta_2030": 93, "anterior": 80, "previsto_2025": 86, "trajetoria": {"2025": 86, "2030": 93},
         "nota": "na conta do Eurostat (SHARES), sem a eletricidade para produzir hidrogénio; o plano prevê que 96% "
                 "da eletricidade produzida em 2030 seja renovável, contando com essa",
         "serie": "quota_renovaveis.csv:eletricidade", "fonte": "Tabela 10, p. 51"},
        {"id": "renovaveis_consumo_final", "nome": "Renováveis no consumo final de energia", "unidade": "%",
         "meta_2030": 51, "anterior": 47, "previsto_2025": 40,
         "trajetoria": {"2020": 31, "2022": 34, "2025": 40, "2027": 44, "2030": 51},
         "serie": "quota_renovaveis.csv:total", "fonte": "Tabela 9, p. 50"},
        {"id": "renovaveis_aquecimento", "nome": "Renováveis no aquecimento e arrefecimento", "unidade": "%",
         "meta_2030": 63, "anterior": 38, "previsto_2025": 46, "trajetoria": {"2025": 46, "2030": 63},
         "serie": "quota_renovaveis.csv:aquecimento_arrefecimento", "fonte": "Tabela 10, p. 51"},
        {"id": "renovaveis_transportes", "nome": "Renováveis nos transportes", "unidade": "%",
         "meta_2030": 29, "anterior": 20, "previsto_2025": 19, "trajetoria": {"2025": 19, "2030": 29},
         "nota": "com pelo menos 1,9% de biocombustíveis e biogás do anexo IX, parte B, da Diretiva das Renováveis",
         "serie": "quota_renovaveis.csv:transportes", "fonte": "Tabela 10, p. 51"},
        {"id": "solar", "nome": "Solar fotovoltaico", "unidade": "GW", "meta_2030": 20.8, "previsto_2025": 8.4,
         "nota": "15,1 GW centralizado e 5,7 GW descentralizado (autoconsumo); inclui o solar para produzir hidrogénio",
         "serie": "potencia_renovavel.csv:solar_fv", "fonte": "Tabela 11, p. 61"},
        {"id": "eolica", "nome": "Eólica", "unidade": "GW", "meta_2030": 12.4, "previsto_2025": 6.3,
         "nota": "10,4 GW em terra e 2,0 GW no mar; inclui a eólica para produzir hidrogénio",
         "serie": "potencia_renovavel.csv:eolica", "fonte": "Tabela 11, p. 61"},
        {"id": "baterias", "nome": "Baterias", "unidade": "GW", "meta_2030": 2.0, "previsto_2025": 0.5,
         "fonte": "Tabela 27, p. 79"},
        {"id": "bombagem", "nome": "Hídrica com bombagem", "unidade": "GW", "meta_2030": 3.9, "previsto_2025": 3.6,
         "nota": "de 8,1 GW de hídrica", "fonte": "Tabela 27, p. 79"},
        {"id": "eletrolisadores", "nome": "Eletrolisadores (hidrogénio)", "unidade": "GW", "meta_2030": 3.0,
         "nota": "capacidade de produção (output), com cerca de 8,6 GW de renováveis novas dedicadas", "fonte": "p. 55"},
        {"id": "interligacoes", "nome": "Interligações elétricas", "unidade": "%", "meta_2030": 15, "anterior": 15,
         "nota": "capacidade de interligação face à potência instalada", "fonte": "Tabela 29, p. 80"},
        {"id": "emissoes", "nome": "Emissões de gases com efeito de estufa", "unidade": "%", "meta_2030": -55,
         "anterior": "−45% a −55%", "nota": "face a 2005, sem o uso do solo e as florestas (LULUCF)",
         "fonte": "Tabela 2, p. 21"},
    ],
}


def pedir(serie):
    """O JSON-stat da série, só com os indicadores que interessam."""
    params = [("format", "JSON"), ("lang", "EN"), ("sinceTimePeriod", serie["desde"])] + serie["params"]
    erro = None
    for tentativa in range(1, TENTATIVAS + 1):
        try:
            r = requests.get(f"{API}/{serie['codigo']}", params=params, timeout=120,
                             headers={"Accept": "application/json"})
            if r.status_code == 200:
                j = r.json()
                if "value" in j and "dimension" in j:
                    return j
                erro = f"resposta sem dados: {str(j)[:200]}"
            else:
                erro = f"HTTP {r.status_code}: {r.text[:200]}"
        except (requests.RequestException, ValueError) as e:
            erro = str(e)[:200]
        if tentativa < TENTATIVAS:
            time.sleep(10 * tentativa)
    raise RuntimeError(f"Eurostat, {serie['codigo']}: {erro}")


def observacoes(j):
    """Cada valor do JSON-stat como (dicionário dimensão → código, valor, marca)."""
    ids, tamanhos = j["id"], j["size"]
    codigos = []
    for dim in ids:
        idx = j["dimension"][dim]["category"]["index"]
        por_pos = [None] * len(idx)
        for cod, pos in idx.items():
            por_pos[pos] = cod
        codigos.append(por_pos)
    marcas = j.get("status", {})
    for chave, valor in j["value"].items():
        if valor is None:
            continue
        resto, pos = int(chave), {}
        for i in range(len(ids) - 1, -1, -1):
            resto, p = divmod(resto, tamanhos[i])
            pos[ids[i]] = codigos[i][p]
        yield pos, valor, "".join(sorted(set(re.findall(r"[a-z]", marcas.get(chave, "")))))


def num(v):
    """O valor como o Eurostat o dá, sem zeros à direita; vazio se não há."""
    if v is None:
        return ""
    s = ("%.3f" % v).rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def linhas_de(j, serie):
    linhas = {}
    for pos, valor, marca in observacoes(j):
        col = serie["colunas"].get(pos[serie["dimensao"]])
        if col is None:
            continue
        k = (pos["time"], pos["geo"])
        r = linhas.setdefault(k, {"ano": k[0], "pais": k[1], "_marcas": set()})
        r[col] = float(valor)
        r["_marcas"].update(marca)
    return linhas


def texto_csv(linhas, serie):
    colunas = ["ano", "pais"] + list(serie["colunas"].values()) + ["estado"]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(colunas)
    for k in sorted(linhas):
        r = linhas[k]
        w.writerow([r["ano"], r["pais"]] + [num(r.get(c)) for c in serie["colunas"].values()]
                   + ["".join(sorted(r["_marcas"]))])
    return buf.getvalue()


def ler(caminho):
    if not os.path.exists(caminho):
        return None
    with open(caminho, "r", encoding="utf-8-sig", newline="") as f:
        return f.read().replace("\r\n", "\n")


def resumo_csv(texto):
    """(linhas, anos) de um CSV já escrito."""
    if not texto:
        return 0, []
    rs = list(csv.reader(io.StringIO(texto)))[1:]
    return len(rs), sorted({r[0] for r in rs})


def repor_ue(linhas, serie, antigo):
    """Põe em linhas o total da UE já publicado nos anos em que o Eurostat o retirou; devolve esses anos.

    Ao rever um ano, o Eurostat pode ficar sem o total da UE durante semanas (o de 2025 do nrg_cb_e desapareceu
    a 17/12/2026). Sem isto, a falta dele prendia as revisões de todos os outros países."""
    anos, repostos = {k[0] for k in linhas}, []
    for r in csv.DictReader(io.StringIO(antigo or "")):
        k = (r["ano"], UE)
        if r["pais"] != UE or r["ano"] not in anos or k in linhas:
            continue
        linhas[k] = {"ano": r["ano"], "pais": UE, "_marcas": set(r["estado"])}
        linhas[k].update({c: float(r[c]) for c in serie["colunas"].values() if r.get(c)})
        repostos.append(r["ano"])
    return repostos


def problemas(linhas, serie, antigo):
    erros = []
    if not linhas:
        return ["nenhum valor"]
    anos = sorted({k[0] for k in linhas})
    ultimo = anos[-1]
    for p in OBRIGATORIOS:
        if not any(k[0] == ultimo and k[1] == p for k in linhas):
            erros.append(f"{p} não está no último ano ({ultimo})")
    lo, hi = serie["limites"]
    fora = [(k, c, v) for k, r in linhas.items() for c, v in r.items()
            if isinstance(v, float) and not lo <= v <= hi]
    if fora:
        erros.append(f"{len(fora)} valor(es) fora de [{lo}, {hi}]: "
                     + ", ".join(f"{k[0]} {k[1]} {c}={v}" for k, c, v in fora[:4]))
    n_ant, anos_ant = resumo_csv(antigo)
    if anos_ant and ultimo < anos_ant[-1]:
        erros.append(f"o último ano recuou de {anos_ant[-1]} para {ultimo}")
    if anos_ant and set(anos_ant) - set(anos):
        erros.append(f"perdia anos: {', '.join(sorted(set(anos_ant) - set(anos))[:6])}")
    if n_ant and len(linhas) < MINIMO_LINHAS * n_ant:
        erros.append(f"{len(linhas)} linhas contra {n_ant} no ficheiro (menos de {MINIMO_LINHAS:.0%})")
    return erros


def atualizado_eurostat(j):
    for a in j.get("extension", {}).get("annotation", []):
        if a.get("type") == "UPDATE_DATA" and a.get("date"):
            return a["date"]
    return j.get("updated")


def ultimo_com(linhas, pais, coluna):
    """O último ano em que o país tem valor nessa coluna (a quota dos transportes pode vir um ano atrás)."""
    anos = [k[0] for k, r in linhas.items() if k[1] == pais and r.get(coluna) is not None]
    return max(anos) if anos else None


def gravar_json(caminho, dados):
    novo = json.dumps(dados, ensure_ascii=False, indent=1) + "\n"
    if ler(caminho) == novo:
        return False
    with open(caminho, "w", encoding="utf-8", newline="\n") as f:
        f.write(novo)
    return True


def main():
    print("Renováveis na Europa e metas do PNEC 2030 (Eurostat)")
    os.makedirs(PASTA, exist_ok=True)
    try:
        meta_antiga = json.load(open(META, encoding="utf-8"))
    except (OSError, ValueError):
        meta_antiga = {}
    ficheiros_meta = dict(meta_antiga.get("ficheiros", {}))
    grupos = dict(meta_antiga.get("grupos", {}))
    falhas = []

    for serie in SERIES:
        nome, caminho = serie["ficheiro"], os.path.join(PASTA, serie["ficheiro"])
        try:
            j = pedir(serie)
        except RuntimeError as e:
            print(f"  ✗ {nome}: {e}")
            falhas.append(nome)
            continue
        linhas = linhas_de(j, serie)
        antigo = ler(caminho)
        repostos = repor_ue(linhas, serie, antigo)
        if repostos:
            print(f"::warning::{nome}: o Eurostat não traz o total da UE de {', '.join(repostos)}; "
                  "fica o que já estava publicado")
        erros = problemas(linhas, serie, antigo)
        if erros:
            print(f"  ✗ {nome}: o ficheiro não foi escrito")
            for e in erros:
                print(f"      {e}")
            falhas.append(nome)
            continue
        novo = texto_csv(linhas, serie)
        anos = sorted({k[0] for k in linhas})
        ficheiros_meta[nome] = {
            "codigo_eurostat": serie["codigo"],
            "titulo_eurostat": j.get("label", ""),
            "url_eurostat": NAVEGADOR.format(codigo=serie["codigo"]),
            "atualizado_eurostat": atualizado_eurostat(j),
            "primeiro_ano": anos[0],
            "ultimo_ano": anos[-1],
            "linhas": len(linhas),
            "paises": len({k[1] for k in linhas}),
        }
        # O último ano com Portugal na coluna principal (é o que as páginas mostram)
        ult_pt = ultimo_com(linhas, "PT", serie["principal"]) or anos[-1]
        grupos[serie["grupo"]] = {"ultimo_ano": ult_pt, "data_fim": f"{ult_pt}-12-31"}
        if novo == antigo:
            print(f"  = {nome}: sem alterações ({len(linhas)} linhas, {anos[0]} a {anos[-1]})")
            continue
        with open(caminho, "w", encoding="utf-8-sig", newline="") as f:
            f.write(novo)
        print(f"  ✓ {nome}: {len(linhas)} linhas, {anos[0]} a {anos[-1]}")
        pt = linhas.get((ult_pt, "PT"), {})
        print(f"      Portugal {ult_pt}: " + ", ".join(f"{c} {num(pt.get(c))}" for c in list(serie["colunas"].values())[:4]))

    if gravar_json(METAS, METAS_PNEC):
        print("  ✓ metas_pnec2030.json")
    meta = {
        "fonte": "Eurostat (nrg_ind_ren, nrg_inf_epcrw, nrg_bal_peh, nrg_cb_e); metas: PNEC 2030",
        "nota": "Quotas em % (critério da Diretiva das Renováveis), potência em MW, produção e balanço em GWh. Ver o README.",
        "grupos": dict(sorted(grupos.items())),
        "ficheiros": {s["ficheiro"]: ficheiros_meta[s["ficheiro"]] for s in SERIES
                      if s["ficheiro"] in ficheiros_meta},
    }
    if gravar_json(META, meta):
        print("  ✓ metadata.json")
    if falhas:
        print(f"ERRO em {len(falhas)} ficheiro(s): {', '.join(falhas)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
