#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
validar_tarifarios_gas_dual.py
Verifica a BD do simulador de gás natural (o xlsx mantido à mão) e o CSV dos
tarifários dual antes de chegarem aos simuladores — o que o
validar_tarifarios_eletricidade.py faz para a eletricidade.

PARA QUE SERVE
--------------
Os dois ficheiros são editados à mão e os simuladores leem-nos sem rede de
segurança. Nada do que se segue dá erro em lado nenhum (quando muito, uma linha
na consola do browser): o simulador calcula, só que mal, ou esconde a oferta.

Gás (simulador de gás; Dual e simulador de potência pelo motor_gas.js):
  * um indexado cujo nome não começa por uma das fórmulas conhecidas
    (FORMULAS_GAS) é calculado com o MIBGAS + a coluna Margem_Index, que não
    existe: fica só o MIBGAS, sem margem;
  * uma constante em falta vale 0 (o C() devolve 0): a TAR, o ISP, a quota ACP
    ou uma constante de uma fórmula;
  * um tipo que não seja "Fixo" nem "Indexado" (ex.: "fixo") deixa a energia a 0;
  * um preço escrito como texto ("0,15") chega ao browser como texto e vale 0;
  * uma linha sem escalão não aparece no simulador de gás (filtra pelo
    escalão), mas no Dual e no de potência conta para os quatro;
  * duas versões do mesmo tarifário em vigor no mesmo dia aparecem as duas.

Dual (Tarifarios_Dual.csv, lido tal e qual pelo simulador Dual):
  * um preço de energia ou de potência vazio ou que não é número vale 0;
  * um escalão de gás com só um dos dois preços, ou fora de [0, 1], é ignorado
    (a oferta desaparece nesse escalão);
  * uma linha com colunas a mais é ignorada; com colunas a menos, os preços que
    faltam valem 0;
  * o preço do gás diferente entre linhas da mesma oferta faz o custo do gás
    depender da potência da eletricidade.
  * um preço novo com regra_tar_seguinte = preco_publicado, mas sem oferta_desde,
    conta como antigo: o Dual aplica-lhe outra vez a diferença das TAR. Caso real,
    01/01/2027: 33 linhas da Plenitude com uns 8 €/mês a menos. A data das TAR
    novas é a do Constantes.csv da eletricidade, o que o Dual lê.

Também confere as colunas e linhas opcionais dos preços a partir de uma data
(regras_tar.js): TAR_Seguinte_* e valor_seguinte nas Constantes do gás, e
regra_tar_seguinte nos tarifários.

ERROS E AVISOS
--------------
O critério do validar_tarifarios_eletricidade.py: ERRO para o que estraga o
cálculo ou a lista do simulador, AVISO para o que pode ser legítimo. Os LIMITES
têm folga larga sobre os valores reais de hoje: servem para apanhar vírgulas no
sítio errado, não para julgar preços. Se um valor verdadeiro sair deles,
alarga-se o limite aqui. As listas de fórmulas e de constantes saíram do código
dos simuladores (motor_gas.js, gás v36, Dual v33): quando o código mudar,
mudam aqui.

O preco_publicado sem a data é ERRO aqui e só AVISO na eletricidade: aqui um erro
não bloqueia nada, e sem ele não havia email; lá travava a exportação dos CSVs.

ONDE CORRE
----------
  1. Workflow validar_bd_gas_dual.yml, a cada push do xlsx do gás, do CSV dual
     ou deste script, e uma vez por dia. Com erros, a corrida chumba e o GitHub
     manda email. NÃO bloqueia nada: o bot do gás continua a exportar os CSVs
     (com o MIBGAS do dia) e o Dual lê o CSV tal como está.
  2. À mão, antes de enviar o xlsx ou o CSV.

USO
---
  python scripts/validar_tarifarios_gas_dual.py               # os dois ficheiros do repositório
  python scripts/validar_tarifarios_gas_dual.py --gas outro.xlsx --dual outro.csv
  python scripts/validar_tarifarios_gas_dual.py --so-gas      # ou --so-dual
  python scripts/validar_tarifarios_gas_dual.py --so-avisar   # sai sempre com 0
