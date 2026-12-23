# ============================================================
# SISTEMA COMPLETO DE ATUALIZAÇÃO DE PREÇOS-HORÁRIOS
# ============================================================

import pandas as pd
import requests
import re
import os
import sys
from datetime import datetime
import io
import csv

# ERC quarto-horário (ver o bloco 0b). Fica na mesma pasta: quando o script
# corre, a pasta dele está no sys.path.
import erc_previsao
# Ficheiros por ano da tabela OMIE_PERDAS_CICLOS do simulador (períodos e perdas)
import omie_perdas_ciclos as opc

# Windows: quando o output é redirecionado (ficheiro de log, pipe), o stdout usa
# cp1252 e qualquer emoji dos prints lança UnicodeEncodeError, abortando o script.
# Forçar UTF-8 com errors='replace' torna os prints seguros em qualquer contexto.
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except (AttributeError, OSError):
    pass  # Python < 3.7 ou stream não reconfigurável — segue sem alterar

# ============================================================
# 0. CONSTANTES ESPERADAS NO XLSX DE CONFIGURAÇÃO
# ============================================================
# Todas as constantes que os cálculos usam (folha "Constantes" do xlsx).
# Serve para dois fins: validar que existem antes de calcular, e filtrar
# a TABELA_CONSTANTES escrita no CSV de saída.
CHAVES_CONSTANTES_UTILIZADAS = {
    # Tarifários
    'Alfa_CGS', 'Alfa_K',
    'Coop_CS', 'Coop_K',
    'EDP_H_K1', 'EDP_H_K2',
    'EZU_K', 'EZU_CGS',
    'Galp_Ci',
    'G9_K1', 'G9_K2', 'G9_K3',
    'Iberdrola_Dinamico_Q', 'Iberdrola_mFRR',
    'Meo_CG', 'Meo_K',
    'Repsol_FA', 'Repsol_Q_Tarifa',
    'Plenitude_CGS', 'Plenitude_GDOs', 'Plenitude_Fee',
    'Financiamento_TSE',
    # TAR Energia
    'TAR_Energia_Simples',
    'TAR_Energia_Bi_Vazio', 'TAR_Energia_Bi_ForaVazio',
    'TAR_Energia_Tri_Vazio', 'TAR_Energia_Tri_Cheias', 'TAR_Energia_Tri_Ponta',
    'TAR_Energia_Tri_27.6_Vazio', 'TAR_Energia_Tri_27.6_Cheias', 'TAR_Energia_Tri_27.6_Ponta',
}

# ============================================================
# 0b. ERC QUARTO-HORÁRIO
# ============================================================
# Os tarifários abaixo cobram os Encargos de Regulação imputados ao consumo (ERC)
# da REN quarto de hora a quarto de hora, e não uma média mensal. Até aqui usava-se
# uma constante (a média recente) igual para todo o dia; agora usa-se a previsão de
# cada quarto de hora feita a partir dos ERC já publicados (data/erc/isp/, recolhidos
# pelo atualizar_erc_ren.py). A constante da BD fica como recurso: entra quando não
# há dados da REN ou quando estão demasiado atrasados.
#
# Porquê: o ERC anda ao contrário do OMIE (correlação intradiária de −0,78 entre
# out/2025 e set/2026). Nas horas de sol chegou a estar 14 €/MWh acima da média do
# dia (set/2026); com uma constante, essas horas pareciam mais baratas do que são.
#
# A previsão está no erc_previsao.py, partilhado com a Fase 2A (coluna ERC dos ficheiros
# por ano da OMIE_PERDAS_CICLOS, que os simuladores leem): os dois dão o mesmo número para o
# mesmo quarto de hora. Ver lá o método e os testes.
#
# Valor por tarifário (CGS/CS/CG = ERC, em €/kWh):
#   Alfa, Coopérnico, EZU, Meo, Plenitude → substitui a constante *_CGS/_CS/_CG,
#       que nas fórmulas é somada ao OMIE antes das perdas;
#   G9 → ERS × (1 + Perdas), somado depois do resto da fórmula (a G9 cobra-o numa
#       linha à parte da fatura); a constante G9_K2, recurso sem ERC, já traz as perdas.
TARIFARIOS_COM_ERC = {
    "Alfa Power Index BTN", "Coopérnico Único", "EZU Tarifa Indexada",
    "G9 Smart Dynamic SPOT 8!", "MeoEnergia Tarifa Dinâmica", "Plenitude - Tendência",
}
# Com os dados da REN mais de erc_previsao.ATRASO_MAX_DIAS atrasados, volta-se às
# constantes da BD (e avisa-se). O .bat local usa o data/erc do clone, que não é
# atualizado, e por isso também cai aí ao fim de umas semanas.

# ============================================================
# 0c. TAR JÁ ANUNCIADAS PARA UMA DATA FUTURA
# ============================================================
# A folha "Constantes" pode trazer já os valores que só valem a partir de uma data (as TAR
# de 1 de janeiro), como nos simuladores do site (regras_tar.js):
#   linha TAR_Seguinte_Em_Vigor   a data, em MM/DD/AAAA;
#   coluna valor_seguinte         o valor a partir dessa data (vazia = não muda).
# Cada quarto de hora usa as constantes em vigor no seu dia, em hora de Portugal. Sem isto,
# a 31/12 os preços de amanhã saíam com as TAR do ano que acaba. Quando a base passar os
# valores novos para valor_unitário, a coluna e a data ficam vazias e não há nada a escolher.
CHAVE_EM_VIGOR = 'TAR_Seguinte_Em_Vigor'
COLUNA_SEGUINTE = 'valor_seguinte'


