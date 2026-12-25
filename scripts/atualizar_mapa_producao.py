"""
Script de recolha de dados de producao de eletricidade por pais europeu.
Utiliza a API Energy-Charts (/public_power) para obter dados de producao
publica liquida por tipo de fonte (solar, eolica, hidrica, nuclear, etc.).

Modo diario (default):  python atualizar_mapa_producao.py
Modo backfill:          python atualizar_mapa_producao.py --backfill

Gera ficheiros JSON mensais em data/mapa_producao/ (ex: 2026-01.json)
e um metadata.json com a ultima data disponivel.
"""

import requests
import json
import os
import sys
import time
import argparse
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

# Paises disponiveis na API Energy-Charts (parametro country, minusculas)
COUNTRIES = [
    "at", "be", "bg", "ch", "cz", "de", "dk", "ee", "es", "fi",
    "fr", "gr", "hr", "hu", "ie", "it", "lt", "lv", "me", "nl",
    "no", "pl", "pt", "ro", "rs", "se", "si", "sk",
]  # 28 paises

# Fuso horario local de cada pais
# Critico: os timestamps da API sao UTC, mas o dia deve ser agrupado pela hora LOCAL
COUNTRY_TIMEZONES = {
    # CET/CEST (UTC+1/+2) - Europa Central
    "at": "Europe/Vienna", "be": "Europe/Brussels", "ch": "Europe/Zurich",
    "cz": "Europe/Prague", "de": "Europe/Berlin",
    "dk": "Europe/Copenhagen", "es": "Europe/Madrid", "fr": "Europe/Paris",
    "hr": "Europe/Zagreb", "hu": "Europe/Budapest", "it": "Europe/Rome",
    "me": "Europe/Podgorica", "nl": "Europe/Amsterdam", "no": "Europe/Oslo",
    "pl": "Europe/Warsaw", "rs": "Europe/Belgrade",
    "se": "Europe/Stockholm", "si": "Europe/Ljubljana", "sk": "Europe/Bratislava",
    # WET/WEST (UTC+0/+1) - Portugal e Irlanda
    "pt": "Europe/Lisbon", "ie": "Europe/Dublin",
    # EET/EEST (UTC+2/+3) - Europa Oriental
    "bg": "Europe/Sofia", "ee": "Europe/Tallinn",
    "fi": "Europe/Helsinki", "gr": "Europe/Athens",
    "lt": "Europe/Vilnius", "lv": "Europe/Riga",
    "ro": "Europe/Bucharest",
}

# Mapeamento: nome do tipo de producao (API) -> categoria agregada
# A API pode retornar nomes com capitalizacao variavel consoante o pais.
# Inclui todas as variantes conhecidas.
TYPE_MAP = {
    # Renováveis
    "Solar": "solar",
    "Wind onshore": "wind_onshore",
    "Wind offshore": "wind_offshore",
    "Hydro Run-of-River": "hydro_run_of_river",
    "Hydro run-of-river": "hydro_run_of_river",
    "Hydro Water Reservoir": "hydro_water_reservoir",
    "Hydro water reservoir": "hydro_water_reservoir",
    "Hydro Pumped Storage": "hydro_pumped_storage",
    "Hydro pumped storage": "hydro_pumped_storage",
    "Biomass": "biomass",
    "Geothermal": "geothermal",
    "Waste": "waste",
    "Other renewables": "other_renewables",
    
    # Não Renováveis
    "Nuclear": "nuclear",
    "Fossil gas": "gas",
    "Fossil coal-derived gas": "gas_coal_derived",
    "Fossil hard coal": "coal_hard",
    "Fossil brown coal / lignite": "coal_lignite",
    "Fossil brown coal/Lignite": "coal_lignite",
    "Fossil oil": "oil",
    "Oil": "oil",
    # Xisto betuminoso (Estonia, ate ~16% da producao no outono e no inverno).
    # Ate 11/2026 caia em "other"; a referencia de tecnologias do projeto
    # (gerar_referencia_tecnologias.py, grupo "petroleo") ja o junta ao petroleo.
    "Fossil oil shale": "oil",
    "Others": "other",
    "Other": "other",
    "other": "other",
    # Turfa (Finlandia, ~1%). Na referencia de tecnologias e um grupo a parte
    # ("turfa"), sem categoria no mapa: fica em "other" de proposito, e assim
    # deixa de aparecer o aviso de tipo desconhecido.
    "Fossil peat": "other",
    # Armazenamento em bateria. Tratado como a bombagem hidroelectrica: a
    # descarga conta como producao (mas NAO como renovavel — e energia
    # armazenada de origem mista) e a carga vai para as categorias extra.
    # Sem isto caiam ambas em "other", que conta para o total: a descarga
    # inflacionava a producao nao-renovavel e a CARGA, sendo negativa,
    # subtraia ao total. Na Grecia o "other" chegou a ficar negativo por
    # ser inteiramente bateria. Cresce a medida que se instala armazenamento.
    "Battery": "battery",
    "Battery Consumption": "battery_consumption",
    "Battery consumption": "battery_consumption",

    # Tipos adicionais (recolhidos para outros usos, nao contam para producao)
    "Cross border electricity trading": "cross_border",
    "Hydro pumped storage consumption": "pumped_storage_consumption",
    "Hydro Pumped Storage consumption": "pumped_storage_consumption",
    "Load": "load",
    "Residual load": "residual_load",
}

