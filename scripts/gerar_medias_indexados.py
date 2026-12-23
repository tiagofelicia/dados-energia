#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gerar_medias_indexados.py
O preço médio de cada dia em cada tarifário indexado e na tarifa regulada.

  data/simuladores/precos-horarios/medias_indexados.csv    o histórico, com uma linha por dia e tarifário
  data/simuladores/precos-horarios/medias_indexados.json   os últimos 30 dias e os últimos 13 meses (~25 KB)

PARA QUE SERVE
--------------
O precos_indexados.json só tem dois dias. Para saber se um indexado compensou, é
preciso olhar para mais tempo: a app «Preço da Luz» compara os últimos 30 dias e
os últimos meses com a tarifa regulada ou com o tarifário de quem a usa.

DE ONDE VÊM AS MÉDIAS
---------------------
Do precos_indexados.json, assim que um dia tem o preço das 24 horas (a última só é
leiloada na manhã do próprio dia). A média é a simples: todos os quartos de hora
pesam o mesmo. Enquanto esse dia for o de hoje, acompanha o que estiver publicado;
depois não se mexe mais, nem que a base mude de TAR ou de fórmulas.

Um dia que tenha falhado (o robô esteve parado, por exemplo) é calculado depois,
com as fórmulas e as constantes do momento, e fica marcado «recalculado». Foi assim
que se fez o ano de 2026 até ao dia em que isto começou:

  python gerar_medias_indexados.py --desde 2026-01-01

Só se recalculam dias do ano das constantes: as TAR mudam a 1 de janeiro.

FORMATO DO JSON
---------------
  dias                               o primeiro e o último dia das listas «dias»
  meses                              os meses das listas «meses», do mais antigo ao mais recente
  recalculado_ate                    até que dia há médias recalculadas, ou null
  tarifarios[id].medias[o].dias[d]   a média do dia d na opção horária o, em €/kWh, com TAR e sem IVA
  tarifarios[id].medias[o].meses[m]  a média do mês m (o último pode ir a meio)
  reguladas[id].medias[o]            o mesmo, da tarifa regulada

null = sem dados: o tarifário ainda não existia, ou faltam dias dele nesse mês.
Os identificadores e as opções são os do precos_indexados.json.

USO
---
  python gerar_medias_indexados.py
  python gerar_medias_indexados.py --pasta X   # testes: uma pasta «data» diferente