def validar_constantes(constantes_dict):
    """
    Avisa se alguma constante usada nos cálculos falta ou não é numérica.

    Sem esta verificação o problema passa despercebido: `constantes_dict.get(k, 0.0)`
    devolve 0 para chaves em falta, pelo que os preços saem SILENCIOSAMENTE errados
    (um tarifário inteiro pode ficar a 0 €/kWh) em vez de rebentar com erro.
    Causa típica: xlsx local desatualizado, ou constante renomeada só no código.
    """
    em_falta, invalidas = [], []
    for chave in sorted(CHAVES_CONSTANTES_UTILIZADAS):
        if chave not in constantes_dict:
            em_falta.append(chave)
            continue
        valor = constantes_dict[chave]
        try:
            if pd.isna(valor):
                invalidas.append(chave)
                continue
            float(valor)
        except (TypeError, ValueError):
            invalidas.append(chave)

    if not em_falta and not invalidas:
        print(f"   - Constantes validadas: {len(CHAVES_CONSTANTES_UTILIZADAS)} chaves OK.")
        return True

    # Sem emoji de propósito: em consola/log com codificação cp1252 (Windows, output
    # redirecionado) um emoji lança UnicodeEncodeError — e este é justamente o caminho
    # que só corre quando algo está mal.
    print("=" * 72)
    print("*** ATENCAO: problema nas constantes do xlsx de configuracao!")
    if em_falta:
        print(f"   - EM FALTA ({len(em_falta)}): {', '.join(em_falta)}")
    if invalidas:
        print(f"   - VAZIAS/NAO NUMERICAS ({len(invalidas)}): {', '.join(invalidas)}")
    print("   Os tarifarios que as usam vao sair com precos ERRADOS (0 ou NaN).")
    print("   Verifique se o xlsx local esta atualizado (o .bat NAO o atualiza -")
    print("   isso e a Fase 2A, que so corre no workflow):")
    print("   data/simuladores/simulador-tarifarios-eletricidade/tarifarios_eletricidade_Tiago_Felicia.xlsx")
    print("=" * 72)
    return False


def avisar(mensagem):
    """Aviso no log e, no GitHub Actions, no resumo da corrida (o log só fica como artefacto)."""
    print(f"⚠️ {mensagem}")
    resumo = os.environ.get("GITHUB_STEP_SUMMARY")
    if resumo:
        with open(resumo, "a", encoding="utf-8") as f:
            f.write(f"### ⚠️ Preços Horários\n\n{mensagem}\n\n")


def ler_numero(valor):
    """float, ou None se estiver vazio ou não for um número ("0,0457" em texto conta, como no site)."""
    try:
        n = float(str(valor).strip().replace(',', '.'))
    except ValueError:
        return None
    return n if pd.notna(n) else None


def ler_data_constante(valor):
    """Data da folha Constantes (MM/DD/AAAA, AAAA-MM-DD ou célula de data do Excel), ou None."""
    if isinstance(valor, datetime):
        return valor.date()
    for formato in ('%m/%d/%Y', '%Y-%m-%d'):
        try:
            return datetime.strptime(str(valor).strip(), formato).date()
        except ValueError:
            continue
    return None


def ler_constantes_novas(constantes_df, constantes_dict, ultimo_dia):
    """
    As TAR já anunciadas para uma data (ver o bloco 0c no topo). Devolve (data, constantes):
    as constantes a usar a partir dessa data, ou (None, constantes_dict) se não houver data.

    Um valor_seguinte vazio quer dizer que a constante não muda. Mas se já houver dias a
    calcular a partir da data (ultimo_dia) e faltar o de alguma TAR, a corrida deixa um aviso.
    """
    celula = constantes_dict.get(CHAVE_EM_VIGOR)
    if pd.isna(celula) or not str(celula).strip():
        return None, constantes_dict
    em_vigor = ler_data_constante(celula)
    if em_vigor is None:
        avisar(f"TAR novas: não se consegue ler a data {CHAVE_EM_VIGOR} da folha Constantes, \"{celula}\" "
               "(escreve-se MM/DD/AAAA). Os preços saem todos com o valor_unitário.")
        return None, constantes_dict

    coluna = constantes_df[COLUNA_SEGUINTE] if COLUNA_SEGUINTE in constantes_df.columns else []
    novas = {k: ler_numero(v) for k, v in zip(constantes_df["constante"], coluna)}
    novas = {k: v for k, v in novas.items() if v is not None}

    if ultimo_dia >= em_vigor:
        print(f"   - TAR novas em vigor a {em_vigor:%d/%m/%Y}: usadas nos preços desse dia em diante.")
        em_falta = sorted(k for k in CHAVES_CONSTANTES_UTILIZADAS if k.startswith('TAR_') and k not in novas)
        if em_falta:
            avisar(f"TAR novas: já há preços a partir de {em_vigor:%d/%m/%Y}, mas na folha Constantes falta o "
                   f"{COLUNA_SEGUINTE} de: {', '.join(em_falta)}. Usa-se o valor_unitário. Se este já for o "
                   f"novo, apague a data {CHAVE_EM_VIGOR} e o aviso desaparece.")
    return em_vigor, {**constantes_dict, **novas}


def ler_omie_perdas_ciclos():
    """
    Períodos horários (BD/BS/TD/TS) e perdas de cada quarto de hora, dos ficheiros
    por ano da OMIE_PERDAS_CICLOS (data/simuladores/.../csv/), do ano mais recente
    para o mais antigo. No workflow, a Fase 2A acabou de os escrever. Num clone
    local que ainda não os tenha, usa o ficheiro único antigo.
    """
    ficheiros = opc.ficheiros_para_leitura()
    if not ficheiros:
        raise FileNotFoundError(f"sem ficheiros {opc.NOME}_AAAA.csv nem {opc.FICHEIRO_COMBINADO} em {opc.PASTA_CSV}")
    print(f"   - Períodos e perdas de: {', '.join(os.path.basename(f) for f in ficheiros)}")
    return pd.concat([opc.ler(f) for f in ficheiros], ignore_index=True)


FUSO_PT = 'Europe/Lisbon'
# Etiqueta da 2.ª passagem pela hora que se repete no último domingo de outubro (01:00–02:00 em
# Portugal): sem ela os quatro quartos de hora apareciam duas vezes com o mesmo nome e quem lê o
# CSV (script-horarios.js, erc.html) não os conseguia distinguir.
SUFIXO_HORA_REPETIDA = ' (2.ª)'


