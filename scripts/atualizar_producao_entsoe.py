"""
Script de recolha INTRA-DIARIA para a pagina balanco-europa.html.

Fonte unica: ENTSO-E Transparency Platform (web-api.tp.entsoe.eu).
Obrigatorio: variavel de ambiente ENTSOE_TOKEN.

Endpoints utilizados:
  A75 / A16 — Actual generation per type (Solar, Wind, Nuclear, Gas, etc., + Pumped Storage in/out)
  A65 / A16 — Total Load actual
  A65 / A01 — Total Load forecast (day-ahead)
  A11      — Cross-border physical flow actual (saldo importador realizado)
  A09 / A01 — Day-ahead scheduled commercial exchanges (saldo importador previsto)
  A69 / A01 — Wind & Solar generation forecast (day-ahead)
  A69 / A40 — Wind & Solar generation forecast (intraday refresh; quando disponivel)
  A71 / A01 — Total generation forecast (day-ahead)
  A44      — Day-ahead auction prices (EUR/MWh)

Modos:
  python atualizar_producao_entsoe.py                     # diario: ultimos 10 dias (~2 semanas ISO)
  python atualizar_producao_entsoe.py --days 2            # ontem + hoje (semana ISO correspondente)
  python atualizar_producao_entsoe.py --weeks 1          # so a semana ISO atual
  python atualizar_producao_entsoe.py --weeks 3          # ultimas 3 semanas ISO
  python atualizar_producao_entsoe.py --countries pt,es  # so PT e ES (combinavel com --days/--weeks)
  python atualizar_producao_entsoe.py --backfill         # desde 2026-01-01
  python atualizar_producao_entsoe.py --lacunas --weeks 8 --countries pt,es
                                                         # só repõe a previsão da véspera que falta
  python atualizar_producao_entsoe.py --weeks 1 --minutos 180
                                                         # termina ao fim de 180 minutos, com o que já tiver

Os países são pedidos 3 de cada vez (PARALELO), primeiro os que estão há mais tempo sem atualização.
Quando o prazo (--minutos) acaba a meio, os já recolhidos ficam gravados e os que faltam são os
primeiros da corrida seguinte.

Previsão da véspera que falta: a ENTSO-E às vezes ainda não a tem quando a semana é pedida (ou a
resposta vem incompleta), e a semana só volta a ser pedida durante 3 semanas. Por isso:
  - ao gravar uma semana, a previsão nova junta-se à que o ficheiro já tinha (onde a nova não tem
    valor, fica o antigo), para uma resposta incompleta não apagar o que estava;
  - --lacunas procura, nas semanas pedidas, horas já com o valor real e sem a previsão do vento ou
    do consumo (6 horas seguidas ou mais; a solar e a eólica no mar não contam, porque vêm vazias de
    noite ou quando o valor se repete) e volta a
    pedir só a previsão dessas semanas, preenchendo só o que falta.

Guarda 1 ficheiro por pais-semana ISO (local time do pais):
  data/producao/producao-entsoe/{cc}/{YYYY}-W{WW}.json
  data/producao/producao-entsoe/metadata.json

Estrutura JSON (mantida compativel com a versao Energy-Charts anterior):
{
  country, iso_year, iso_week, timezone, interval_minutes,
  start_local, end_local, last_actual_ts,
  unix_seconds:        [...],                        # grid actuals
  production_types:    [{name, data:[...]}, ...],   # actuals por fonte (A75 + Load A65 + Cross-border A11)
  forecast: {                                        # forecasts (A69 + A65/A01)
    unix_seconds: [...],
    by_name: { "Solar":[...], "Wind onshore":[...], "Wind offshore":[...], "Load":[...] }
  },
  price:               {unix_seconds, values, bzn, unit},   # A44
  exchanges_forecast:  {unix_seconds, net_mw, by_neighbor}, # A09
  total_generation_forecast_entsoe: {unix_seconds, values},  # A71/A01 (day-ahead)
  wind_solar_forecast_intraday_entsoe: {unix_seconds, by_name}  # A69/A40 (intraday, opcional)
}
"""

import json
import os
import sys
import time
import bisect
import statistics
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import entsoe_client


COUNTRIES = [
    "at", "be", "bg", "ch", "cz", "de", "dk", "ee", "es", "fi",
    "fr", "gr", "hr", "hu", "ie", "it", "lt", "lv", "me", "nl",
    "no", "pl", "pt", "ro", "rs", "se", "si", "sk",
    # Balcãs com mix parcial na ENTSO-E (ver probe_entsoe_paises.py)
    "al", "mk", "xk",
    # Publicam geração (A75) mas não preços day-ahead (A44) — confirmado com
    # o sondar_zonas_producao_entsoe.py. Por isso não estão no mapa de preços.
    "ba", "cy", "ge", "md",
]