"""

import argparse
import csv
import importlib.util
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

import gerar_precos_indexados as gpi  # noqa: E402  (também põe a saída em UTF-8)

OPCOES = list(gpi.OPCOES.values())
CABECALHO = ["data", "intervalos", "tarifario", *OPCOES, "origem"]
PUBLICADO, RECALCULADO = "publicado", "recalculado"
N_DIAS, N_MESES = 30, 13

# Opção horária → período → a TAR de energia na tabela de constantes
TRI = {"V": "Vazio", "C": "Cheias", "P": "Ponta"}
TAR = {
    "S": {None: "TAR_Energia_Simples"},
    **{o: {"V": "TAR_Energia_Bi_Vazio", "F": "TAR_Energia_Bi_ForaVazio"} for o in ("BD", "BS")},
    **{o: {p: f"TAR_Energia_Tri_{n}" for p, n in TRI.items()} for o in ("TD", "TS")},
    **{o: {p: f"TAR_Energia_Tri_27.6_{n}" for p, n in TRI.items()} for o in ("TDA", "TSA")},
}


def media(serie):
    """A média de um dia, ou None se lhe faltar algum preço."""
    return None if not serie or None in serie else round(sum(serie) / len(serie), 5)


def dia_seguinte(iso):
    return (date.fromisoformat(iso) + timedelta(days=1)).isoformat()


# ------------------------------------------------------------
# O histórico: {(dia, tarifário): {"intervalos": n, "origem": …, "medias": {opção: €/kWh}}}
# ------------------------------------------------------------

def ler_historico(caminho):
    if not os.path.exists(caminho):
        return {}
    historico = {}
    with open(caminho, encoding="utf-8", newline="") as f:
        for l in csv.DictReader(f):
            historico[l["data"], l["tarifario"]] = {
                "intervalos": int(l["intervalos"]), "origem": l["origem"],
                "medias": {o: float(l[o]) for o in OPCOES if l[o]},
            }
    return historico


def escrever_historico(historico):
    linhas = [",".join(CABECALHO)]
    for (dia, ident), x in sorted(historico.items()):
        precos = [f"{x['medias'][o]:.5f}" if o in x["medias"] else "" for o in OPCOES]
        linhas.append(",".join([dia, str(x["intervalos"]), ident, *precos, x["origem"]]))
    return "\n".join(linhas) + "\n"


def do_ficheiro(dados, d):
    """As médias do dia d do precos_indexados.json, ou None se ainda lhe faltar o fim."""
    dia = dados["dias"][d]
    if None in dia["omie_pt"]:
        return None
    linhas = {}
    for grupo in ("tarifarios", "reguladas"):
        for ident, t in dados.get(grupo, {}).items():
            medias = {o: media(p[d]) for o, p in t["precos"].items()}
            medias = {o: m for o, m in medias.items() if m is not None}
            if medias:
                linhas[ident] = {"intervalos": dia["intervalos"], "origem": PUBLICADO, "medias": medias}
    return linhas


def e_hoje(dia, agora):
    inicio = datetime.fromisoformat(dia["inicio_utc"].replace("Z", "+00:00"))
    return inicio <= agora < inicio + dia["intervalos"] * gpi.PASSO


# ------------------------------------------------------------
# Os dias que falharam
# ------------------------------------------------------------

def carregar_formulas():
    """O módulo do robô dos preços: as fórmulas são as mesmas. O nome dele não dá para um import normal."""
    caminho = os.path.join(SCRIPT_DIR, "atualizar_precos-horarios_csv.py")
    spec = importlib.util.spec_from_file_location("atualizar_precos_horarios", caminho)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def ler_constantes(caminho):
    """A TABELA_CONSTANTES do precos-horarios.csv: as que serviram para os preços publicados."""
    constantes, dentro = {}, False
    with open(caminho, encoding="utf-8-sig", newline="") as f:
        for linha in csv.reader(f):
            celulas = [c for c in linha if c]
            if celulas == ["TABELA_CONSTANTES"]:
                dentro = True
            elif dentro and len(celulas) == 2 and celulas[0] != "constante":
                constantes[celulas[0]] = float(celulas[1])
    if not constantes:
        raise gpi.DadosInvalidos("o precos-horarios.csv não tem a TABELA_CONSTANTES")
    return constantes


def ler_ciclos(caminho, dias):
    """{dia: linhas da OMIE_PERDAS_CICLOS, por ordem}, só dos dias pedidos."""
    por_dia = {}
    with open(caminho, encoding="utf-8-sig", newline="") as f:
        for l in csv.DictReader(f):
            m, d, a = l["Data"].split("/")
            iso = f"{a}-{m}-{d}"
            if iso in dias:
                por_dia.setdefault(iso, []).append(l)
    return por_dia


def precos_do_dia(linhas, formulas, constantes, tarifarios):
    """{identificador: {opção: [€/kWh por quarto de hora]}}, com as contas do robô dos preços."""
    precos = {i: {o: [] for o in opcoes} for i, (_, opcoes) in tarifarios.items()}
    for l in linhas:
        omie, perdas, erc = float(l["OMIE"]) / 1000, float(l["Perdas"]), gpi.numero(l["ERC"])
        for ident, (nome, opcoes) in tarifarios.items():
            energia = formulas.calcular_preco_comercializador(nome, omie, perdas, constantes, None if erc is None else erc / 1000)
            for o in opcoes:
                periodo = l[gpi.COLUNA_PERIODOS[o]] if o in gpi.COLUNA_PERIODOS else None
                precos[ident][o].append(round(energia + constantes[TAR[o][periodo]], 5))
    return precos


def recalcular(dias, dados, pastas):
    """(médias dos dias pedidos, avisos). Um dia de que falte alguma coisa fica de fora."""
    formulas, constantes = carregar_formulas(), ler_constantes(pastas["precos"])
    # As constantes são as do primeiro dia do ficheiro
    ano = dados["dias"][0]["dia"][:4]
    novos, avisos = {}, [f"{d}: não se recalcula, porque as constantes são de {ano}" for d in dias if d[:4] != ano]
    dias = [d for d in dias if d[:4] == ano]
    if not dias:
        return novos, avisos
    tarifarios = {i: (t["nome"], list(t["precos"])) for i, t in dados["tarifarios"].items()}
    linhas = ler_ciclos(pastas["ciclos"].format(ano=ano), set(dias))
    for dia in dias:
        do_dia = linhas.get(dia, [])
        if len(do_dia) not in gpi.INTERVALOS_VALIDOS or any(not l["OMIE"] or not l["Perdas"] for l in do_dia):
            avisos.append(f"{dia}: não se recalcula, porque lhe faltam dados na OMIE_PERDAS_CICLOS")
            continue
        n = len(do_dia)
        medias = {i: {o: media(p) for o, p in x.items()} for i, x in precos_do_dia(do_dia, formulas, constantes, tarifarios).items()}
        reguladas, sem = gpi.construir_reguladas([{"dia": dia, "intervalos": n}], pastas["regulado"], pastas["ciclos"])
        avisos += sem
        medias.update({i: {o: media(p[0]) for o, p in t["precos"].items() if p[0]} for i, t in reguladas.items()})
        for ident, x in medias.items():
            if x:
                novos[dia, ident] = {"intervalos": n, "origem": RECALCULADO, "medias": x}
    return novos, avisos


# ------------------------------------------------------------
# O ficheiro da app
# ------------------------------------------------------------

def construir(historico, dados):
    dias = sorted({d for d, _ in historico})
    ultimo = date.fromisoformat(dias[-1])
    janela = [(ultimo - timedelta(days=N_DIAS - 1 - i)).isoformat() for i in range(N_DIAS)]
    meses = sorted({d[:7] for d in dias})[-N_MESES:]
    dias_do_mes = {m: [d for d in dias if d[:7] == m] for m in meses}

    def series(ident, opcoes):
        medias = {}
        for o in opcoes:
            def no_dia(d):
                return historico.get((d, ident), {}).get("medias", {}).get(o)

            def no_mes(m):
                # Nos dias em que a hora muda há 92 ou 100 quartos de hora: cada dia pesa os que tem
                x = [(no_dia(d), historico[d, ident]["intervalos"]) for d in dias_do_mes[m] if no_dia(d) is not None]
                if len(x) < len(dias_do_mes[m]):
                    return None
                return round(sum(v * n for v, n in x) / sum(n for _, n in x), 5)

            s = {"dias": [no_dia(d) for d in janela], "meses": [no_mes(m) for m in meses]}
            if any(v is not None for v in s["dias"] + s["meses"]):
                medias[o] = s
        return medias

    recalculados = [d for (d, _), x in historico.items() if x["origem"] == RECALCULADO and (d[:7] in meses or d in janela)]
    saida = {
        "versao": 1,
        "descricao": "Preço médio da energia em cada tarifário indexado, por dia e por mês, com a TAR de energia e sem IVA",
        "pagina": "https://www.tiagofelicia.pt/precos-horarios",
        "licenca": dados["licenca"],
        "unidade": "EUR/kWh",
        "dias": {"primeiro": janela[0], "ultimo": janela[-1]},
        "meses": meses,
        "recalculado_ate": max(recalculados, default=None),
    }
    for grupo in ("tarifarios", "reguladas"):
        # Só os que ainda existem: os que acabaram ficam no histórico
        x = {i: {"nome": t["nome"], "medias": series(i, t["precos"])} for i, t in dados.get(grupo, {}).items()}
        saida[grupo] = {i: t for i, t in x.items() if t["medias"]}
    return saida


def formatar(dados):
    """JSON com cada série numa linha, como no precos_indexados.json."""
    def curto(x):
        return json.dumps(x, ensure_ascii=False, separators=(",", ":"))

    linhas = [f'"{k}":{curto(v)}' for k, v in dados.items() if k not in ("tarifarios", "reguladas")]
    for grupo in ("tarifarios", "reguladas"):
        blocos = []
        for ident, t in dados[grupo].items():
            series = ",\n".join(f'"{o}":{curto(s)}' for o, s in t["medias"].items())
            blocos.append(f'"{ident}":{{"nome":{curto(t["nome"])},"medias":{{\n{series}\n}}}}')
        linhas.append(f'"{grupo}":{{\n' + ",\n".join(blocos) + "\n}")
    return "{\n" + ",\n".join(linhas) + "\n}\n"


def gravar(texto, caminho):
    """Primeiro para um temporário: quem lê nunca apanha um ficheiro a meio."""
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    tmp = caminho + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(texto)
    os.replace(tmp, caminho)
    print(f"   ✓ {os.path.basename(caminho)} ({len(texto.encode('utf-8')) / 1024:.1f} KB)")


def gravar_json(dados, caminho):
    """Só se as médias mudaram: o carimbo gerado_em, sozinho, não conta."""
    try:
        with open(caminho, encoding="utf-8") as f:
            antigo = json.load(f)
        antigo.pop("gerado_em", None)
        if antigo == dados:
            print(f"   = {os.path.basename(caminho)} (sem alterações)")
            return
    except (OSError, ValueError):
        pass
    agora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    gravar(formatar({"versao": dados["versao"], "gerado_em": agora, **dados}), caminho)


def atualizar(pastas, desde=None, agora=None):
    """Devolve (dados do JSON, avisos)."""
    agora = agora or datetime.now(timezone.utc)
    with open(pastas["indexados"], encoding="utf-8") as f:
        dados = json.load(f)
    if dados.get("versao") != 1:
        raise gpi.DadosInvalidos("o precos_indexados.json tem outra versão")
    historico = ler_historico(pastas["historico"])
    antes = escrever_historico(historico)
    tinha = {d for d, _ in historico}

    completos = []
    for d, dia in enumerate(dados["dias"]):
        linhas = do_ficheiro(dados, d)
        if linhas is None:
            continue
        iso = dia["dia"]
        completos.append(iso)
        # Um dia que já passou fica como estava; o de hoje acompanha o que está publicado
        if iso not in tinha or e_hoje(dia, agora):
            for chave in [k for k in historico if k[0] == iso]:
                del historico[chave]
            historico.update({(iso, i): x for i, x in linhas.items()})

    avisos = []
    presentes = {d for d, _ in historico}
    if completos and (presentes or desde):
        em_falta, d, fim = [], desde or min(presentes), max(completos)
        while d < fim:
            if d not in presentes:
                em_falta.append(d)
            d = dia_seguinte(d)
        if em_falta:
            novos, avisos = recalcular(em_falta, dados, pastas)
            historico.update(novos)
            print(f"   - {len({d for d, _ in novos})} dias recalculados")
    if not historico:
        raise gpi.DadosInvalidos("ainda não há nenhum dia completo")

    texto = escrever_historico(historico)
    if texto == antes:
        print(f"   = {os.path.basename(pastas['historico'])} (sem alterações)")
    else:
        gravar(texto, pastas["historico"])
    saida = construir(historico, dados)
    gravar_json(saida, pastas["saida"])
    return saida, avisos


def caminhos(pasta):
    """Onde está cada ficheiro, a partir da pasta «data»."""
    def em(caminho):
        return os.path.join(pasta, os.path.relpath(caminho, gpi.DATA_DIR))

    leves = os.path.dirname(em(gpi.SAIDA))
    return {
        "indexados": em(gpi.SAIDA), "precos": em(gpi.ENTRADA), "regulado": em(gpi.REGULADO), "ciclos": em(gpi.CICLOS),
        "historico": os.path.join(leves, "medias_indexados.csv"), "saida": os.path.join(leves, "medias_indexados.json"),
    }


def main():
    p = argparse.ArgumentParser(description="Médias diárias e mensais dos indexados.")
    p.add_argument("--desde", help="AAAA-MM-DD: recalcula os dias que faltem desde este")
    p.add_argument("--pasta", default=gpi.DATA_DIR, help="a pasta «data»")
    args = p.parse_args()
    try:
        _, avisos = atualizar(caminhos(args.pasta), args.desde)
    except (OSError, ValueError, KeyError, gpi.DadosInvalidos) as e:
        print(f"::error::medias_indexados.json não foi atualizado: {type(e).__name__}: {e}")
        return 1
    for aviso in avisos:
        print(f"::warning::medias_indexados: {aviso}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