def instantes_omie_perdas_ciclos(df):
    """
    Início, em UTC, de cada quarto de hora da OMIE_PERDAS_CICLOS.

    A Data (MM/DD/AAAA) e a Hora são de Portugal e a Hora é o FIM do quarto de hora. Nos dias
    de mudança de hora a etiqueta não chega: em outubro a hora 01:00–02:00 aparece duas vezes e
    em março salta das 01:00 para as 02:00. Antes lia-se a etiqueta como hora de Madrid, o que
    nesses dias empilhava vários quartos de hora no mesmo instante (o merge multiplicava linhas).
    Agora conta-se a posição de cada linha no seu dia (vêm por ordem) a partir da meia-noite de
    Lisboa, o que dá o instante certo também nos dias de 92 e 100 quartos de hora.
    """
    dia = pd.to_datetime(df['Data'], format='%m/%d/%Y', errors='coerce')
    posicao = df.groupby('Data', sort=False).cumcount()
    n_dia = df.groupby('Data', sort=False)['Data'].transform('size')
    estranhos = sorted(set(df.loc[~n_dia.isin([92, 96, 100]), 'Data']))
    if estranhos:
        print(f"⚠️ {opc.NOME}: dias com um n.º de quartos de hora inesperado: {', '.join(estranhos[:5])}")
    # A meia-noite nunca é ambígua nem inexistente em Lisboa (a hora muda à 01:00/02:00)
    return (dia.dt.tz_localize(FUSO_PT) + pd.to_timedelta(posicao * 15, unit='min')).dt.tz_convert('UTC')


# ============================================================
# 1. CARREGADOR DE DADOS LOCAIS
# ============================================================

def carregar_dados_locais(ficheiro_historico):
    """
    Carrega os dados quarto-horários do ficheiro CSV local
    preparado pela Fase 1 (atualizar_mibel_ano_atual_ACUM.py).
    
    Este script foca-se apenas no Preco_PT.
    """
    print(f"ℹ️ A carregar dados locais de '{ficheiro_historico}'...")
    try:
        df = pd.read_csv(
            ficheiro_historico,
            parse_dates=['Data'],
            usecols=['Data', 'Hora', 'Preco_PT'] # Só precisamos de PT para este script
        )
        
        # O script principal espera a coluna de preço chamada 'Preco'
        df = df.rename(columns={'Preco_PT': 'Preco'})
        
        # Garantir a ordenação
        df = df.sort_values(['Data', 'Hora']).reset_index(drop=True)
        
        print(f"✅ Dados locais carregados: {len(df)} registos")
        print(f"   - Período: {df['Data'].min().date()} a {df['Data'].max().date()}")
        
        return df
        
    except FileNotFoundError:
        print(f"❌ ERRO: Ficheiro histórico '{ficheiro_historico}' não encontrado.")
        print("   - Por favor, execute primeiro o script 'atualizar_mibel_ano_atual_ACUM.py'.")
        raise
    except Exception as e:
        print(f"❌ ERRO: Falha ao ler o ficheiro '{ficheiro_historico}': {e}")
        raise


# ============================================================
# 1b. PREVISÃO DO ERC QUARTO-HORÁRIO
# ============================================================

def carregar_previsao_erc(pasta_isp, dias_alvo):
    """
    Prevê o ERC (€/MWh) de cada quarto de hora dos dias pedidos, com o
    erc_previsao.py (ver o bloco 0b no topo).

    Devolve (previsao, ultimo_dia):
      previsao   {(date, 'HH:MM'): €/MWh} — hora de Portugal, início do intervalo;
      ultimo_dia último dia (hora de Portugal) com ERC publicado, ou None.
    Um dia sem previsão fica fora do dicionário, e o cálculo usa a constante.

    Nos dias de mudança de hora, os dois 01:00–01:15 do recuo partilham a mesma
    previsão e o salto da primavera simplesmente não tem esses slots.
    """
    try:
        dados = erc_previsao.carregar(pasta_isp)
    except Exception as e:
        print(f"⚠️ ERC: não foi possível ler os ficheiros da REN ({e}) — usam-se as constantes da BD.")
        return {}, None
    if dados is None:
        print("⚠️ ERC: sem dados da REN — usam-se as constantes da BD.")
        return {}, None

    ultimo = dados["ultimo"]
    print(f"ℹ️ ERC: dados da REN até {ultimo.strftime('%d/%m/%Y')} ({dados['atraso']} dias de atraso)")
    if dados["desatualizado"]:
        print(f"⚠️ ERC: mais de {erc_previsao.ATRASO_MAX_DIAS} dias de atraso — usam-se as constantes da BD.")
        return {}, ultimo

    previsao = {}
    for dia in dias_alvo:
        dia = pd.Timestamp(dia).normalize()
        prev, troco = erc_previsao.prever_dia(dados, dia)
        if prev is None:
            print(f"⚠️ ERC: sem previsão para {dia.strftime('%d/%m/%Y')} — usa-se a constante da BD nesse dia.")
            continue
        for hhmm, v in prev.items():
            previsao[(dia.date(), hhmm)] = float(v)
        print(f"   - {dia.strftime('%d/%m/%Y')} ({erc_previsao.tipo_de_dia(dia)}, {troco} prazo): ERC previsto "
              f"médio {prev.mean():.2f} €/MWh (de {prev.min():.2f} a {prev.max():.2f}) em {len(prev)} quartos de hora")
    return previsao, ultimo


# ============================================================
# 2. MOTOR DE CÁLCULO
# ============================================================