COUNTRY_TIMEZONES = {
    "at": "Europe/Vienna", "be": "Europe/Brussels", "ch": "Europe/Zurich",
    "cz": "Europe/Prague", "de": "Europe/Berlin",
    "dk": "Europe/Copenhagen", "es": "Europe/Madrid", "fr": "Europe/Paris",
    "hr": "Europe/Zagreb", "hu": "Europe/Budapest", "it": "Europe/Rome",
    "me": "Europe/Podgorica", "nl": "Europe/Amsterdam", "no": "Europe/Oslo",
    "pl": "Europe/Warsaw", "rs": "Europe/Belgrade",
    "se": "Europe/Stockholm", "si": "Europe/Ljubljana", "sk": "Europe/Bratislava",
    "pt": "Europe/Lisbon", "ie": "Europe/Dublin",
    "bg": "Europe/Sofia", "ee": "Europe/Tallinn",
    "fi": "Europe/Helsinki", "gr": "Europe/Athens",
    "lt": "Europe/Vilnius", "lv": "Europe/Riga",
    "ro": "Europe/Bucharest",
    "al": "Europe/Tirane", "mk": "Europe/Skopje", "xk": "Europe/Belgrade",
    "ba": "Europe/Sarajevo", "cy": "Asia/Nicosia",
    "ge": "Asia/Tbilisi", "md": "Europe/Chisinau",
}

# Caminho ancorado no diretório do script (e não no cwd), para funcionar
# quando corrido da raiz do repositório dados-energia ou de scripts/.
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
DATA_DIR = os.path.join(ROOT_DIR, "data", "producao", "producao-entsoe")
BACKFILL_START = "2026-01-01"
# Países pedidos ao mesmo tempo. Quase todo o tempo é espera pela resposta da ENTSO-E (15 s por
# pedido em dezembro de 2026), e com 3 fica-se longe do limite de 400 pedidos por minuto.
PARALELO = 3
ROUND_DECIMALS = 1     # MW
PRICE_DECIMALS = 2     # EUR/MWh


# ---------- Helpers de ISO week + alinhamento ----------

def iso_week_bounds_local(iso_year, iso_week, tz):
    monday_naive = datetime.strptime(f"{iso_year}-W{iso_week:02d}-1", "%G-W%V-%u")
    start_local = monday_naive.replace(tzinfo=tz)
    end_local = (monday_naive + timedelta(days=7)).replace(tzinfo=tz)
    return start_local, end_local


def weeks_between(start_date, end_date):
    seen = set()
    d = start_date
    while d <= end_date:
        iso = d.isocalendar()
        key = (iso.year, iso.week)
        if key not in seen:
            seen.add(key)
            yield key
        d += timedelta(days=1)