# Tipos a ignorar (valores derivados/calculados, nao sao dados primarios)
SKIP_TYPES = {
    "Renewable share of load",
    "Renewable share of generation",
}

# Categorias renovaveis (para calculo de ren_share)
RENEWABLE_CATS = {
    "solar", "wind_onshore", "wind_offshore",
    "hydro_run_of_river", "hydro_water_reservoir",
    "biomass", "geothermal", "waste", "other_renewables"
}

# Categorias de producao (contam para total e ren_share)
PRODUCTION_CATS = [
    "solar", "wind_onshore", "wind_offshore",
    "hydro_run_of_river", "hydro_water_reservoir", "hydro_pumped_storage",
    "biomass", "geothermal", "waste", "other_renewables",
    "nuclear", "gas", "gas_coal_derived", "coal_hard", "coal_lignite", "oil", "other",
    "battery"
]

# Categorias extra (recolhidas para outros usos, nao contam para total)
EXTRA_CATS = ["cross_border", "pumped_storage_consumption", "battery_consumption",
              "load", "residual_load"]

# Todas as categorias (ordem fixa para consistencia)
ALL_CATS = PRODUCTION_CATS + EXTRA_CATS

# Tipos ja avisados como desconhecidos, para nao repetir o aviso por dia/pais.
_TIPOS_DESCONHECIDOS = set()

# Caminho ancorado no diretório do script (e não no cwd), para funcionar
# tanto quando é corrido a partir da raiz do repositório como de scripts/.
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
DATA_DIR = os.path.join(ROOT_DIR, "data", "mapas", "producao")
BACKFILL_START = "2026-01-01"
API_BASE = "https://api.energy-charts.info/public_power"
API_FORECAST_BASE = "https://api.energy-charts.info/public_power_forecast"

# Tipos de producao disponiveis na API de previsao (day-ahead)
FORECAST_TYPES = ["solar", "wind_onshore", "wind_offshore", "load"]


# Estados HTTP transitorios: 429 (rate limit) e 5xx (falha do lado da API).
# Ao contrario do mapa de precos, aqui nao existe fonte alternativa — se o
# Energy-Charts falhar, o pais fica sem dados nessa corrida. Daí insistir.
RETRY_STATUS = {429, 500, 502, 503, 504}

# ----- API parada ------------------------------------------------------------
# A 24 e 25/12/2026 a API respondeu 503 a tudo. Insistir 5 vezes em cada um dos
# 28 paises levava a corrida alem dos 45 minutos do workflow, que a cancelava sem
# gravar nada. Agora, quando um pedido falha de vez, ve-se se a API responde a
# outros paises. Se nao, espera-se por ela e repete-se o pedido; se nao voltar a
# tempo, a corrida acaba e grava o que ja recolheu.
ESPERA_MAX = 10   # minutos a espera da API, no total da corrida
MAX_MINUTOS = 38  # a corrida normal para aqui, antes de o workflow a cancelar aos 45
_espera = ESPERA_MAX * 60
_parada = False
_prazo = None


def sem_tempo():
    """A corrida normal ja gastou os MAX_MINUTOS? (o backfill nao tem prazo)"""
    return _prazo is not None and time.monotonic() >= _prazo