def gerar_tabelas_tarifarias(df_omie, ficheiro_config, previsao_erc=None):
    """
    Função principal que orquestra todos os cálculos.
    Garante que todos os intervalos de tempo (96 por dia) são gerados, mesmo que faltem dados OMIE no final do dia.
    previsao_erc: {(date, 'HH:MM'): €/MWh} de carregar_previsao_erc(); vazio = constantes.
    """
    previsao_erc = previsao_erc or {}
    print("ℹ️ A iniciar cálculos dos tarifários...")

    # 1. Carregar dados de configuração do Excel (caminho local ou URL)
    try:
        print(f"   - A ler configuração de: {ficheiro_config}")
        if str(ficheiro_config).startswith("http"):
            r = requests.get(ficheiro_config, timeout=10)
            r.raise_for_status()
            excel_bytes = io.BytesIO(r.content)
        else:
            with open(ficheiro_config, 'rb') as fh:
                excel_bytes = io.BytesIO(fh.read())
        
        constantes_df = pd.read_excel(excel_bytes, sheet_name="Constantes")
        constantes_dict = dict(zip(constantes_df["constante"], constantes_df["valor_unitário"]))

        # Guarda: constantes em falta dariam preços a 0 sem qualquer erro visível
        validar_constantes(constantes_dict)

        # TAR já anunciadas para uma data (bloco 0c): desse dia em diante valem as constantes_novas
        em_vigor, constantes_novas = ler_constantes_novas(constantes_df, constantes_dict,
                                                          df_omie['Data'].max().date())

        # Períodos horários e perdas: os ficheiros por ano da OMIE_PERDAS_CICLOS
        # (já não são uma folha do xlsx — ver omie_perdas_ciclos.py)
        omie_perdas_ciclos = ler_omie_perdas_ciclos()
        omie_perdas_ciclos['DataHoraUTC'] = instantes_omie_perdas_ciclos(omie_perdas_ciclos)
        print("   - Ficheiro de configuração lido com sucesso.")
    except Exception as e:
        print(f"❌ Erro ao carregar configuração: {e}")
        raise

    def constantes_do_dia(dia):
        """As constantes em vigor nesse dia (hora de Portugal)."""
        return constantes_novas if em_vigor and dia >= em_vigor else constantes_dict

    # 2. Preparar DataFrame OMIE com o início de cada quarto de hora em UTC. Os merges fazem-se
    # SEMPRE em UTC: em hora de Portugal sem fuso, a hora que se repete em outubro aparecia duas
    # vezes dos dois lados e o merge multiplicava as linhas (110–117 por tarifário em 26/10/2025).
    df_omie_trabalho = df_omie.copy()
    df_omie_trabalho['DataHoraUTC'] = df_omie_trabalho.apply(
        lambda row: pd.Timestamp(row['Data'], tz='Europe/Madrid') + pd.Timedelta(minutes=15 * (row['Hora'] - 1)),
        axis=1
    ).dt.tz_convert('UTC')


    # --- Criar um "MOLDE" com todos os intervalos de 15 minutos ---
    print("   - A criar molde de tempo completo (96 registos/dia; 92 e 100 nos dias de mudança de hora)...")
    dias_a_processar = df_omie_trabalho['Data'].dt.date.unique() # Usar df_omie_trabalho que já está filtrado
    todos_intervalos = []

    # Da meia-noite à meia-noite seguinte de Lisboa: dá 92 e 100 quartos de hora nos dias de
    # mudança de hora sem ter de os identificar
    for dia in dias_a_processar:
        inicio = pd.Timestamp(dia, tz=FUSO_PT)
        fim = pd.Timestamp(dia + pd.Timedelta(days=1), tz=FUSO_PT)
        todos_intervalos.extend(pd.date_range(start=inicio, end=fim, freq='15min', inclusive='left'))

    # Molde: instante em UTC (chave dos merges), hora de Portugal sem fuso (etiquetas, dia,
    # previsão do ERC) e se é a 2.ª passagem pela mesma hora (a hora que se repete em outubro)
    df_scaffold = pd.DataFrame({'DataHoraUTC': pd.DatetimeIndex(todos_intervalos).tz_convert('UTC')})
    df_scaffold['DataHora'] = df_scaffold['DataHoraUTC'].dt.tz_convert(FUSO_PT).dt.tz_localize(None)
    df_scaffold['Repetida'] = df_scaffold.groupby('DataHora').cumcount() > 0

    # Juntar o molde com os dados OMIE. Onde não houver dados, 'Preco' será NaN.
    df_omie_completo = pd.merge(df_scaffold, df_omie_trabalho.drop(columns=['Data', 'Hora']),
                                on='DataHoraUTC', how='left')
    # --------------------------------------------------------------------

    # 3. Fazer merge com OMIE_PERDAS_CICLOS
    df_merged = pd.merge(
        df_omie_completo,
        omie_perdas_ciclos[['DataHoraUTC', 'Perdas', 'BD', 'BS', 'TD', 'TS']],
        on='DataHoraUTC',
        how='left'
    )
    if len(df_merged) != len(df_scaffold):
        raise ValueError(f"o merge mudou o n.º de quartos de hora ({len(df_scaffold)} → {len(df_merged)}): "
                         "há instantes repetidos no OMIE ou na OMIE_PERDAS_CICLOS")
    df_merged['Perdas'] = df_merged['Perdas'].fillna(1.04)

    # 4. Calcular preços para cada comercializador
    resultados = []
    comercializadores = [
        "Alfa Power Index BTN", "Coopérnico Único", "EDP Indexada Horária",
        "EZU Tarifa Indexada", "Galp Plano Dinâmico", "G9 Smart Dynamic SPOT 8!",
        "MeoEnergia Tarifa Dinâmica", "Repsol Leve Sem Mais",
        "Iberdrola - Simples Indexado Dinâmico", "Plenitude - Tendência",
    ]
    ordem_ciclo = {
        'Simples': 0, 'Bi-horário - Ciclo Diário': 1, 'Bi-horário - Ciclo Semanal': 2,
        'Tri-horário - Ciclo Diário': 3, 'Tri-horário - Ciclo Semanal': 4,
        'Tri-horário > 20.7 kVA - Ciclo Diário': 5, 'Tri-horário > 20.7 kVA - Ciclo Semanal': 6
    }

    # Tarifários que só existem na opção Simples
    so_simples = {"Iberdrola - Simples Indexado Dinâmico", "Plenitude - Tendência"}

    for _, row in df_merged.iterrows():
        dt = row['DataHora']
        
        # Salvaguarda para intervalos NaT que possam aparecer do merge
        if pd.isna(dt):
            continue
            
        hora_inicio = dt.strftime('%H:%M')
        hora_fim = (dt + pd.Timedelta(minutes=15)).strftime('%H:%M')
        hora_str = f"[{hora_inicio}-{hora_fim}[" + (SUFIXO_HORA_REPETIDA if row['Repetida'] else '')
        t_utc = row['DataHoraUTC']  # para ordenar: a etiqueta não chega no dia em que a hora se repete

        # Verifica se existe preço OMIE para este intervalo de tempo
        if pd.isna(row['Preco']):
            # CASO 1: NÃO HÁ DADOS OMIE -> Criar linhas com valores vazios
            for comercializador in comercializadores:
                # É preciso determinar os ciclos mesmo sem preço
                
                ciclos_a_processar = []
                if comercializador not in so_simples:
                    if pd.notna(row.get('BD')): ciclos_a_processar.append({'opcao_nome': 'Bi-horário - Ciclo Diário'})
                    if pd.notna(row.get('BS')): ciclos_a_processar.append({'opcao_nome': 'Bi-horário - Ciclo Semanal'})
                    if pd.notna(row.get('TD')): 
                        ciclos_a_processar.append({'opcao_nome': 'Tri-horário - Ciclo Diário'})
                        ciclos_a_processar.append({'opcao_nome': 'Tri-horário > 20.7 kVA - Ciclo Diário'})
                    if pd.notna(row.get('TS')): 
                        ciclos_a_processar.append({'opcao_nome': 'Tri-horário - Ciclo Semanal'})
                        ciclos_a_processar.append({'opcao_nome': 'Tri-horário > 20.7 kVA - Ciclo Semanal'})
                ciclos_a_processar.append({'opcao_nome': 'Simples'})

                for ciclo in list({c['opcao_nome']: c for c in ciclos_a_processar}.values()): # Remove duplicados
                    resultados.append({
                        'Dia': dt.strftime('%Y-%m-%d'),
                        'Tarifário': comercializador,
                        'Opção Horária e Ciclo': ciclo['opcao_nome'],
                        'Hora': hora_str,
                        'Valor': None,  # VALORES NUMÉRICOS FICAM VAZIOS
                        'OMIE_PT': None,
                        'TAR': None,
                        'OMIE*Perdas+TAR': None,
                        'ERC': None,
                        '_ordem_ciclo': ordem_ciclo.get(ciclo['opcao_nome'], 99),
                        '_t': t_utc, '_rep': bool(row['Repetida'])
                    })
        else:
            # CASO 2: HÁ DADOS OMIE -> Calcular normalmente
            omie_kwh = row['Preco'] / 1000.0
            perdas = row['Perdas']
            # ERC previsto deste quarto de hora (€/MWh), ou None → constante da BD
            erc_mwh = previsao_erc.get((dt.date(), hora_inicio))
            erc_kwh = erc_mwh / 1000.0 if erc_mwh is not None else None
            constantes_dia = constantes_do_dia(dt.date())

            for comercializador in comercializadores:
                preco_comercializador_kwh = calcular_preco_comercializador(comercializador, omie_kwh, perdas, constantes_dia, erc_kwh)
                # Só nas linhas dos tarifários que o usam: vazio = não se aplica ou usou-se a constante
                erc_linha = erc_mwh if comercializador in TARIFARIOS_COM_ERC else None
                
                ciclos_processar = []
                ciclos_processar.append({'ciclo_codigo': 'S','periodo': None, 'opcao_nome': 'Simples','tar_key': 'TAR_Energia_Simples'})
                if comercializador not in so_simples:
                    if pd.notna(row.get('BD')): ciclos_processar.append({'ciclo_codigo': 'BD','periodo': row['BD'],'opcao_nome': 'Bi-horário - Ciclo Diário','tar_key': 'TAR_Energia_Bi_Vazio' if row['BD'] == 'V' else 'TAR_Energia_Bi_ForaVazio'})
                    if pd.notna(row.get('BS')): ciclos_processar.append({'ciclo_codigo': 'BS','periodo': row['BS'],'opcao_nome': 'Bi-horário - Ciclo Semanal','tar_key': 'TAR_Energia_Bi_Vazio' if row['BS'] == 'V' else 'TAR_Energia_Bi_ForaVazio'})
                    if pd.notna(row.get('TD')): 
                        periodo_td = row['TD']
                        tar_map_td = {'V': 'TAR_Energia_Tri_Vazio','C': 'TAR_Energia_Tri_Cheias','P': 'TAR_Energia_Tri_Ponta'}
                        ciclos_processar.append({'ciclo_codigo': 'TD','periodo': periodo_td,'opcao_nome': 'Tri-horário - Ciclo Diário','tar_key': tar_map_td.get(periodo_td)})
                        tar_map_td_alta = {'V': 'TAR_Energia_Tri_27.6_Vazio','C': 'TAR_Energia_Tri_27.6_Cheias','P': 'TAR_Energia_Tri_27.6_Ponta'}
                        ciclos_processar.append({'ciclo_codigo': 'TD>20.7','periodo': periodo_td,'opcao_nome': 'Tri-horário > 20.7 kVA - Ciclo Diário','tar_key': tar_map_td_alta.get(periodo_td)})
                    if pd.notna(row.get('TS')):
                        periodo_ts = row['TS']
                        tar_map_ts = {'V': 'TAR_Energia_Tri_Vazio','C': 'TAR_Energia_Tri_Cheias','P': 'TAR_Energia_Tri_Ponta'}
                        ciclos_processar.append({'ciclo_codigo': 'TS','periodo': periodo_ts,'opcao_nome': 'Tri-horário - Ciclo Semanal','tar_key': tar_map_ts.get(periodo_ts)})
                        tar_map_ts_alta = {'V': 'TAR_Energia_Tri_27.6_Vazio','C': 'TAR_Energia_Tri_27.6_Cheias','P': 'TAR_Energia_Tri_27.6_Ponta'}
                        ciclos_processar.append({'ciclo_codigo': 'TS>20.7','periodo': periodo_ts,'opcao_nome': 'Tri-horário > 20.7 kVA - Ciclo Semanal','tar_key': tar_map_ts_alta.get(periodo_ts)})

                for ciclo_info in ciclos_processar:
                    # Se a tar_key não for encontrada, tar_kwh será 0.0 (seguro)
                    tar_kwh = constantes_dia.get(ciclo_info['tar_key'], 0.0) 
                    valor_final_kwh = preco_comercializador_kwh + tar_kwh
                    omie_perdas_tar_kwh = (omie_kwh * perdas) + tar_kwh
                    
                    resultados.append({
                        'Dia': dt.strftime('%Y-%m-%d'),
                        'Tarifário': comercializador,
                        'Opção Horária e Ciclo': ciclo_info['opcao_nome'],
                        'Hora': hora_str,
                        'Valor': round(valor_final_kwh, 5),
                        'OMIE_PT': round(omie_kwh, 5),
                        'TAR': round(tar_kwh, 5),
                        'OMIE*Perdas+TAR': round(omie_perdas_tar_kwh, 5),
                        'ERC': round(erc_linha, 5) if erc_linha is not None else None,
                        '_ordem_ciclo': ordem_ciclo.get(ciclo_info['opcao_nome'], 99),
                        '_t': t_utc, '_rep': bool(row['Repetida'])
                    })

    # 5. Gerar tabelas finais
    df_quarto_horario_final = pd.DataFrame(resultados)
    # Ordenar pelo instante (_t) e não pela etiqueta: no dia em que a hora se repete, a ordem
    # alfabética intercalava as duas passagens pela hora 01:00
    df_quarto_horario_final = df_quarto_horario_final.sort_values(
        by=['Tarifário', 'Dia', '_ordem_ciclo', '_t'],
        ascending=[True, False, True, True]
    ).reset_index(drop=True)
    df_quarto_horario_final = df_quarto_horario_final.drop(columns=['_ordem_ciclo'])
    print(f"   - Cálculos quarto-horários concluídos: {len(df_quarto_horario_final)} registos")

    # Calcular médias horárias
    df_quarto_horario_final['Hora_Int'] = df_quarto_horario_final['Hora'].str.extract(r'\[(\d{2}):\d{2}').astype(int)
    # Lidar com valores 'None' (que se tornam NaN) antes de agregar
    cols_numericas = ['OMIE_PT', 'Valor']
    for col in cols_numericas:
        df_quarto_horario_final[col] = pd.to_numeric(df_quarto_horario_final[col], errors='coerce')
        
    # A 2.ª passagem pela hora que se repete em outubro é uma hora à parte (_rep)
    df_horario_final = df_quarto_horario_final.groupby(
        ['Dia', 'Tarifário', 'Opção Horária e Ciclo', 'Hora_Int', '_rep']
    ).agg(
        OMIE_PT=('OMIE_PT', 'mean'),
        Valor=('Valor', 'mean'),
        _t=('_t', 'min')
    ).reset_index()
    
    df_horario_final['Hora'] = df_horario_final.apply(
        lambda r: f"[{r['Hora_Int']:02d}:00-{(r['Hora_Int'] + 1) % 24:02d}:00[" + (SUFIXO_HORA_REPETIDA if r['_rep'] else ''), axis=1)
    df_horario_final['_ordem_ciclo'] = df_horario_final['Opção Horária e Ciclo'].map(ordem_ciclo)
    df_horario_final = df_horario_final.sort_values(
        by=['Tarifário', 'Dia', '_ordem_ciclo', '_t'],
        ascending=[True, False, True, True]
    ).reset_index(drop=True)
    df_horario_final = df_horario_final.drop(columns=['_ordem_ciclo', 'Hora_Int', '_rep', '_t'])
    df_quarto_horario_final['DataUTC'] = df_quarto_horario_final['_t'].dt.strftime('%Y-%m-%d %H:%M')
    df_quarto_horario_final = df_quarto_horario_final.drop(columns=['Hora_Int', '_rep', '_t'])
    df_horario_final = df_horario_final[['Dia', 'Tarifário', 'Opção Horária e Ciclo', 'Hora', 'OMIE_PT', 'Valor']]
    print(f"   - Tabela horária gerada: {len(df_horario_final)} registos")

    print("✅ Cálculos concluídos.")

    # Filtrar apenas as constantes efetivamente utilizadas nos cálculos
    # (lista única em CHAVES_CONSTANTES_UTILIZADAS, no topo do ficheiro), com os valores
    # do primeiro dia; a TAR de cada quarto de hora está na coluna 'tar'
    constantes_utilizadas = {k: v for k, v in constantes_do_dia(min(dias_a_processar)).items()
                             if k in CHAVES_CONSTANTES_UTILIZADAS}

    return df_quarto_horario_final, df_horario_final, constantes_utilizadas


