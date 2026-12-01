#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
atualizar_entsoe_pt_previsao.py
A previsão da véspera da produção eólica, da solar e do consumo de Portugal e o que de facto
aconteceu, hora a hora, desde 2015.

Serve para medir quanto falha a previsão (gerar_erro_previsao.py e a página /previsao-vento-sol
do site). Os ficheiros semanais de data/producao/producao-entsoe/pt/ também têm a previsão, mas
só começam em 2026.

Fonte: ENTSO-E Transparency Platform. Obrigatório: variável de ambiente ENTSOE_TOKEN.
  A69 / A01   previsão da véspera da produção eólica e solar (art. 14.1.D do Regulamento (UE)
              n.º 543/2013)
  A75 / A16   produção real por tipo (art. 16.1.B e C): daqui só entram a eólica e a solar
  A65 / A01   previsão da véspera do consumo (art. 6.1.B)
  A65 / A16   consumo real (art. 6.1.A)

USO
---
  python atualizar_entsoe_pt_previsao.py                       # últimos 14 dias
  python atualizar_entsoe_pt_previsao.py --dias 400            # revisão longa (ao domingo)
  python atualizar_entsoe_pt_previsao.py --backfill            # tudo desde 01/01/2015
  python atualizar_entsoe_pt_previsao.py --desde 2020-01-01    # de uma data até ontem

Só dias completos: o último é ontem (hora de Lisboa). Como o de Espanha e França, sem ficheiros
na pasta NÃO faz o backfill sozinho (são quatro pedidos por mês desde 2015, mais do que o tempo
da corrida diária): o backfill pede-se à mão (input backfill_previsao do workflow).

SAÍDA
-----
  data/producao/entsoe-pt-previsao/entsoe_pt_previsao_AAAA.csv   um ficheiro por ano (UTC)

    data_utc            início da hora, em UTC (AAAA-MM-DD HH:00)
    eolica_prevista     MW médios da hora previstos na véspera: em terra (B19) + no mar (B18)
    eolica              MW médios produzidos (A75), em terra + no mar
    solar_prevista      MW médios previstos na véspera (B16)
    solar               MW médios produzidos (B16)
    consumo_previsto    MW médios previstos na véspera (A65 / A01)
    consumo             MW médios consumidos (A65 / A16)

  A ENTSO-E publica umas séries ao quarto de hora e outras à hora; cada valor vale para o seu
  intervalo e a hora fica com a média dos quartos de hora com valor. Uma série que não veio
  nessa hora fica vazia (não é zero).

  A previsão da véspera sai por dia de mercado (da meia-noite à meia-noite em Madrid): a hora
  das 23:00 UTC de um dia de Lisboa vem no documento do dia seguinte. Quando a ENTSO-E não tem
  a previsão de um dia, essas horas ficam vazias (por exemplo, a do vento e do sol de julho de 2018).
  De outubro de 2016 a março de 2018 a previsão da eólica falha metade do habitual: pode não ser a
  da véspera (o erro está no gerar_erro_previsao.py e na página).

Uma hora refeita substitui a que lá estava, por grupo (previsão do vento e do sol, produção
real, previsão do consumo, consumo real), mas só se o grupo vier com pelo menos tantas colunas
com valor como antes: uma resposta incompleta da API não apaga uma hora que estava completa.
Só se reescreve um ficheiro se alguma coisa mudou.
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
# Portugal dia a dia, que já corre todos os dias desde 2015
from atualizar_entsoe_pt_diario import (  # noqa: E402
    series_em_quartos, _chave_tipo, _chave_unica, _pedir, meses, utc_meia_noite, TZ,
)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

PASTA = os.path.join(ROOT_DIR, "data", "producao", "entsoe-pt-previsao")
INICIO_BACKFILL = date(2015, 1, 1)
DIAS_INCREMENTAL = 14

