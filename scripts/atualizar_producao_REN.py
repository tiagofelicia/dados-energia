#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
atualizar_producao_REN.py
Atualiza data/producao_dados_atuais.csv com dados da Repartição da Produção
da REN (serviço 1354), a 15 min.

Uso:
  python atualizar_producao_REN.py                  # últimos 14 dias (re-pedidos sempre)
  python atualizar_producao_REN.py --dias 30        # últimos 30 dias
  python atualizar_producao_REN.py --from 2026-01-01 --to 2026-06-03   # backfill custom
  python atualizar_producao_REN.py --ano-completo   # 01/01 do ano corrente até hoje (full refresh)

Comportamento:
  • Modo default (sem args): pede sempre os últimos 14 dias e funde no CSV existente
    (substitui as linhas desses dias). A REN publica correções retroativas em dias
    provisórios, daí re-pedir sempre. Se a última recolha for mais antiga do que isso
    (a REN esteve parada), o pedido recua até ela, para não ficarem dias em falta.
  • Fallback automático para "ano completo" quando o CSV ainda não existe.
  • Fecho do ano: cada linha vai para o ficheiro do seu ano. Na primeira corrida em que a
    REN já traz linhas de 1 de janeiro, o ano que acabou passa inteiro para
    data/producao/historico/producao_historico_AAAA.csv e o CSV atual recomeça no ano
    novo. Nas duas semanas seguintes, as correções da REN aos últimos dias de dezembro
    vão para o histórico.
  • Cada pedido tem retry com exponential backoff (3 tentativas: 2s, 4s, 8s).
  • Timeout de 60s (REN datahub tem latência variável).
  • Última coluna 'data_utc': início do intervalo em UTC ('AAAA-MM-DD HH:MM'). É por
    ela que o ficheiro se ordena: no último domingo de outubro a hora 01:00–02:00 de
    Portugal passa duas vezes e, ordenando pela hora local, as duas passagens ficavam
    intercaladas (aconteceu em 27/10/2024 e 26/10/2025).

Endpoint (a REN tem alternado — não assumir que só existe um):
  • /service/download/csv/{id}                       — o histórico, separador ';'
  • /service/exports/csv?...&country=PT&modelId={id} — separador ','
  Em 28/08/2026 o primeiro passou a 404 e o segundo assumiu; em 01/09/2026 a
  REN reverteu (o primeiro voltou, o segundo passou a 404). Por isso ENDPOINTS_REN
  tenta ambos por ordem, em vez de fixar um. O separador é detetado a partir da
  linha de cabeçalho, pelo que os dois formatos são lidos indistintamente.

Gás Natural (ATENÇÃO):
  O export /service/exports/csv repete o TOTAL de Gás Natural nas duas colunas
  de gás, perdendo a separação Ciclo Combinado / Cogeração (o /download/csv
  traz-na correta — daí ser o preferido em ENDPOINTS_REN). Ver
  corrigir_colunas_gas(): nas linhas afetadas o total fica em
  'Gás Natural - Ciclo Combinado' e 'Gás natural - Cogeração' fica a 0.
  Consequência: --ano-completo apaga a separação real já gravada — para tapar
  buracos, preferir --from/--to apenas sobre os dias em falta.