def _erc_ou_constante(erc_kwh, constantes_dict, chave):
    """ERC previsto do quarto de hora (€/kWh) ou, sem previsão, a constante da BD."""
    return erc_kwh if erc_kwh is not None else constantes_dict.get(chave, 0.0)


def calcular_preco_comercializador(nome_tarifario, omie_kwh, perdas, constantes_dict, erc_kwh=None):
    """
    Calcula o preço do comercializador baseado nas fórmulas específicas. RETORNA: Preço em €/kWh
    erc_kwh: ERC previsto deste quarto de hora (€/kWh) para os TARIFARIOS_COM_ERC;
             None → usa-se a constante da BD (ver o bloco 0b no topo).
    """
    if "Alfa Power Index BTN" in nome_tarifario:
        return ((omie_kwh + _erc_ou_constante(erc_kwh, constantes_dict, 'Alfa_CGS')) * perdas + constantes_dict.get('Alfa_K', 0.0) + constantes_dict.get('Financiamento_TSE', 0.0))

    elif nome_tarifario == "Coopérnico Único":
        # Único: a margem k fica fora das perdas (só o OMIE e o CS as levam)
        return (omie_kwh + _erc_ou_constante(erc_kwh, constantes_dict, 'Coop_CS')) * perdas + constantes_dict.get('Coop_K', 0.0) + constantes_dict.get('Financiamento_TSE', 0.0)

    elif "EDP Indexada Horária" in nome_tarifario:
        return (omie_kwh * perdas * constantes_dict.get('EDP_H_K1', 1.0) + constantes_dict.get('EDP_H_K2', 0.0))
    
    elif "EZU Tarifa Indexada" in nome_tarifario:
        return (omie_kwh + constantes_dict.get('EZU_K', 0.0) + _erc_ou_constante(erc_kwh, constantes_dict, 'EZU_CGS')) * perdas + constantes_dict.get('Financiamento_TSE', 0.0)
        
    elif "Galp Plano Dinâmico" in nome_tarifario:
        return (omie_kwh + constantes_dict.get('Galp_Ci', 0.0)) * perdas    
    
    elif "G9 Smart Dynamic SPOT 8!" in nome_tarifario:
        # Fórmula da G9: (OMIE + K) × (1 + Perdas) × Fadeq + ERS × (1 + Perdas), com Fadeq = G9_K1 e K = G9_K3.
        # REGRA G9: Se o valor OMIE for negativo, considera-se 0.
        omie_kwh_g9 = max(0, omie_kwh)
        # ERS = ERC (a G9 cobra-o numa linha à parte da fatura); sem ERC, a constante G9_K2, que já traz as perdas
        ers = erc_kwh * perdas if erc_kwh is not None else constantes_dict.get('G9_K2', 0.0)
        # TSE à parte, como no simulador (financiamento_tse_incluido = False na BD)
        return ((omie_kwh_g9 + constantes_dict.get('G9_K3', 0.0)) * perdas * constantes_dict.get('G9_K1', 0.0)
                + ers + constantes_dict.get('Financiamento_TSE', 0.0))
    
    elif "MeoEnergia Tarifa Dinâmica" in nome_tarifario:
        # Fórmula: (OMIE + Meo_CG) * (1 + FP) + Meo_K
        resultado_formula = (omie_kwh + _erc_ou_constante(erc_kwh, constantes_dict, 'Meo_CG')) * perdas + constantes_dict.get('Meo_K', 0.0)

        # REGRA MEO: se o resultado for negativo, aplica-se €0 ao período temporal
        return max(0, resultado_formula)
    
    elif "Repsol Leve Sem Mais" in nome_tarifario:
        return (omie_kwh * perdas * constantes_dict.get('Repsol_FA', 0.0) + constantes_dict.get('Repsol_Q_Tarifa', 0.0)) + constantes_dict.get('Financiamento_TSE', 0.0)
    
    elif "Iberdrola - Simples Indexado Dinâmico" in nome_tarifario:
        # TSE à parte, como no simulador (financiamento_tse_incluido = False na BD)
        return (omie_kwh * perdas + constantes_dict.get("Iberdrola_Dinamico_Q", 0.0) + constantes_dict.get('Iberdrola_mFRR', 0.0)
                + constantes_dict.get('Financiamento_TSE', 0.0))

    elif "Plenitude - Tendência" in nome_tarifario:
        return (omie_kwh + _erc_ou_constante(erc_kwh, constantes_dict, 'Plenitude_CGS') + constantes_dict.get('Plenitude_GDOs', 0.0)) * perdas + constantes_dict.get('Plenitude_Fee', 0.0)

    else:
        # Fallback
        return omie_kwh * perdas