def _api_responde(url, params):
    """O mesmo pedido, curto, para outros dois paises."""
    for pais in ("de", "fr"):
        try:
            resp = requests.get(url, params={**params, "country": pais}, timeout=20)
            if resp.status_code not in RETRY_STATUS:
                return True
        except requests.RequestException:
            pass
    return False


def esperar_pela_api(url, params):
    """Um pedido falhou de vez: True se vale a pena repeti-lo (a API parou e voltou).

    False se a API responde aos outros paises (o problema e so deste) ou se nao
    voltou em ESPERA_MAX minutos; neste caso _parada acaba com a recolha.
    """
    global _espera, _parada
    if _api_responde(url, params):
        return False
    print(" [aviso] A Energy-Charts nao responde a nenhum pais; a aguardar...",
          end=" ", flush=True)
    while _espera > 0 and not sem_tempo():
        time.sleep(60)
        _espera -= 60
        if _api_responde(url, params):
            print("voltou.", end=" ", flush=True)
            return True
    _parada = True
    return False


def _retry_wait(resp, attempt):
    """Espera antes de nova tentativa, respeitando Retry-After quando existe."""
    try:
        wait = float(resp.headers.get("Retry-After", ""))
    except ValueError:
        wait = 0
    # O 429 do Energy-Charts exige esperas longas; os 5xx recuperam mais depressa.
    base = 30 * (attempt + 1) if resp.status_code == 429 else 10 * (attempt + 1)
    return max(wait, base)


def fetch_production(country, start_date, end_date, max_retries=5):
    """Buscar dados de producao da API Energy-Charts para um pais e intervalo.

    Repete em erros transitorios (429 e 5xx) e em falhas de rede/timeout, com
    backoff progressivo. Um 404 significa "pais sem dados" e devolve {}.
    """
    params = {"country": country, "start": start_date, "end": end_date}

    for attempt in range(max_retries):
        last_attempt = attempt == max_retries - 1 or sem_tempo()
        try:
            resp = requests.get(API_BASE, params=params, timeout=60)
        except requests.RequestException as e:
            if last_attempt:
                if esperar_pela_api(API_BASE, params):
                    return fetch_production(country, start_date, end_date, max_retries)
                raise
            wait = 10 * (attempt + 1)
            print(f" [Aviso rede] {type(e).__name__}; nova tentativa em {wait}s...",
                  end=" ", flush=True)
            time.sleep(wait)
            continue

        # Se o país não tiver dados (404 Not Found), devolvemos um dicionário vazio
        if resp.status_code == 404:
            return {}

        if resp.status_code in RETRY_STATUS and not last_attempt:
            wait = _retry_wait(resp, attempt)
            print(f" [Aviso API {resp.status_code}] a aguardar {wait:.0f}s "
                  f"(tentativa {attempt + 1}/{max_retries})...", end=" ", flush=True)
            time.sleep(wait)
            continue

        if resp.status_code in RETRY_STATUS and esperar_pela_api(API_BASE, params):
            return fetch_production(country, start_date, end_date, max_retries)
        resp.raise_for_status()
        return resp.json()

    raise Exception(f"Falha ao obter dados de {country.upper()} apos "
                    f"{max_retries} tentativas (API indisponivel ou rate limit).")


def fetch_forecast(country, production_type):
    """Buscar previsao day-ahead da API Energy-Charts para um pais e tipo.

    Inclui retry com backoff para erros 429 (rate limiting).
    Retorna None se o recurso nao existe (404).
    """
    params = {
        "country": country,
        "production_type": production_type,
        "forecast_type": "day-ahead",
    }
    for attempt in range(3):
        last_attempt = attempt == 2 or sem_tempo()
        try:
            resp = requests.get(API_FORECAST_BASE, params=params, timeout=60)
        except requests.RequestException:
            if last_attempt:
                if esperar_pela_api(API_FORECAST_BASE, params):
                    return fetch_forecast(country, production_type)
                return None  # Previsao e opcional: nao vale a pena falhar o pais
            time.sleep(5 * (attempt + 1))
            continue
        if resp.status_code in (400, 404):
            return None  # Tipo nao disponivel para este pais
        if resp.status_code in RETRY_STATUS and not last_attempt:
            time.sleep(_retry_wait(resp, attempt))
            continue
        if resp.status_code in RETRY_STATUS and esperar_pela_api(API_FORECAST_BASE, params):
            return fetch_forecast(country, production_type)
        resp.raise_for_status()
        return resp.json()
    # Tentativas esgotadas
    return None


