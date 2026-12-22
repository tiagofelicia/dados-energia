#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gerar_precos_indexados.py
Escreve data/simuladores/precos-horarios/precos_indexados.json — o preço de cada
tarifário indexado, quarto de hora a quarto de hora, num ficheiro pequeno.

PARA QUE SERVE
--------------
O precos-horarios.csv tem ~1,7 MB: serve a página Preços Horários, que mostra
também o OMIE, a TAR e o ERC de cada intervalo, mas é demasiado para quem só quer
o preço de agora (um widget de telemóvel, por exemplo). Aqui vão só os preços
finais: ~90 KB, ~20 KB comprimidos.

Não calcula nada: lê o precos-horarios.csv já publicado, por isso os dois têm
sempre os mesmos valores.

O IDENTIFICADOR DE CADA TARIFÁRIO
---------------------------------
Quem guarda a escolha de um tarifário não a pode guardar pela posição na lista,
que muda quando entra ou sai um, nem pelo nome, que o comercializador pode mudar.
Por isso cada um tem um identificador fixo, na tabela IDENTIFICADORES.

  - O comercializador mudou o nome: mudar o nome na tabela e MANTER o identificador.
  - Tarifário novo: acrescentar uma linha. Enquanto ela não existir, o identificador
    sai do nome e a corrida deixa um aviso.
  - Um identificador nunca se reutiliza para outro tarifário.

FORMATO
-------
  dias[d]                      dia, início em UTC, n.º de intervalos e OMIE de Portugal
  opcoes[o]                    o nome de cada opção horária
  tarifarios[id].precos[o][d]  os preços do dia d, um por quarto de hora

O intervalo i começa em inicio_utc + i × 15 minutos: não é preciso saber nada de
fusos nem de mudanças de hora (nesses dias há 92 ou 100 intervalos em vez de 96).
null = ainda sem preço (a última hora do último dia só é leiloada no dia seguinte).

USO
---
  python gerar_precos_indexados.py
  python gerar_precos_indexados.py --csv X --saida Y   # testes
