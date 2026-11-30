#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
atualizar_entsoe_es_fr_horario.py
Produção de Espanha e de França por tecnologia e fluxos físicos França–Espanha, hora a hora,
desde 2015.

Serve para saber de onde vem a eletricidade que Portugal importa (gerar_origem_importacoes.py):
numa hora em que Portugal importa, o que chega de Espanha leva a mistura do que se produziu em
Espanha nessa hora mais o que entrou de França, com a mistura francesa.

Os ficheiros semanais de data/producao/producao-entsoe/ só começam em 2026 e guardam as trocas
de Espanha somadas (Portugal e França juntos); estes vão a 2015 e separam a fronteira francesa.

Fonte: ENTSO-E Transparency Platform. Obrigatório: variável de ambiente ENTSOE_TOKEN.
  A75 / A16   produção por tipo de Espanha e de França (art. 16.1.B e C do Regulamento (UE)
              n.º 543/2013)
  A11         fluxos físicos França → Espanha e Espanha → França (art. 12.1.G)

A fronteira com Marrocos não está na ENTSO-E. Fica de fora: Espanha quase só exporta para
Marrocos, e o que sai de Espanha não muda a mistura do que fica.

USO
---
  python atualizar_entsoe_es_fr_horario.py                       # últimos 14 dias
  python atualizar_entsoe_es_fr_horario.py --dias 400            # revisão longa (ao domingo)
  python atualizar_entsoe_es_fr_horario.py --backfill            # tudo desde 01/01/2015
  python atualizar_entsoe_es_fr_horario.py --desde 2020-01-01    # de uma data até ontem

Só dias completos: o último é ontem (hora de Lisboa). Ao contrário do recolector de Portugal,
sem ficheiros na pasta NÃO faz o backfill sozinho (leva perto de uma hora, mais do que o
tempo da corrida diária): o backfill pede-se à mão (input backfill_es_fr do workflow).

SAÍDA
-----
  data/producao/entsoe-es-fr-horario/entsoe_es_fr_horario_AAAA.csv   um ficheiro por ano (UTC)

    data_utc                        início da hora, em UTC (AAAA-MM-DD HH:00)
    es_* e fr_*                     MW médios da hora, por tecnologia:
      hidrica                       fio de água (B11) + albufeira (B12)
      eolica                        em terra (B19) + no mar (B18)
      solar                         B16 (em Espanha, fotovoltaica e solar térmica juntas)
      biomassa                      B01
      outras_renov                  geotérmica (B09), ondas e marés (B13), outras renováveis (B15)
      nuclear                       B14
      gas                           B04 (em Espanha inclui a cogeração)
      carvao                        hulha (B05), lenhite (B02), gás de carvão (B03), xisto (B07), turfa (B08)
      petroleo                      B06
      residuos                      B17
      outros                        B20
      armazenamento                 o que devolvem a bombagem (B10) e as baterias (B25)
      armazenamento_consumo         o que absorvem as bombas e as baterias
    fluxo_fr_es                     MW médios de França para Espanha (A11)
    fluxo_es_fr                     MW médios de Espanha para França (A11)

  A ENTSO-E publica uns tipos ao quarto de hora e outros à hora; cada valor vale para o seu
  intervalo e a hora fica com a média dos quartos de hora com valor. Um tipo que não veio
  nessa hora fica vazio (não é zero); uma tecnologia sem nenhum tipo com valor também.
  O consumo próprio das outras centrais (MW pequenos que a ENTSO-E publica como «consumption»
  do gás, do carvão…) não entra.