def compute_daily_forecasts(country, tz_name):
    """Buscar e calcular previsoes diarias de solar, eolica onshore e offshore.

    Chama a API de previsao day-ahead para cada tipo, agrupa por dia local,
    e converte MW*h para GWh.

    Retorna dict: {day_str: {solar: GWh, wind_onshore: GWh, wind_offshore: GWh}}
    """
    tz = ZoneInfo(tz_name)
    daily_fc = {}

    for ptype in FORECAST_TYPES:
        if _parada or sem_tempo():
            break
        try:
            data = fetch_forecast(country, ptype)
            if data is None:
                continue  # Tipo nao disponivel (404) ou rate limited

            unix_secs = data.get("unix_seconds", [])
            values = data.get("forecast_values", [])

            if len(unix_secs) >= 2:
                interval_hours = (unix_secs[1] - unix_secs[0]) / 3600.0
            else:
                interval_hours = 1.0

            for i, ts in enumerate(unix_secs):
                if i >= len(values) or values[i] is None:
                    continue
                local_dt = datetime.fromtimestamp(ts, tz=tz)
                day = local_dt.strftime("%Y-%m-%d")

                if day not in daily_fc:
                    daily_fc[day] = {}
                daily_fc[day].setdefault(ptype, 0.0)
                daily_fc[day][ptype] += values[i] * interval_hours / 1000.0

            time.sleep(5)  # Respeitar rate limits da API
        except Exception as e:
            print(f"[fc:{ptype}:{e}]", end="")

    # Arredondar
    for day in daily_fc:
        for ptype in daily_fc[day]:
            daily_fc[day][ptype] = round(daily_fc[day][ptype], 2)

    return daily_fc


def compute_daily_production(api_data, tz_name):
    """Agrupar producao por dia LOCAL do pais e calcular totais diarios.

    Os timestamps da API sao UTC. O agrupamento deve usar a hora local
    do pais para que os dias coincidam com os valores publicados.

    NOTA: A API retorna valores em MW. O intervalo entre timestamps pode
    variar (15 min para DE, 1h para PT, etc.). O intervalo e detetado
    automaticamente a partir dos primeiros 2 timestamps.

    Retorna por dia: production (dict por categoria em GWh),
                     total (GWh), ren_share (%).
    """
    tz = ZoneInfo(tz_name)
    unix_seconds = api_data.get("unix_seconds", [])
    production_types = api_data.get("production_types", [])

    if not unix_seconds or not production_types:
        return {}

    # Detetar intervalo em horas a partir dos timestamps
    # (ex: 900s = 0.25h para 15 min, 3600s = 1h para horario)
    if len(unix_seconds) >= 2:
        interval_hours = (unix_seconds[1] - unix_seconds[0]) / 3600.0
    else:
        interval_hours = 1.0  # fallback: assumir 1 hora

    # Estrutura: daily[day][categoria] = lista de valores em MW
    daily = {}

    for ptype in production_types:
        type_name = ptype.get("name", "")
        data_values = ptype.get("data", [])

        # Ignorar tipos que nao sao producao real
        if type_name in SKIP_TYPES:
            continue

        if type_name in TYPE_MAP:
            category = TYPE_MAP[type_name]
        else:
            # Um tipo novo ou renomeado pela API cai em "other", que conta
            # para o total e NAO conta como renovavel — distorce o ren_share
            # em silencio. Foi o que aconteceu com as baterias durante meses.
            # Avisar uma vez por tipo para nao voltar a passar despercebido.
            category = "other"
            if type_name not in _TIPOS_DESCONHECIDOS:
                _TIPOS_DESCONHECIDOS.add(type_name)
                print(f"\n  [AVISO] tipo desconhecido {type_name!r} -> contado em "
                      f"'other'. Acrescenta-o ao TYPE_MAP.", flush=True)

        # Descarga conta, carga (negativa) nao. Vale para a bombagem e para
        # as baterias — a carga tem categoria propria nas EXTRA_CATS.
        so_descarga = type_name in (
            "Hydro Pumped Storage", "Hydro pumped storage", "Battery",
        )

        for i, ts in enumerate(unix_seconds):
            if i >= len(data_values):
                break
            value = data_values[i]
            if value is None:
                continue
            # Ignorar valores negativos (consumo) nas categorias de descarga
            if so_descarga and value < 0:
                continue

            local_dt = datetime.fromtimestamp(ts, tz=tz)
            day = local_dt.strftime("%Y-%m-%d")

            if day not in daily:
                daily[day] = {cat: [] for cat in ALL_CATS}
            daily[day][category].append(value)

    # Converter MW para GWh diarios
    # Energia (MWh) = Potencia (MW) * intervalo (h)
    # GWh = MWh / 1000
    result = {}
    production_set = set(PRODUCTION_CATS)
    for day, categories in daily.items():
        production = {}
        total = 0.0
        ren_total = 0.0

        for cat in ALL_CATS:
            # sum(MW) * interval_hours = MWh total; /1000 = GWh
            gwh = sum(categories[cat]) * interval_hours / 1000.0
            production[cat] = round(gwh, 2)
            # Apenas categorias de producao contam para total e ren_share
            if cat in production_set:
                total += gwh
                if cat in RENEWABLE_CATS:
                    ren_total += gwh

        ren_share = round((ren_total / total) * 100, 2) if total > 0 else 0.0

        result[day] = {
            "ren_share": ren_share,
            "production": production,
            "total": round(total, 2),
        }

    return result