"""

import argparse
import csv
import io
import math
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

import openpyxl

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
FICHEIRO_GAS = os.path.join(ROOT_DIR, "data", "simuladores", "simulador-tarifarios-gas",
                            "tarifarios_gas_natural_Tiago_Felicia.xlsx")
FICHEIRO_DUAL = os.path.join(ROOT_DIR, "data", "simuladores", "simulador-tarifarios-dual", "Tarifarios_Dual.csv")
FICHEIRO_CONSTANTES_ELEC = os.path.join(ROOT_DIR, "data", "simuladores", "simulador-tarifarios-eletricidade", "csv",
                                        "Constantes.csv")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass


# ============================================================
# Regras comuns
# ============================================================

HOJE = date.today()

SEGMENTOS = {"Doméstico", "Não Doméstico", "Doméstico e Não Doméstico"}
FATURACAO = {"Fatura eletrónica", "Fatura em papel"}
PAGAMENTO = {"Débito Direto", "Multibanco", "Numerário/Payshop/CTT"}
REGRAS_TAR = {"mantem_final", "repercute_tar", "preco_publicado"}

LIMITES_MESES = (1, 36)
FIDELIZACAO_MAX_DOMESTICO = 12
CONDICAO_MAX_CARACTERES = 40
# Ofertas que o nome diz serem para clientes de um parceiro (como na eletricidade)
PADROES_CONDICAO = [r"\bACP\b", r"\bVodafone\b", r"\bMEO M\d"]
LIMITES_COMUNS = {
    "desconto_fatura_mes": (0.01, 50),        # €/mês
    "desconto_amigo_mes": (0.01, 50),         # €/mês; 1,23–7,5
    "desconto_amigo_inicial": (0.01, 200),    # € (uma vez)
    "custo_pack_mes": (0.01, 100),            # €/mês
}
MESES = ["desconto_mes_inicio", "desconto_meses_limite", "desconto_amigo_meses", "meses_promo",
         "fidelizacao_meses", "fatura_gratis_n"]
DATAS_ADESAO = ["oferta_desde", "oferta_ate", "campanha_desde", "campanha_ate"]


# ============================================================
# Regras do gás (xlsx)
# ============================================================

ABA_GAS = "Tarifas_Gas_Master"
COLUNAS_GAS = {
    ABA_GAS: ["Comercializador", "Nome_Tarifa_G", "tipo", "escalao", "Termo_Fixo_eur_dia", "Termo_Energia_eur_kwh",
              "tar_incluida_termo_fixo", "tar_incluida_energia"],
    "TOS": [],              # as colunas encontram-se como no getTOS (ver ver_tos)
    "Constantes": ["constante", "valor_unitário"],
}
TIPOS_GAS = {"Fixo", "Indexado"}
ESCALOES = [1, 2, 3, 4]

# Indexados: a fórmula vem do início do nome (motor_gas.js e gás v36) e usa estas constantes.
# Sem correspondência, o simulador usa MIBGAS + Margem_Index.
FORMULAS_GAS = {
    "Luzigás | Plano Gás": ["Luzigas_Gas_K", "Luzigas_Gas_CGS"],
    "EDP | Indexado | Gás": ["EDP_Gas_(1+Perdas)", "EDP_Gas_K1", "EDP_Gas_K2"],
    "Galp | Plano Flexível | Gás": ["Galp_Gas_C", "Galp_Gas_(1+L)"],
    "Endesa | Tarifa Indexada | Gás": [f"Endesa_Gas_A{e}" for e in ESCALOES],
    "Goldenergy | Tarifa Index Gas 100% Online": ["GE_Gas_(1+Perdas)", "GE_Gas_QTarifa", "GE_Gas_CG"],
}
# Constantes que os simuladores usam sempre (C('…') no gás v36 e no motor_gas.js; ISP e quota ACP também no Dual)
CONSTANTES_GAS = ([f"TAR_Gas_Fixo_E{e}" for e in ESCALOES] + [f"TAR_Gas_Energia_E{e}" for e in ESCALOES]
                  + [f"Desconto_TS_Gas_Fixo_E{e}" for e in (1, 2)] + [f"Desconto_TS_Gas_Energia_E{e}" for e in (1, 2)]
                  + ["ISP_Gas_eur_kwh", "Quota_ACP"])
# Opcionais conhecidas (não são números, ou têm valor por omissão no código)
CONSTANTES_OPCIONAIS = {"MIBGAS_Default", "IVA_normal", "IVA_reduzido"}
# (mínimo, máximo) das constantes; valores a 17/12/2026 em comentário
LIMITES_CONSTANTES = [
    (r"^TAR_Gas_Fixo_E\d$", (0, 1)),               # €/dia; 0,0159–0,1457
    (r"^TAR_Gas_Energia_E\d$", (0, 0.1)),          # €/kWh; 0,0355–0,0451
    (r"^Desconto_TS_Gas_Fixo_E\d$", (0, 1)),       # €/dia; 0,0159–0,0383
    (r"^Desconto_TS_Gas_Energia_E\d$", (0, 0.1)),  # €/kWh; 0,0204–0,0252
    (r"^ISP_Gas_eur_kwh$", (0, 0.05)),             # €/kWh; 0,0153
    (r"^Quota_ACP$", (0, 50)),                     # €/mês; 4,9
    (r"\(1\+", (1, 1.5)),                          # fatores de perdas; 1,0093–1,036
]
DATAS_TAR_SEGUINTE = ["TAR_Seguinte_Em_Vigor", "TAR_Seguinte_Mostrar_Desde"]
K_FORCAR = "TAR_Seguinte_Forcar"

LIMITES_GAS = {
    "Termo_Fixo_eur_dia": (0, 2),              # €/dia; 0–0,91 (há ofertas com termo fixo zero)
    "Termo_Energia_eur_kwh": (0.02, 0.5),      # €/kWh; 0,0595–0,222
    "Margem_Index": (-0.05, 0.2),              # €/kWh (coluna opcional dos indexados sem fórmula)
    **LIMITES_COMUNS,
}
NUMERICAS_GAS = ["Termo_Fixo_eur_dia", "Margem_Index", "desconto_fatura_mes", "desconto_amigo_inicial",
                 "desconto_amigo_mes", "custo_pack_mes", *MESES]
BOOLEANAS_GAS = ["tar_incluida_termo_fixo", "tar_incluida_energia", "so_novos_clientes", "apenas_fase",
                 "servicos_adicionais"]
CONSTANTES_NO_TARIFARIO_GAS = ["tar_incluida_termo_fixo", "tar_incluida_energia", "desconto_amigo_inicial",
                               "desconto_amigo_mes", "desconto_amigo_meses", "custo_pack_mes"]
QUASE_CONSTANTES_NO_TARIFARIO_GAS = ["tipo", "segmento", "faturacao", "pagamento", "site_adesao",
                                     "fidelizacao_meses", "fidelizacao_nota", "condicao_adesao", "fatura_gratis_n",
                                     "so_novos_clientes", "ficha_padronizada", "regra_tar_seguinte"]
LIMITES_TOS = {"fixo": (0, 1), "var": (0, 0.1)}   # €/dia 0–0,031; €/kWh 0–0,027


# ============================================================
# Regras do Dual (CSV)
# ============================================================

ABA_DUAL = "Tarifarios_Dual.csv"
OPCOES = {
    "Simples": ["preco_energia_simples"],
    "Bi-horário - Ciclo Diário": ["preco_energia_fora_vazio", "preco_energia_vazio_bi"],
    "Bi-horário - Ciclo Semanal": ["preco_energia_fora_vazio", "preco_energia_vazio_bi"],
    "Tri-horário - Ciclo Diário": ["preco_energia_ponta", "preco_energia_cheias", "preco_energia_vazio_tri"],
    "Tri-horário - Ciclo Semanal": ["preco_energia_ponta", "preco_energia_cheias", "preco_energia_vazio_tri"],
    "Tri-horário > 20.7 kVA - Ciclo Diário": ["preco_energia_ponta", "preco_energia_cheias", "preco_energia_vazio_tri"],
    "Tri-horário > 20.7 kVA - Ciclo Semanal": ["preco_energia_ponta", "preco_energia_cheias", "preco_energia_vazio_tri"],
}
PRECOS_ENERGIA = sorted({c for cols in OPCOES.values() for c in cols})
POTENCIAS_KVA = [1.15, 2.3, 3.45, 4.6, 5.75, 6.9, 10.35, 13.8, 17.25, 20.7, 27.6, 34.5, 41.4]
GAS_V2 = [f"Gas_Termo_{t}_E{e}" for e in ESCALOES for t in ("Fixo", "Energia")]
GAS_V1 = ["Gas_Termo_Fixo_eur_dia", "Gas_Termo_Energia_eur_kwh"]
COLUNAS_DUAL = ["Comercializador", "Nome_Tarifa_Dual", "opcao_horaria_e_ciclo", "potencia_kva", "preco_potencia_dia",
                *PRECOS_ENERGIA, "elet_tar_incluida_energia", "elet_tar_incluida_potencia",
                "financiamento_tse_incluido", "Gas_tar_incluida_termo_fixo", "Gas_tar_incluida_energia"]
TIPOS_DUAL = {"Fixo"}
LIMITES_DUAL = {
    "preco_potencia_dia": (0.02, 6.0),         # €/dia; 0,139–2,69
    **{c: (0.03, 1.0) for c in PRECOS_ENERGIA},  # €/kWh; 0,090–0,398
    "custo_regulacao_kwh": (0.0001, 0.1),
    **LIMITES_COMUNS,
}
# O Dual ignora o escalão fora disto; dentro, a gama plausível apanha as vírgulas
GAMA_GAS_DUAL = (0, 1)
PLAUSIVEL_GAS = {"Fixo": (0, 2), "Energia": (0.02, 0.5)}   # €/dia 0,076–0,67; €/kWh 0,090–0,116
NUMERICAS_DUAL = ["custo_regulacao_kwh", "desconto_fatura_mes", "desconto_amigo_inicial", "desconto_amigo_mes",
                  "custo_pack_mes", *MESES]
BOOLEANAS_DUAL = ["elet_tar_incluida_energia", "elet_tar_incluida_potencia", "financiamento_tse_incluido",
                  "regulacao_iva_23", "regulacao_fixo", "perdas_autonomas", "100_Verde",
                  "Gas_tar_incluida_termo_fixo", "Gas_tar_incluida_energia", "so_novos_clientes",
                  "servicos_adicionais", "apenas_fase"]
# Vazias, o simulador assume um valor por omissão sem avisar
BOOLEANAS_TAR = {"elet_tar_incluida_energia", "elet_tar_incluida_potencia", "Gas_tar_incluida_termo_fixo",
                 "Gas_tar_incluida_energia", "tar_incluida_termo_fixo", "tar_incluida_energia"}
CONSTANTES_NO_TARIFARIO_DUAL = ["elet_tar_incluida_energia", "elet_tar_incluida_potencia", "financiamento_tse_incluido",
                                "custo_regulacao_kwh", "regulacao_iva_23", "regulacao_fixo", "perdas_autonomas",
                                "Gas_tar_incluida_termo_fixo", "Gas_tar_incluida_energia", *GAS_V2, *GAS_V1,
                                "desconto_amigo_inicial", "desconto_amigo_mes", "desconto_amigo_meses",
                                "custo_pack_mes"]
QUASE_CONSTANTES_NO_TARIFARIO_DUAL = ["Tipo", "Segmento", "Faturacao", "Pagamento", "100_Verde", "site_adesao",
                                      "fidelizacao_meses", "fidelizacao_nota", "condicao_adesao", "fatura_gratis_n",
                                      "so_novos_clientes", "ficha_padronizada", "regra_tar_seguinte"]


# ============================================================
# Relatório
# ============================================================

class Relatorio:
    """Acumula o que se encontrou. Os ERROS chumbam a corrida, os AVISOS não."""

    def __init__(self):
        self.erros = []
        self.avisos = []

    def erro(self, aba, msg):
        self.erros.append((aba, msg))

    def aviso(self, aba, msg):
        self.avisos.append((aba, msg))

    def texto(self, limite=60):
        linhas_txt = [f"{len(self.erros)} erro(s) · {len(self.avisos)} aviso(s)"]
        for titulo, itens in (("ERROS", self.erros), ("AVISOS", self.avisos)):
            if not itens:
                continue
            linhas_txt += ["", f"{titulo}:"]
            linhas_txt += [f"  [{aba}] {msg}" for aba, msg in itens[:limite]]
            if len(itens) > limite:
                linhas_txt.append(f"  ... e mais {len(itens) - limite}")
        return "\n".join(linhas_txt)

    def markdown(self, titulo, limite=60):
        if self.erros:
            estado = ("❌ **Com erros**: corrija-os no xlsx do gás ou no Tarifarios_Dual.csv. Este alarme não "
                      "bloqueia nada — os simuladores continuam a ler os ficheiros como estão.")
        else:
            estado = "✅ Sem erros."
        partes = [f"### {titulo}", "", estado, ""]
        for nome, itens in (("Erros", self.erros), ("Avisos", self.avisos)):
            if not itens:
                continue
            partes.append(f"**{nome} ({len(itens)})**")
            partes += [f"- `{aba}` {msg}" for aba, msg in itens[:limite]]
            if len(itens) > limite:
                partes.append(f"- … e mais {len(itens) - limite}")
            partes.append("")
        return "\n".join(partes)

    def escrever_resumo_github(self, titulo):
        """Resumo na página da corrida (só dentro do GitHub Actions)."""
        caminho = os.environ.get("GITHUB_STEP_SUMMARY")
        if caminho:
            with open(caminho, "a", encoding="utf-8") as f:
                f.write(self.markdown(titulo) + "\n")

    def anotacoes_github(self, limite=20):
        """Erros e avisos como anotações do Actions (aparecem no topo da corrida)."""
        for nivel, itens in (("error", self.erros), ("warning", self.avisos)):
            for aba, msg in itens[:limite]:
                print(f"::{nivel}::[{aba}] {msg}")


# ============================================================
# Auxiliares
# ============================================================

def vazio(v):
    return v is None or (isinstance(v, float) and math.isnan(v)) or (isinstance(v, str) and v.strip() == "")


def numero(v):
    """Como o gás lê: número da célula, ou texto com ponto ("0.15"); "0,15" falha, de propósito
    (no CSV exportado fica texto, e o motor_gas.js lê-o como 0). True/False não contam."""
    if vazio(v) or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        f = float(v)
        return f if math.isfinite(f) else None
    try:
        f = float(str(v).strip())
        return f if math.isfinite(f) else None
    except ValueError:
        return None


def numero_csv(v):
    """Como o csvNum() do Dual: a primeira vírgula vira ponto ("0,15" e "0.15" servem). Mais estrito que o
    parseFloat (que lê "0,15abc" como 0,15): o que não for um número inteiro é None."""
    if vazio(v):
        return None
    try:
        f = float(str(v).strip().replace(",", ".", 1))
        return f if math.isfinite(f) else None
    except ValueError:
        return None


def booleano(v):
    """Como o excelBool() do motor_gas.js e o csvBool() do Dual: True/False, ou None se não reconhecer."""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and v in (0, 1):
        return v == 1
    if isinstance(v, str):
        t = v.strip().upper()
        if t in ("TRUE", "1", "VERDADEIRO", "SIM"):
            return True
        if t in ("FALSE", "0", "FALSO", "NÃO", "NAO"):
            return False
    return None


def data_excel(n):
    return (datetime(1899, 12, 30) + timedelta(days=int(n))).date() if 30000 < n < 80000 else None


def data_adesao(v):
    """date, ou None. O que os simuladores aceitam (dataBD): data do Excel, número de série,
    "31/12/2026" (dia primeiro) e "2026-12-31" (com ou sem a hora)."""
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return data_excel(v)
    s = str(v).strip()
    try:
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
        if m:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        m = re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$", s)
        if m:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None
    return None


def data_constante(v):
    """As datas das Constantes (dataConstante do regras_tar.js): MM/DD/AAAA, AAAA-MM-DD, série ou data do Excel."""
    if isinstance(v, (datetime, date)) or (isinstance(v, (int, float)) and not isinstance(v, bool)):
        return data_adesao(v)
    s = str(v).strip()
    try:
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
        if m:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", s)
        if m:
            return date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
    except ValueError:
        return None
    return None


def normalizar(v, ler_numero=numero):
    """Valor comparável entre linhas: booleanos, números arredondados e texto aparado."""
    if vazio(v):
        return None
    if isinstance(v, bool):
        return v
    n = ler_numero(v)
    if n is not None:
        return round(n, 9)
    b = booleano(v)
    if b is not None:
        return b
    return str(v).strip()


def fmt(v):
    if v is None:
        return "(vazio)"
    if isinstance(v, float):
        return f"{v:g}"
    if isinstance(v, date):
        return f"{v:%d/%m/%Y}"
    return str(v)


def linhas(nums, n=8):
    nums = sorted(set(nums))
    resto = f" (+{len(nums) - n})" if len(nums) > n else ""
    return ", ".join(str(x) for x in nums[:n]) + resto


def texto(v):
    return "" if vazio(v) else str(v).strip()


def janela_oferta(r):
    """(oferta_desde, oferta_ate) como datas; vazia ou inválida = sem limite (None)."""
    return tuple(None if vazio(r.get(c)) else data_adesao(r.get(c)) for c in ("oferta_desde", "oferta_ate"))


def sobrepoem(j1, j2):
    """As duas janelas de adesão têm algum dia em comum (sem limite = desde sempre / para sempre)."""
    (d1, a1), (d2, a2) = j1, j2
    return (d1 or date.min) <= (a2 or date.max) and (d2 or date.min) <= (a1 or date.max)


def rotulo_janela(j):
    d, a = j
    if not d and not a:
        return ""
    return " (oferta " + " ".join(p for p in ((f"de {d:%d/%m/%Y}" if d else ""), (f"até {a:%d/%m/%Y}" if a else "")) if p) + ")"


def agrupar(problemas, rel, aba):
    for (nivel, msg), lns in problemas.items():
        getattr(rel, nivel)(aba, f"{msg} — linha(s) {linhas(lns)}")


# ============================================================
# Verificações comuns às duas BD (por linha e por tarifário)
# ============================================================

def ver_campos_comuns(r, ln, problemas, ler_numero, numericas, limites, booleanas, col_seg, col_fat, col_pag):
    """Números, meses, booleanos, fidelização, fatura grátis, links, datas, filtros e regra da TAR seguinte."""
    for c in numericas:
        if c not in r or vazio(r[c]):
            continue
        n = ler_numero(r[c])
        if n is None:
            problemas[("erro", f"{c} não é um número: \"{r[c]}\" (o simulador lê 0)")].append(ln)
        elif c in MESES:
            lo, hi = LIMITES_MESES
            if n != int(n) or not lo <= n <= hi:
                problemas[("erro", f"{c} = {fmt(n)} (tem de ser um n.º inteiro de meses entre {lo} e {hi})")].append(ln)
        elif c in limites:
            lo, hi = limites[c]
            if not lo <= n <= hi:
                problemas[("erro", f"{c} = {fmt(n)} fora do intervalo plausível [{fmt(lo)}, {fmt(hi)}]")].append(ln)

    for c in booleanas:
        if c not in r:
            continue
        if vazio(r[c]):
            if c in BOOLEANAS_TAR:
                problemas[("aviso", f"{c} vazio: o simulador assume um valor por omissão (escreva TRUE ou FALSE)")].append(ln)
        elif booleano(r[c]) is None:
            problemas[("erro", f"{c} não é verdadeiro/falso: \"{r[c]}\" (o simulador assume o valor por omissão)")].append(ln)

    fid = ler_numero(r.get("fidelizacao_meses")) if not vazio(r.get("fidelizacao_meses")) else None
    if fid is None and not vazio(r.get("fidelizacao_nota")):
        problemas[("aviso", "fidelizacao_nota preenchida sem fidelizacao_meses (o simulador só a mostra com os meses)")].append(ln)
    elif fid and vazio(r.get("fidelizacao_nota")):
        problemas[("aviso", "fidelizacao_meses sem fidelizacao_nota (falta dizer a contrapartida e o que se paga ao sair antes)")].append(ln)
    seg = texto(r.get(col_seg))
    if fid and fid > FIDELIZACAO_MAX_DOMESTICO and seg in ("Doméstico", "Doméstico e Não Doméstico"):
        problemas[("aviso", f"fidelização de {fmt(fid)} meses num tarifário doméstico (o limite para consumidores "
                            f"é de {FIDELIZACAO_MAX_DOMESTICO} meses) — confirme")].append(ln)

    fg = ler_numero(r.get("fatura_gratis_n")) if not vazio(r.get("fatura_gratis_n")) else None
    if fg is not None and fg == int(fg) and fg < 2:
        problemas[("erro", f"fatura_gratis_n = {fmt(fg)} (é o n.º da fatura oferecida em cada ano, ex.: 12; 1 seria todas)")].append(ln)

    cond = texto(r.get("condicao_adesao"))
    if len(cond) > CONDICAO_MAX_CARACTERES:
        problemas[("aviso", f"condicao_adesao com mais de {CONDICAO_MAX_CARACTERES} caracteres (é o texto do selo: "
                            f"curto, ex. \"Sócio ACP\"; os pormenores vão nas notas)")].append(ln)

    site = texto(r.get("site_adesao"))
    if site and not site.lower().startswith(("http://", "https://")):
        problemas[("aviso", "site_adesao não começa por https:// (o simulador não mostra o link)")].append(ln)
    for c in ("ficha_padronizada", "condicoes_campanha"):
        v = texto(r.get(c))
        if v and not v.lower().startswith(("http://", "https://", "www.")):
            problemas[("aviso", f"{c} não é um link (tem de começar por https:// ou www.)")].append(ln)

    datas = {}
    for c in DATAS_ADESAO:
        if vazio(r.get(c)):
            continue
        d = data_adesao(r.get(c))
        if d is None:
            problemas[("aviso", f"{c} não é uma data (escreva dd/mm/aaaa): \"{r.get(c)}\" — o simulador ignora-a")].append(ln)
        else:
            datas[c] = d
    for qual, depois_do_fim in (("oferta", "a oferta já não aparece nos simuladores: pode tirá-la"),
                                ("campanha", "o desconto da campanha já não conta: pode limpar as colunas da campanha")):
        de, ate = datas.get(f"{qual}_desde"), datas.get(f"{qual}_ate")
        if de and ate and de > ate:
            problemas[("aviso", f"{qual}_desde depois de {qual}_ate: nunca está em vigor")].append(ln)
        if ate and ate < HOJE:
            problemas[("aviso", f"{qual}_ate já passou ({ate:%d/%m/%Y}): {depois_do_fim}")].append(ln)
    if ("campanha_desde" in datas or "campanha_ate" in datas) and vazio(r.get("desconto_fatura_mes")):
        problemas[("aviso", "campanha_desde/campanha_ate sem desconto_fatura_mes: as datas da campanha só se aplicam "
                            "ao desconto da campanha")].append(ln)

    if seg and seg not in SEGMENTOS:
        problemas[("aviso", f"{col_seg} desconhecido: \"{seg}\" (o filtro do segmento esconde a oferta)")].append(ln)
    for c, conhecidos in ((col_fat, FATURACAO), (col_pag, PAGAMENTO)):
        if vazio(r.get(c)):
            continue
        estranhos = [p.strip() for p in str(r[c]).split(",") if p.strip() not in conhecidos]
        if estranhos:
            problemas[("aviso", f"{c} com valor desconhecido: \"{', '.join(estranhos)}\"")].append(ln)

    regra = texto(r.get("regra_tar_seguinte")).lower()
    if regra and regra not in REGRAS_TAR:
        problemas[("erro", f"regra_tar_seguinte desconhecida: \"{r.get('regra_tar_seguinte')}\" (aceita "
                           f"{', '.join(sorted(REGRAS_TAR))}; o simulador usa a regra por omissão ou, se a linha já começa na "
                           f"data da alteração, mostra \"Preço confirmado\")")].append(ln)


def data_das_tar_novas(constantes):
    """A data TAR_Seguinte_Em_Vigor nos registos de uma tabela Constantes, ou None. Sem nenhum número em valor_seguinte
    também é None: aí o regras_tar.js não mexe nos preços."""
    em_vigor, ha_valores = None, False
    for r in constantes:
        nome = texto(r.get("constante"))
        if nome == "TAR_Seguinte_Em_Vigor":
            em_vigor = None if vazio(r.get("valor_unitário")) else data_constante(r.get("valor_unitário"))
        elif nome and numero(r.get("valor_seguinte")) is not None:
            ha_valores = True
    return em_vigor if ha_valores else None


def ver_preco_publicado(regs, em_vigor, chaves_da_linha, rel, aba):
    """preco_publicado numa linha que não começa na data das TAR novas (falta a oferta_desde): para o regras_tar.js ainda é
    o preço antigo. Não conta a linha que acaba antes dessa data nem a que já tem a versão nova noutra linha. O mesmo do
    validar_tarifarios_eletricidade.py (ver_regra_tar)."""
    if not em_vigor:
        return
    publicadas = {k for _, r in regs if (janela_oferta(r)[0] or date.min) >= em_vigor for k in chaves_da_linha(r)}
    problemas = defaultdict(list)
    for ln, r in regs:
        desde, acaba = janela_oferta(r)
        if texto(r.get("regra_tar_seguinte")).lower() != "preco_publicado" or (desde or date.min) >= em_vigor \
                or (acaba and acaba < max(em_vigor, HOJE)) or publicadas.issuperset(chaves_da_linha(r)):
            continue
        falta = ("sem oferta_desde" if vazio(r.get("oferta_desde")) else
                 f"com oferta_desde a {desde:%d/%m/%Y}" if desde else "com uma oferta_desde que não é data")
        problemas[("erro", f"{texto(r.get('Comercializador'))}: preco_publicado {falta} — para o simulador ainda é o preço "
                           f"antigo: aplica-lhe a diferença das TAR e mostra \"Estimativa\". A linha do preço novo tem de ter "
                           f"oferta_desde = {em_vigor:%d/%m/%Y}")].append(ln)
    agrupar(problemas, rel, aba)


def ver_duplicados(regs, chaves_da_linha, rel, aba, nome_de, descr_chave):
    """A mesma chave duas vezes com datas de oferta que se sobrepõem: os simuladores mostram as duas.
    Um erro por tarifário (copiar um tarifário inteiro repete todas as chaves)."""
    vistos = defaultdict(list)
    for ln, r in regs:
        for k in set(chaves_da_linha(r)):
            if all(x is not None and x != "" for x in k):
                vistos[k].append((ln, r))
    repetidos = defaultdict(list)
    for k, ocorr in vistos.items():
        js = [janela_oferta(r) for _, r in ocorr]
        juntos = [o for i, o in enumerate(ocorr) if any(sobrepoem(js[i], js[j]) for j in range(len(ocorr)) if j != i)]
        if len(juntos) > 1:
            repetidos[k[:2]].append((k, juntos))
    for casos in repetidos.values():
        casos.sort(key=lambda kc: [ln for ln, _ in kc[1]])
        exemplos = [f"{descr_chave(k)}: linhas {', '.join(str(ln) for ln, _ in ocorr)}" for k, ocorr in casos[:3]]
        resto = f" (+{len(casos) - 3})" if len(casos) > 3 else ""
        dica = ""
        if len({janela_oferta(r) for _, ocorr in casos for _, r in ocorr}) > 1:
            dica = (" — as datas de oferta (oferta_desde / oferta_ate) sobrepõem-se: para preços novos, a versão nova "
                    "tem de começar depois de a antiga acabar")
        rel.erro(aba, f"linha repetida ({nome_de(casos[0][1][0][1])}, {len(casos)} vez(es)): "
                      f"{'; '.join(exemplos)}{resto}{dica}")


def ver_intervalos(regs, chaves_da_linha, rel, aba, nome_de, descr_chave):
    """Uma versão acaba (oferta_ate) e a seguinte do mesmo tarifário só começa dias depois: nesses dias a oferta
    sai da lista. Só conta o que ainda não passou (o buraco acaba hoje ou depois)."""
    janelas = defaultdict(set)
    for _, r in regs:
        for k in set(chaves_da_linha(r)):
            if all(x is not None and x != "" for x in k):
                janelas[k].add(janela_oferta(r))
    buracos = defaultdict(set)   # (comercializador, nome) → {(de, até)}
    exemplo = {}
    for k, js in janelas.items():
        ordem = sorted(js, key=lambda j: (j[0] or date.min, j[1] or date.max))
        for j1, j2 in zip(ordem, ordem[1:]):
            fim, inicio = j1[1], j2[0]
            if fim and inicio and inicio > fim + timedelta(days=1):
                de, ate = fim + timedelta(days=1), inicio - timedelta(days=1)
                if ate >= HOJE:
                    buracos[k[:2]].add((de, ate))
                    exemplo.setdefault(k[:2], k)
    nomes = {}
    for ln, r in regs:
        for k in chaves_da_linha(r):
            nomes.setdefault(k[:2], nome_de(r))
    for t, bs in buracos.items():
        quando = "; ".join(f"a {de:%d/%m/%Y}" if de == ate else f"de {de:%d/%m/%Y} a {ate:%d/%m/%Y}"
                           for de, ate in sorted(bs))
        rel.aviso(aba, f"{nomes.get(t, t[1])}: nenhuma versão em vigor {quando} (ex.: {descr_chave(exemplo[t])}) — "
                       f"a oferta sai da lista nesses dias; se não for de propósito, a versão nova começa no dia "
                       f"a seguir ao fim da antiga")


def por_versao(regs, col_com, col_nome):
    """{(comercializador, nome + datas da oferta): [(linha, registo)]}: cada versão compara-se consigo própria."""
    grupos = defaultdict(list)
    for ln, r in regs:
        if not vazio(r.get(col_nome)):
            nome = str(r[col_nome]).strip() + rotulo_janela(janela_oferta(r))
            grupos[(texto(r.get(col_com)), nome)].append((ln, r))
    return grupos


def ver_janelas_misturadas(regs, rel, aba, col_com, col_nome):
    """Linhas do mesmo tarifário com datas de oferta diferentes que se sobrepõem: cópia mal feita."""
    janelas = defaultdict(lambda: defaultdict(list))
    for ln, r in regs:
        if not vazio(r.get(col_nome)):
            janelas[(texto(r.get(col_com)), str(r[col_nome]).strip())][janela_oferta(r)].append(ln)
    for (_, nome), por_janela in janelas.items():
        js = list(por_janela)
        if any(sobrepoem(a, b) for i, a in enumerate(js) for b in js[i + 1:]):
            partes = "; ".join(f"{rotulo_janela(j).strip(' ()') or 'sem datas'}: linha(s) {linhas(lns)}"
                               for j, lns in por_janela.items())
            rel.aviso(aba, f"{nome}: datas de oferta diferentes que se sobrepõem ({partes}) — ponha as mesmas em "
                           f"todas as linhas; para preços novos, a versão nova começa depois de a antiga acabar")


def ver_arrasto(regs, rel, aba, col_com, col_nome, ler_numero):
    """Uma coluna de meses que sobe de 1 em 1 em 3 ou mais linhas seguidas do mesmo tarifário: é o Excel a somar 1
    quando se puxa a célula. Devolve {(versão, coluna)} assinalados, para a coerência não repetir o caso."""
    assinalados = set()
    for chave, lrs in por_versao(regs, col_com, col_nome).items():
        for c in MESES:
            if c not in lrs[0][1]:
                continue
            seq = [(ln, ler_numero(r.get(c))) for ln, r in lrs]
            i = 0
            while i < len(seq):
                j = i
                while (j + 1 < len(seq) and seq[j][1] is not None and seq[j + 1][1] is not None
                       and seq[j + 1][0] == seq[j][0] + 1 and seq[j + 1][1] == seq[j][1] + 1):
                    j += 1
                if j - i >= 2:
                    valores = [fmt(v) for _, v in seq[i:j + 1]]
                    mostra = ", ".join(valores[:3]) + (f" … {valores[-1]}" if len(valores) > 3 else "")
                    rel.erro(aba, f"{chave[1]}: {c} sobe de 1 em 1 nas linhas {seq[i][0]}–{seq[j][0]} ({mostra}) — "
                                  f"é o Excel a somar 1 ao puxar a célula; ponha o mesmo valor em todas")
                    assinalados.add((chave, c))
                i = j + 1
    return assinalados


def ver_coerencia(regs, rel, aba, col_com, col_nome, erro_cols, aviso_cols, ler_numero, ignorar=frozenset()):
    """Colunas que têm de ser iguais em todas as linhas de uma versão do tarifário."""
    for nivel, colunas in (("erro", erro_cols), ("aviso", aviso_cols)):
        for chave, lrs in por_versao(regs, col_com, col_nome).items():
            for c in colunas:
                if c not in lrs[0][1] or (chave, c) in ignorar:
                    continue
                valores = Counter(normalizar(r.get(c), ler_numero) for _, r in lrs)
                if len(valores) < 2:
                    continue
                maioria, n_maioria = valores.most_common(1)[0]
                diferentes = [(ln, normalizar(r.get(c), ler_numero)) for ln, r in lrs
                              if normalizar(r.get(c), ler_numero) != maioria]
                exemplos = "; ".join(f"linha {ln} = {fmt(v)}" for ln, v in diferentes[:6])
                resto = f" (+{len(diferentes) - 6})" if len(diferentes) > 6 else ""
                getattr(rel, nivel)(aba, f"{chave[1]}: {c} = {fmt(maioria)} em {n_maioria} linha(s), "
                                         f"mas {exemplos}{resto}")


def ver_condicao_pelo_nome(regs, rel, aba, col_com, col_nome):
    for (_, nome), lrs in por_versao(regs, col_com, col_nome).items():
        if "condicao_adesao" not in lrs[0][1]:
            return
        padrao = next((p for p in PADROES_CONDICAO if re.search(p, nome, re.IGNORECASE)), None)
        if padrao and all(vazio(r.get("condicao_adesao")) for _, r in lrs):
            rel.aviso(aba, f"{nome}: o nome indica uma oferta condicionada "
                           f"({re.search(padrao, nome, re.IGNORECASE).group(0)}), mas condicao_adesao está vazia — sem "
                           f"ela não leva o selo 🔑 nem sai com o filtro \"Ocultar ofertas condicionadas\"")


# ============================================================
# Gás
# ============================================================

def ler_xlsx_gas(caminho):
    """{folha: (cabeçalho, [(linha do Excel, registo)])} das folhas que interessam, lidas como o
    exportar_tarifarios_gas_csv.py as lê (valores guardados, só as colunas com nome)."""
    wb = openpyxl.load_workbook(caminho, read_only=True, data_only=True)
    folhas = {"_folhas": list(wb.sheetnames)}
    for folha in COLUNAS_GAS:
        if folha not in wb.sheetnames:
            continue
        todas = list(wb[folha].iter_rows(values_only=True))
        if not todas:
            folhas[folha] = ([], [])
            continue
        cab = todas[0]
        cols = [i for i, c in enumerate(cab) if c is not None and str(c).strip() != ""]
        nomes = [str(cab[i]).strip() for i in cols]
        regs = []
        for n, r in enumerate(todas[1:], start=2):
            valores = [r[i] if i < len(r) else None for i in cols]
            if any(not vazio(v) for v in valores):
                regs.append((n, dict(zip(nomes, valores))))
        folhas[folha] = (nomes, regs)
    wb.close()
    return folhas


def formula_do_nome(nome):
    return next((p for p in FORMULAS_GAS if nome.startswith(p)), None)


def escalao_de(r):
    n = numero(r.get("escalao"))
    return int(n) if n is not None and n == int(n) and 1 <= n <= 4 else None


def chaves_gas(r):
    return [(texto(r.get("Comercializador")), texto(r.get("Nome_Tarifa_G")).lower(), escalao_de(r))]


def nome_gas(r):
    return texto(r.get("Nome_Tarifa_G"))


def descr_gas(k):
    return f"E{k[2]}"


def ver_linhas_gas(regs, rel, constantes):
    aba = ABA_GAS
    problemas = defaultdict(list)
    for ln, r in regs:
        em_falta = [c for c in ("Comercializador", "Nome_Tarifa_G") if vazio(r.get(c))]
        if em_falta:
            problemas[("erro", f"linha sem {', '.join(em_falta)}")].append(ln)

        if vazio(r.get("escalao")):
            problemas[("erro", "linha sem escalão: o simulador de gás não a mostra (e o Dual conta-a nos quatro)")].append(ln)
        elif escalao_de(r) is None:
            problemas[("erro", f"escalão inválido: \"{r.get('escalao')}\" (1, 2, 3 ou 4)")].append(ln)

        tipo = texto(r.get("tipo"))
        nome = nome_gas(r)
        if not tipo:
            problemas[("aviso", "tipo vazio: o simulador conta-o como Fixo")].append(ln)
            tipo = "Fixo"
        elif tipo not in TIPOS_GAS:
            problemas[("erro", f"tipo desconhecido: \"{tipo}\" (Fixo ou Indexado; com outro, a energia vale 0)")].append(ln)

        fixo = r.get("Termo_Fixo_eur_dia")
        if vazio(fixo):
            problemas[("erro", "Termo_Fixo_eur_dia vazio (o simulador lê 0; se for zero, escreva 0)")].append(ln)

        energia = r.get("Termo_Energia_eur_kwh")
        if tipo == "Fixo":
            n = numero(energia)
            if vazio(energia):
                problemas[("erro", "Fixo sem Termo_Energia_eur_kwh (o simulador lê 0)")].append(ln)
            elif n is None:
                problemas[("erro", f"Termo_Energia_eur_kwh não é um número: \"{energia}\" (num Fixo, o tarifário "
                                   f"desaparece ou fica com a energia a 0)")].append(ln)
            else:
                lo, hi = LIMITES_GAS["Termo_Energia_eur_kwh"]
                if not lo <= n <= hi:
                    problemas[("erro", f"Termo_Energia_eur_kwh = {fmt(n)} fora do intervalo plausível "
                                       f"[{fmt(lo)}, {fmt(hi)}]")].append(ln)
        elif tipo == "Indexado":
            formula = formula_do_nome(nome)
            if formula is None:
                if numero(r.get("Margem_Index")) is None:
                    problemas[("erro", "indexado sem fórmula: o nome não começa por nenhuma das fórmulas conhecidas "
                                       f"({'; '.join(FORMULAS_GAS)}) e não há Margem_Index — o simulador calcula só o "
                                       "MIBGAS, sem margem")].append(ln)
                else:
                    problemas[("aviso", "indexado sem fórmula própria: usa MIBGAS + Margem_Index")].append(ln)
            else:
                falta = [c for c in FORMULAS_GAS[formula] if numero(constantes.get(c)) is None]
                if falta:
                    problemas[("erro", f"a fórmula \"{formula}\" usa constante(s) em falta ou não numérica(s) nas "
                                       f"Constantes: {', '.join(falta)} (valem 0)")].append(ln)
            if numero(energia) is not None:
                problemas[("aviso", "indexado com Termo_Energia_eur_kwh: a energia vem da fórmula e este valor é "
                                    "ignorado (o habitual é \"-\")")].append(ln)

        if "Goldenergy | ACP" in nome and not nome.startswith("Goldenergy | ACP | Gás"):
            problemas[("aviso", "nome com «Goldenergy | ACP» que não começa por «Goldenergy | ACP | Gás»: a quota ACP "
                                "não é somada")].append(ln)

        ver_campos_comuns(r, ln, problemas, numero, NUMERICAS_GAS, LIMITES_GAS, BOOLEANAS_GAS,
                          "segmento", "faturacao", "pagamento")
    agrupar(problemas, rel, aba)


def ver_escaloes_gas(regs, rel):
    """Cada versão de um tarifário com os quatro escalões (uma oferta só para alguns é legítima: só avisa)."""
    for (_, nome), lrs in por_versao(regs, "Comercializador", "Nome_Tarifa_G").items():
        esc = {escalao_de(r) for _, r in lrs} - {None}
        if esc and esc != set(ESCALOES):
            rel.aviso(ABA_GAS, f"{nome}: só tem o(s) escalão(ões) {', '.join(map(str, sorted(esc)))} — nos outros "
                               f"não aparece (linhas {linhas([ln for ln, _ in lrs])})")


def ver_cadeias_gas(regs, rel):
    """nome_pos_promo tem de existir no mesmo escalão (o gás procura-o pelo nome e pelo escalão)."""
    indice = {(nome_gas(r).lower(), escalao_de(r)) for _, r in regs}
    quebradas, sem_meses = defaultdict(list), defaultdict(list)
    for ln, r in regs:
        prox = texto(r.get("nome_pos_promo"))
        if not prox:
            continue
        if (prox.lower(), escalao_de(r)) not in indice:
            quebradas[(nome_gas(r), prox)].append(ln)
        if numero(r.get("meses_promo")) is None:
            sem_meses[nome_gas(r)].append(ln)
    for (nome, prox), lns in quebradas.items():
        rel.erro(ABA_GAS, f"{nome}: nome_pos_promo \"{prox}\" não existe no mesmo escalão — linha(s) {linhas(lns)}")
    for nome, lns in sem_meses.items():
        rel.erro(ABA_GAS, f"{nome}: nome_pos_promo preenchido sem meses_promo — linha(s) {linhas(lns)}")


def ver_tos(cab, regs, rel):
    """Municípios: as colunas encontram-se como no getTOS do motor_gas.js."""
    aba = "TOS"
    col_mun = next((c for c in cab if re.search("munic", c, re.I)), None)
    col_fixo = next((c for c in cab if re.search("tos.*fix", c, re.I)), None)
    col_var = next((c for c in cab if re.search("tos.*var", c, re.I)), None)
    faltam = [n for n, c in (("município", col_mun), ("TOS fixa", col_fixo), ("TOS variável", col_var)) if c is None]
    if faltam:
        rel.erro(aba, f"coluna(s) em falta: {', '.join(faltam)} (a TOS de todos os municípios valeria 0)")
        return
    vistos = defaultdict(list)
    problemas = defaultdict(list)
    for ln, r in regs:
        mun = texto(r.get(col_mun))
        if not mun:
            problemas[("erro", "linha sem município")].append(ln)
            continue
        vistos[mun].append(ln)
        for qual, c in (("fixo", col_fixo), ("var", col_var)):
            n = numero(r.get(c))
            if n is None:
                problemas[("erro", f"{c} não é um número (o simulador usa 0)")].append(ln)
            elif not LIMITES_TOS[qual][0] <= n <= LIMITES_TOS[qual][1]:
                problemas[("erro", f"{c} fora do intervalo plausível [{fmt(LIMITES_TOS[qual][0])}, "
                                   f"{fmt(LIMITES_TOS[qual][1])}]")].append(ln)
    for mun, lns in vistos.items():
        if len(lns) > 1:
            rel.erro(aba, f"município repetido: {mun} — linhas {linhas(lns)} (o simulador usa só a primeira)")
    agrupar(problemas, rel, aba)


def ver_constantes_gas(cab, regs, rel, indexados):
    """Constantes usadas, limites, e as linhas e a coluna dos preços a partir de uma data."""
    aba = "Constantes"
    valores, contagem = {}, Counter()
    for ln, r in regs:
        nome = texto(r.get("constante"))
        if not nome:
            continue
        contagem[nome] += 1
        valores[nome] = (ln, r.get("valor_unitário"), r.get("valor_seguinte"))
    for nome, n in contagem.items():
        if n > 1:
            rel.erro(aba, f"constante repetida {n} vezes: {nome} (o simulador fica com a última)")

    usadas = list(CONSTANTES_GAS)
    for formula, consts in FORMULAS_GAS.items():
        if any(nome.startswith(formula) for nome in indexados):
            usadas += consts
    for nome in usadas:
        if nome not in valores:
            rel.erro(aba, f"constante usada pelo simulador em falta: {nome} (valeria 0)")
        elif numero(valores[nome][1]) is None:
            ln, v, _ = valores[nome]
            rel.erro(aba, f"{nome} (linha {ln}) não é um número: \"{fmt(v)}\" (valeria 0)")

    for nome, (ln, v, _) in valores.items():
        n = numero(v)
        if n is None:
            continue
        for padrao, (lo, hi) in LIMITES_CONSTANTES:
            if re.search(padrao, nome):
                if not lo <= n <= hi:
                    rel.erro(aba, f"{nome} (linha {ln}) = {fmt(n)} fora do intervalo plausível [{fmt(lo)}, {fmt(hi)}]")
                break

    # Preços a partir de uma data (regras_tar.js): datas MM/DD/AAAA, como as outras datas da folha
    datas = {}
    for nome in DATAS_TAR_SEGUINTE:
        if nome not in valores or vazio(valores[nome][1]):
            continue
        ln, v, _ = valores[nome]
        d = data_constante(v)
        if d is None:
            rel.aviso(aba, f"{nome} (linha {ln}) não é uma data MM/DD/AAAA: \"{fmt(v)}\" — o seletor não liga")
            continue
        datas[nome] = d
        # Lida como MM/DD não cai no dia 1 e ao contrário cai: quase de certeza o dia e o mês trocados (as alterações
        # são ao dia 1; as datas dos tarifários escrevem-se DD/MM). O mesmo do validar_tarifarios_eletricidade.py
        m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", str(v).strip())
        if m and int(m.group(1)) == 1 and 1 < int(m.group(2)) <= 12:
            trocada = date(int(m.group(3)), int(m.group(2)), 1)
            rel.aviso(aba, f"{nome} (linha {ln}) = \"{v}\" lê-se MM/DD: {d:%d/%m/%Y} — se queria {trocada:%d/%m/%Y}, "
                           f"escreva {trocada:%m/%d/%Y} (nas Constantes as datas são MM/DD/AAAA)")
    em_vigor, desde = datas.get("TAR_Seguinte_Em_Vigor"), datas.get("TAR_Seguinte_Mostrar_Desde")
    if em_vigor and desde and desde > em_vigor:
        rel.aviso(aba, f"TAR_Seguinte_Mostrar_Desde ({desde:%d/%m/%Y}) depois de TAR_Seguinte_Em_Vigor "
                       f"({em_vigor:%d/%m/%Y}): o seletor nunca aparece")
    if K_FORCAR in valores and not vazio(valores[K_FORCAR][1]) and booleano(valores[K_FORCAR][1]) is None \
            and str(valores[K_FORCAR][1]).strip().lower() not in ("sim", "verdadeiro"):
        ln, v, _ = valores[K_FORCAR]
        rel.aviso(aba, f"{K_FORCAR} (linha {ln}) = \"{fmt(v)}\": só 1 (ou TRUE) liga o seletor antes do dia")

    com_seguinte = []
    if "valor_seguinte" in cab:
        for nome, (ln, _, vs) in valores.items():
            if vazio(vs):
                continue
            if numero(vs) is None:
                rel.erro(aba, f"{nome} (linha {ln}): valor_seguinte não é um número: \"{fmt(vs)}\" (o simulador "
                              f"ignora-o e o valor não muda na data)")
            else:
                com_seguinte.append(nome)
    if com_seguinte and not em_vigor:
        rel.aviso(aba, f"valor_seguinte preenchido ({', '.join(com_seguinte[:5])}) sem TAR_Seguinte_Em_Vigor: "
                       f"não faz nada")
    if com_seguinte and em_vigor and em_vigor <= HOJE:
        rel.aviso(aba, f"TAR_Seguinte_Em_Vigor ({em_vigor:%d/%m/%Y}) já passou e a coluna valor_seguinte ainda tem "
                       f"valores ({', '.join(com_seguinte[:5])}): falta passar os valores novos para valor_unitário")

    for nome, (ln, v, _) in valores.items():
        if nome in usadas or nome in DATAS_TAR_SEGUINTE or nome == K_FORCAR or nome in CONSTANTES_OPCIONAIS:
            continue
        if not vazio(v) and numero(v) is None:
            rel.aviso(aba, f"{nome} (linha {ln}) não é um número: \"{fmt(v)}\"")


def validar_gas(folhas):
    """folhas: o resultado de ler_xlsx_gas (ou o mesmo formato, nos testes)."""
    rel = Relatorio()
    ok = {}
    for folha, obrigatorias in COLUNAS_GAS.items():
        if folha not in folhas:
            rel.erro(folha, "folha em falta no xlsx do gás")
            continue
        cab, regs = folhas[folha]
        faltam = [c for c in obrigatorias if c not in cab]
        repetidas = sorted({c for c in cab if cab.count(c) > 1})
        if faltam:
            rel.erro(folha, f"coluna(s) em falta: {', '.join(faltam)}")
        if repetidas:
            rel.erro(folha, f"colunas com o mesmo nome: {', '.join(repetidas)}")
        if not regs:
            rel.erro(folha, "folha sem linhas")
        if not faltam and not repetidas and regs:
            ok[folha] = (cab, regs)

    constantes = {}
    if "Constantes" in ok:
        constantes = {texto(r.get("constante")): r.get("valor_unitário") for _, r in ok["Constantes"][1]}
    if ABA_GAS in ok:
        regs = ok[ABA_GAS][1]
        ver_linhas_gas(regs, rel, constantes if "Constantes" in ok else defaultdict(lambda: 0))
        ver_preco_publicado(regs, data_das_tar_novas([r for _, r in ok["Constantes"][1]] if "Constantes" in ok else []),
                            chaves_gas, rel, ABA_GAS)
        ver_duplicados(regs, chaves_gas, rel, ABA_GAS, nome_gas, descr_gas)
        ver_intervalos(regs, chaves_gas, rel, ABA_GAS, nome_gas, descr_gas)
        ver_janelas_misturadas(regs, rel, ABA_GAS, "Comercializador", "Nome_Tarifa_G")
        ignorar = ver_arrasto(regs, rel, ABA_GAS, "Comercializador", "Nome_Tarifa_G", numero)
        ver_coerencia(regs, rel, ABA_GAS, "Comercializador", "Nome_Tarifa_G", CONSTANTES_NO_TARIFARIO_GAS,
                      QUASE_CONSTANTES_NO_TARIFARIO_GAS, numero, ignorar)
        ver_condicao_pelo_nome(regs, rel, ABA_GAS, "Comercializador", "Nome_Tarifa_G")
        ver_escaloes_gas(regs, rel)
        ver_cadeias_gas(regs, rel)
    if "TOS" in ok:
        ver_tos(*ok["TOS"], rel)
    if "Constantes" in ok:
        indexados = {nome_gas(r) for _, r in ok.get(ABA_GAS, ([], []))[1] if texto(r.get("tipo")) == "Indexado"}
        ver_constantes_gas(*ok["Constantes"], rel, indexados)
    return rel


# ============================================================
# Dual
# ============================================================

def ler_csv_dual(caminho):
    """(cabeçalho, [(linha, registo, n.º de campos)], avisos de leitura). Como o Dual: UTF-8 (com ou sem BOM; se
    não for, o Dual lê windows-1252), separador adivinhado (o Papa.parse escolhe; os ficheiros usam ';'),
    linhas vazias ignoradas. A linha é a do registo (cabeçalho = 1), a mesma da consola do Dual."""
    with open(caminho, "rb") as f:
        bruto = f.read()
    avisos = []
    try:
        txt = bruto.decode("utf-8")
    except UnicodeDecodeError:
        txt = bruto.decode("windows-1252", errors="replace")
        avisos.append("o ficheiro não está em UTF-8: o Dual lê-o como windows-1252 (grave como «CSV UTF-8»)")
    txt = txt.lstrip("﻿")
    primeira = txt.split("\n", 1)[0]
    sep = ";" if primeira.count(";") >= primeira.count(",") else ","
    if sep != ";":
        avisos.append("o separador não é ';' (o Dual adivinha-o, mas os ficheiros sempre usaram ';')")
    leitor = csv.reader(io.StringIO(txt, newline=""), delimiter=sep)
    cab, regs = None, []
    n = 1
    for campos in leitor:
        if cab is None:
            cab = [c.strip() for c in campos]
            continue
        if not campos or (len(campos) == 1 and campos[0] == ""):
            continue
        n += 1
        regs.append((n, dict(zip(cab, campos)), len(campos)))
    return cab or [], regs, avisos


def opcoes_da_linha(r):
    return [p.strip() for p in texto(r.get("opcao_horaria_e_ciclo")).split(",") if p.strip()]


def chaves_dual(r):
    kva = numero_csv(r.get("potencia_kva"))
    base = (texto(r.get("Comercializador")), texto(r.get("Nome_Tarifa_Dual")).lower())
    return [base + (p.lower(), round(kva, 2) if kva is not None else None) for p in opcoes_da_linha(r)]


def nome_dual(r):
    return texto(r.get("Nome_Tarifa_Dual"))


def descr_dual(k):
    return f"{k[2]} · {fmt(k[3])} kVA"


def escaloes_gas_dual(r, v1):
    """{escalão: (fixo, energia)} dos escalões que o Dual aceita; e os problemas dos outros."""
    bons, maus = {}, []
    if v1:
        f, e = numero_csv(r.get(GAS_V1[0])), numero_csv(r.get(GAS_V1[1]))
        esc = numero_csv(r.get("escalao"))
        alvo = [int(esc)] if esc is not None else ESCALOES
        if f is None or e is None or not all(GAMA_GAS_DUAL[0] <= x <= GAMA_GAS_DUAL[1] for x in (f, e)):
            maus.append(("todos", f, e))
        else:
            for x in alvo:
                bons[x] = (f, e)
        return bons, maus
    for esc in ESCALOES:
        cf, ce = r.get(f"Gas_Termo_Fixo_E{esc}"), r.get(f"Gas_Termo_Energia_E{esc}")
        if vazio(cf) and vazio(ce):
            continue
        f, e = numero_csv(cf), numero_csv(ce)
        if f is None or e is None or not all(GAMA_GAS_DUAL[0] <= x <= GAMA_GAS_DUAL[1] for x in (f, e)):
            maus.append((esc, cf, ce))
        else:
            bons[esc] = (f, e)
    return bons, maus


def ver_linhas_dual(cab, regs, rel):
    aba = ABA_DUAL
    problemas = defaultdict(list)
    v1 = all(c in cab for c in GAS_V1) and not all(c in cab for c in GAS_V2)
    for ln, r, ncampos in regs:
        if ncampos > len(cab):
            problemas[("erro", "linha com colunas a mais (um separador a mais?): o Dual ignora-a")].append(ln)
            continue
        if ncampos < len(cab):
            problemas[("erro", f"linha com {ncampos} colunas em vez de {len(cab)}: as que faltam valem 0 no Dual")].append(ln)

        em_falta = [c for c in ("Comercializador", "Nome_Tarifa_Dual") if vazio(r.get(c))]
        if em_falta:
            problemas[("erro", f"linha sem {', '.join(em_falta)}: o Dual ignora-a")].append(ln)
            continue

        opcao = texto(r.get("opcao_horaria_e_ciclo"))
        partes = opcoes_da_linha(r)
        if not partes:
            problemas[("erro", "linha sem opcao_horaria_e_ciclo")].append(ln)
        for p in partes:
            if p not in OPCOES:
                problemas[("erro", f"opção horária desconhecida: \"{p}\"")].append(ln)
        validas = [p for p in partes if p in OPCOES]
        if len(set(partes)) < len(partes):
            problemas[("erro", f"opção horária repetida na mesma linha: \"{opcao}\"")].append(ln)
        if len({tuple(OPCOES[p]) for p in validas}) > 1:
            problemas[("erro", f"opções com preços em colunas diferentes na mesma linha: \"{opcao}\" — separe-as")].append(ln)
            validas = []

        kva = numero_csv(r.get("potencia_kva"))
        if kva is None:
            problemas[("erro", f"potencia_kva vazia ou não é um número: \"{texto(r.get('potencia_kva'))}\"")].append(ln)
        elif not any(abs(kva - p) < 0.001 for p in POTENCIAS_KVA):
            problemas[("aviso", f"potência {fmt(kva)} kVA fora da lista das 13 potências")].append(ln)

        precisa = ["preco_potencia_dia"] + (OPCOES[validas[0]] if validas else [])
        for c in precisa:
            n = numero_csv(r.get(c))
            if vazio(r.get(c)):
                problemas[("erro", f"{opcao or 'linha'} sem {c} (o Dual usa 0)")].append(ln)
            elif n is None:
                problemas[("erro", f"{c} não é um número: \"{r.get(c)}\" (o Dual usa 0)")].append(ln)
            elif n == 0:
                problemas[("erro", f"{c} = 0")].append(ln)
            else:
                lo, hi = LIMITES_DUAL[c]
                if not lo <= n <= hi:
                    problemas[("erro", f"{c} = {fmt(n)} fora do intervalo plausível [{fmt(lo)}, {fmt(hi)}]")].append(ln)
        if validas:
            a_mais = [c for c in PRECOS_ENERGIA if c not in OPCOES[validas[0]] and not vazio(r.get(c))]
            if a_mais:
                problemas[("aviso", f"{opcao} com preço noutra coluna ({', '.join(a_mais)}), que é ignorado")].append(ln)

        bons, maus = escaloes_gas_dual(r, v1)
        for esc, cf, ce in maus:
            problemas[("erro", f"gás E{esc}: preços inválidos (fixo = \"{texto(cf)}\", energia = \"{texto(ce)}\"; "
                               f"têm de estar os dois, entre {GAMA_GAS_DUAL[0]} e {GAMA_GAS_DUAL[1]}) — o Dual "
                               f"ignora este escalão")].append(ln)
        if not bons and not maus:
            problemas[("erro", "linha sem preços de gás: o Dual ignora-a")].append(ln)
        for esc, (f, e) in bons.items():
            for qual, x in (("Fixo", f), ("Energia", e)):
                lo, hi = PLAUSIVEL_GAS[qual]
                if not lo <= x <= hi:
                    problemas[("erro", f"Gas_Termo_{qual}_E{esc} = {fmt(x)} fora do intervalo plausível "
                                       f"[{fmt(lo)}, {fmt(hi)}]")].append(ln)

        tipo = texto(r.get("Tipo"))
        if tipo and tipo not in TIPOS_DUAL:
            problemas[("aviso", f"Tipo desconhecido: \"{tipo}\"")].append(ln)

        ver_campos_comuns(r, ln, problemas, numero_csv, NUMERICAS_DUAL, LIMITES_DUAL, BOOLEANAS_DUAL,
                          "Segmento", "Faturacao", "Pagamento")
    agrupar(problemas, rel, aba)
    return v1


def ver_escaloes_dual(regs, rel, v1):
    """Cada versão de uma oferta dual com os quatro escalões do gás (legítimo não ter: só avisa)."""
    for (_, nome), lrs in por_versao(regs, "Comercializador", "Nome_Tarifa_Dual").items():
        esc = set()
        for _, r in lrs:
            esc |= set(escaloes_gas_dual(r, v1)[0])
        if esc and esc != set(ESCALOES):
            rel.aviso(ABA_DUAL, f"{nome}: o gás só tem o(s) escalão(ões) {', '.join(map(str, sorted(esc)))} — nos "
                                f"outros a oferta não aparece")


def validar_dual(cab, regs_brutos, avisos_leitura=(), em_vigor=None):
    """cab, regs_brutos: o resultado de ler_csv_dual (linha, registo, n.º de campos). em_vigor: a data das TAR novas da
    eletricidade (data_das_tar_novas), ou None se não houver."""
    rel = Relatorio()
    for a in avisos_leitura:
        rel.aviso(ABA_DUAL, a)
    repetidas = sorted({c for c in cab if c and cab.count(c) > 1})
    if repetidas:
        rel.erro(ABA_DUAL, f"colunas com o mesmo nome: {', '.join(repetidas)}")
    faltam = [c for c in COLUNAS_DUAL if c not in cab]
    if not all(c in cab for c in GAS_V2) and not all(c in cab for c in GAS_V1):
        faltam.append("preços do gás (Gas_Termo_Fixo_E1…E4 e Gas_Termo_Energia_E1…E4)")
    if faltam:
        rel.erro(ABA_DUAL, f"coluna(s) em falta: {', '.join(faltam)}")
        return rel
    if not regs_brutos:
        rel.erro(ABA_DUAL, "ficheiro sem linhas")
        return rel
    v1 = ver_linhas_dual(cab, regs_brutos, rel)
    regs = [(ln, r) for ln, r, n in regs_brutos if n <= len(cab) and not vazio(r.get("Nome_Tarifa_Dual"))]
    ver_preco_publicado(regs, em_vigor, chaves_dual, rel, ABA_DUAL)
    ver_duplicados(regs, chaves_dual, rel, ABA_DUAL, nome_dual, descr_dual)
    ver_intervalos(regs, chaves_dual, rel, ABA_DUAL, nome_dual, descr_dual)
    ver_janelas_misturadas(regs, rel, ABA_DUAL, "Comercializador", "Nome_Tarifa_Dual")
    ignorar = ver_arrasto(regs, rel, ABA_DUAL, "Comercializador", "Nome_Tarifa_Dual", numero_csv)
    ver_coerencia(regs, rel, ABA_DUAL, "Comercializador", "Nome_Tarifa_Dual", CONSTANTES_NO_TARIFARIO_DUAL,
                  QUASE_CONSTANTES_NO_TARIFARIO_DUAL, numero_csv, ignorar)
    ver_condicao_pelo_nome(regs, rel, ABA_DUAL, "Comercializador", "Nome_Tarifa_Dual")
    ver_escaloes_dual(regs, rel, v1)
    return rel


# ============================================================
# Entrada
# ============================================================

def juntar(*rels):
    total = Relatorio()
    for r in rels:
        total.erros += r.erros
        total.avisos += r.avisos
    return total


def main():
    global HOJE
    p = argparse.ArgumentParser(description="Valida a BD do simulador de gás natural (xlsx) e o CSV dos tarifários dual.")
    p.add_argument("--gas", default=FICHEIRO_GAS, help="xlsx do gás (por omissão, o do repositório)")
    p.add_argument("--dual", default=FICHEIRO_DUAL, help="Tarifarios_Dual.csv (por omissão, o do repositório)")
    p.add_argument("--constantes", default=FICHEIRO_CONSTANTES_ELEC,
                   help="Constantes.csv da eletricidade, com a data das TAR novas que o Dual usa (por omissão, o do repositório)")
    p.add_argument("--so-gas", dest="so_gas", action="store_true", help="validar só o xlsx do gás")
    p.add_argument("--so-dual", dest="so_dual", action="store_true", help="validar só o CSV dual")
    p.add_argument("--so-avisar", dest="so_avisar", action="store_true", help="reportar tudo mas sair sempre com 0")
    p.add_argument("--hoje", help=argparse.SUPPRESS)   # AAAA-MM-DD (testes)
    args = p.parse_args()
    if args.hoje:
        HOJE = date.fromisoformat(args.hoje)

    rels = []
    if not args.so_dual:
        print(f"validar_tarifarios_gas_dual — gás: {os.path.basename(args.gas)}")
        rel_gas = validar_gas(ler_xlsx_gas(args.gas))
        print(rel_gas.texto())
        rels.append(rel_gas)
    if not args.so_gas:
        print(f"\nvalidar_tarifarios_gas_dual — dual: {os.path.basename(args.dual)}")
        cab, regs, avisos = ler_csv_dual(args.dual)
        em_vigor = None
        try:
            with open(args.constantes, encoding="utf-8-sig", newline="") as f:
                em_vigor = data_das_tar_novas(csv.DictReader(f))
        except OSError:
            avisos.append("não se encontra o Constantes.csv da eletricidade, com a data das TAR novas: as linhas com "
                          "preco_publicado ficam por conferir")
        rel_dual = validar_dual(cab, regs, avisos, em_vigor)
        print(rel_dual.texto())
        rels.append(rel_dual)
    rel = juntar(*rels)

    if os.environ.get("GITHUB_ACTIONS") == "true":
        rel.anotacoes_github()
        rel.escrever_resumo_github("Validação da BD do gás natural e dos tarifários dual")

    return 1 if rel.erros and not args.so_avisar else 0


if __name__ == "__main__":
    sys.exit(main())