# Tipo da ENTSO-E (nome do entsoe_client.PSR_TYPES) → fonte
FONTE = {"Wind onshore": "eolica", "Wind offshore": "eolica", "Solar": "solar"}
GRUPOS = {
    "previsao": ["eolica_prevista", "solar_prevista"],
    "real": ["eolica", "solar"],
    "consumo_previsto": ["consumo_previsto"],
    "consumo": ["consumo"],
}
COLUNAS = ["data_utc", "eolica_prevista", "eolica", "solar_prevista", "solar", "consumo_previsto", "consumo"]


# ---------- Pedidos ----------

def recolher(inicio_utc, fim_utc, token):
    """Os quatro pedidos de um intervalo → {"previsao": {tipo: {q: MW}}, "real": {tipo: {q: MW}},
    "consumo_previsto": {q: MW}, "consumo": {q: MW}}."""
    pt = entsoe_client.EIC_MAP["pt"]
    return {
        "previsao": series_em_quartos(_pedir({"documentType": "A69", "processType": "A01", "in_Domain": pt},
                                             inicio_utc, fim_utc, token), _chave_tipo),
        "real": series_em_quartos(_pedir({"documentType": "A75", "processType": "A16", "in_Domain": pt},
                                         inicio_utc, fim_utc, token), _chave_tipo),
        "consumo_previsto": series_em_quartos(_pedir({"documentType": "A65", "processType": "A01",
                                                      "outBiddingZone_Domain": pt},
                                                     inicio_utc, fim_utc, token), _chave_unica).get("valor", {}),
        "consumo": series_em_quartos(_pedir({"documentType": "A65", "processType": "A16",
                                             "outBiddingZone_Domain": pt},
                                            inicio_utc, fim_utc, token), _chave_unica).get("valor", {}),
    }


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


def horas_de_quartos(dados):
    """Saída do recolher() → {data_utc: linha}. Só aparecem as horas com algum valor."""
    horas = {}   # hora → coluna → MW
    for grupo, sufixo in (("previsao", "_prevista"), ("real", "")):
        for nome, serie in dados[grupo].items():
            fonte = FONTE.get(nome)
            if fonte is None:
                continue
            for h, mw in _media_horaria(serie).items():
                linha = horas.setdefault(h, {})
                col = fonte + sufixo
                # MW negativos (consumo próprio mal assinalado) não tiram ao que os outros tipos produziram
                linha[col] = linha.get(col, 0.0) + max(0.0, mw)
    for col in ("consumo_previsto", "consumo"):
        for h, mw in _media_horaria(dados[col]).items():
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
    return os.path.join(PASTA, f"entsoe_pt_previsao_{ano}.csv")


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
    print(f"ENTSO-E Portugal, previsão da véspera e real, hora a hora (A69 + A75 + A65): {inicio} → "
          f"{fim - timedelta(days=1)}{' (backfill)' if backfill else ''}")

    novas = {}
    for a, b in meses(inicio, fim):
        ini_utc, fim_utc = utc_meia_noite(a), utc_meia_noite(b)
        linhas = horas_de_quartos(recolher(ini_utc, fim_utc, token))
        # As horas fora do intervalo (a API pode devolver mais) não entram
        lim_a = ini_utc.strftime("%Y-%m-%d %H:00")
        lim_b = fim_utc.strftime("%Y-%m-%d %H:00")
        linhas = {k: v for k, v in linhas.items() if lim_a <= k < lim_b}
        n = int((fim_utc - ini_utc).total_seconds() // 3600)
        conta = {g: sum(1 for l in linhas.values() if any(l[c] != "" for c in cols)) for g, cols in GRUPOS.items()}
        print(f"  {a} → {b}: {n} horas · previsão do vento e do sol {conta['previsao']} · real {conta['real']}"
              f" · previsão do consumo {conta['consumo_previsto']} · consumo {conta['consumo']}")
        novas.update(linhas)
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
        sem_prev = sum(1 for l in existentes.values() if l["eolica_prevista"] == "" and l["eolica"] != "")
        if sem_prev:
            print(f"  {ano}: {sem_prev} hora(s) com o vento real e sem a previsão da véspera")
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