def store_entry(monthly_cache, year_month, date_str, country, stats):
    """Escrever a entrada de um pais/dia preservando a previsao ja guardada.

    Quando os dados reais chegam substituem a entrada por completo. Se a
    entrada anterior trazia uma previsao day-ahead ('forecast'), essa e a
    UNICA copia que existe: a API de previsao so publica hoje/amanha, pelo
    que um dia passado nunca mais consegue recuperar a sua previsao. Manter
    o sub-objeto e o que permite comparar previsto vs. realizado.
    """
    dia = monthly_cache[year_month].setdefault(date_str, {})
    anterior = dia.get(country)
    if anterior:
        previsao = anterior.get("forecast")
        if previsao and "forecast" not in stats:
            stats["forecast"] = previsao
    dia[country] = stats


def load_monthly_file(year_month):
    """Carregar ficheiro JSON mensal existente, ou retornar dict vazio."""
    filepath = os.path.join(DATA_DIR, f"{year_month}.json")
    if os.path.exists(filepath):
        with open(filepath, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_monthly_file(year_month, data):
    """Guardar ficheiro JSON mensal."""
    filepath = os.path.join(DATA_DIR, f"{year_month}.json")
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(data, f, sort_keys=True, ensure_ascii=False)


def save_metadata(latest_date):
    """Guardar metadata com a ultima data disponivel.

    Nunca a faz recuar: um --backfill so conhece dias ate ontem e, sem esta
    guarda, apagaria a data de amanha que o modo diario ja tinha gravado a
    partir das previsoes day-ahead. Devolve o valor que ficou no ficheiro.
    """
    filepath = os.path.join(DATA_DIR, "metadata.json")
    atual = None
    if os.path.exists(filepath):
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                atual = json.load(f).get("ultima_data")
        except (ValueError, OSError):
            atual = None

    if atual and atual >= latest_date:
        return atual

    with open(filepath, "w", encoding="utf-8") as f:
        json.dump({"ultima_data": latest_date}, f, ensure_ascii=False)
    return latest_date


def get_month_ranges(start_date, end_date):
    """Gerar intervalos mensais entre duas datas (para backfill eficiente)."""
    ranges = []
    current = start_date.replace(day=1)
    while current <= end_date:
        month_start = max(current, start_date)
        # Ultimo dia do mes
        if current.month == 12:
            month_end_limit = current.replace(year=current.year + 1, month=1, day=1) - timedelta(days=1)
        else:
            month_end_limit = current.replace(month=current.month + 1, day=1) - timedelta(days=1)
        month_end = min(month_end_limit, end_date)
        ranges.append((month_start, month_end))
        # Proximo mes
        if current.month == 12:
            current = current.replace(year=current.year + 1, month=1)
        else:
            current = current.replace(month=current.month + 1)
    return ranges


def inicio_da_janela(hoje, normal, max_dias=31):
    """Primeiro dia a pedir na corrida normal: em regra, 6 dias antes de hoje.

    Se a API esteve parada mais tempo do que isso, os dias que ficaram sem dados
    reais ja nao voltavam a ser pedidos. Nesse caso a janela comeca no primeiro
    deles, ate max_dias atras.
    """
    meses = {}
    dia = hoje - timedelta(days=max_dias)
    while dia < normal:
        year_month = dia.strftime("%Y-%m")
        if year_month not in meses:
            meses[year_month] = load_monthly_file(year_month)
        paises = meses[year_month].get(dia.isoformat(), {})
        reais = sum(1 for v in paises.values()
                    if v.get("production") and v.get("source", "real") == "real")
        if reais < len(COUNTRIES) / 2:
            return dia
        dia += timedelta(days=1)
    return normal


def main():
    global _parada, _prazo
    os.makedirs(DATA_DIR, exist_ok=True)

    # Configuração dos argumentos de linha de comando
    parser = argparse.ArgumentParser()
    parser.add_argument("--backfill", action="store_true",
                        help=f"Recolha histórica (default: {BACKFILL_START} -> ontem)")
    parser.add_argument("--start", metavar="AAAA-MM-DD",
                        help="Data inicial do backfill (implica --backfill)")
    parser.add_argument("--end", metavar="AAAA-MM-DD",
                        help="Data final do backfill (default: ontem)")
    parser.add_argument("--countries", nargs="+", help="Lista de países (ex: pt es)")
    args = parser.parse_args()

    # --start/--end implicam backfill: so nesse modo faz sentido um intervalo
    # arbitrario (o modo diario tem a janela fixa -6 dias -> amanha).
    backfill = bool(args.backfill or args.start or args.end)

    # Se fornecer países, usa esses. Se não, usa a lista completa (COUNTRIES)
    countries_to_run = [c.lower() for c in args.countries] if args.countries else COUNTRIES
   
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).date()
    today = datetime.now(timezone.utc).date()

    if backfill:
        def _parse_date(value, nome):
            try:
                return datetime.strptime(value, "%Y-%m-%d").date()
            except ValueError:
                print(f"ERRO: {nome} invalida: {value!r} (formato AAAA-MM-DD).",
                      file=sys.stderr)
                sys.exit(1)

        start_date = _parse_date(args.start or BACKFILL_START, "--start")
        end_date = _parse_date(args.end, "--end") if args.end else yesterday
        if start_date > end_date:
            print(f"ERRO: --start ({start_date}) e posterior a --end ({end_date}).",
                  file=sys.stderr)
            sys.exit(1)
        print(f"Modo BACKFILL: {start_date} a {end_date}")
    else:
        # Modo diario (corre as 14:30 UTC):
        # - Amanha: dados day-ahead ja devem estar disponiveis
        # - Hoje: re-verificar (pode ter sido incompleto na execucao anterior)
        # - 6 dias anteriores: corrigir atualizacoes tardias dos operadores de rede
        tomorrow = today + timedelta(days=1)
        start_date = today - timedelta(days=6)
        end_date = tomorrow
        # Depois de uma paragem longa da API, recuar ate ao primeiro dia por corrigir
        primeiro = start_date if args.countries else inicio_da_janela(today, start_date)
        if primeiro < start_date:
            start_date = primeiro
            print(f"Modo DIARIO: {start_date} a {end_date} (desde o primeiro dia sem dados reais)")
        else:
            print(f"Modo DIARIO: {start_date} a {end_date} (6 dias anteriores + hoje + amanha)")
        _prazo = time.monotonic() + MAX_MINUTOS * 60

    # Cache de ficheiros mensais carregados
    monthly_cache = {}
    latest_date = None

    # Limite ate ao qual um dia conta para o 'ultima_data' do metadata.
    #
    # Os paises em fuso EET (Finlandia, Balticos) publicam, na vista CET, os
    # primeiros slots do dia seguinte ao de amanha. Isso cria um dia com dois
    # paises em vinte e oito — nao e um dia disponivel, e nao deve ser
    # apresentado como "ultimo dia disponivel". Sem este corte o catalogo
    # declarava-se actualizado ate depois de amanha: o seletor de datas do site
    # deixava escolher um mapa praticamente vazio, e a validacao de frescura
    # ficava cega tres dias em vez de um, porque a data so comecava a envelhecer
    # dois dias depois de a recolha parar.
    #
    # O atualizar_mapa_precos_entsoe.py ja fazia isto (ver metadata_limit la);
    # este script e que nunca recebeu a guarda.
    metadata_limit = None if backfill else (today + timedelta(days=1)).isoformat()

    total_countries = len(countries_to_run)
    sem_dados = []  # paises que esta corrida nao conseguiu recolher

    for i, country in enumerate(countries_to_run, 1):
        if not backfill and (_parada or sem_tempo()):
            sem_dados += countries_to_run[i - 1:]
            break
        print(f"[{i}/{total_countries}] A recolher {country.upper()}...", end=" ")

        if backfill:
            # Em backfill, buscar mes a mes para evitar respostas muito grandes
            month_ranges = get_month_ranges(start_date, end_date)
            country_days = 0
            for m_start, m_end in month_ranges:
                try:
                    api_data = fetch_production(
                        country, m_start.isoformat(), m_end.isoformat()
                    )
                    daily_prod = compute_daily_production(
                        api_data, COUNTRY_TIMEZONES.get(country, "Europe/Berlin")
                    )

                    for date_str, stats in daily_prod.items():
                        year_month = date_str[:7]
                        if year_month not in monthly_cache:
                            monthly_cache[year_month] = load_monthly_file(year_month)
                        store_entry(monthly_cache, year_month, date_str, country, stats)
                        country_days += 1

                        if (latest_date is None or date_str > latest_date) and (
                                metadata_limit is None or date_str <= metadata_limit):
                            latest_date = date_str

                    time.sleep(5)  # Respeitar rate limits
                except Exception as e:
                    print(f"ERRO {country.upper()} ({m_start}-{m_end}): {e}")
                    time.sleep(3)

            print(f"{country_days} dias")
        else:
            # Modo diario: buscar intervalo completo
            try:
                api_data = fetch_production(
                    country, start_date.isoformat(), end_date.isoformat()
                )
                daily_prod = compute_daily_production(
                    api_data, COUNTRY_TIMEZONES.get(country, "Europe/Berlin")
                )

                for date_str, stats in daily_prod.items():
                    year_month = date_str[:7]
                    if year_month not in monthly_cache:
                        monthly_cache[year_month] = load_monthly_file(year_month)
                    # Marcar fonte: dados de hoje sao provisorios, restantes sao finais
                    if date_str == str(today):
                        stats["source"] = "provisional"
                    else:
                        stats["source"] = "real"
                    store_entry(monthly_cache, year_month, date_str, country, stats)

                    if (latest_date is None or date_str > latest_date) and (
                            metadata_limit is None or date_str <= metadata_limit):
                        latest_date = date_str

                days_found = len(daily_prod)
                print(f"OK ({days_found} dias)")
                time.sleep(5)
            except Exception as e:
                print(f"ERRO: {e}")
                sem_dados.append(country)
                time.sleep(1)

    # --- PREVISOES DAY-AHEAD (apenas modo diario) ---
    if not backfill:
        tomorrow = today + timedelta(days=1)
        today_str = str(today)
        tomorrow_str = str(tomorrow)
        yesterday_str = str(yesterday)

        print(f"\nA recolher previsões day-ahead ({today_str}, {tomorrow_str})...")
        _parada = False  # as previsoes sao outro pedido: tentar pelo menos o primeiro pais
        for i, country in enumerate(countries_to_run, 1):
            if _parada or sem_tempo():
                print(f"  Ficam por pedir as previsões de {total_countries - i + 1} país(es).")
                break
            print(f"  [{i}/{total_countries}] Previsão {country.upper()}...", end=" ")
            try:
                tz_name = COUNTRY_TIMEZONES.get(country, "Europe/Berlin")
                daily_fc = compute_daily_forecasts(country, tz_name)

                # Proxy para as categorias sem previsao: os dados REAIS de
                # ontem. Se ontem for ele proprio uma previsao — acontece
                # porque a API publica a producao real com ~2 dias de atraso —
                # a estimativa passaria a assentar noutra estimativa, e o erro
                # propaga-se de dia para dia. Nesse caso preferimos nao ter
                # proxy de todo.
                yesterday_ym = yesterday_str[:7]
                yesterday_entry = (
                    monthly_cache.get(yesterday_ym, {})
                    .get(yesterday_str, {})
                    .get(country, {})
                )
                if yesterday_entry.get("source") == "forecast":
                    yesterday_prod = {}
                else:
                    yesterday_prod = yesterday_entry.get("production", {})

                for date_str, fc_data in daily_fc.items():
                    year_month = date_str[:7]
                    if year_month not in monthly_cache:
                        monthly_cache[year_month] = load_monthly_file(year_month)

                    existing = (
                        monthly_cache[year_month]
                        .get(date_str, {})
                        .get(country)
                    )

                    if existing and existing.get("source") != "forecast":
                        # Dados reais existem - juntar sub-objeto de previsao
                        existing["forecast"] = fc_data
                    elif not yesterday_prod:
                        # Sem proxy, a entrada sintetica ficaria so com a
                        # solar/eolica previstas: total muito abaixo do real e
                        # ren_share de 100%. Aconteceu 10 vezes em Montenegro,
                        # com totais de 0.3 a 2.1 GWh/dia num pais que produz
                        # 6-7 e e dominado por lignito. Um dia sem dados e
                        # preferivel a um dia errado — guardamos so a previsao.
                        alvo = monthly_cache[year_month].setdefault(date_str, {})
                        if existing:
                            existing["forecast"] = fc_data
                        else:
                            alvo[country] = {"source": "forecast", "forecast": fc_data}
                    else:
                        # Sem dados reais - criar entrada de previsao
                        # Solar/eolica: da previsao; restantes: proxy de ontem
                        production = {}
                        total = 0.0
                        ren_total = 0.0

                        for cat in PRODUCTION_CATS:
                            if cat in fc_data:
                                production[cat] = fc_data[cat]
                            else:
                                production[cat] = yesterday_prod.get(cat, 0.0)
                            total += production[cat]
                            if cat in RENEWABLE_CATS:
                                ren_total += production[cat]

                        # Extras: usar previsao se disponivel (ex: load), senao proxy de ontem
                        for cat in EXTRA_CATS:
                            if cat in fc_data:
                                production[cat] = fc_data[cat]
                            else:
                                production[cat] = yesterday_prod.get(cat, 0.0)

                        ren_share = (
                            round((ren_total / total) * 100, 2)
                            if total > 0 else 0.0
                        )

                        entry = {
                            "ren_share": ren_share,
                            "production": production,
                            "total": round(total, 2),
                            "source": "forecast",
                            "forecast": fc_data,
                        }

                        monthly_cache[year_month].setdefault(
                            date_str, {}
                        )[country] = entry

                        if (latest_date is None or date_str > latest_date) and (
                                metadata_limit is None or date_str <= metadata_limit):
                            latest_date = date_str

                fc_days = len(daily_fc)
                print(f"OK ({fc_days} dias)")
                time.sleep(2.0)  # Pausa extra entre paises
            except Exception as e:
                print(f"ERRO: {e}")
                time.sleep(1)

        if not monthly_cache:
            # Codigo != 0, para a falha ficar a vista na lista de corridas
            print("\n::error::A Energy-Charts não respondeu a nenhum pedido: esta corrida não "
                  "recolheu nada e os ficheiros ficam como estavam.")
            sys.exit(1)
        if sem_dados:
            print(f"\n::warning::Sem produção nova da Energy-Charts em {len(sem_dados)} de "
                  f"{total_countries} países: {', '.join(c.upper() for c in sem_dados)}")

    # Guardar todos os ficheiros mensais atualizados
    print(f"\nA guardar {len(monthly_cache)} ficheiro(s) mensal(is)...")
    for year_month, data in sorted(monthly_cache.items()):
        save_monthly_file(year_month, data)
        num_days = len(data)
        print(f"  {year_month}.json ({num_days} dias)")

    # Guardar metadata
    if latest_date:
        gravada = save_metadata(latest_date)
        if gravada == latest_date:
            print(f"\nMetadata: ultima_data = {gravada}")
        else:
            print(f"\nMetadata: ultima_data mantida em {gravada} "
                  f"(esta corrida so chegou a {latest_date})")

    print("Concluido!")


if __name__ == "__main__":
    main()
