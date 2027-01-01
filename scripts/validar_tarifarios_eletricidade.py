#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
validar_tarifarios_eletricidade.py
Verifica a BD do simulador de eletricidade (o xlsx mantido à mão) antes de ela
ser publicada.

PARA QUE SERVE
--------------
O xlsx é editado à mão e o simulador lê-o sem rede de segurança. Nada do que se
segue dá erro em lado nenhum — o simulador calcula, só que mal:

  * um preço escrito como texto ("0,15") chega ao browser como 0;
  * uma constante em falta vale 0 (o getConst() devolve 0), como já aconteceu
    com a G9 no atualizar_precos-horarios_csv.py;
  * uma célula copiada de outro tarifário muda o preço só naquela potência e
    naquela opção horária. Caso real, 09/10/2026: o YesEnergy | #SMARTLIVING
    tinha custo_regulacao_kwh 0,0158688 em 35 linhas e 0,0160312 (o da EZU) na
    linha 2869;
  * um nome_pos_promo com uma gralha parte a cadeia de fases do 1.º ano, e o
    simulador mostra "⚠ fase seguinte não encontrada na BD" aos visitantes;
  * o ciclo diário e o semanal com preços diferentes, quando o comercializador
    cobra o mesmo nos dois. Caso real, 10/10/2026: a Ibelectra Solução Segura
    (-8%) tinha a potência do semanal errada em 27,6, 34,5 e 41,4 kVA.
  * um preço novo com regra_tar_seguinte = preco_publicado, mas sem oferta_desde,
    conta como antigo: o simulador aplica-lhe outra vez a diferença das TAR.
    Caso real, 01/01/2027: 63 linhas da Plenitude com uns 8 €/mês a menos.

Uma linha pode servir várias opções horárias com os mesmos preços, separadas
por vírgula ("Bi-horário - Ciclo Diário, Bi-horário - Ciclo Semanal"): os
simuladores (v65, Dual v19 e motor_elet.js) leem-na como uma linha por opção.

Verifica as linhas e as colunas opcionais da alteração das TAR (regras_tar.js
e transicao_tar.py): as datas TAR_Seguinte_* (MM/DD/AAAA), a coluna
valor_seguinte das Constantes (um "0,0457" escrito como texto é ignorado e a
vista "A partir de …" fica com o valor de hoje) e a coluna regra_tar_seguinte
dos tarifários (ver_regra_tar: mal escrita, não dá erro nenhum no simulador). E
lembra a passagem: passada a data, com a coluna valor_seguinte ainda preenchida,
o --passagem chumba (ver DIAS_ATE_ALARME_PASSAGEM).

Verifica também a tabela OMIE_PERDAS_CICLOS, que deixou de ser uma folha do
xlsx e passou a ser um ficheiro por ano (ver omie_perdas_ciclos.py): as bases
exportadas pelo autor (base/) e os ficheiros publicados (csv/). Aí o que se
verifica é o calendário — todos os dias do ano, 96 quartos de hora por dia e
92/100 nos dias em que o relógio muda — os ciclos horários, os perfis BTN (que
somam 1000 num ano), as perdas, e no ficheiro publicado o OMIE e o ERC. A janela
do arranque dos simuladores tem de ser a fatia exata dos ficheiros por ano.

ONDE CORRE
----------
  1. Passo 6 do atualizar_tarifarios_eletricidade.py: com erros, os CSVs do
     simulador NÃO são exportados e ficam os da última versão boa.
  2. Workflow validar_bd_eletricidade.yml, a cada push do xlsx ou de uma base,
     e uma vez por dia. É ele o alarme: chumba, e o GitHub manda email.
  3. À mão, antes de enviar o xlsx (e as bases, se as houver):
       python scripts/validar_tarifarios_eletricidade.py [caminho.xlsx] [--base pasta]
  4. Com --passagem, num passo à parte do mesmo workflow: só o lembrete da
     passagem das TAR. Chumba (email) sem travar nada — como erro do validar(),
     o Passo 6 deixava de exportar os CSVs, e o simulador funciona bem até lá.

ERROS E AVISOS
--------------
O mesmo critério do validar_dados.py: ERRO para o que estraga o cálculo ou a
lista do simulador, AVISO para o que pode ser legítimo. Só os erros bloqueiam.

  * A coerência dentro de um tarifário só é ERRO nas colunas de custo que não
    podem depender da potência nem da opção (CONSTANTES_NO_TARIFARIO). As
    condições de campanha podem variar, e variam: a EDP Indexada tem o desconto
    de 10 € só nalgumas potências e opções.
  * Os LIMITES têm folga larga sobre os valores reais de hoje. Servem para
    apanhar vírgulas no sítio errado (0,01548 em vez de 0,1548), não para julgar
    preços. Se um valor verdadeiro sair deles, alarga-se o limite aqui.
  * CONSTANTES_USADAS saiu do código do simulador (getConst, erc() e as famílias
    montadas com a potência). Quando o simulador passar a usar uma constante
    nova, acrescenta-se aqui; quando deixar de usar uma, tira-se.

USO
---
  python validar_tarifarios_eletricidade.py               # o xlsx, as bases e os anos do repositório
  python validar_tarifarios_eletricidade.py outro.xlsx --base "G:/O meu disco"
  python validar_tarifarios_eletricidade.py --so-avisar   # sai sempre com 0
  python validar_tarifarios_eletricidade.py --passagem    # só o lembrete da passagem das TAR