def _align_to_grid(series, grid_sorted):
    """Alinha [(ts,val)] a uma grid ordenada usando match exacto + nearest-neighbor
    dentro de tolerancia (metade do intervalo da serie origem). Devolve lista
    com len(grid_sorted), None onde nao ha match.
    """
    if not series:
        return [None] * len(grid_sorted)
    series_dict = {ts: val for ts, val in series}
    if not series_dict:
        return [None] * len(grid_sorted)
    series_ts = sorted(series_dict.keys())
    if len(series_ts) >= 2:
        series_interval = series_ts[1] - series_ts[0]
    else:
        series_interval = 3600
    tol = max(60, series_interval // 2)

    out = []
    for g in grid_sorted:
        if g in series_dict:
            out.append(series_dict[g])
            continue
        # Busca binaria do mais proximo
        if g <= series_ts[0]:
            best = series_ts[0]
        elif g >= series_ts[-1]:
            best = series_ts[-1]
        else:
            lo, hi = 0, len(series_ts) - 1
            while lo + 1 < hi:
                mid = (lo + hi) // 2
                if series_ts[mid] <= g:
                    lo = mid
                else:
                    hi = mid
            best = series_ts[lo] if abs(series_ts[lo] - g) <= abs(series_ts[hi] - g) else series_ts[hi]
        if abs(best - g) <= tol:
            out.append(series_dict[best])
        else:
            out.append(None)
    return out


def _alinhar_por_patamar(series, grid_sorted):
    """Alinha [(ts,val)] a uma grid propagando cada valor ate ao ponto seguinte.

    Diferente do _align_to_grid, que faz vizinho-mais-proximo com tolerancia
    simetrica de meio intervalo: para somar zonas e preciso semantica de
    PATAMAR. Um valor horario vale para a hora toda, incluindo o quarto a
    +45 min — que o vizinho-mais-proximo descartava por ficar a 45 min do
    ponto, acima da tolerancia de 30. Era uma fuga de 1 em cada 4 quartos.

    Nao propaga para alem do patamar do proprio valor, para nao inventar dados
    depois do fim da serie de uma zona.
    """
    if not series:
        return [None] * len(grid_sorted)
    pontos = sorted({ts: val for ts, val in series}.items())
    ts_list = [t for t, _ in pontos]
    if len(ts_list) >= 2:
        intervalo = min(b - a for a, b in zip(ts_list, ts_list[1:]))
    else:
        intervalo = 3600

    saida = []
    for g in grid_sorted:
        i = bisect.bisect_right(ts_list, g) - 1
        if i < 0:
            saida.append(None)
            continue
        t, val = pontos[i]
        saida.append(val if g < t + intervalo else None)
    return saida


def _somar_zonas(parciais):
    """Soma as series A75 das varias zonas de um pais.

    Cada zona pode publicar com resolucao diferente (IT-North a 15 min,
    IT-Sicily a 60 min, por exemplo). Somar por timestamp exato deixaria a
    zona horaria de fora em 3 de cada 4 quartos e baixaria o total. Por isso
    alinhamos cada zona a grid uniao com o _align_to_grid, cuja tolerancia de
    meio intervalo propaga o valor horario pelos quartos.

    Um instante entra no total se pelo menos uma zona tiver valor la; zonas
    sem valor nesse instante nao sao contadas como zero. Nao e exato quando
    uma zona tem um buraco real no meio da serie — nesse caso o total fica
    subestimado nesse instante — mas e preferivel a alternativa, que era
    perder a zona inteira.
    """
    if len(parciais) == 1:
        return parciais[0]

    tipos = set()
    for p in parciais:
        tipos.update(p)

    # UMA grid comum a todos os tipos, nao uma por tipo. O collect_actuals
    # alinha depois por match exato, portanto um tipo que so exista numa zona
    # horaria ficaria com nulos em 3 de cada 4 quartos da grid quarto-horaria
    # — o artefacto de "pente" nos graficos. Com a grid partilhada, todas as
    # series tem valor em todos os instantes onde ha dados.
    grid = sorted({ts for p in parciais for s in p.values() for ts, _ in s})
    if not grid:
        return {}

    somado = {}
    for tipo in sorted(tipos):
        series = [p[tipo] for p in parciais if p.get(tipo)]
        if not series:
            continue
        alinhadas = [_alinhar_por_patamar(s, grid) for s in series]
        pontos = []
        for i, ts in enumerate(grid):
            vals = [a[i] for a in alinhadas if a[i] is not None]
            if vals:
                pontos.append((ts, sum(vals)))
        if pontos:
            somado[tipo] = pontos
    return somado


# ---------- Collectors ENTSO-E ----------

def collect_actuals(country, start_local, end_local, token):
    """A75 + A65/A16 + A11 → formato production_types compatível com versão anterior.

    Devolve dict {interval_minutes, unix_seconds, last_actual_ts, production_types}.
    Returns None se A75 falhar (sem actuals = sem dados úteis).
    """
    eic = entsoe_client.EIC_MAP.get(country)
    if not eic:
        return None

    # 1. A75 — generation per PSR type, somando todas as zonas do pais.
    # Paises mono-zona fazem um so pedido, exatamente como antes.
    zonas = entsoe_client.zonas_geracao(country)
    parciais = []
    for zona_eic in zonas:
        try:
            parcial = entsoe_client.fetch_actual_generation(
                zona_eic, start_local, end_local, token)
            time.sleep(0.6)
        except Exception as e:
            print(f"  [A75 {country}/{zona_eic}: {e}]")
            continue
        if parcial:
            parciais.append(parcial)

    if not parciais:
        return None
    if len(zonas) > 1:
        print(f"  {country.upper()}: {len(parciais)}/{len(zonas)} zonas")
    gen_typed = _somar_zonas(parciais)
    if not gen_typed:
        return None

    # Determinar grid (uniao de timestamps) e filtrar à janela local
    start_ts = int(start_local.timestamp())
    end_ts = int(end_local.timestamp())
    grid = set()
    for series in gen_typed.values():
        for (ts, _v) in series:
            if start_ts <= ts < end_ts:
                grid.add(ts)
    grid_sorted = sorted(grid)
    if not grid_sorted:
        return None

    # Intervalo: MEDIANA dos espacamentos, nao o primeiro.
    # Usar so o primeiro par dava valores absurdos quando a semana comeca com
    # um buraco — o Chipre teve uma semana com interval_minutes=1320 (22h)
    # porque faltavam os primeiros dias. A mediana e imune a esses extremos.
    if len(grid_sorted) >= 2:
        gaps = [b - a for a, b in zip(grid_sorted, grid_sorted[1:])]
        interval_min = max(1, int(statistics.median(gaps)) // 60)
    else:
        interval_min = 60

    # 2. A65 / A16 — Load actual
    try:
        load_actual = entsoe_client.fetch_total_load(eic, start_local, end_local, token, forecast=False)
        time.sleep(0.5)
    except Exception as e:
        print(f"  [A65 actual {country}: {e}]")
        load_actual = []

    # 3. A11 — Cross-border physical flow (saldo)
    try:
        cb = entsoe_client.get_net_cross_border_actual(country, start_local, end_local, token)
    except Exception as e:
        print(f"  [A11 {country}: {e}]")
        cb = None

    # Construir production_types alinhados à grid
    production_types = []
    last_actual_ts = None

    for name, series in gen_typed.items():
        series_dict = {ts: val for ts, val in series}
        data = []
        for g in grid_sorted:
            v = series_dict.get(g)
            if v is None:
                data.append(None)
            else:
                data.append(round(float(v), ROUND_DECIMALS))
                if last_actual_ts is None or g > last_actual_ts:
                    last_actual_ts = g
        production_types.append({"name": name, "data": data})

    # Load
    if load_actual:
        load_aligned = _align_to_grid(load_actual, grid_sorted)
        production_types.append({
            "name": "Load",
            "data": [round(float(v), ROUND_DECIMALS) if v is not None else None for v in load_aligned],
        })

    # Cross-border (saldo: positivo = importação, negativo = exportação)
    if cb and cb.get("unix_seconds"):
        cb_series = list(zip(cb["unix_seconds"], cb["net_mw"]))
        cb_aligned = _align_to_grid(cb_series, grid_sorted)
        production_types.append({
            "name": "Cross border electricity trading",
            "data": [round(float(v), ROUND_DECIMALS) if v is not None else None for v in cb_aligned],
        })

    return {
        "interval_minutes": interval_min,
        "unix_seconds": grid_sorted,
        "last_actual_ts": last_actual_ts,
        "production_types": production_types,
    }


def collect_forecast(country, start_local, end_local, token):
    """A69 (Solar/Wind on/off) + A65/A01 (Load forecast) → formato forecast.

    Devolve dict {unix_seconds, by_name}.
    """
    eic = entsoe_client.EIC_MAP.get(country)
    if not eic:
        return None

    try:
        ws_typed = entsoe_client.fetch_wind_solar_forecast(eic, start_local, end_local, token)
        time.sleep(0.5)
    except Exception as e:
        print(f"  [A69 {country}: {e}]")
        ws_typed = {}

    try:
        load_fc = entsoe_client.fetch_total_load(eic, start_local, end_local, token, forecast=True)
        time.sleep(0.5)
    except Exception as e:
        print(f"  [A65 forecast {country}: {e}]")
        load_fc = []

    if not ws_typed and not load_fc:
        return None

    start_ts = int(start_local.timestamp())
    end_ts = int(end_local.timestamp())

    # Grid: união de timestamps na janela
    grid = set()
    for series in ws_typed.values():
        for (ts, _v) in series:
            if start_ts <= ts < end_ts:
                grid.add(ts)
    for (ts, _v) in load_fc:
        if start_ts <= ts < end_ts:
            grid.add(ts)
    grid_sorted = sorted(grid)
    if not grid_sorted:
        return None

    by_name = {}
    for name, series in ws_typed.items():
        series_dict = {ts: val for ts, val in series}
        aligned = []
        for g in grid_sorted:
            v = series_dict.get(g)
            aligned.append(round(float(v), ROUND_DECIMALS) if v is not None else None)
        by_name[name] = aligned

    if load_fc:
        load_aligned = _align_to_grid(load_fc, grid_sorted)
        by_name["Load"] = [
            round(float(v), ROUND_DECIMALS) if v is not None else None for v in load_aligned
        ]

    return {"unix_seconds": grid_sorted, "by_name": by_name}


def collect_wind_solar_forecast_intraday(country, start_local, end_local, token):
    """A69 / A40 — Wind & Solar forecast intraday.

    Devolve dict {unix_seconds, by_name} com apenas Solar / Wind onshore / Wind offshore
    (sem Load, que so existe em day-ahead). Devolve None se nao houver dados.
    """
    eic = entsoe_client.EIC_MAP.get(country)
    if not eic:
        return None
    try:
        ws_typed = entsoe_client.fetch_wind_solar_forecast_intraday(eic, start_local, end_local, token)
        time.sleep(0.5)
    except Exception as e:
        print(f"  [A69/A40 {country}: {e}]")
        return None
    if not ws_typed:
        return None
    start_ts = int(start_local.timestamp())
    end_ts = int(end_local.timestamp())
    grid = set()
    for series in ws_typed.values():
        for (ts, _v) in series:
            if start_ts <= ts < end_ts:
                grid.add(ts)
    grid_sorted = sorted(grid)
    if not grid_sorted:
        return None
    by_name = {}
    for name, series in ws_typed.items():
        # Ignorar entradas que nao sao Solar/Wind onshore/Wind offshore (defesa)
        if name not in ("Solar", "Wind onshore", "Wind offshore"):
            continue
        series_dict = {ts: val for ts, val in series}
        aligned = []
        for g in grid_sorted:
            v = series_dict.get(g)
            aligned.append(round(float(v), ROUND_DECIMALS) if v is not None else None)
        by_name[name] = aligned
    if not by_name:
        return None
    return {"unix_seconds": grid_sorted, "by_name": by_name}


def collect_price(country, start_local, end_local, token):
    """A44 → bloco price."""
    eic = entsoe_client.EIC_MAP.get(country)
    if not eic:
        return None
    try:
        prices = entsoe_client.fetch_day_ahead_prices(eic, start_local, end_local, token)
        time.sleep(0.5)
    except Exception as e:
        print(f"  [A44 {country}: {e}]")
        return None
    if not prices:
        return None
    start_ts = int(start_local.timestamp())
    end_ts = int(end_local.timestamp())
    secs, vals = [], []
    for ts, val in prices:
        if start_ts <= ts < end_ts and val is not None:
            secs.append(ts)
            vals.append(round(float(val), PRICE_DECIMALS))
    if not secs:
        return None
    return {
        "unix_seconds": secs,
        "values": vals,
        "bzn": eic,
        "unit": "EUR/MWh",
    }


def collect_exchanges_forecast(country, start_local, end_local, token):
    """A09 — saldo importador previsto (day-ahead)."""
    try:
        result = entsoe_client.get_net_imports_forecast(
            country, start_local, end_local, token, verbose=False,
        )
    except Exception as e:
        print(f"  [A09 {country}: {e}]")
        return None
    if not result:
        return None
    return {
        "unix_seconds": result["unix_seconds"],
        "net_mw": result["net_mw"],
        "by_neighbor": result.get("by_neighbor", {}),
        "source": "ENTSO-E A09 day-ahead",
    }


def collect_total_generation_forecast(country, start_local, end_local, token):
    """A71 — Total generation forecast day-ahead."""
    eic = entsoe_client.EIC_MAP.get(country)
    if not eic:
        return None
    try:
        series = entsoe_client.fetch_total_generation_forecast(eic, start_local, end_local, token)
        time.sleep(0.5)
    except Exception as e:
        print(f"  [A71 {country}: {e}]")
        return None
    if not series:
        return None
    start_ts = int(start_local.timestamp())
    end_ts = int(end_local.timestamp())
    secs, vals = [], []
    for ts, val in series:
        if start_ts <= ts < end_ts and val is not None:
            secs.append(ts)
            vals.append(round(float(val), ROUND_DECIMALS))
    if not secs:
        return None
    return {"unix_seconds": secs, "values": vals}


# ---------- I/O ----------

def week_filepath(country, iso_year, iso_week):
    return os.path.join(DATA_DIR, country, f"{iso_year}-W{iso_week:02d}.json")


def ler_semana(country, iso_year, iso_week):
    fp = week_filepath(country, iso_year, iso_week)
    if not os.path.exists(fp):
        return None
    try:
        with open(fp, "r", encoding="utf-8") as f:
            return json.load(f)
    except (ValueError, OSError):
        return None


def juntar_previsao(nova, antiga):
    """A previsão nova com a que estava no ficheiro: em cada instante fica o valor novo e, onde a resposta
    nova não tem valor (ou nem tem o instante), o antigo. Devolve (previsão, n.º de valores repostos)."""
    if not antiga or not antiga.get("unix_seconds"):
        return nova, 0
    if not nova or not nova.get("unix_seconds"):
        return antiga, sum(1 for s in antiga.get("by_name", {}).values() for v in s if v is not None)
    grid = sorted(set(nova["unix_seconds"]) | set(antiga["unix_seconds"]))
    i_n = {t: i for i, t in enumerate(nova["unix_seconds"])}
    i_a = {t: i for i, t in enumerate(antiga["unix_seconds"])}
    by_name, repostos = {}, 0
    for nome in list(nova["by_name"]) + [n for n in antiga["by_name"] if n not in nova["by_name"]]:
        vn, va = nova["by_name"].get(nome), antiga["by_name"].get(nome)
        out = []
        for t in grid:
            v = vn[i_n[t]] if vn is not None and t in i_n else None
            if v is None and va is not None and t in i_a and va[i_a[t]] is not None:
                v = va[i_a[t]]
                repostos += 1
            out.append(v)
        by_name[nome] = out
    return {"unix_seconds": grid, "by_name": by_name}, repostos


def save_week(country, iso_year, iso_week, tz_name, start_local, end_local,
              actuals, forecast, price, exchanges, total_gen_fc, ws_fc_intraday):
    filepath = week_filepath(country, iso_year, iso_week)
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    # A previsão da véspera não se perde: o que a resposta nova não trouxe fica como estava
    antigo = ler_semana(country, iso_year, iso_week)
    forecast, repostos = juntar_previsao(forecast, (antigo or {}).get("forecast"))
    if repostos:
        print(f"  {country.upper()}: (previsão: {repostos} valores que a ENTSO-E não devolveu agora ficam como estavam)")
    body = {
        "country": country,
        "iso_year": iso_year,
        "iso_week": iso_week,
        "start_local": start_local.strftime("%Y-%m-%dT%H:%M:%S"),
        "end_local": end_local.strftime("%Y-%m-%dT%H:%M:%S"),
        "timezone": tz_name,
        "interval_minutes": actuals["interval_minutes"],
        "unix_seconds": actuals["unix_seconds"],
        "last_actual_ts": actuals.get("last_actual_ts"),
        "production_types": actuals["production_types"],
    }
    if forecast:
        body["forecast"] = {
            "unix_seconds": forecast["unix_seconds"],
            "by_name": forecast["by_name"],
        }
    if price:
        body["price"] = price
    if exchanges:
        body["exchanges_forecast"] = exchanges
    if total_gen_fc:
        body["total_generation_forecast_entsoe"] = total_gen_fc
    if ws_fc_intraday:
        body["wind_solar_forecast_intraday_entsoe"] = ws_fc_intraday
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(body, f, ensure_ascii=False, separators=(",", ":"))


def load_metadata():
    fp = os.path.join(DATA_DIR, "metadata.json")
    if os.path.exists(fp):
        with open(fp, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_metadata(meta):
    """Grava o metadata FUNDINDO com o que ja esta em disco.

    O meta em memoria foi carregado no arranque e so tem os paises desta
    corrida. Escreve-lo tal e qual apagaria as entradas de qualquer outra
    corrida que tivesse terminado entretanto — o que impedia correr varios
    paises em paralelo, unica forma pratica de acelerar (a latencia do
    ENTSO-E domina, e o limite deles e 400 pedidos/minuto).
    """
    fp = os.path.join(DATA_DIR, "metadata.json")
    os.makedirs(DATA_DIR, exist_ok=True)

    em_disco = {}
    if os.path.exists(fp):
        try:
            with open(fp, "r", encoding="utf-8") as f:
                em_disco = json.load(f)
        except (ValueError, OSError):
            em_disco = {}

    em_disco.update(meta)
    with open(fp, "w", encoding="utf-8") as f:
        json.dump(em_disco, f, ensure_ascii=False, indent=2, sort_keys=True)


# ---------- Previsões em falta (--lacunas) ----------

LACUNA_MIN_S = 6 * 3600     # um buraco conta a partir de 6 horas seguidas sem previsão
# A solar vem vazia de noite e a eólica no mar (pequena) fica horas no mesmo valor, que a ENTSO-E não repete
# (curva A03): só a eólica em terra e o consumo servem para ver se falta a previsão
SERIES_LACUNA = ("Wind onshore", "Load")


def lacunas_semana(d, esperadas):
    """Os buracos da previsão da véspera numa semana: [(série, início, fim)] com 6 h ou mais seguidas sem valor,
    entre os instantes que já têm o valor real (até last_actual_ts). esperadas: as séries que o país publica."""
    fc = d.get("forecast") or {}
    i_f = {t: i for i, t in enumerate(fc.get("unix_seconds", []))}
    by = fc.get("by_name", {})
    ultimo = d.get("last_actual_ts") or 0
    ts = [t for t in d.get("unix_seconds", []) if t <= ultimo]
    if not ts:
        return []
    passo = (d.get("interval_minutes") or 60) * 60
    out = []
    for nome in esperadas:
        serie = by.get(nome)
        ini = None
        for t in ts + [None]:
            falta = t is not None and (serie is None or t not in i_f or serie[i_f[t]] is None)
            if falta and ini is None:
                ini = t
            elif not falta and ini is not None:
                fim = (t if t is not None else ts[-1] + passo)
                if fim - ini >= LACUNA_MIN_S:
                    out.append((nome, ini, fim))
                ini = None
    return out


def completar_previsoes(country, week_list, token):
    """Volta a pedir a previsão da véspera das semanas com buracos e preenche só o que falta."""
    tz = ZoneInfo(COUNTRY_TIMEZONES.get(country, "Europe/Berlin"))
    # As séries que o país publica: as que aparecem na previsão de alguma das semanas
    esperadas = set()
    for (y, w) in week_list:
        d = ler_semana(country, y, w)
        if d:
            esperadas |= set((d.get("forecast") or {}).get("by_name", {})) & set(SERIES_LACUNA)
    pedidas = repostas = 0
    for (y, w) in week_list:
        d = ler_semana(country, y, w)
        if not d:
            continue
        buracos = lacunas_semana(d, sorted(esperadas))
        if not buracos:
            continue
        horas = sum(f - i for _, i, f in buracos) / 3600
        start_local, end_local = iso_week_bounds_local(y, w, tz)
        try:
            nova = collect_forecast(country, start_local, end_local, token)
        except Exception as e:
            print(f"  {y}-W{w:02d}: ERRO ao pedir a previsão: {e}")
            continue
        pedidas += 1
        antiga = d.get("forecast")
        # Fica o que estava; a resposta nova só preenche os vazios
        junta, n = juntar_previsao(antiga, nova) if antiga else (nova, 0)
        if not antiga and nova:
            n = sum(1 for s in nova["by_name"].values() for v in s if v is not None)
        if n and junta:
            d["forecast"] = junta
            with open(week_filepath(country, y, w), "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
            restam = sum(f - i for _, i, f in lacunas_semana(d, sorted(esperadas))) / 3600
            repostas += 1
            print(f"  {y}-W{w:02d}: {horas:.0f} h sem previsão -> {n} valores repostos; ficam {restam:.0f} h")
        else:
            print(f"  {y}-W{w:02d}: {horas:.0f} h sem previsão; a ENTSO-E continua sem ela")
        time.sleep(1.0)
    return pedidas, repostas


# ---------- Pipeline ----------

def process_country_weeks(country, week_list, token):
    """Recolhe e grava as semanas do país. Devolve (semanas gravadas, completo); completo é False
    quando o prazo (--minutos) acabou a meio."""
    tz_name = COUNTRY_TIMEZONES.get(country, "Europe/Berlin")
    tz = ZoneInfo(tz_name)
    ok = 0
    for (iso_year, iso_week) in week_list:
        start_local, end_local = iso_week_bounds_local(iso_year, iso_week, tz)
        try:
            actuals = collect_actuals(country, start_local, end_local, token)
            # Vazio porque o país não publicou, ou porque a ENTSO-E deixou de responder? No segundo caso
            # espera que ela volte (até ao prazo): saltando os países, uma falha de poucos minutos
            # chegava para percorrer a lista toda sem recolher nada.
            while actuals is None and entsoe_client.PRAZO and not entsoe_client.responde(token):
                print(f"  {country.upper()}: a ENTSO-E não responde; nova tentativa dentro de 1 minuto")
                time.sleep(60)
                actuals = collect_actuals(country, start_local, end_local, token)
            if actuals is None:
                print(f"  {country.upper()} {iso_year}-W{iso_week:02d}: sem actuals (skip)")
                time.sleep(1.0)
                continue

            forecast = collect_forecast(country, start_local, end_local, token)
            price = collect_price(country, start_local, end_local, token)
            exchanges = collect_exchanges_forecast(country, start_local, end_local, token)
            total_gen_fc = collect_total_generation_forecast(country, start_local, end_local, token)
            ws_fc_id = collect_wind_solar_forecast_intraday(country, start_local, end_local, token)

            save_week(
                country, iso_year, iso_week, tz_name,
                start_local, end_local, actuals, forecast, price, exchanges,
                total_gen_fc, ws_fc_id,
            )
            ok += 1
            tags = (
                "A"  # actuals (A75) — guaranteed if we got here
                + ("F" if forecast else "-")    # A69 + A65/A01
                + ("f" if ws_fc_id else "-")    # A69/A40 (intraday W&S)
                + ("P" if price else "-")       # A44
                + ("X" if exchanges else "-")   # A09
                + ("G" if total_gen_fc else "-")  # A71 day-ahead
            )
            print(f"  {country.upper()} {iso_year}-W{iso_week:02d}: OK [{tags}]")
            time.sleep(1.0)
        except entsoe_client.SemTempo:
            return ok, False
        except Exception as e:
            print(f"  {country.upper()} {iso_year}-W{iso_week:02d}: ERRO {e}")
            time.sleep(2.5)
    return ok, True


def main():
    token = os.environ.get("ENTSOE_TOKEN")
    if not token:
        print("ERRO: variavel de ambiente ENTSOE_TOKEN nao definida.")
        sys.exit(1)

    os.makedirs(DATA_DIR, exist_ok=True)
    backfill = "--backfill" in sys.argv
    today_utc = datetime.now(timezone.utc).date()

    # --weeks N / --days N  definem a janela; cada um recolhe as semanas ISO que
    # cobrem essa janela (o ficheiro guardado é sempre por semana ISO).
    #   --weeks 1 = so a semana atual;  --weeks 3 = ultimas 3 semanas
    #   --days 2  = ontem + hoje (1 semana; 2 semanas se atravessar segunda)
    def _parse_int_flag(name):
        for ai, arg in enumerate(sys.argv):
            if arg == name and ai + 1 < len(sys.argv):
                src = sys.argv[ai + 1]
            elif arg.startswith(name + "="):
                src = arg.split("=", 1)[1]
            else:
                continue
            try:
                return max(1, int(src))
            except ValueError:
                print(f"ERRO: {name} requer um inteiro >= 1.")
                sys.exit(1)
        return None
    weeks_arg = _parse_int_flag("--weeks")
    days_arg = _parse_int_flag("--days")
    # --minutos N   prazo da recolha. Sem ele, uma corrida que chegue ao timeout do workflow é
    # cancelada e perde tudo, porque o commit é o último passo.
    minutos_arg = _parse_int_flag("--minutos")
    if minutos_arg:
        entsoe_client.PRAZO = time.monotonic() + minutos_arg * 60

    # --countries pt,es,fr   filtra a lista por códigos (case-insensitive, ignora desconhecidos)
    selected_countries = COUNTRIES
    for ai, arg in enumerate(sys.argv):
        if arg == "--countries" and ai + 1 < len(sys.argv):
            requested = [c.strip().lower() for c in sys.argv[ai + 1].split(",") if c.strip()]
            unknown = [c for c in requested if c not in COUNTRIES]
            if unknown:
                print(f"AVISO: códigos desconhecidos ignorados: {', '.join(unknown)}")
            selected_countries = [c for c in requested if c in COUNTRIES]
            if not selected_countries:
                print(f"ERRO: nenhum código válido em --countries. Disponíveis: {', '.join(COUNTRIES)}")
                sys.exit(1)
            break
        if arg.startswith("--countries="):
            requested = [c.strip().lower() for c in arg.split("=", 1)[1].split(",") if c.strip()]
            selected_countries = [c for c in requested if c in COUNTRIES]
            if not selected_countries:
                print(f"ERRO: nenhum código válido em --countries.")
                sys.exit(1)
            break

    if backfill:
        start = datetime.strptime(BACKFILL_START, "%Y-%m-%d").date()
        end = today_utc + timedelta(days=1)
        print(f"Modo BACKFILL: {start} -> {end}")
    elif weeks_arg is not None:
        # Recua (N-1) semanas; weeks_between(start, end) cobre N semanas ISO
        start = today_utc - timedelta(days=7 * (weeks_arg - 1))
        end = today_utc + timedelta(days=1)
        print(f"Modo SEMANAS ({weeks_arg}): {start} -> {end}")
    elif days_arg is not None:
        # Recua (N-1) dias; processa a(s) semana(s) ISO que cobrem esses dias
        start = today_utc - timedelta(days=(days_arg - 1))
        end = today_utc + timedelta(days=1)
        print(f"Modo DIAS ({days_arg}): {start} -> {end}")
    else:
        start = today_utc - timedelta(days=10)
        end = today_utc + timedelta(days=1)
        print(f"Modo DIARIO: {start} -> {end}")

    if selected_countries is not COUNTRIES:
        print(f"Países seleccionados: {', '.join(c.upper() for c in selected_countries)}")

    if "--lacunas" in sys.argv:
        # Só repõe a previsão da véspera que falta; não mexe no resto nem no metadata.json
        print("Previsões em falta (só a previsão da véspera)")
        tot_p = tot_r = 0
        for i, country in enumerate(selected_countries, 1):
            weeks = list(weeks_between(start, end))
            print(f"[{i}/{len(selected_countries)}] {country.upper()} ({len(weeks)} semana(s))")
            try:
                p, r = completar_previsoes(country, weeks, token)
            except entsoe_client.SemTempo:
                print(f"::warning::Passaram {minutos_arg} minutos: a previsão em falta ficou por acabar.")
                break
            tot_p += p
            tot_r += r
        print(f"\nConcluido. {tot_p} semana(s) com buracos pedidas de novo; {tot_r} com valores repostos.")
        return

    meta = load_metadata()
    total_ok = 0
    por_fazer = []
    weeks = list(weeks_between(start, end))
    # Primeiro os que estão há mais tempo sem atualização (ver o cabeçalho)
    ordem = sorted(selected_countries, key=lambda c: meta.get(c, {}).get("actualizado_em", ""))
    print(f"{len(ordem)} país(es), {len(weeks)} semana(s) de cada, {PARALELO} ao mesmo tempo")

    with ThreadPoolExecutor(max_workers=PARALELO) as grupo:
        resultados = grupo.map(lambda c: process_country_weeks(c, weeks, token), ordem)
        for country, (n, completo) in zip(ordem, resultados):
            total_ok += n
            if not completo:
                por_fazer.append(country)
            elif weeks:
                last = weeks[-1]
                meta[country] = {
                    "ultima_iso_year": last[0],
                    "ultima_iso_week": last[1],
                    "eic": entsoe_client.EIC_MAP.get(country),
                    "actualizado_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                }

    if not total_ok:
        # Sem isto, uma ENTSO-E em baixo acabava a verde e com todos os países dados como atualizados
        print("\n::error::A ENTSO-E não deu dados de nenhum país: nada foi gravado.")
        sys.exit(1)

    save_metadata(meta)
    if por_fazer:
        print(f"\n::warning::Passaram {minutos_arg} minutos. Ficam para a próxima corrida "
              f"{len(por_fazer)} de {len(ordem)} países: {', '.join(c.upper() for c in por_fazer)}")
    print(f"\nConcluido. {total_ok} ficheiros semanais gravados.")


if __name__ == "__main__":
    main()