"""

import argparse
import calendar
import io
import os
import sys
import time
from datetime import date, datetime, timedelta

import pandas as pd
import requests

# --- 1. CONFIGURAÇÕES ---

API_REN_SERVICE_ID = "1354"

# A REN tem alternado entre dois endpoints (ver "Endpoint" no docstring), pelo que
# ambos são tentados por ordem, em vez de se fixar um. O primeiro é o preferido:
# é o único que traz a separação Ciclo Combinado / Cogeração. Só se ele falhar é
# que se recorre ao segundo (que devolve o total do gás repetido nas 2 colunas).
ENDPOINTS_REN = (
    (f"https://datahub.ren.pt/service/download/csv/{API_REN_SERVICE_ID}", {}),
    ("https://datahub.ren.pt/service/exports/csv",
     {"country": "PT", "modelId": API_REN_SERVICE_ID}),
)
# Caminho ancorado no diretório do script (e não no cwd), para funcionar
# tanto quando é corrido a partir da raiz do repositório como de scripts/.
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
OUT_PATH = os.path.join(ROOT_DIR, "data", "producao", "producao_dados_atuais.csv")
# Os anos já terminados, um ficheiro por ano (producao_historico_AAAA.csv)
PASTA_HISTORICO = os.path.join(ROOT_DIR, "data", "producao", "historico")

HEADERS = {
    'Cache-Control': 'no-cache, no-store, must-revalidate',
    'Pragma': 'no-cache',
    'Expires': '0',
}

COL_GAS_CC = 'Gás Natural - Ciclo Combinado'
COL_GAS_COG = 'Gás natural - Cogeração'

FUSO_PT = 'Europe/Lisbon'


# --- 2. BUSCA NA API ---

def ler_csv_ren(texto):
    """
    Lê o CSV da REN (2 linhas de metadados antes da linha de nomes de colunas).
    Deteta o separador a partir do cabeçalho: o export novo usa ',', o antigo ';'.
    """
    linhas = texto.splitlines()
    cabecalho = linhas[2] if len(linhas) > 2 else ''
    sep = ';' if cabecalho.count(';') > cabecalho.count(',') else ','
    return pd.read_csv(io.StringIO(texto), sep=sep, skiprows=2, engine='python')


def corrigir_colunas_gas(df):
    """
    O export novo (/service/exports/csv, modelId 1354) devolve o TOTAL de Gás
    Natural repetido nas DUAS colunas de gás — a separação Ciclo Combinado /
    Cogeração deixou de vir na série a 15 min (o resumo diário, modelId 1363,
    ainda a traz). Como gerar_records_producao.py soma as duas colunas para
    obter 'Gás Natural', deixá-las repetidas duplicaria o gás.

    Mantém-se o total em COL_GAS_CC e zera-se COL_GAS_COG, preservando a
    invariante  COL_GAS_CC + COL_GAS_COG == Gás Natural total.

    A deteção é feita LINHA A LINHA (e não ao lote todo) para o caso de a REN
    corrigir o export a meio de um intervalo pedido: nesse dia de transição
    convivem linhas duplicadas e linhas já corretas, e só as primeiras devem
    ser mexidas. Exige-se valor > 0 porque nas linhas em que as duas parcelas
    são genuinamente 0 a igualdade não significa duplicação (acontece em 53 das
    22 940 linhas recolhidas pelo endpoint antigo — todas com ambas a 0; com
    valor > 0 a igualdade nunca ocorreu). Quando a REN corrigir o export, as
    colunas voltam a vir diferentes e esta função deixa de tocar em nada.
    """
    if COL_GAS_CC not in df.columns or COL_GAS_COG not in df.columns:
        print(f"  [!] ATENÇÃO: colunas de gás não encontradas no export da REN "
              f"(esperadas '{COL_GAS_CC}' e '{COL_GAS_COG}'); "
              f"recebidas: {list(df.columns)}", file=sys.stderr)
        return df
    cc = pd.to_numeric(df[COL_GAS_CC], errors='coerce')
    cog = pd.to_numeric(df[COL_GAS_COG], errors='coerce')
    duplicadas = cc.notna() & (cc == cog) & (cc > 0)
    if duplicadas.any():
        print(f"  [!] REN devolve o total de Gás Natural repetido em '{COL_GAS_CC}' e "
              f"'{COL_GAS_COG}' em {int(duplicadas.sum())}/{len(df)} linhas; "
              f"total mantido em '{COL_GAS_CC}', '{COL_GAS_COG}' zerada nessas linhas.")
        df.loc[duplicadas, COL_GAS_COG] = 0.0
    return df


def buscar_dados_ren(data_inicio, data_fim, max_tentativas=3, timeout=60):
    """
    Busca dados de Repartição da Produção da REN para um intervalo.
    Tenta os endpoints de ENDPOINTS_REN por ordem; o backoff só entra quando
    NENHUM deles responde, para que um endpoint desligado (404) passe logo ao
    seguinte em vez de gastar as esperas de 2s/4s/8s.
    Retorna DataFrame ou None em caso de falha (após retries).
    """
    print(f"Buscando dados da REN de {data_inicio} a {data_fim}...")
    params_base = {
        "startDateString": data_inicio,
        "endDateString": data_fim,
        "culture": "pt-PT",
    }
    ultimo_erro = None
    for tentativa in range(1, max_tentativas + 1):
        for url, params_extra in ENDPOINTS_REN:
            try:
                response = requests.get(url, params={**params_base, **params_extra},
                                        headers=HEADERS, timeout=timeout)
                response.raise_for_status()
                response_text = response.content.decode('utf-8-sig')
                df = ler_csv_ren(response_text)
                df['datetime'] = pd.to_datetime(df['Data e Hora'], format='%Y-%m-%d %H:%M:%S')
                df = corrigir_colunas_gas(df)
                print(f"  [OK] {len(df)} linhas carregadas de {url} (sem cache).")
                return df
            except Exception as e:
                ultimo_erro = e
                print(f"  [!] {url} falhou ({type(e).__name__}: {e})", file=sys.stderr)
        if tentativa < max_tentativas:
            espera = 2 ** tentativa  # 2s, 4s, 8s
            print(f"  [!] tentativa {tentativa}/{max_tentativas}: nenhum endpoint respondeu; "
                  f"a tentar de novo em {espera}s...", file=sys.stderr)
            time.sleep(espera)
        else:
            print(f"  [ERR] {max_tentativas} tentativas falharam em todos os endpoints: {ultimo_erro}", file=sys.stderr)
    return None


# --- 3. TRANSFORMAÇÃO ---

def instantes_utc(hora_local):
    """
    Converte a hora de Portugal (sem fuso) no instante em UTC.

    Na hora que se repete em outubro, a 1.ª ocorrência é a de verão (UTC+1) e a 2.ª a de
    inverno (UTC+0). Por isso as linhas têm de vir pela ordem em que aconteceram, como vêm
    da REN. Uma hora inexistente (a que salta em março) dá NaT.
    """
    primeira = (hora_local.groupby(hora_local).cumcount() == 0).to_numpy()
    return hora_local.dt.tz_localize(FUSO_PT, ambiguous=primeira,
                                     nonexistent='NaT').dt.tz_convert('UTC')


def data_utc_das_etiquetas(df):
    """
    data_utc das linhas gravadas antes de esta coluna existir, a partir do 'dia' e do
    início do 'intervalo', pela ordem do ficheiro. Só serve para dias sem hora repetida:
    os do último domingo de outubro vêm sempre da REN, que os re-pede durante 14 dias.
    """
    hora_local = pd.to_datetime(df['dia'] + ' ' + df['intervalo'].astype(str).str[1:6],
                                format='%d/%m/%Y %H:%M', errors='coerce')
    return instantes_utc(hora_local).dt.strftime('%Y-%m-%d %H:%M')


def transformar_dados(df_ren):
    """
    Transforma o DataFrame da REN para o formato esperado:
    cria as colunas 'dia', 'hora' e 'intervalo' e, no fim, 'data_utc'.
    """
    if df_ren is None or 'datetime' not in df_ren.columns:
        print("DataFrame de entrada inválido. Transformação cancelada.")
        return None

    print("Transformando para o formato OMIE-compatível...")
    df = df_ren.copy()
    df['dia'] = df['datetime'].dt.strftime('%d/%m/%Y')

    hora_inicio_str = df['datetime'].dt.strftime('%H:%M')
    datetime_fim = df['datetime'] + pd.Timedelta(minutes=15)
    hora_fim_str = datetime_fim.dt.strftime('%H:%M')

    df['intervalo'] = '[' + hora_inicio_str + '-' + hora_fim_str + '['
    # 'hora' é o fim do intervalo; '00:00' representa-se como '23:59'
    df['hora'] = hora_fim_str.replace('00:00', '23:59')
    df['data_utc'] = instantes_utc(df['datetime']).dt.strftime('%Y-%m-%d %H:%M')

    cols_remover = ['Data e Hora', 'datetime']
    cols_dados = [c for c in df.columns if c not in cols_remover]
    cols_finais = ['dia', 'hora', 'intervalo'] + \
                  [c for c in cols_dados if c not in ['dia', 'hora', 'intervalo', 'data_utc']] + \
                  ['data_utc']
    return df[cols_finais]


# --- 4. MERGE COM CSV EXISTENTE ---

def carregar_csv_existente():
    """Carrega o CSV existente como DataFrame. Retorna None se não existir/falhar."""
    if not os.path.exists(OUT_PATH):
        return None
    try:
        return pd.read_csv(OUT_PATH, encoding='utf-8-sig')
    except Exception as e:
        print(f"  [!] Erro a ler {OUT_PATH}: {e}", file=sys.stderr)
        return None


def fundir(df_existente, df_novo):
    """
    Funde df_novo no df_existente e devolve o resultado:
      - Remove de df_existente as linhas cujos 'dia' aparecem em df_novo
      - Anexa df_novo
      - Ordena cronologicamente por data_utc
    """
    if df_existente is None or df_existente.empty:
        final = df_novo.copy()
    else:
        dias_novos = set(df_novo['dia'].unique())
        df_keep = df_existente[~df_existente['dia'].isin(dias_novos)].copy()
        if 'data_utc' not in df_keep.columns:
            print("  [i] CSV sem a coluna data_utc: calculada a partir do dia e do intervalo.")
            df_keep['data_utc'] = data_utc_das_etiquetas(df_keep)
            repetidos = sorted(set(df_keep.loc[df_keep.duplicated(['dia', 'intervalo']), 'dia']))
            if repetidos:
                print(f"  [!] ATENÇÃO: hora repetida em {', '.join(repetidos)} calculada pela ordem do "
                      f"ficheiro, que pode estar errada; re-pedir esses dias com --from/--to.",
                      file=sys.stderr)
        final = pd.concat([df_keep, df_novo], ignore_index=True)

    # Ordenação cronológica pelo instante em UTC: a hora de Portugal repete-se em outubro e,
    # ordenando por ela, as duas passagens pela hora 01:00 ficavam intercaladas. O texto
    # 'AAAA-MM-DD HH:MM' ordena-se como a data.
    final = final.dropna(subset=['data_utc']).sort_values('data_utc', kind='stable').reset_index(drop=True)
    return final[[c for c in final.columns if c != 'data_utc'] + ['data_utc']]


def arquivar_ano(ano, df_ano):
    """
    Junta as linhas de um ano já terminado ao seu ficheiro do histórico, com a mesma regra
    do CSV atual: os dias que vêm agora substituem os que lá estavam. Cria o ficheiro se
    ainda não existir e só o reescreve se alguma coisa mudou.
    """
    caminho = os.path.join(PASTA_HISTORICO, f"producao_historico_{ano}.csv")
    antes, fim_de_linha = None, '\n'
    if os.path.exists(caminho):
        with open(caminho, 'rb') as f:
            antes = f.read()
        if b'\r\n' in antes:  # os ficheiros até 2025 têm finais de linha do Windows
            fim_de_linha = '\r\n'
        df_ano = fundir(pd.read_csv(io.BytesIO(antes), encoding='utf-8-sig'), df_ano)

    agora = df_ano.to_csv(index=False, lineterminator=fim_de_linha).encode('utf-8-sig')
    if agora == antes:
        print(f"\nHistórico de {ano}: sem alterações.")
    else:
        os.makedirs(PASTA_HISTORICO, exist_ok=True)
        with open(caminho, 'wb') as f:
            f.write(agora)
        print(f"\nHistórico de {ano}: '{caminho}' guardado com {len(df_ano)} registos.")

    # 96 quartos de hora por dia: os 4 que faltam em março sobram em outubro
    esperados = 96 * (366 if calendar.isleap(ano) else 365)
    if len(df_ano) != esperados or df_ano['data_utc'].duplicated().any():
        print(f"::warning::{os.path.basename(caminho)}: {len(df_ano)} quartos de hora "
              f"({df_ano['data_utc'].nunique()} distintos), esperados {esperados}.")


def gravar(final):
    """
    Grava cada linha no ficheiro do seu ano: as do ano mais recente em OUT_PATH, as dos
    anteriores no histórico. É assim que o ano se fecha sozinho (ver "Fecho do ano" no
    docstring do módulo). Quem manda é o que a REN já traz, e não o relógio: enquanto não
    houver linhas do ano novo, fica tudo em OUT_PATH.

    O histórico grava-se primeiro: se falhar, o script pára aqui e o CSV atual, que ainda
    tem o ano inteiro, fica como estava.
    """
    anos = final['dia'].str[-4:].astype(int)
    for ano in sorted(anos.unique())[:-1]:
        arquivar_ano(int(ano), final[anos == ano])
    final = final[anos == anos.max()]

    final.to_csv(OUT_PATH, index=False, encoding='utf-8-sig')
    print(f"\nSUCESSO! '{OUT_PATH}' guardado com {len(final)} registos.")
    if not final.empty:
        print(f"Intervalo: {final['dia'].iloc[0]} a {final['dia'].iloc[-1]}")


# --- 5. EXECUÇÃO PRINCIPAL ---

def main():
    ap = argparse.ArgumentParser(description='Atualiza dados de produção REN (serviço 1354).')
    ap.add_argument('--from', dest='dfrom', help='Data início YYYY-MM-DD (backfill custom)')
    ap.add_argument('--to', dest='dto', help='Data fim YYYY-MM-DD (backfill custom)')
    ap.add_argument('--dias', type=int, default=14,
                    help='Nº de dias recentes a re-pedir (default 14, re-pedidos sempre)')
    ap.add_argument('--ano-completo', action='store_true',
                    help='Re-baixar 01/01 do ano corrente até hoje (full refresh)')
    args = ap.parse_args()

    print("--- INICIANDO atualizar_producao_REN.py ---")
    hoje = date.today()

    df_existente = carregar_csv_existente()

    # Determinar intervalo de pedido
    if args.ano_completo:
        d0, d1 = date(hoje.year, 1, 1), hoje
        modo = "ano completo"
        # Substitui tudo do ano corrente. Linhas de um ano anterior ainda por fechar ficam,
        # para seguirem para o histórico.
        if df_existente is not None:
            df_existente = df_existente[~df_existente['dia'].str.endswith(f"/{hoje.year}")]
    elif args.dfrom and args.dto:
        d0 = datetime.strptime(args.dfrom, '%Y-%m-%d').date()
        d1 = datetime.strptime(args.dto, '%Y-%m-%d').date()
        modo = "backfill custom"
    else:
        # Modo default: últimos N dias
        d1 = hoje
        d0 = d1 - timedelta(days=max(1, args.dias) - 1)
        modo = f"últimos {args.dias} dias"

        if df_existente is None or df_existente.empty:
            # Fallback: se o CSV ainda não existe, baixar ano completo
            print("  [!] CSV ainda não existe — fallback para ano completo.")
            d0 = date(hoje.year, 1, 1)
            modo = "ano completo (fallback)"
        else:
            # Se a última recolha já ficou para trás, recuar até ela (e aos dias que ainda
            # podiam ter correções): senão, os dias pelo meio nunca eram pedidos
            ultimo = datetime.strptime(df_existente['dia'].iloc[-1], '%d/%m/%Y').date()
            if ultimo < d0:
                d0 = ultimo - timedelta(days=max(1, args.dias) - 1)
                modo = f"desde a última recolha, de {ultimo}"

    print(f"[modo: {modo}] {d0} a {d1}")

    df_bruto = buscar_dados_ren(d0.strftime('%Y-%m-%d'), d1.strftime('%Y-%m-%d'))
    if df_bruto is None:
        sys.exit("Falha na busca de dados. Script terminado.")

    df_novo = transformar_dados(df_bruto)
    if df_novo is None or df_novo.empty:
        sys.exit("Falha na transformação ou dados vazios.")

    gravar(fundir(df_existente, df_novo))
    print("--- SCRIPT TERMINADO ---")


if __name__ == "__main__":
    main()