Uma hora refeita substitui a que lá estava, por grupo (Espanha, França, fluxos), mas só se o
grupo vier com pelo menos tantas colunas com valor como antes: uma resposta incompleta da API
não apaga uma hora que estava completa. Só se reescreve um ficheiro se alguma coisa mudou.
"""

import csv
import io
import os
import sys
from datetime import date, datetime, timedelta, timezone

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
sys.path.insert(0, SCRIPT_DIR)

import entsoe_client  # noqa: E402
# A leitura do XML (resolução, curva A03, quartos de hora) e os pedidos são os do recolector de
# Portugal, que já corre todos os dias desde 2015
from atualizar_entsoe_pt_diario import (  # noqa: E402
    series_em_quartos, _chave_tipo, _chave_unica, _pedir, meses, utc_meia_noite, TZ,
)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

PASTA = os.path.join(ROOT_DIR, "data", "producao", "entsoe-es-fr-horario")
INICIO_BACKFILL = date(2015, 1, 1)
DIAS_INCREMENTAL = 14
PAISES = ("es", "fr")

# Tipo da ENTSO-E (nome do entsoe_client.PSR_TYPES, com « consumption» no sentido de carga)
# → tecnologia
TECNOLOGIA = {
    "Hydro Run-of-River": "hidrica",
    "Hydro water reservoir": "hidrica",
    "Wind onshore": "eolica",
    "Wind offshore": "eolica",
    "Solar": "solar",
    "Biomass": "biomassa",
    "Geothermal": "outras_renov",
    "Marine": "outras_renov",
    "Other renewables": "outras_renov",
    "Nuclear": "nuclear",
    "Fossil gas": "gas",
    "Fossil hard coal": "carvao",
    "Fossil brown coal / lignite": "carvao",
    "Fossil coal-derived gas": "carvao",
    "Fossil oil shale": "carvao",
    "Fossil peat": "carvao",
    "Fossil oil": "petroleo",
    "Waste": "residuos",
    "Others": "outros",
    "Hydro pumped storage": "armazenamento",
    "Energy storage": "armazenamento",
    "Hydro pumped storage consumption": "armazenamento_consumo",
    "Energy storage consumption": "armazenamento_consumo",
}
TECNOLOGIAS = ["hidrica", "eolica", "solar", "biomassa", "outras_renov", "nuclear", "gas", "carvao",
               "petroleo", "residuos", "outros", "armazenamento", "armazenamento_consumo"]
GRUPOS = {
    "es": [f"es_{t}" for t in TECNOLOGIAS],
    "fr": [f"fr_{t}" for t in TECNOLOGIAS],
    "fluxos": ["fluxo_fr_es", "fluxo_es_fr"],
}
COLUNAS = ["data_utc"] + GRUPOS["es"] + GRUPOS["fr"] + GRUPOS["fluxos"]


# ---------- Pedidos ----------

def recolher(inicio_utc, fim_utc, token):
    """Os quatro pedidos de um intervalo → {"es": {tipo: {q: MW}}, "fr": {...},
    "fr_es": {q: MW}, "es_fr": {q: MW}}."""
    es = entsoe_client.EIC_MAP["es"]
    fr = entsoe_client.EIC_MAP["fr"]
    out = {}
    for cc, eic in (("es", es), ("fr", fr)):
        out[cc] = series_em_quartos(_pedir({"documentType": "A75", "processType": "A16", "in_Domain": eic},
                                           inicio_utc, fim_utc, token), _chave_tipo)
    # A11: in_Domain é a zona que recebe
    out["fr_es"] = series_em_quartos(_pedir({"documentType": "A11", "in_Domain": es, "out_Domain": fr},
                                            inicio_utc, fim_utc, token), _chave_unica).get("valor", {})
    out["es_fr"] = series_em_quartos(_pedir({"documentType": "A11", "in_Domain": fr, "out_Domain": es},
                                            inicio_utc, fim_utc, token), _chave_unica).get("valor", {})
    return out


# ---------- Agregação por hora ----------

def _media_horaria(serie):
    """{q: MW} → {hora (unix UTC): MW médio dos quartos de hora com valor}."""
    somas = {}
    for q, mw in serie.items():
        h = q - q % 3600
        s = somas.setdefault(h, [0.0, 0])
        s[0] += mw
        s[1] += 1
    return {h: s / n for h, (s, n) in somas.items()}


def horas_de_quartos(dados, desconhecidos=None):
    """Saída do recolher() → {data_utc: linha}. Só aparecem as horas com algum valor.
    desconhecidos (set) recebe os tipos sem tecnologia (ficam de fora)."""
    horas = {}   # hora → coluna → MW

    for cc in PAISES:
        for nome, serie in dados[cc].items():
            tec = TECNOLOGIA.get(nome)
            if tec is None:
                if not nome.endswith(" consumption") and desconhecidos is not None:
                    desconhecidos.add(f"{cc.upper()}: {nome}")
                continue
            for h, mw in _media_horaria(serie).items():
                linha = horas.setdefault(h, {})
                col = f"{cc}_{tec}"
                # Os tipos de produção com MW negativos (consumo próprio mal assinalado) não
                # tiram ao que os outros produziram
                linha[col] = linha.get(col, 0.0) + max(0.0, mw)

    fr_es, es_fr = dados["fr_es"], dados["es_fr"]
    if bool(fr_es) != bool(es_fr):
        # Um sentido sem nenhum valor no pedido inteiro: sem fluxo nesse sentido (zero), e não
        # uma lacuna (como no recolector de Portugal)
        print(f"  Aviso: A11 sem {'Espanha → França' if fr_es else 'França → Espanha'} no pedido inteiro; conta como 0")
        fr_es = fr_es or {q: 0.0 for q in es_fr}
        es_fr = es_fr or {q: 0.0 for q in fr_es}
    # Fluxos só nos quartos de hora com os dois sentidos, para o saldo não misturar horas
    comuns = fr_es.keys() & es_fr.keys()
    for col, serie in (("fluxo_fr_es", fr_es), ("fluxo_es_fr", es_fr)):
        for h, mw in _media_horaria({q: serie[q] for q in comuns}).items():
            horas.setdefault(h, {})[col] = mw

    linhas = {}
    for h, valores in horas.items():
        chave = datetime.fromtimestamp(h, timezone.utc).strftime("%Y-%m-%d %H:00")
        linha = {"data_utc": chave}
        for col in COLUNAS[1:]:
            linha[col] = f"{valores[col]:.0f}" if col in valores else ""
        linhas[chave] = linha
    return linhas


# ---------- Ficheiros ----------

def caminho_ano(ano):
    return os.path.join(PASTA, f"entsoe_es_fr_horario_{ano}.csv")


def ler_ano(ano):
    c = caminho_ano(ano)
    if not os.path.exists(c):
        return {}
    with open(c, "r", encoding="utf-8", newline="") as f:
        return {r["data_utc"]: {k: r.get(k, "") or "" for k in COLUNAS} for r in csv.DictReader(f)}


def texto_csv(linhas):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUNAS, lineterminator="\n")
    w.writeheader()
    for k in sorted(linhas):
        w.writerow(linhas[k])
    return buf.getvalue()


def juntar(existente, nova):
    """Junta uma hora refeita à que estava, grupo a grupo. Devolve (linha, [grupos mantidos])."""
    if existente is None:
        return nova, []
    linha = dict(existente)
    mantidos = []
    for grupo, cols in GRUPOS.items():
        n_novo = sum(1 for c in cols if nova.get(c, "") != "")
        n_antigo = sum(1 for c in cols if existente.get(c, "") != "")
        if n_novo > 0 and n_novo >= n_antigo:
            for c in cols:
                linha[c] = nova.get(c, "")
        elif n_antigo > n_novo:
            mantidos.append(grupo)
    return linha, mantidos


def main():
    token = os.environ.get("ENTSOE_TOKEN")
    if not token:
        print("ERRO: variável de ambiente ENTSOE_TOKEN não definida.")
        sys.exit(1)

    args = sys.argv[1:]
    hoje = datetime.now(TZ).date()
    if "--backfill" in args:
        inicio = INICIO_BACKFILL
    elif "--desde" in args:
        inicio = date.fromisoformat(args[args.index("--desde") + 1])
    else:
        dias = int(args[args.index("--dias") + 1]) if "--dias" in args else DIAS_INCREMENTAL
        inicio = max(INICIO_BACKFILL, hoje - timedelta(days=dias))
    fim = hoje   # exclusivo: o último dia é ontem
    backfill = inicio == INICIO_BACKFILL
    print(f"ENTSO-E Espanha e França, hora a hora (A75 + A11): {inicio} → {fim - timedelta(days=1)}"
          f"{' (backfill)' if backfill else ''}")

    novas, desconhecidos = {}, set()
    for a, b in meses(inicio, fim):
        ini_utc, fim_utc = utc_meia_noite(a), utc_meia_noite(b)
        linhas = horas_de_quartos(recolher(ini_utc, fim_utc, token), desconhecidos)
        # As horas fora do intervalo (a API pode devolver mais) não entram
        lim_a = ini_utc.strftime("%Y-%m-%d %H:00")
        lim_b = fim_utc.strftime("%Y-%m-%d %H:00")
        linhas = {k: v for k, v in linhas.items() if lim_a <= k < lim_b}
        n = int((fim_utc - ini_utc).total_seconds() // 3600)
        conta = {g: sum(1 for l in linhas.values() if any(l[c] != "" for c in cols)) for g, cols in GRUPOS.items()}
        print(f"  {a} → {b}: {n} horas · Espanha {conta['es']} · França {conta['fr']} · fluxos {conta['fluxos']}")
        novas.update(linhas)
    if desconhecidos:
        print(f"  Aviso: tipos sem tecnologia, que ficam de fora: {', '.join(sorted(desconhecidos))}")
    if not novas:
        print("Nenhuma hora devolvida pela ENTSO-E.")
        sys.exit(1 if backfill else 0)

    os.makedirs(PASTA, exist_ok=True)
    for ano in sorted({int(k[:4]) for k in novas}):
        existentes = ler_ano(ano)
        antigo = texto_csv(existentes) if existentes else None
        avisos = []
        for k, linha in novas.items():
            if int(k[:4]) != ano:
                continue
            existentes[k], mantidos = juntar(existentes.get(k), linha)
            if mantidos:
                avisos.append(f"{k} ({', '.join(mantidos)})")
        if avisos:
            print(f"  Aviso: {len(avisos)} hora(s) de {ano} com menos colunas do que antes; fica o que estava: "
                  f"{', '.join(avisos[:5])}{' …' if len(avisos) > 5 else ''}")
        chaves = sorted(existentes)
        um = timedelta(hours=1)
        falta = [(datetime.strptime(x, "%Y-%m-%d %H:00") + um).strftime("%Y-%m-%d %H:00")
                 for x, y in zip(chaves, chaves[1:])
                 if datetime.strptime(y, "%Y-%m-%d %H:00") - datetime.strptime(x, "%Y-%m-%d %H:00") != um]
        if falta:
            print(f"  Aviso: horas em falta em {ano} (a 1.ª de cada lacuna): {', '.join(falta[:10])}"
                  f"{' …' if len(falta) > 10 else ''}")
        novo = texto_csv(existentes)
        rel = os.path.relpath(caminho_ano(ano), ROOT_DIR)
        if novo == antigo:
            print(f"= {rel} sem alterações ({len(existentes)} horas)")
            continue
        with open(caminho_ano(ano), "w", encoding="utf-8", newline="") as f:
            f.write(novo)
        print(f"✓ {rel}: {len(existentes)} horas, a última de {chaves[-1]} UTC")


if __name__ == "__main__":
    main()