# ============================================================
# 3. EXPORTADOR CSV
# ============================================================

def exportar_para_csv_compativel(df_q_horario, df_horario, constantes_dict, nome_ficheiro):
    """
    Gera o ficheiro CSV com a formatação final e exata.
    """
    print(f"ℹ️ A gerar ficheiro CSV com formato final para '{nome_ficheiro}'...")

    # --- 1. PREPARAÇÃO DA TABELA QUARTO-HORÁRIA ---
    df_q_export = df_q_horario.copy()
    
    df_q_export['Dia'] = pd.to_datetime(df_q_export['Dia']).dt.strftime('%d/%m/%Y')
    
    df_q_export = df_q_export.rename(columns={
        'Dia': 'dia', 'Tarifário': 'tarifario', 'Opção Horária e Ciclo': 'opcao',
        'Hora': 'intervalo', 'Valor': 'col', 'OMIE_PT': 'omie',
        'TAR': 'tar', 'OMIE*Perdas+TAR': 'omieTar', 'ERC': 'erc', 'DataUTC': 'data_utc'
    })
    # 'erc' (€/MWh) vai no fim de propósito: o script-horarios.js lê as colunas
    # por posição (0 a 8) e ignora as seguintes. Só vem preenchida nos tarifários
    # que usam o ERC previsto; vazia = não se aplica ou entrou a constante da BD.
    # 'data_utc' (início do intervalo em UTC) é a 10.ª e última que cabe: a
    # TABELA_HORARIA começa na 11.ª coluna (K).
    colunas_qh = ['dia', 'tarifario', 'opcao', 'intervalo', 'col', 'omie', 'tar', 'omieTar', 'erc', 'data_utc']
    df_q_export = df_q_export[colunas_qh]

    # --- 2. PREPARAÇÃO DA TABELA HORÁRIA ---
    df_h_export = df_horario.copy()

    df_h_export['Dia'] = pd.to_datetime(df_h_export['Dia']).dt.strftime('%d/%m/%Y')

    df_h_export['OMIE_PT'] = df_h_export['OMIE_PT'] * 1000
    df_h_export = df_h_export.rename(columns={
        'Dia': 'CSV_Dia', 'Tarifário': 'CSV_Tarifario', 'Opção Horária e Ciclo': 'CSV_Opcao',
        'Hora': 'CSV_Hora', 'OMIE_PT': 'CSV_OMIE_Medio_MWh', 'Valor': 'CSV_Preco_Medio_kWh'
    })
    colunas_horarias = ['CSV_Dia', 'CSV_Tarifario', 'CSV_Opcao', 'CSV_Hora', 'CSV_OMIE_Medio_MWh', 'CSV_Preco_Medio_kWh']
    df_h_export = df_h_export[colunas_horarias]

    # --- 3. PREPARAÇÃO DA TABELA CONSTANTES ---
    df_const = pd.DataFrame(list(constantes_dict.items()), columns=['constante', 'valor_unitário'])

    # --- 4. CONSTRUÇÃO DO FICHEIRO CSV ---
    try:
        # Garantir que o diretório 'data/' existe
        import os
        os.makedirs(os.path.dirname(nome_ficheiro), exist_ok=True)
        
        with open(nome_ficheiro, 'w', encoding='utf-8-sig', newline='') as f:
            # Tabela 1: Quarto-Horária
            f.write(df_q_export.to_csv(index=False, header=True, decimal='.', float_format='%.5f'))
            
            # Separador + Tabela 2: Horária (offset coluna K = 10 vírgulas)
            f.write("\n" + "," * 10 + "TABELA_HORARIA\n")

            df_h_export['CSV_OMIE_Medio_MWh'] = df_h_export['CSV_OMIE_Medio_MWh'].apply(
                lambda x: f'{x:.2f}' if pd.notna(x) else ''
            )
            df_h_export['CSV_Preco_Medio_kWh'] = df_h_export['CSV_Preco_Medio_kWh'].apply(
                lambda x: f'{x:.5f}' if pd.notna(x) else ''
            )
            
            csv_tabela_h = df_h_export.to_csv(index=False, header=True, decimal='.')
            offset_h = "," * 10
            for i, linha in enumerate(csv_tabela_h.strip().split('\n')):
                f.write(offset_h + linha + '\n')

            # Separador + Tabela 3: Constantes (offset coluna S = 18 vírgulas)
            f.write("\n" + "," * 18 + "TABELA_CONSTANTES\n")

            csv_tabela_c = df_const.to_csv(index=False, header=True, decimal='.')
            offset_c = "," * 18
            for linha in csv_tabela_c.strip().split('\n'):
                f.write(offset_c + linha + '\n')

        print(f"✅ Ficheiro CSV '{nome_ficheiro}' criado com o formato definitivo.")
    
    except Exception as e:
        print(f"❌ ERRO ao escrever o ficheiro CSV '{nome_ficheiro}': {e}")
        raise