"""

import argparse
import csv
import json
import os
import re
import sys
import unicodedata
from datetime import datetime, timedelta, timezone

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(os.path.dirname(SCRIPT_DIR), "data")
ENTRADA = os.path.join(DATA_DIR, "omie", "precos-horarios.csv")
SAIDA = os.path.join(DATA_DIR, "simuladores", "precos-horarios", "precos_indexados.json")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

# Nome no precos-horarios.csv → identificador (ver no topo quando se mexe aqui)
IDENTIFICADORES = {
    "Alfa Power Index BTN": "alfa-power-index",
    "Coopérnico Único": "coopernico-unico",
    "EDP Indexada Horária": "edp-indexada-horaria",
    "EZU Tarifa Indexada": "ezu-tarifa-indexada",
    "G9 Smart Dynamic SPOT 8!": "g9-smart-dynamic",
    "Galp Plano Dinâmico": "galp-plano-dinamico",
    "Iberdrola - Simples Indexado Dinâmico": "iberdrola-simples-indexado-dinamico",
    "MeoEnergia Tarifa Dinâmica": "meo-tarifa-dinamica",
    "Plenitude - Tendência": "plenitude-tendencia",
    "Repsol Leve Sem Mais": "repsol-leve-sem-mais",
}

# Opção horária no precos-horarios.csv → código
OPCOES = {
    "Simples": "S",
    "Bi-horário - Ciclo Diário": "BD",
    "Bi-horário - Ciclo Semanal": "BS",
    "Tri-horário - Ciclo Diário": "TD",
    "Tri-horário - Ciclo Semanal": "TS",
    "Tri-horário > 20.7 kVA - Ciclo Diário": "TDA",
    "Tri-horário > 20.7 kVA - Ciclo Semanal": "TSA",
}

PASSO = timedelta(minutes=15)
INTERVALOS_VALIDOS = (92, 96, 100)   # 23, 24 e 25 horas
PRECO_MIN, PRECO_MAX = -1.0, 5.0     # €/kWh: fora disto é erro, não preço


class DadosInvalidos(Exception):
    """O CSV não está como se espera: não se escreve nada e fica o ficheiro anterior."""


def slug(nome):
    ascii_ = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", ascii_.lower()).strip("-")


def numero(texto):
    texto = (texto or "").strip()
    return float(texto) if texto else None


def ler_csv(caminho):
    """A 1.ª tabela do ficheiro (a quarto-horária), até à linha em branco.

    Devolve {dia ISO: {(tarifário, opção): [(instante UTC, preço, OMIE), ...]}}.
    """
    series = {}
    with open(caminho, encoding="utf-8-sig", newline="") as f:
        leitor = csv.reader(f)
        cab = next(leitor, [])
        em_falta = {"dia", "tarifario", "opcao", "col", "omie", "data_utc"} - set(cab)
        if em_falta:
            raise DadosInvalidos(f"faltam colunas no CSV: {', '.join(sorted(em_falta))}")
        i_dia, i_tar, i_opc, i_col, i_omie, i_utc = (
            cab.index(c) for c in ("dia", "tarifario", "opcao", "col", "omie", "data_utc"))
        for linha in leitor:
            if not linha or not linha[0]:
                break
            try:
                d, m, a = linha[i_dia].split("/")
                utc = datetime.strptime(linha[i_utc], "%Y-%m-%d %H:%M")
                ponto = (utc, numero(linha[i_col]), numero(linha[i_omie]))
            except (IndexError, ValueError) as e:
                raise DadosInvalidos(f"linha {leitor.line_num} do CSV incompleta ou mal escrita ({e})") from e
            series.setdefault(f"{a}-{m}-{d}", {}).setdefault((linha[i_tar], linha[i_opc]), []).append(ponto)
    if not series:
        raise DadosInvalidos("o CSV não tem preços")
    return series


def construir(series):
    """(dados, avisos). Lança DadosInvalidos se os intervalos não baterem certo."""
    avisos = []
    dias, tarifarios = [], {}
    iso_dias = sorted(series)

    for d, iso in enumerate(iso_dias):
        grelha = None   # os instantes do dia, iguais para todos os tarifários
        for (nome, opcao), pontos in series[iso].items():
            pontos.sort(key=lambda p: p[0])
            instantes = [p[0] for p in pontos]
            if grelha is None:
                if len(instantes) not in INTERVALOS_VALIDOS:
                    raise DadosInvalidos(f"{iso}: {len(instantes)} intervalos")
                if any(b - a != PASSO for a, b in zip(instantes, instantes[1:])):
                    raise DadosInvalidos(f"{iso}: os intervalos não são seguidos")
                grelha = instantes
                dias.append({
                    "dia": iso,
                    "inicio_utc": instantes[0].strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "intervalos": len(instantes),
                    # No CSV vem em €/kWh com 5 casas: em €/MWh são as 2 casas do OMIE
                    "omie_pt": [None if p[2] is None else round(p[2] * 1000, 2) for p in pontos],
                })
            elif instantes != grelha:
                raise DadosInvalidos(f"{iso}: {nome} | {opcao} não tem os intervalos dos outros")

            precos = [p[1] for p in pontos]
            fora = [v for v in precos if v is not None and not PRECO_MIN <= v <= PRECO_MAX]
            if fora:
                raise DadosInvalidos(f"{iso}: {nome} | {opcao} com {fora[0]} €/kWh")
            com_preco = [i for i, v in enumerate(precos) if v is not None]
            if not com_preco:
                avisos.append(f"{iso}: {nome} | {opcao} sem nenhum preço")
            elif None in precos[:com_preco[-1]]:
                avisos.append(f"{iso}: {nome} | {opcao} com falhas a meio do dia")

            codigo = OPCOES.get(opcao)
            if codigo is None:
                raise DadosInvalidos(f"opção horária desconhecida: {opcao}")
            ident = IDENTIFICADORES.get(nome)
            if ident is None:
                ident = slug(nome)
                aviso = f"tarifário fora da tabela IDENTIFICADORES: {nome} (fica com «{ident}»)"
                if aviso not in avisos:
                    avisos.append(aviso)
            t = tarifarios.setdefault(ident, {"nome": nome, "precos": {}})
            if t["nome"] != nome:
                raise DadosInvalidos(f"o identificador {ident} serve a {t['nome']} e a {nome}")
            # Um tarifário que não exista num dos dias fica com null nesse dia
            t["precos"].setdefault(codigo, [None] * len(iso_dias))[d] = precos

    dados = {
        "versao": 1,
        "descricao": "Preço da energia de cada tarifário indexado por quarto de hora, com a TAR de energia e sem IVA",
        "pagina": "https://www.tiagofelicia.pt/precos-horarios",
        "licenca": "© Tiago Felícia — todos os direitos reservados (ver data/simuladores/LICENSE.md)",
        "unidades": {"precos": "EUR/kWh", "omie_pt": "EUR/MWh"},
        "dias": dias,
        "opcoes": {codigo: nome for nome, codigo in OPCOES.items()},
        "tarifarios": {i: tarifarios[i] for i in sorted(tarifarios)},
    }
    return dados, avisos


def formatar(dados):
    """JSON com cada série numa linha: pequeno e, mesmo assim, legível num diff."""
    def curto(x):
        return json.dumps(x, ensure_ascii=False, separators=(",", ":"))

    linhas = ["{"]
    for chave in ("versao", "gerado_em", "descricao", "pagina", "licenca", "unidades"):
        linhas.append(f'"{chave}":{curto(dados[chave])},')
    linhas.append('"dias":[')
    linhas.append(",\n".join(curto(d) for d in dados["dias"]))
    linhas.append("],")
    linhas.append(f'"opcoes":{curto(dados["opcoes"])},')
    linhas.append('"tarifarios":{')
    blocos = []
    for ident, t in dados["tarifarios"].items():
        series = ",\n".join(f'"{o}":{curto(p)}' for o, p in t["precos"].items())
        blocos.append(f'"{ident}":{{"nome":{curto(t["nome"])},"precos":{{\n{series}\n}}}}')
    linhas.append(",\n".join(blocos))
    linhas.append("}")
    linhas.append("}")
    return "\n".join(linhas) + "\n"


def gravar(dados, caminho):
    """Escreve só se os preços mudaram: o carimbo gerado_em, sozinho, não conta."""
    if os.path.exists(caminho):
        try:
            with open(caminho, encoding="utf-8") as f:
                antigo = json.load(f)
            antigo.pop("gerado_em", None)
            if antigo == dados:
                print(f"   = {os.path.basename(caminho)} (sem alterações)")
                return False
        except (OSError, ValueError):
            pass
    agora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    texto = formatar({**dados, "gerado_em": agora})
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    # Primeiro para um temporário: quem lê nunca apanha um ficheiro a meio
    tmp = caminho + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(texto)
    os.replace(tmp, caminho)
    print(f"   ✓ {os.path.basename(caminho)} ({len(texto.encode('utf-8')) / 1024:.1f} KB)")
    return True


def main():
    p = argparse.ArgumentParser(description="Preços dos indexados num ficheiro leve.")
    p.add_argument("--csv", default=ENTRADA)
    p.add_argument("--saida", default=SAIDA)
    args = p.parse_args()

    try:
        dados, avisos = construir(ler_csv(args.csv))
    except (OSError, ValueError, KeyError, DadosInvalidos) as e:
        print(f"::error::precos_indexados.json não foi atualizado: {e}")
        return 1
    for aviso in avisos:
        print(f"::warning::precos_indexados.json: {aviso}")
    gravar(dados, args.saida)
    return 0


if __name__ == "__main__":
    sys.exit(main())