"""

import argparse
import math
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

import pandas as pd

import omie_perdas_ciclos as opc

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
FICHEIRO_EXCEL = os.path.join(opc.PASTA_SIMULADOR, "tarifarios_eletricidade_Tiago_Felicia.xlsx")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass


# ============================================================
# Regras
# ============================================================

ABAS = ["Constantes", "Tarifarios_fixos", "Indexados"]
ABAS_TARIFARIOS = ["Tarifarios_fixos", "Indexados"]
# Folha antiga: se o xlsx ainda a trouxer, é ignorada (só avisa)
ABA_OMIE_ANTIGA = "OMIE_PERDAS_CICLOS"

# Colunas de que o simulador depende. Não é o cabeçalho todo de propósito: uma
# coluna nova é bem-vinda, uma coluna a menos não.
COLUNAS = {
    "Tarifarios_fixos": [
        "comercializador", "nome", "tipo", "segmento", "faturacao", "pagamento",
        "opcao_horaria_e_ciclo", "potencia_kva", "preco_potencia_dia",
        "preco_energia_simples", "preco_energia_fora_vazio", "preco_energia_vazio_bi",
        "preco_energia_ponta", "preco_energia_cheias", "preco_energia_vazio_tri",
        "tar_incluida_energia", "tar_incluida_potencia", "financiamento_tse_incluido",
        "custo_regulacao_kwh", "regulacao_iva_23", "perdas_autonomas", "100_Verde",
        "desconto_fatura_mes", "desconto_meses_limite", "desconto_amigo_mes",
        "desconto_amigo_meses", "site_adesao", "custo_pack_mes", "meses_promo",
        "nome_pos_promo"],
    "Indexados": [
        "comercializador", "nome", "tipo", "segmento", "faturacao", "pagamento",
        "opcao_horaria_e_ciclo", "potencia_kva", "preco_potencia_dia",
        "tar_incluida_energia", "tar_incluida_potencia", "financiamento_tse_incluido",
        "100_Verde", "site_adesao"],
    "Constantes": ["constante", "valor_unitário"],
}

# Uma linha com dados tem de ter estes campos preenchidos
IDENTIFICACAO = ["comercializador", "nome", "tipo", "opcao_horaria_e_ciclo",
                 "potencia_kva", "preco_potencia_dia"]

# Opção horária → preços de energia que um tarifário fixo tem de ter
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

# Valores conhecidos dos filtros do simulador (o filtro procura o texto dentro
# da célula — um valor com gralha faz o tarifário desaparecer quando se filtra)
TIPOS = {"Tarifarios_fixos": {"Fixo"},
         "Indexados": {"Indexado quarto-horário", "Indexado Média"}}
SEGMENTOS = {"Doméstico", "Não Doméstico", "Doméstico e Não Doméstico"}
FATURACAO = {"Fatura eletrónica", "Fatura em papel"}
PAGAMENTO = {"Débito Direto", "Multibanco", "Numerário/Payshop/CTT"}

NUMERICAS = ["potencia_kva", "preco_potencia_dia", *PRECOS_ENERGIA, "custo_regulacao_kwh",
             "desconto_fatura_mes", "desconto_amigo_inicial", "desconto_amigo_mes",
             "custo_pack_mes", "desconto_mes_inicio", "desconto_meses_limite",
             "desconto_amigo_meses", "meses_promo", "fidelizacao_meses", "fatura_gratis_n"]
MESES = ["desconto_mes_inicio", "desconto_meses_limite", "desconto_amigo_meses", "meses_promo",
         "fidelizacao_meses", "fatura_gratis_n"]
# Fatura grátis (coluna opcional; vazio = sem): o n.º da fatura oferecida em cada ano (ex.: 12 = a 12.ª, Endesa
# Tarifa Aniversário). Os simuladores contam-na só quando o período chega a essa fatura (uma fatura média)
# Fidelização (colunas opcionais; vazio = sem fidelização). Os simuladores mostram-na com um selo e
# a nota (contrapartida e o que se paga ao sair antes), sem mexer no custo nem na ordenação.
# Nos contratos com consumidores a fidelização tem limite de duração: acima disto, só avisa
FIDELIZACAO_MAX_DOMESTICO = 12
BOOLEANAS = ["tar_incluida_energia", "tar_incluida_potencia", "financiamento_tse_incluido",
             "100_Verde", "regulacao_iva_23", "perdas_autonomas", "apenas_fase", "so_novos_clientes",
             "regulacao_fixo", "regulacao_discriminada"]
# Custos de regulação (ERS) — colunas opcionais, nas duas folhas:
#   custo_regulacao_kwh preenchido = o tarifário cobra-os à parte; os simuladores usam o ERS do período (ERC da REN ×
#     perdas, pesado pelo consumo) e este valor só onde falta o ERC; com regulacao_fixo = TRUE, usam este valor;
#   regulacao_discriminada = TRUE (indexados quarto-horários) mostra a parte ERS da fórmula como custos de regulação,
#     fora do comercializador, sem mudar o preço — só nas fórmulas com esse termo (com regulacao_iva_23 = TRUE, essa
#     parte leva IVA a 23% em todo o consumo, como na G9):
FORMULAS_COM_ERS = ["Coopérnico | Único", "Alfa Energia | ALFA POWER", "Plenitude | Tendência", "EZU | Indexada",
                    "G9 | Smart Dynamic", "BTN SPOTDEF"]

# (mínimo, máximo), inclusive. Valores reais a 09/10/2026 em comentário.
LIMITES = {
    "preco_potencia_dia": (0.02, 6.0),        # €/dia; 0,057–3,58
    **{c: (0.03, 1.0) for c in PRECOS_ENERGIA},  # €/kWh; 0,088–0,49
    "custo_regulacao_kwh": (0.0001, 0.1),     # €/kWh; 0,0159–0,0160
    "desconto_fatura_mes": (0.01, 50),        # €/mês; 4–10
    "desconto_amigo_mes": (0.01, 50),         # €/mês; 1,23–7,5
    "desconto_amigo_inicial": (0.01, 200),    # € (uma vez); vazia
    "custo_pack_mes": (0.01, 100),            # €/mês; 12,18–19,56
}
LIMITES_MESES = (1, 36)                       # 2–20
LIMITES_PERDAS = (1.0, 1.5)                   # 1,118–1,253

# Propriedades do tarifário, que não dependem da potência nem da opção horária.
# Valores diferentes entre linhas do mesmo tarifário são uma cópia mal feita.
CONSTANTES_NO_TARIFARIO = [
    "tar_incluida_energia", "tar_incluida_potencia", "financiamento_tse_incluido",
    "custo_regulacao_kwh", "regulacao_iva_23", "perdas_autonomas", "regulacao_fixo", "regulacao_discriminada",
    "desconto_amigo_inicial", "desconto_amigo_mes", "desconto_amigo_meses", "custo_pack_mes"]
# Estas também costumam ser iguais, mas não mudam o preço: só avisam
QUASE_CONSTANTES_NO_TARIFARIO = ["tipo", "segmento", "100_Verde", "site_adesao",
                                 "fidelizacao_meses", "fidelizacao_nota", "condicao_adesao", "fatura_gratis_n",
                                 "so_novos_clientes", "ficha_padronizada", "regra_tar_seguinte"]
# Datas de adesão (colunas opcionais; vazio = sem limite). Os simuladores comparam-nas com o dia de HOJE:
#   oferta_desde / oferta_ate — fora delas a linha sai da lista (com oferta_desde preparam-se preços novos);
#   campanha_desde / campanha_ate — fora delas o tarifário fica, sem o desconto da campanha (desconto_fatura_mes,
#   desconto_meses_limite, desconto_mes_inicio), sem as datas e sem o link condicoes_campanha.
# As da campanha não entram na coerência: a campanha pode ser só de algumas potências e opções. As da oferta
# separam versões do mesmo tarifário (por_tarifario, ver_duplicados) e têm o seu aviso (ver_janelas_oferta).
# Nada disto bloqueia a publicação: são só avisos.
DATAS_ADESAO = ["oferta_desde", "oferta_ate", "campanha_desde", "campanha_ate"]
HOJE = date.today()
# Oferta condicionada (coluna opcional condicao_adesao; vazio = sem condição): texto curto, igual para o
# mesmo parceiro ("Sócio ACP", "Cliente Vodafone", "Cliente MEO (M4e ou M5e)"); os pormenores vão nas notas
CONDICAO_MAX_CARACTERES = 40
# Nomes de ofertas para clientes de um parceiro. Sem condicao_adesao, o selo 🔑 e o filtro "Ocultar
# ofertas condicionadas" não as apanham — acontece ao acrescentar um tarifário sem preencher a coluna.
# "MEO M<n>" e não "MEO": o MEO Energia | FIXA sozinho é para todos.
PADROES_CONDICAO = [r"\bACP\b", r"\bVodafone\b", r"\bMEO M\d"]

# Constantes que o simulador (Tiago_Felicia_JS_v64 + motor_elet.js) vai buscar
# pelo nome. Datas à parte, em DATAS_CONSTANTES.
CONSTANTES_USADAS = [
    "Coop_K", "Coop_CS", "Repsol_FA", "Repsol_Q_Tarifa", "Repsol_Q_Tarifa_Pro",
    "Luzboa_FA", "Luzboa_CGS", "Luzboa_Kp", "Ibelectra_CS", "Ibelectra_Perdas",
    "Ibelectra_K", "Ibelectra_K_a", "Luzigas_CGS", "Luzigas_8_8_K", "Luzigas_K",
    "Plenitude_CGS", "Plenitude_Fee", "Plenitude_GDOs", "EDP_M_Perdas", "EDP_M_K1",
    "EDP_M_K2", "EDP_H_K1", "EDP_H_K2", "Iberdrola_Perdas", "Iberdrola_Media_Q",
    "Iberdrola_Dinamico_Q", "Iberdrola_mFRR", "Galp_Ci", "Alfa_CGS", "Alfa_K",
    "GE_Q_Tarifa", "GE_CG", "Meo_K", "Meo_CG", "EZU_K", "EZU_CGS",
    "Endesa_A_S", "Endesa_A_V", "Endesa_A_FV", "G9_K1", "G9_K2", "G9_K3",
    "TAR_Energia_Simples", "TAR_Energia_Bi_Vazio", "TAR_Energia_Bi_ForaVazio",
    "TAR_Energia_Tri_Vazio", "TAR_Energia_Tri_Cheias", "TAR_Energia_Tri_Ponta",
    "TAR_Energia_Tri_27.6_Vazio", "TAR_Energia_Tri_27.6_Cheias", "TAR_Energia_Tri_27.6_Ponta",
    *[f"TAR_Potencia {k:g}" for k in POTENCIAS_KVA],
    "Desconto TS Energia",
    *[f"Desconto TS Potencia {k:g}" for k in POTENCIAS_KVA if k <= 6.9],
    "Quota_ACP", "Financiamento_TSE", "DGEG", "CAV", "IEC",
]
# Escritas pelo bot (B90–B92), em MM/DD/AAAA. A do ERC só existe no xlsx do bot.
DATAS_CONSTANTES = {"Data_Valores_OMIE": True, "Data_Valores_OMIP": True, "Data_Valores_ERC": False}

# Alteração anunciada das TAR (regras_tar.js; a passagem é o transicao_tar.py). Tudo opcional:
#   Constantes, linhas TAR_Seguinte_Em_Vigor / TAR_Seguinte_Mostrar_Desde (datas MM/DD/AAAA, como as de cima) e
#   TAR_Seguinte_Forcar (1 = o seletor aparece já); coluna valor_seguinte (o valor a partir da data; vazio = não muda);
#   tarifários, coluna regra_tar_seguinte (vazia = mantem_final nos fixos, repercute_tar nos indexados).
#   Uma linha com oferta_desde na data da alteração ou depois traz o preço feito e o simulador não lhe mexe: sem regra
#   (ou com preco_publicado) mostra "Preço confirmado"; com repercute_tar ou mantem_final, a estimativa dessa regra.
#   Sem essa data, preco_publicado não chega: o preço conta como o antigo e o simulador repercute-lhe a TAR.
DATAS_TAR_SEGUINTE = ["TAR_Seguinte_Em_Vigor", "TAR_Seguinte_Mostrar_Desde"]
K_FORCAR = "TAR_Seguinte_Forcar"
COL_SEGUINTE = "valor_seguinte"
REGRAS_TAR = {"mantem_final", "repercute_tar", "preco_publicado"}
# Lembrete da passagem (--passagem): passada a data, com valores na coluna valor_seguinte, chumba a partir deste
# número de dias depois da data; antes disso é só aviso. Até à passagem o simulador funciona (estado 'so_seguinte'),
# e convém rever primeiro os preços de janeiro: a passagem grava as estimativas nos preços.
DIAS_ATE_ALARME_PASSAGEM = 7
# valor_seguinte mais de FATOR_SEGUINTE vezes acima ou abaixo do atual (os dois positivos): vírgula no sítio errado?
# Só avisa — uma TAR pode mudar muito de um ano para o outro (as de 2027 desceram até 0,68×)
FATOR_SEGUINTE = 3
# Folga (€/kWh ou €/dia) ao conferir o preço feito com a diferença das TAR: preços arredondados às milésimas
FOLGA_TAR = 0.0006

# OMIE_PERDAS_CICLOS (bases e ficheiros por ano)
CICLOS_VALIDOS = {"Simp": {"S"}, "BD": {"V", "F"}, "BS": {"V", "F"},
                  "TD": {"V", "C", "P"}, "TS": {"V", "C", "P"}}
PERFIS = ["BTN_A", "BTN_B", "BTN_C"]
# Os perfis BTN da ERSE somam 1000 num ano (2025 e 2026: 1000,000000). Uma soma
# diferente é um quarto de hora a mais, a menos ou com o valor errado.
SOMA_PERFIL = 1000.0
TOLERANCIA_SOMA = 0.001


# ============================================================
# Relatório
# ============================================================

class Relatorio:
    """Acumula o que se encontrou. ERRO bloqueia a publicação, AVISO não."""

    def __init__(self):
        self.erros = []
        self.avisos = []

    def erro(self, aba, msg):
        self.erros.append((aba, msg))

    def aviso(self, aba, msg):
        self.avisos.append((aba, msg))

    def texto(self, limite=60):
        linhas = [f"{len(self.erros)} erro(s) · {len(self.avisos)} aviso(s)"]
        for titulo, itens in (("ERROS", self.erros), ("AVISOS", self.avisos)):
            if not itens:
                continue
            linhas += ["", f"{titulo}:"]
            linhas += [f"  [{aba}] {msg}" for aba, msg in itens[:limite]]
            if len(itens) > limite:
                linhas.append(f"  ... e mais {len(itens) - limite}")
        return "\n".join(linhas)

    def markdown(self, titulo, limite=60):
        if self.erros:
            estado = ("❌ **Com erros**: enquanto não forem corrigidos no xlsx, "
                      "o bot não publica os CSVs do simulador (ficam os da última versão boa).")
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
    # (NaT: a célula vazia numa coluna só de datas, como oferta_ate)
    if v is None or v is pd.NaT:
        return True
    if isinstance(v, float) and math.isnan(v):
        return True
    return isinstance(v, str) and v.strip() == ""


def numero(v):
    """float, ou None se não for um número. True/False não contam como número."""
    if vazio(v) or isinstance(v, bool) or type(v).__name__ == "bool_":
        return None
    if isinstance(v, (int, float)) or type(v).__name__.startswith(("int", "float")):
        f = float(v)
        return f if math.isfinite(f) else None
    try:
        # Texto: aceita "0.15" (o browser lê-o bem); "0,15" falha, de propósito
        return float(str(v).strip())
    except ValueError:
        return None


def booleano(v):
    """Como o parseBool() do simulador: True/False, ou None se não reconhecer."""
    if isinstance(v, bool) or type(v).__name__ == "bool_":
        return bool(v)
    n = numero(v)
    if n in (0.0, 1.0):
        return n == 1.0
    if isinstance(v, str):
        t = v.strip().lower()
        if t in ("true", "sim", "yes", "1"):
            return True
        if t in ("false", "não", "nao", "no", "0"):
            return False
    return None


def data_mdy(v):
    if isinstance(v, (datetime, pd.Timestamp)):
        return v
    try:
        return datetime.strptime(str(v).strip(), "%m/%d/%Y")
    except ValueError:
        return None


def data_adesao(v):
    """date, ou None. Aceita o que os simuladores aceitam (dataBD): data do Excel, número de série,
    "31/12/2026" e "2026-12-31" (com ou sem a hora)."""
    if isinstance(v, (datetime, pd.Timestamp)):
        return v.date()
    if isinstance(v, date):
        return v
    n = numero(v)
    if n is not None:
        return (datetime(1899, 12, 30) + timedelta(days=int(n))).date() if 30000 < n < 80000 else None
    s = str(v).strip()
    for padrao, fmt_data in ((r"^(\d{4}-\d{2}-\d{2})", "%Y-%m-%d"), (r"^(\d{1,2}[/.-]\d{1,2}[/.-]\d{4})$", None)):
        m = re.match(padrao, s)
        if not m:
            continue
        try:
            if fmt_data:
                return datetime.strptime(m.group(1), fmt_data).date()
            d, mes, a = re.split(r"[/.-]", m.group(1))
            return date(int(a), int(mes), int(d))
        except ValueError:
            return None
    return None


def normalizar(v):
    """Valor comparável entre linhas: números arredondados, booleanos e texto aparado."""
    if vazio(v):
        return None
    b = booleano(v) if (isinstance(v, bool) or type(v).__name__ == "bool_") else None
    if b is not None:
        return b
    n = numero(v)
    if n is not None:
        return round(n, 9)
    return str(v).strip()


def fmt(v):
    if v is None:
        return "(vazio)"
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


def linhas(nums, n=8):
    nums = sorted(nums)
    resto = f" (+{len(nums) - n})" if len(nums) > n else ""
    return ", ".join(str(x) for x in nums[:n]) + resto


def descr(r):
    return f"{r['nome']} · {r['opcao_horaria_e_ciclo']} · {fmt(numero(r['potencia_kva']))} kVA"


def opcoes_da_linha(r):
    """As opções horárias de uma linha: uma, ou várias separadas por vírgula."""
    return [p.strip() for p in str(r.get("opcao_horaria_e_ciclo") or "").split(",") if p.strip()]


# ============================================================
# Verificações
# ============================================================

def ver_colunas(abas, rel):
    """Folhas e colunas obrigatórias. Devolve as abas que se podem verificar."""
    ok = {}
    for aba in ABAS:
        df = abas.get(aba)
        if df is None:
            rel.erro(aba, "folha em falta no xlsx")
            continue
        faltam = [c for c in COLUNAS[aba] if c not in df.columns]
        if faltam:
            rel.erro(aba, f"coluna(s) em falta: {', '.join(faltam)}")
            continue
        ok[aba] = df
    return ok


def linhas_com_dados(df):
    """[(linha do Excel, registo)] das linhas que não estão totalmente vazias."""
    res = []
    for i, r in enumerate(df.to_dict("records")):
        if all(vazio(v) for v in r.values()):
            continue
        res.append((i + 2, r))  # +1 do cabeçalho, +1 porque o Excel conta de 1
    return res


def ver_linhas(aba, regs, rel):
    """Campos de cada linha: preenchimento, tipos, valores conhecidos e limites."""
    problemas = defaultdict(list)  # mensagem → [linhas]; agrupa os repetidos

    for ln, r in regs:
        em_falta = [c for c in IDENTIFICACAO if vazio(r.get(c))]
        if em_falta:
            problemas[("erro", f"linha sem {', '.join(em_falta)}")].append(ln)

        opcao = str(r.get("opcao_horaria_e_ciclo") or "").strip()
        partes = opcoes_da_linha(r)
        for p in partes:
            if p not in OPCOES:
                problemas[("erro", f"opção horária desconhecida: \"{p}\"")].append(ln)
        validas = [p for p in partes if p in OPCOES]
        if len(set(partes)) < len(partes):
            problemas[("erro", f"opção horária repetida na mesma linha: \"{opcao}\"")].append(ln)
        # Só se juntam opções com os preços nas mesmas colunas (diário com semanal; bi com tri não)
        if len({tuple(OPCOES[p]) for p in validas}) > 1:
            problemas[("erro", f"opções com preços em colunas diferentes na mesma linha: \"{opcao}\" — separe-as")].append(ln)
            validas = []

        for c in NUMERICAS:
            if c not in r or vazio(r[c]):
                continue
            n = numero(r[c])
            if n is None:
                problemas[("erro", f"{c} não é um número: \"{r[c]}\"")].append(ln)
            elif c in MESES:
                lo, hi = LIMITES_MESES
                if n != int(n) or not lo <= n <= hi:
                    problemas[("erro", f"{c} = {fmt(n)} (tem de ser um n.º inteiro de meses entre {lo} e {hi})")].append(ln)
            elif c in LIMITES:
                lo, hi = LIMITES[c]
                if not lo <= n <= hi:
                    problemas[("erro", f"{c} = {fmt(n)} fora do intervalo plausível [{fmt(lo)}, {fmt(hi)}]")].append(ln)

        for c in BOOLEANAS:
            if c in r and not vazio(r[c]) and booleano(r[c]) is None:
                problemas[("erro", f"{c} não é verdadeiro/falso: \"{r[c]}\"")].append(ln)

        kva = numero(r.get("potencia_kva"))
        if kva is not None and not any(abs(kva - p) < 0.001 for p in POTENCIAS_KVA):
            problemas[("aviso", f"potência {fmt(kva)} kVA fora da lista das 13 potências")].append(ln)

        if aba == "Tarifarios_fixos" and validas:
            precisa = OPCOES[validas[0]]
            faltam = [c for c in precisa if vazio(r.get(c))]
            if faltam:
                problemas[("erro", f"{opcao} sem {', '.join(faltam)}")].append(ln)
            a_mais = [c for c in PRECOS_ENERGIA if c not in precisa and not vazio(r.get(c))]
            if a_mais:
                problemas[("aviso", f"{opcao} com preço noutra coluna ({', '.join(a_mais)}), que é ignorado")].append(ln)

        # Fidelização: a nota sem os meses não aparece no simulador; os meses sem a nota mostram o selo
        # sem dizer a contrapartida nem o custo de sair antes
        fid = numero(r.get("fidelizacao_meses")) if not vazio(r.get("fidelizacao_meses")) else None
        if fid is None and not vazio(r.get("fidelizacao_nota")):
            problemas[("aviso", "fidelizacao_nota preenchida sem fidelizacao_meses (o simulador só a mostra com os meses)")].append(ln)
        elif fid and vazio(r.get("fidelizacao_nota")):
            problemas[("aviso", "fidelizacao_meses sem fidelizacao_nota (falta dizer a contrapartida e o que se paga ao sair antes)")].append(ln)
        if fid and fid > FIDELIZACAO_MAX_DOMESTICO and "Doméstico" in str(r.get("segmento") or "") \
                and "Não Doméstico" != str(r.get("segmento") or "").strip():
            problemas[("aviso", f"fidelização de {fmt(fid)} meses num tarifário doméstico (o limite para consumidores "
                                f"é de {FIDELIZACAO_MAX_DOMESTICO} meses) — confirme")].append(ln)

        # Fatura grátis: 1 seria todas as faturas (os simuladores ignoram valores abaixo de 2); e as notas
        # antigas diziam que a oferta não estava nas contas
        fg = numero(r.get("fatura_gratis_n")) if not vazio(r.get("fatura_gratis_n")) else None
        if fg is not None and fg == int(fg) and fg < 2:
            problemas[("erro", f"fatura_gratis_n = {fmt(fg)} (é o n.º da fatura oferecida em cada ano, ex.: 12; 1 seria todas)")].append(ln)
        if fg and "não refletida" in str(r.get("notas") if not vazio(r.get("notas")) else ""):
            problemas[("aviso", "fatura_gratis_n preenchida, mas as notas ainda dizem «não refletida nos valores»")].append(ln)

        # vazio() e não `or ""`: a célula vazia vem do pandas como NaN, que é verdadeiro e dava "nan"
        cond = "" if vazio(r.get("condicao_adesao")) else str(r.get("condicao_adesao")).strip()
        if len(cond) > CONDICAO_MAX_CARACTERES:
            problemas[("aviso", f"condicao_adesao com mais de {CONDICAO_MAX_CARACTERES} caracteres (é o texto do selo: "
                                f"curto, ex. \"Sócio ACP\"; os pormenores vão nas notas)")].append(ln)

        ficha = "" if vazio(r.get("ficha_padronizada")) else str(r.get("ficha_padronizada")).strip()
        # "www.…" também serve: os simuladores acrescentam o https://
        if ficha and not ficha.lower().startswith(("http://", "https://", "www.")):
            problemas[("aviso", "ficha_padronizada não é um link (tem de começar por https:// ou www.)")].append(ln)

        # Condições da campanha: um link, como a ficha
        cc = "" if vazio(r.get("condicoes_campanha")) else str(r.get("condicoes_campanha")).strip()
        if cc and not cc.lower().startswith(("http://", "https://", "www.")):
            problemas[("aviso", "condicoes_campanha não é um link (tem de começar por https:// ou www.)")].append(ln)

        # Datas de adesão (ver DATAS_ADESAO)
        datas = {}
        for c in DATAS_ADESAO:
            if vazio(r.get(c)):
                continue
            d = data_adesao(r.get(c))
            if d is None:
                problemas[("aviso", f"{c} não é uma data (escreva dd/mm/aaaa): \"{r.get(c)}\" — o simulador ignora-a")].append(ln)
            else:
                datas[c] = d
        for qual, depois_do_fim in (("oferta", "a oferta já não aparece nos simuladores: pode tirá-la da BD"),
                                    ("campanha", "o desconto da campanha já não conta: pode limpar as colunas da campanha")):
            de, ate = datas.get(f"{qual}_desde"), datas.get(f"{qual}_ate")
            if de and ate and de > ate:
                problemas[("aviso", f"{qual}_desde depois de {qual}_ate: nunca está em vigor")].append(ln)
            if ate and ate < HOJE:
                problemas[("aviso", f"{qual}_ate já passou ({ate:%d/%m/%Y}): {depois_do_fim}")].append(ln)
        if ("campanha_desde" in datas or "campanha_ate" in datas) and vazio(r.get("desconto_fatura_mes")):
            problemas[("aviso", "campanha_desde/campanha_ate sem desconto_fatura_mes: as datas da campanha só se aplicam "
                                "ao desconto da campanha (para uma promoção com meses_promo, use oferta_ate na linha "
                                "da promoção)")].append(ln)

        # Custos de regulação (ver FORMULAS_COM_ERS): as marcas que não fazem nada
        tipo = str(r.get("tipo") or "").strip()
        sem_reg = vazio(r.get("custo_regulacao_kwh")) or (numero(r.get("custo_regulacao_kwh")) or 0) <= 0
        discriminada = booleano(r.get("regulacao_discriminada")) is True
        for c in ("regulacao_fixo", "regulacao_iva_23"):
            # o regulacao_iva_23 também serve à parte discriminada da fórmula (G9)
            if sem_reg and booleano(r.get(c)) is True and not (c == "regulacao_iva_23" and discriminada):
                problemas[("aviso", f"{c} sem custo_regulacao_kwh: não faz nada")].append(ln)
        if booleano(r.get("regulacao_discriminada")) is True:
            nome = str(r.get("nome") or "")
            if aba != "Indexados" or tipo != "Indexado quarto-horário" or not any(f in nome for f in FORMULAS_COM_ERS):
                problemas[("aviso", "regulacao_discriminada só serve nos indexados quarto-horários com o ERC na fórmula "
                                    f"({', '.join(FORMULAS_COM_ERS)}): aqui não faz nada")].append(ln)
        if tipo and tipo not in TIPOS[aba]:
            problemas[("aviso", f"tipo desconhecido: \"{tipo}\"")].append(ln)
        seg = str(r.get("segmento") or "").strip()
        if seg and seg not in SEGMENTOS:
            problemas[("aviso", f"segmento desconhecido: \"{seg}\"")].append(ln)
        for c, conhecidos in (("faturacao", FATURACAO), ("pagamento", PAGAMENTO)):
            if vazio(r.get(c)):
                continue
            estranhos = [p.strip() for p in str(r[c]).split(",") if p.strip() not in conhecidos]
            if estranhos:
                problemas[("aviso", f"{c} com valor desconhecido: \"{', '.join(estranhos)}\"")].append(ln)

    for (nivel, msg), lns in problemas.items():
        getattr(rel, nivel)(aba, f"{msg} — linha(s) {linhas(lns)}")


def chaves(r):
    """(comercializador, nome, opção, potência) de cada opção horária da linha."""
    kva = numero(r.get("potencia_kva"))
    base = (str(r.get("comercializador") or "").strip(), str(r.get("nome") or "").strip().lower())
    return [base + (p.lower(), round(kva, 2) if kva is not None else None) for p in opcoes_da_linha(r)]


def ver_duplicados(regs_por_aba, rel):
    """A mesma (comercializador, nome, opção, potência) duas vezes, na mesma folha ou nas
    duas — também uma linha com várias opções e outra só com uma delas."""
    vistos = defaultdict(list)
    for aba, regs in regs_por_aba.items():
        for ln, r in regs:
            for k in set(chaves(r)):
                if all(k) and k[3] is not None:
                    vistos[k].append((aba, ln, r))
    # Um erro por tarifário: copiar um tarifário inteiro repete todas as opções e potências, e o
    # GitHub só mostra as 10 primeiras anotações (com uma por linha, o resto ficava escondido)
    repetidos = defaultdict(list)
    for k, ocorr in vistos.items():
        # Com datas de oferta que não se sobrepõem são versões diferentes (os preços de hoje e os que entram
        # noutro dia): os simuladores só mostram uma de cada vez. Só se repete o que está em vigor ao mesmo tempo
        js = [janela_oferta(r) for _, _, r in ocorr]
        juntos = [o for i, o in enumerate(ocorr) if any(sobrepoem(js[i], js[j]) for j in range(len(ocorr)) if j != i)]
        if len(juntos) > 1:
            repetidos[k[:2]].append((k, juntos))
    for casos in repetidos.values():
        casos.sort(key=lambda kc: [ln for _, ln, _ in kc[1]])
        exemplos = []
        for k, ocorr in casos[:3]:
            r = ocorr[0][2]
            opcao = next((p for p in opcoes_da_linha(r) if p.lower() == k[2]), k[2])
            exemplos.append(f"{opcao} · {fmt(k[3])} kVA: " + ", ".join(f"{aba} linha {ln}" for aba, ln, _ in ocorr))
        resto = f" (+{len(casos) - 3})" if len(casos) > 3 else ""
        segmentos = {str(r.get("segmento") or "").strip() for _, ocorr in casos for _, _, r in ocorr}
        dica = (" — é o mesmo nome em segmentos diferentes: dê outro nome a um deles (ex.: «… · Empresarial»), "
                "porque o simulador distingue os tarifários pelo comercializador + nome") if len(segmentos) > 1 else ""
        if not dica and len({janela_oferta(r) for _, ocorr in casos for _, _, r in ocorr}) > 1:
            dica = (" — as datas de oferta (oferta_desde / oferta_ate) sobrepõem-se: para preços novos, a versão nova "
                    "tem de começar depois de a antiga acabar")
        primeiro = casos[0][1][0]
        rel.erro(primeiro[0], f"linha repetida ({primeiro[2]['nome']}, {len(casos)} vez(es)): "
                              f"{'; '.join(exemplos)}{resto}{dica}")


# Colunas que não contam para comparar o diário com o semanal (texto descritivo)
IGNORAR_DIARIO_SEMANAL = {"opcao_horaria_e_ciclo", "formula_calculo"}


def ver_diario_semanal(aba, regs, rel):
    """O ciclo diário e o semanal em linhas separadas, com valores diferentes. O preço é o
    mesmo nos dois em todos os comercializadores de hoje (nos indexados a energia vem da
    fórmula, com o OMIE de cada ciclo, e não da BD): uma diferença é quase sempre gralha.
    É aviso e não erro, para não bloquear se um dia algum cobrar mesmo diferente."""
    grupos = defaultdict(dict)  # (comercializador, nome, potência, família) → {ciclo: (linha, registo)}
    for ln, r in regs:
        partes = opcoes_da_linha(r)
        if len(partes) != 1:
            continue  # numa linha com as duas opções os preços são os mesmos por construção
        m = re.fullmatch(r"(.+) - Ciclo (Diário|Semanal)", partes[0])
        if not m:
            continue
        kva = numero(r.get("potencia_kva"))
        # (o nome com as datas de oferta: cada versão compara-se consigo própria)
        k = (str(r.get("comercializador") or "").strip(), str(r.get("nome") or "").strip() + rotulo_janela(janela_oferta(r)),
             round(kva, 2) if kva is not None else None, m.group(1))
        grupos[k][m.group(2)] = (ln, r)
    juntos = defaultdict(list)  # (nome, família, colunas) → [(potência, linha D, linha S)]
    for (_, nome, kva, familia), ciclos in grupos.items():
        if len(ciclos) < 2:
            continue
        (ln_d, rd), (ln_s, rs) = ciclos["Diário"], ciclos["Semanal"]
        cols = tuple(c for c in rd if c not in IGNORAR_DIARIO_SEMANAL
                     and normalizar(rd.get(c)) != normalizar(rs.get(c)))
        if cols:
            juntos[(nome, familia, cols)].append((kva, ln_d, ln_s))
    for (nome, familia, cols), casos in juntos.items():
        casos.sort()
        onde = "; ".join(f"{fmt(kva)} kVA (linhas {d} e {s})" for kva, d, s in casos[:6])
        resto = f" (+{len(casos) - 6})" if len(casos) > 6 else ""
        rel.aviso(aba, f"{nome} · {familia}: o ciclo diário e o semanal têm {', '.join(cols)} diferente "
                       f"em {onde}{resto} — se for gralha, corrija; se o preço for o mesmo, pode juntar "
                       f"as duas linhas numa só (\"{familia} - Ciclo Diário, {familia} - Ciclo Semanal\")")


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


def por_tarifario(regs):
    """{(comercializador, nome): [(linha, registo), …]}, pela ordem do xlsx.

    As linhas do mesmo tarifário com datas de oferta diferentes (oferta_desde / oferta_ate) são versões
    diferentes — os preços de hoje e os que entram noutro dia — e vão em grupos separados, com as datas
    no nome ("Nome (oferta de 01/01/2027)"): a coerência e o arrasto comparam cada versão consigo própria."""
    grupos = defaultdict(list)
    for ln, r in regs:
        if not vazio(r.get("nome")):
            nome = str(r["nome"]).strip() + rotulo_janela(janela_oferta(r))
            grupos[(str(r.get("comercializador") or "").strip(), nome)].append((ln, r))
    return grupos


def ver_janelas_oferta(aba, regs, rel):
    """Linhas do mesmo tarifário com datas de oferta diferentes que se sobrepõem: é uma cópia mal feita (umas
    linhas com a data e outras sem). Para preços novos, a versão nova começa depois de a antiga acabar."""
    janelas = defaultdict(lambda: defaultdict(list))  # (comercializador, nome) → {janela: [linhas]}
    for ln, r in regs:
        if not vazio(r.get("nome")):
            janelas[(str(r.get("comercializador") or "").strip(), str(r["nome"]).strip())][janela_oferta(r)].append(ln)
    for (_, nome), por_janela in janelas.items():
        js = list(por_janela)
        if any(sobrepoem(a, b) for i, a in enumerate(js) for b in js[i + 1:]):
            partes = "; ".join(f"{rotulo_janela(j).strip(' ()') or 'sem datas'}: linha(s) {linhas(lns)}" for j, lns in por_janela.items())
            rel.aviso(aba, f"{nome}: datas de oferta diferentes que se sobrepõem ({partes}) — ponha as mesmas em "
                           f"todas as linhas; para preços novos, a versão nova começa depois de a antiga acabar")


def ver_arrasto(aba, regs, rel):
    """Uma coluna de meses que sobe de 1 em 1 em 3 ou mais linhas seguidas do mesmo tarifário: é o
    Excel a somar 1 quando se puxa a célula (ex.: fidelizacao_meses 12, 13, 14 … 34). Nunca é de
    propósito — os meses são do tarifário, não da potência. Devolve {(tarifário, coluna)} assinalados,
    para o ver_coerencia não repetir o mesmo caso como aviso."""
    assinalados = set()
    for chave, lrs in por_tarifario(regs).items():
        for c in MESES:
            if c not in lrs[0][1]:
                continue
            seq = [(ln, numero(r.get(c))) for ln, r in lrs]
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
                                  f"é o Excel a somar 1 ao puxar a célula; ponha o mesmo valor em todas "
                                  f"(copiar e colar, ou Ctrl ao puxar)")
                    assinalados.add((chave, c))
                i = j + 1
    return assinalados


def ver_condicao_pelo_nome(aba, regs, rel):
    """Ofertas que o nome diz serem para clientes de um parceiro e sem condicao_adesao."""
    for (_, nome), lrs in por_tarifario(regs).items():
        if "condicao_adesao" not in lrs[0][1]:
            return
        padrao = next((p for p in PADROES_CONDICAO if re.search(p, nome, re.IGNORECASE)), None)
        if padrao and all(vazio(r.get("condicao_adesao")) for _, r in lrs):
            rel.aviso(aba, f"{nome}: o nome indica uma oferta condicionada ({re.search(padrao, nome, re.IGNORECASE).group(0)}), "
                           f"mas condicao_adesao está vazia — sem ela não leva o selo 🔑 nem sai com o filtro "
                           f"\"Ocultar ofertas condicionadas\"")


def ver_coerencia(aba, regs, rel, ignorar=frozenset()):
    """Colunas que têm de ser iguais em todas as linhas de um tarifário."""
    for nivel, colunas in (("erro", CONSTANTES_NO_TARIFARIO), ("aviso", QUASE_CONSTANTES_NO_TARIFARIO)):
        for chave, lrs in por_tarifario(regs).items():
            nome = chave[1]
            for c in colunas:
                if c not in lrs[0][1] or (chave, c) in ignorar:
                    continue
                valores = Counter(normalizar(r[c]) for _, r in lrs)
                if len(valores) < 2:
                    continue
                maioria, n_maioria = valores.most_common(1)[0]
                diferentes = [(ln, normalizar(r[c])) for ln, r in lrs if normalizar(r[c]) != maioria]
                exemplos = "; ".join(f"linha {ln} = {fmt(v)}" for ln, v in diferentes[:6])
                resto = f" (+{len(diferentes) - 6})" if len(diferentes) > 6 else ""
                getattr(rel, nivel)(aba, f"{nome}: {c} = {fmt(maioria)} em {n_maioria} linha(s), "
                                         f"mas {exemplos}{resto}")


def ver_cadeias(regs_por_aba, rel):
    """nome_pos_promo tem de apontar para uma linha que exista (como o encontrarLinhaPorNome)."""
    indice = {k for regs in regs_por_aba.values() for _, r in regs for k in chaves(r)}
    quebradas = defaultdict(list)
    sem_meses = defaultdict(list)
    for aba, regs in regs_por_aba.items():
        for ln, r in regs:
            prox = r.get("nome_pos_promo")
            if vazio(prox):
                continue
            prox = str(prox).strip()
            # a fase seguinte tem de existir em cada opção horária desta linha
            if any((k[0], prox.lower(), k[2], k[3]) not in indice for k in chaves(r)):
                quebradas[(aba, str(r["nome"]).strip(), prox)].append(ln)
            if numero(r.get("meses_promo")) is None:
                sem_meses[(aba, str(r["nome"]).strip())].append(ln)
    for (aba, nome, prox), lns in quebradas.items():
        rel.erro(aba, f"{nome}: nome_pos_promo \"{prox}\" não existe com a mesma potência e opção "
                      f"— linha(s) {linhas(lns)}")
    for (aba, nome), lns in sem_meses.items():
        rel.erro(aba, f"{nome}: nome_pos_promo preenchido sem meses_promo — linha(s) {linhas(lns)}")


def data_tar_seguinte(v):
    """As datas das linhas TAR_Seguinte_*, como o dataConstante() do regras_tar.js: MM/DD/AAAA, AAAA-MM-DD, data ou
    número de série do Excel. date, ou None."""
    if vazio(v):
        return None
    if isinstance(v, (datetime, pd.Timestamp, date)) or numero(v) is not None:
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


def dia_trocado(v):
    """A data lida como MM/DD não cai no dia 1 e lida ao contrário (DD/MM) cai: quase de certeza o dia e o mês
    trocados (as alterações das TAR são ao dia 1; as datas dos tarifários escrevem-se DD/MM). date da leitura
    DD/MM, ou None."""
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", str(v).strip())
    if not m:
        return None
    mes, dia, ano = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if dia != 1 and mes == 1 and dia <= 12:
        return date(ano, dia, 1)
    return None


def ler_tar_seguinte(df):
    """(data da alteração, {constante: (valor atual, valor seguinte)}) das Constantes; a data é None se não houver.
    Contam só os números, como no regras_tar.js (lerConstantes)."""
    em_vigor, tar = None, {}
    for r in [] if df is None else df.to_dict("records"):
        if vazio(r.get("constante")):
            continue
        nome = str(r["constante"]).strip()
        if nome == "TAR_Seguinte_Em_Vigor":
            em_vigor = data_tar_seguinte(r.get("valor_unitário"))
        elif numero(r.get(COL_SEGUINTE)) is not None:
            tar[nome] = (numero(r.get("valor_unitário")), numero(r.get(COL_SEGUINTE)))
    return em_vigor, tar


def passagem_pendente(df, hoje=None):
    """Passada a data da alteração, a coluna valor_seguinte ainda tem valores? (data, dias desde a data, [constantes])
    ou None. É o que o transicao_tar.py resolve: passa-os para valor_unitário e esvazia a coluna e as linhas
    TAR_Seguinte_*."""
    hoje = hoje or HOJE
    em_vigor, tar = ler_tar_seguinte(df)
    if not em_vigor or not tar or hoje < em_vigor:
        return None
    return em_vigor, (hoje - em_vigor).days, list(tar)


def precos_com_tar(r):
    """{coluna do preço: constante da TAR que está lá dentro} de uma linha (a chaveTarEnergia do regras_tar.js)."""
    kva = numero(r.get("potencia_kva")) or 0
    res = {}
    if booleano(r.get("tar_incluida_potencia")):
        res["preco_potencia_dia"] = f"TAR_Potencia {kva:g}"
    if booleano(r.get("tar_incluida_energia")):
        opcao = (opcoes_da_linha(r) or [""])[0]
        tri = "TAR_Energia_Tri_27.6_" if kva > 20.7 else "TAR_Energia_Tri_"
        if opcao == "Simples":
            res["preco_energia_simples"] = "TAR_Energia_Simples"
        elif opcao.startswith("Bi"):
            res.update(preco_energia_fora_vazio="TAR_Energia_Bi_ForaVazio", preco_energia_vazio_bi="TAR_Energia_Bi_Vazio")
        elif opcao.startswith("Tri"):
            res.update(preco_energia_ponta=tri + "Ponta", preco_energia_cheias=tri + "Cheias",
                       preco_energia_vazio_tri=tri + "Vazio")
    return res


def ver_regra_tar(aba, regs, constantes, rel):
    """A coluna regra_tar_seguinte. Uma regra mal escrita não dá erro em lado nenhum: o regras_tar.js usa a regra por
    omissão e, numa linha que já começa na data da alteração, mostra "Preço confirmado". Nessas linhas o preço já vem
    feito e a regra só escolhe a etiqueta, por isso confere-se com o da linha que acaba na véspera: com repercute_tar
    tem de mudar, e nunca mais do que a TAR (menos, se ela entrar antes de um desconto em %); com mantem_final, nada.
    Com preco_publicado falta ver o contrário: a linha que não começa nessa data, não acaba antes dela nem tem a versão
    nova noutra linha. Só avisa: como erro, travava a exportação dos CSVs (com o OMIE do dia) por causa de uma data."""
    em_vigor, tar = ler_tar_seguinte(constantes)
    tse = abs(tar["Financiamento_TSE"][1] - (tar["Financiamento_TSE"][0] or 0)) if "Financiamento_TSE" in tar else 0
    problemas = defaultdict(list)
    acabam = defaultdict(list)  # chave → [(oferta_ate, linha, registo)]
    for ln, r in regs:
        ate = janela_oferta(r)[1]
        for k in chaves(r) if ate else ():
            acabam[k].append((ate, ln, r))
    publicadas = {k for _, r in regs if em_vigor and (janela_oferta(r)[0] or date.min) >= em_vigor for k in chaves(r)}

    for ln, r in regs:
        regra = "" if vazio(r.get("regra_tar_seguinte")) else str(r["regra_tar_seguinte"]).strip().lower()
        desde, acaba = janela_oferta(r)
        preco_feito = bool(em_vigor and desde and desde >= em_vigor)
        if regra and regra not in REGRAS_TAR:
            efeito = "mostraria \"Preço confirmado\"" if preco_feito else "usaria a regra por omissão"
            problemas[("erro", f"regra_tar_seguinte desconhecida: \"{r['regra_tar_seguinte']}\" (aceita "
                               f"{', '.join(sorted(REGRAS_TAR))}; o simulador {efeito})")].append(ln)
        if regra == "preco_publicado" and em_vigor and tar and not preco_feito \
                and not (acaba and acaba < max(em_vigor, HOJE)) and not publicadas.issuperset(chaves(r)):
            falta = ("sem oferta_desde" if vazio(r.get("oferta_desde")) else
                     f"com oferta_desde a {desde:%d/%m/%Y}" if desde else "com uma oferta_desde que não é data")
            problemas[("aviso", f"{str(r.get('comercializador') or '').strip()}: preco_publicado {falta} — para o simulador "
                                f"ainda é o preço antigo: aplica-lhe a diferença das TAR e mostra \"Estimativa\". A linha do "
                                f"preço novo tem de ter oferta_desde = {em_vigor:%d/%m/%Y}")].append(ln)
        if not preco_feito or regra not in ("repercute_tar", "mantem_final"):
            continue
        antes = [a for k in chaves(r) for a in acabam.get(k, ()) if a[0] < desde]
        if not antes:
            continue
        ate, _, antiga = max(antes, key=lambda a: a[:2])
        mudou = []  # (coluna, quanto mudou o preço, quanto muda a TAR, folga)
        for c, k in precos_com_tar(r).items():
            a, b = numero(antiga.get(c)), numero(r.get(c))
            if a is None or b is None or k not in tar or tar[k][0] is None:
                continue
            com_tse = c != "preco_potencia_dia" and booleano(r.get("financiamento_tse_incluido"))
            mudou.append((c, b - a, tar[k][1] - tar[k][0], FOLGA_TAR + (tse if com_tse else 0)))
        if regra == "repercute_tar" and any(abs(dt) > FOLGA_TAR for _, _, dt, _ in mudou) \
                and all(abs(d) < 1e-9 for _, d, _, _ in mudou):
            problemas[("erro", f"repercute_tar com os preços da linha que acaba a {ate:%d/%m/%Y}: nas linhas a partir de "
                               f"{em_vigor:%d/%m/%Y} o simulador já não soma a diferença das TAR — escreva o preço com ela "
                               f"(ou mantem_final, se o preço se mantém)")].append(ln)
            continue
        fora = [c for c, d, dt, folga in mudou
                if not min(0, dt if regra == "repercute_tar" else 0) - folga <= d
                <= max(0, dt if regra == "repercute_tar" else 0) + folga]
        if fora:
            problemas[("aviso", f"{regra}, mas {', '.join(fora)} não {'mudou' if len(fora) == 1 else 'mudaram'} como a "
                                f"regra diz, face à linha que acaba a {ate:%d/%m/%Y}: se já é o preço do comercializador, "
                                f"escreva preco_publicado")].append(ln)

    for (nivel, msg), lns in problemas.items():
        getattr(rel, nivel)(aba, f"{msg} — linha(s) {linhas(lns)}")


def ver_tar_seguinte(valores, seguintes, tem_coluna, rel):
    """As linhas TAR_Seguinte_* e a coluna valor_seguinte (ver DATAS_TAR_SEGUINTE). Nada disto bloqueia a
    publicação, salvo um valor_seguinte que não é número (a vista "A partir de …" ficava com o valor de hoje)."""
    aba = "Constantes"
    datas = {}
    for nome in DATAS_TAR_SEGUINTE:
        if nome not in valores or vazio(valores[nome][1]):
            continue
        ln, v = valores[nome]
        d = data_tar_seguinte(v)
        if d is None:
            rel.aviso(aba, f"{nome} (linha {ln}) não é uma data MM/DD/AAAA: \"{fmt(v)}\" — o seletor das TAR não liga")
            continue
        datas[nome] = d
        trocada = dia_trocado(v)
        if trocada:
            rel.aviso(aba, f"{nome} (linha {ln}) = \"{v}\" lê-se MM/DD: {d:%d/%m/%Y} — se queria {trocada:%d/%m/%Y}, "
                           f"escreva {trocada:%m/%d/%Y} (nas Constantes as datas são MM/DD/AAAA)")
    em_vigor, desde = datas.get("TAR_Seguinte_Em_Vigor"), datas.get("TAR_Seguinte_Mostrar_Desde")
    if em_vigor and desde and desde > em_vigor:
        rel.aviso(aba, f"TAR_Seguinte_Mostrar_Desde ({desde:%d/%m/%Y}) depois de TAR_Seguinte_Em_Vigor "
                       f"({em_vigor:%d/%m/%Y}): o seletor nunca aparece")
    if K_FORCAR in valores and not vazio(valores[K_FORCAR][1]) and booleano(valores[K_FORCAR][1]) is None:
        ln, v = valores[K_FORCAR]
        rel.aviso(aba, f"{K_FORCAR} (linha {ln}) = \"{fmt(v)}\": só 1 (ou TRUE) mostra o seletor antes do dia")

    if not tem_coluna:
        return
    com = []
    for nome, (ln, vs) in seguintes.items():
        if vazio(vs):
            continue
        n = numero(vs)
        if n is None:
            rel.erro(aba, f"{nome} (linha {ln}): valor_seguinte não é um número: \"{fmt(vs)}\" (o simulador ignora-o e "
                          f"a vista \"A partir de …\" fica com o valor de hoje)")
            continue
        com.append(nome)
        atual = numero(valores.get(nome, (None, None))[1])
        if atual and atual > 0 and n > 0 and max(n / atual, atual / n) > FATOR_SEGUINTE:
            rel.aviso(aba, f"{nome} (linha {ln}): valor_seguinte {fmt(n)} é {n / atual:.2g}× o atual ({fmt(atual)}) — "
                           f"vírgula no sítio errado?")
    if com and not em_vigor:
        rel.aviso(aba, f"valor_seguinte preenchido ({', '.join(com[:5])}{'…' if len(com) > 5 else ''}) sem "
                       f"TAR_Seguinte_Em_Vigor: não faz nada")
    if com and em_vigor and em_vigor <= HOJE:
        limite = em_vigor + timedelta(days=DIAS_ATE_ALARME_PASSAGEM)
        rel.aviso(aba, f"TAR_Seguinte_Em_Vigor ({em_vigor:%d/%m/%Y}) já passou e a coluna valor_seguinte ainda tem "
                       f"{len(com)} valor(es): falta a passagem (transicao_tar.py, primeiro em ensaio e depois com "
                       f"--gravar)" + (f" — o lembrete do workflow chumba a partir de {limite:%d/%m/%Y}"
                                       if HOJE < limite else ""))


def ver_constantes(df, rel):
    aba = "Constantes"
    valores = {}
    seguintes = {}
    contagem = Counter()
    for i, r in enumerate(df.to_dict("records")):
        nome = r.get("constante")
        if vazio(nome):
            continue
        nome = str(nome).strip()
        contagem[nome] += 1
        valores[nome] = (i + 2, r.get("valor_unitário"))
        seguintes[nome] = (i + 2, r.get(COL_SEGUINTE))

    for nome, n in contagem.items():
        if n > 1:
            rel.erro(aba, f"constante repetida {n} vezes: {nome}")

    for nome in CONSTANTES_USADAS:
        if nome not in valores:
            rel.erro(aba, f"constante usada pelo simulador em falta: {nome} (valeria 0)")
        elif numero(valores[nome][1]) is None:
            ln, v = valores[nome]
            rel.erro(aba, f"{nome} (linha {ln}) não é um número: \"{fmt(v)}\" (valeria 0)")

    for nome, obrigatoria in DATAS_CONSTANTES.items():
        if nome not in valores or vazio(valores[nome][1]):
            if obrigatoria:
                rel.erro(aba, f"{nome} em falta")
        elif data_mdy(valores[nome][1]) is None:
            ln, v = valores[nome]
            rel.erro(aba, f"{nome} (linha {ln}) não é uma data MM/DD/AAAA: \"{fmt(v)}\"")

    ver_tar_seguinte(valores, seguintes, COL_SEGUINTE in df.columns, rel)

    for nome, (ln, v) in valores.items():
        if nome in CONSTANTES_USADAS or nome in DATAS_CONSTANTES or nome in DATAS_TAR_SEGUINTE or nome == K_FORCAR:
            continue
        if not vazio(v) and numero(v) is None:
            rel.aviso(aba, f"{nome} (linha {ln}) não é um número: \"{fmt(v)}\"")


def ver_tabela_ano(ano, df, rel, aba, base=False, fechado=False):
    """Uma base (base=True) ou um ficheiro publicado de um ano da OMIE_PERDAS_CICLOS.
    As linhas contam como no ficheiro: a 1.ª linha de dados é a 2."""
    colunas = opc.COLUNAS_BASE if base else opc.COLUNAS_ANO
    faltam = [c for c in colunas if c not in df.columns]
    if faltam:
        rel.erro(aba, f"coluna(s) em falta: {', '.join(faltam)}")
        return
    if df.empty:
        rel.erro(aba, "ficheiro sem linhas")
        return
    ln = lambda idx: linhas([i + 2 for i in idx])

    # Calendário: todos os dias do ano, cada um num bloco seguido, com 96 quartos
    # de hora (92 e 100 nos dias em que o relógio muda)
    dia = pd.to_datetime(df["Data"], format="%m/%d/%Y", errors="coerce")
    maus = df.index[dia.isna()]
    if len(maus):
        rel.erro(aba, f"Data que não é MM/DD/AAAA — linha(s) {ln(maus)}")
        return
    fora = df.index[dia.dt.year != ano]
    if len(fora):
        rel.erro(aba, f"datas fora de {ano} — linha(s) {ln(fora)}")
        return
    if not dia.is_monotonic_increasing:
        rel.erro(aba, "os dias não estão por ordem (cada dia tem de estar num bloco seguido)")
    contagem = dia.dt.date.value_counts()
    todos = [date(ano, 1, 1) + timedelta(days=i) for i in range((date(ano + 1, 1, 1) - date(ano, 1, 1)).days)]
    em_falta = [d for d in todos if d not in contagem.index]
    if em_falta:
        rel.erro(aba, f"{len(em_falta)} dia(s) em falta: " + ", ".join(d.strftime("%d/%m") for d in em_falta[:8])
                 + (" …" if len(em_falta) > 8 else ""))
    errados = [(d, n, opc.quartos_do_dia(d)) for d, n in sorted(contagem.items()) if n != opc.quartos_do_dia(d)]
    if errados:
        rel.erro(aba, f"{len(errados)} dia(s) com o número errado de quartos de hora: "
                 + ", ".join(f"{d.strftime('%d/%m')} tem {n} (devia ter {e})" for d, n, e in errados[:6])
                 + (" …" if len(errados) > 6 else ""))

    maus = df.index[~df["Hora"].fillna("").str.match(opc.RE_HORA)]
    if len(maus):
        exemplos = ", ".join(sorted(set(df.loc[maus[:50], "Hora"].fillna("(vazio)")))[:5])
        rel.erro(aba, f"Hora fora do formato HH:MM de 00:00 a 23:59 ({exemplos}) — os simuladores não "
                      f"encontravam esses quartos de hora — linha(s) {ln(maus)}")

    for c, validos in CICLOS_VALIDOS.items():
        maus = df.index[~df[c].isin(validos)]
        if len(maus):
            rel.erro(aba, f"{c} com valor fora de {sorted(validos)} — linha(s) {ln(maus)}")

    for c in PERFIS:
        nums = pd.to_numeric(df[c], errors="coerce")
        maus = df.index[nums.isna() | (nums < 0)]
        if len(maus):
            rel.erro(aba, f"{c} vazio, negativo ou não numérico — linha(s) {ln(maus)}")
        elif abs(nums.sum() - SOMA_PERFIL) > TOLERANCIA_SOMA:
            rel.erro(aba, f"{c} soma {nums.sum():.6f} no ano (devia somar {SOMA_PERFIL:g})")

    perdas = pd.to_numeric(df["Perdas"], errors="coerce")
    lo, hi = LIMITES_PERDAS
    maus = df.index[perdas.isna() | (perdas < lo) | (perdas > hi)]
    if len(maus):
        rel.erro(aba, f"Perdas vazias ou fora do intervalo plausível [{lo}, {hi}] — linha(s) {ln(maus)}")

    if base:
        return
    # O simulador conta um OMIE em falta como 0 €/MWh. Num ano aberto os futuros
    # cobrem até 31/12, por isso um buraco é sempre um erro.
    omie = pd.to_numeric(df["OMIE"], errors="coerce")
    maus = df.index[omie.isna()]
    if len(maus):
        rel.erro(aba, f"OMIE vazio ou não numérico em {len(maus)} quarto(s) de hora — linha(s) {ln(maus)}")
    erc = pd.to_numeric(df["ERC"], errors="coerce")
    maus = df.index[df["ERC"].notna() & erc.isna()]
    if len(maus):
        rel.erro(aba, f"ERC não numérico — linha(s) {ln(maus)}")
    # Fechado = sem estimativas: o ERC tem de estar todo (a partir do 1.º dia com
    # dados da REN; antes disso fica vazio e os simuladores usam a constante)
    sem_erc = erc.isna() & (dia.dt.date >= opc.ERC_DESDE)
    if fechado and sem_erc.any():
        rel.erro(aba, f"ano fechado com {int(sem_erc.sum())} quarto(s) de hora sem ERC")


def ver_estado_anos(estado, rel, ano_atual=None):
    """Que anos há, quais estão fechados e se cada ano aberto tem a sua base."""
    aba = opc.NOME
    ano_atual = ano_atual or opc.hoje_pt().year
    sem_base = (estado["abertos_manifest"] | estado["publicados"]) - estado["bases"] - estado["fechados"]
    for a in sorted(sem_base):
        rel.erro(aba, f"{a} está aberto mas falta a base ({os.path.basename(opc.caminho_base(a))}): "
                      f"o ano deixava de ser atualizado")
    for a in sorted(estado["fechados_manifest"] - estado["publicados"]):
        rel.erro(aba, f"{a} está fechado no manifest mas o ficheiro {os.path.basename(opc.caminho_ano(a))} não existe")
    for a in estado.get("importar", []):
        if not os.path.exists(opc.caminho_historico(a)):
            rel.erro(aba, f"há base de {a}, mas não há histórico do OMIE desse ano "
                          f"({os.path.basename(opc.caminho_historico(a))}) para o montar")
    if ano_atual not in estado["bases"] | estado["fechados"]:
        rel.aviso(aba, f"não há base de {ano_atual}: os simuladores estimam {ano_atual} a partir do ano anterior")


def ver_janela(pasta_csv, rel):
    """A janela do arranque publicada (csv/OMIE_PERDAS_CICLOS_janela.csv) e as somas das
    perdas do manifest têm de bater com os ficheiros por ano publicados ao lado: é com
    elas que os simuladores fazem as contas ao abrir."""
    aba = opc.NOME_JANELA
    manifest = opc.ler_manifest(pasta_csv)
    if not manifest.get(aba):
        rel.aviso(aba, "não está no manifest: os simuladores abrem com os ficheiros dos anos inteiros (mais devagar)")
        return
    try:
        inicio, fim = (date.fromisoformat(manifest["janela"][k]) for k in ("inicio", "fim"))
        ficheiros = {a: opc.caminho_ano(a, pasta_csv) for a in opc.anos_publicados(pasta_csv)}
        texto, perdas_ano = opc.montar_janela(ficheiros, inicio, fim)
        with open(os.path.join(pasta_csv, f"{aba}.csv"), encoding="utf-8-sig", newline="") as f:
            publicada = f.read()
    except (OSError, KeyError, TypeError, ValueError) as e:
        rel.erro(aba, f"não se consegue verificar: {e}")
        return
    if publicada.splitlines() != texto.splitlines():
        rel.erro(aba, f"não é igual às linhas de {inicio} a {fim} dos ficheiros por ano")
    if manifest.get("perdas_ano") != perdas_ano:
        rel.erro(aba, "as somas das perdas (perdas_ano, no manifest) não são as dos ficheiros por ano")
    if fim < opc.hoje_pt() + timedelta(days=31) and fim < date(max(ficheiros), 12, 31):
        rel.aviso(aba, f"acaba a {fim}: já não cobre o mês com que os simuladores abrem")


# ============================================================
# Entrada
# ============================================================

def ler_abas(caminho):
    """{aba: DataFrame} das três abas; None nas que não existem. Em "_folhas" vão
    os nomes de todas as folhas do xlsx (para avisar da folha OMIE antiga).

    Lido exatamente como o Passo 6 sempre leu (pd.read_excel com as opções por
    omissão), para que os CSVs exportados destes DataFrames não mudem.
    """
    with pd.ExcelFile(caminho) as xl:
        abas = {aba: (xl.parse(aba) if aba in xl.sheet_names else None) for aba in ABAS}
        abas["_folhas"] = list(xl.sheet_names)
    return abas


def validar(abas, anos=None, bases=None, estado=None):
    """abas: o xlsx (ler_abas). anos: {ano: DataFrame} dos ficheiros publicados (ou
    a publicar); bases: {ano: DataFrame} das bases; estado: opc.estado_dos_anos()."""
    rel = Relatorio()
    ok = ver_colunas(abas, rel)

    regs = {aba: linhas_com_dados(ok[aba]) for aba in ABAS_TARIFARIOS if aba in ok}
    for aba, rs in regs.items():
        ver_linhas(aba, rs, rel)
        ver_regra_tar(aba, rs, ok.get("Constantes"), rel)
        ver_coerencia(aba, rs, rel, ignorar=ver_arrasto(aba, rs, rel))
        ver_condicao_pelo_nome(aba, rs, rel)
        ver_diario_semanal(aba, rs, rel)
        ver_janelas_oferta(aba, rs, rel)
    ver_duplicados(regs, rel)
    ver_cadeias(regs, rel)

    if "Constantes" in ok:
        ver_constantes(ok["Constantes"], rel)
    if ABA_OMIE_ANTIGA in abas.get("_folhas", []):
        rel.aviso("xlsx", f"a folha {ABA_OMIE_ANTIGA} já não é usada (os dados vêm de base/ e de csv/): "
                          f"pode deixar de a exportar")

    fechados = estado["fechados"] if estado else set()
    for a, df in sorted((bases or {}).items()):
        ver_tabela_ano(a, df, rel, os.path.basename(opc.caminho_base(a)), base=True)
    for a, df in sorted((anos or {}).items()):
        ver_tabela_ano(a, df, rel, os.path.basename(opc.caminho_ano(a)), fechado=a in fechados)
    if estado:
        ver_estado_anos(estado, rel)
    return rel


def lembrar_passagem(caminho, hoje=None):
    """--passagem: só o lembrete da passagem das TAR (ver DIAS_ATE_ALARME_PASSAGEM). Sai com 1 (a corrida chumba e o
    GitHub manda email) a partir desse dia; antes, só avisa. Não lê as bases nem os anos da OMIE_PERDAS_CICLOS."""
    hoje = hoje or HOJE
    pend = passagem_pendente(ler_abas(caminho).get("Constantes"), hoje)
    if not pend:
        print("Passagem das TAR: nada por fazer.")
        return 0
    em_vigor, dias, com = pend
    limite = em_vigor + timedelta(days=DIAS_ATE_ALARME_PASSAGEM)
    chumba = hoje >= limite
    msg = (f"As TAR novas estão em vigor desde {em_vigor:%d/%m/%Y} (há {dias} dia(s)) e a coluna valor_seguinte das "
           f"Constantes ainda tem {len(com)} valor(es) ({', '.join(com[:4])}{'…' if len(com) > 4 else ''}): falta a "
           f"passagem — transicao_tar.py, primeiro em ensaio e depois com --gravar; a seguir, enviar o xlsx e o "
           f"Tarifarios_Dual.csv. Até lá o simulador funciona, só com os preços novos.")
    if not chumba:
        msg += f" Este lembrete chumba a corrida a partir de {limite:%d/%m/%Y}."
    print(("❌ " if chumba else "⚠️ ") + msg)
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::{'error' if chumba else 'warning'}::{msg}")
        caminho_resumo = os.environ.get("GITHUB_STEP_SUMMARY")
        if caminho_resumo:
            with open(caminho_resumo, "a", encoding="utf-8") as f:
                f.write(f"### Passagem das TAR\n\n{'❌' if chumba else '⚠️'} {msg}\n")
    return 1 if chumba else 0


def main():
    global HOJE
    p = argparse.ArgumentParser(description="Valida a BD do simulador de eletricidade: o xlsx, "
                                            "as bases e os ficheiros por ano da OMIE_PERDAS_CICLOS.")
    p.add_argument("xlsx", nargs="?", default=FICHEIRO_EXCEL, help="por omissão, o xlsx do repositório")
    p.add_argument("--base", default=opc.PASTA_BASE, help="pasta das bases (por omissão, a do repositório)")
    p.add_argument("--csv", default=opc.PASTA_CSV, help="pasta dos ficheiros por ano publicados")
    p.add_argument("--so-avisar", dest="so_avisar", action="store_true",
                   help="reportar tudo mas sair sempre com 0")
    p.add_argument("--passagem", action="store_true",
                   help=f"só o lembrete da passagem das TAR: sai com 1 a partir de {DIAS_ATE_ALARME_PASSAGEM} dias "
                        f"depois da data, se a coluna valor_seguinte ainda tiver valores")
    p.add_argument("--hoje", help=argparse.SUPPRESS)   # AAAA-MM-DD (testes)
    args = p.parse_args()
    if args.hoje:
        HOJE = date.fromisoformat(args.hoje)
    if args.passagem:
        return lembrar_passagem(args.xlsx)

    print(f"validar_tarifarios_eletricidade — {os.path.basename(args.xlsx)}")
    estado = opc.estado_dos_anos(args.csv, args.base)
    bases = {a: opc.ler(opc.caminho_base(a, args.base)) for a in sorted(estado["bases"])}
    anos = {a: opc.ler(opc.caminho_ano(a, args.csv)) for a in sorted(estado["publicados"])}
    print(f"bases: {sorted(bases) or '—'} · anos publicados: {sorted(anos) or '—'} "
          f"(fechados: {sorted(estado['fechados']) or '—'})")
    rel = validar(ler_abas(args.xlsx), anos=anos, bases=bases, estado=estado)
    # A janela do arranque só se confere no GitHub, onde o bot a refaz todos os dias. Noutro computador, a pasta csv é uma
    # cópia com a data em que foi descarregada: o aviso falava dessa cópia, não do que está publicado
    if os.environ.get("GITHUB_ACTIONS") == "true":
        ver_janela(args.csv, rel)
    print(rel.texto())

    if os.environ.get("GITHUB_ACTIONS") == "true":
        rel.anotacoes_github()
        rel.escrever_resumo_github("Validação da BD do simulador de eletricidade")

    return 1 if rel.erros and not args.so_avisar else 0


if __name__ == "__main__":
    sys.exit(main())