# ============================================================
# 4. MAIN (Adaptado)
# ============================================================

def main():
    print("=" * 60)
    print("SISTEMA DE ATUALIZAÇÃO DE PREÇOS-HORÁRIOS")
    print("(Fonte: MIBEL_ano_atual_ACUM.csv)")
    print("=" * 60)

    # --- Definir constantes ---
    # Caminhos ancorados no diretório do script (e não no cwd), para funcionar
    # tanto quando é corrido a partir da raiz do repositório como de scripts/.
    import os as _os
    _SCRIPT_DIR = _os.path.dirname(_os.path.abspath(__file__))
    _ROOT_DIR = _os.path.dirname(_SCRIPT_DIR)
    # Configuração de tarifários: o xlsx do simulador vive neste mesmo repo.
    # No workflow, este script corre DEPOIS de atualizar_tarifarios_eletricidade.py,
    # pelo que lê o xlsx acabado de atualizar (OMIE+OMIP frescos).
    URL_CONFIG = _os.path.join(_ROOT_DIR, "data", "simuladores",
                               "simulador-tarifarios-eletricidade",
                               "tarifarios_eletricidade_Tiago_Felicia.xlsx")
    FICHEIRO_MIBEL_CSV = _os.path.join(_ROOT_DIR, "data", "omie", "MIBEL_ano_atual_ACUM.csv") # Input
    FICHEIRO_SAIDA_CSV = _os.path.join(_ROOT_DIR, "data", "omie", "precos-horarios.csv")     # Output
    PASTA_ERC_ISP = _os.path.join(_ROOT_DIR, "data", "erc", "isp")                          # Input (ERC da REN)

    try:
        # 1. Carregar dados locais
        df_omie = carregar_dados_locais(FICHEIRO_MIBEL_CSV)

        # 2. Determinar período (últimos 2 dias com dados)
        data_omie = df_omie['Data'].max()
        data_anterior = data_omie - pd.Timedelta(days=1)
        
        print(f"\nℹ️ Data de referência (última data no CSV): {data_omie.date()}")
        print(f"ℹ️ A processar os 2 últimos dias: {data_anterior.date()} e {data_omie.date()}")

        # 3. Filtrar para os 2 dias
        df_omie_filtrado = df_omie[df_omie['Data'].isin([data_omie, data_anterior])].copy()
        print(f"ℹ️ Registos filtrados para processamento: {len(df_omie_filtrado)}")
        
        # 4. Previsão do ERC de cada quarto de hora dos 2 dias (ver bloco 0b)
        previsao_erc, erc_ultimo_dia = carregar_previsao_erc(PASTA_ERC_ISP, [data_anterior, data_omie])

        # 5. Executar cálculos, passando o URL de configuração
        df_qh, df_h, constantes_dict = gerar_tabelas_tarifarias(
            df_omie_filtrado,
            URL_CONFIG,
            previsao_erc
        )
        # Para a página dizer de quando são os dados da REN: AAAAMMDD, porque a
        # TABELA_CONSTANTES é lida como números (parseFloat no script-horarios.js)
        if previsao_erc and erc_ultimo_dia is not None:
            constantes_dict['ERC_REN_Ultimo_Dia'] = int(erc_ultimo_dia.strftime('%Y%m%d'))

        # 6. Aplicar filtro de datas (redundante mas seguro)
        df_qh['Dia_dt'] = pd.to_datetime(df_qh['Dia'])
        data_minima = pd.to_datetime(data_anterior) 
        df_qh = df_qh[df_qh['Dia_dt'] >= data_minima].copy()
        df_qh = df_qh.drop(columns=['Dia_dt'])
        
        df_h['Dia_dt'] = pd.to_datetime(df_h['Dia'])
        df_h = df_h[df_h['Dia_dt'] >= data_minima].copy()
        df_h = df_h.drop(columns=['Dia_dt'])
        print(f"✂️ Após filtro: {len(df_qh)} registos quarto-horários | {len(df_h)} registos horários")

        # 7. Exportar para CSV
        exportar_para_csv_compativel(df_qh, df_h, constantes_dict, FICHEIRO_SAIDA_CSV)
        
        print("\n" + "=" * 60)
        print("✅ PROCESSO CONCLUÍDO COM SUCESSO")
        print("=" * 60)

    except Exception as e:
        print("\n" + "=" * 60)
        print(f"❌ ERRO NO PROCESSO: {e}")
        print("=" * 60)
        import traceback
        traceback.print_exc()
        raise

if __name__ == "__main__":
    main()