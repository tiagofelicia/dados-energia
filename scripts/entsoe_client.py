"""
Cliente ligeiro para a API ENTSO-E Transparency Platform.

Foco actual: scheduled commercial exchanges (day-ahead, A09) entre cada um dos
28 paises e os seus vizinhos, para poder calcular import/export liquido previsto.

Usar:
    import os
    import entsoe_client as ec
    token = os.environ['ENTSOE_TOKEN']
    net = ec.get_net_imports_forecast('pt', start_dt_utc, end_dt_utc, token)
    # net = {'unix_seconds': [...], 'net_mw': [...], 'by_neighbor': {'es': [...]}}

Notas:
- Todos os timestamps de periodStart/periodEnd em UTC, formato YYYYMMDDhhmm.
- A API devolve XML; aqui parseamos com ElementTree.
- Resolucao tipica: PT60M (1 valor por hora). Pontos em falta = 0 ou herdam o anterior.
"""

import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import requests

ENTSOE_BASE = "https://web-api.tp.entsoe.eu/api"

# Prazo marcado por quem chama, em time.monotonic(): depois dele, _get não faz mais pedidos.
# None = sem prazo.
PRAZO = None


class SemTempo(BaseException):
    """Passou o PRAZO. Não deriva de Exception de propósito: os 'except Exception' à volta de
    cada pedido deixam-na passar, e um país a meio não é dado como completo."""


# EIC codes principais por pais (bidding zone usado nos leiloes day-ahead).
# Para paises com multiplas zonas, escolhida zona representativa (DE-LU uniao,
# DK1, NO2, SE3, IT-North, IE-SEM).
EIC_MAP = {
    "at": "10YAT-APG------L",
    "be": "10YBE----------2",
    "bg": "10YCA-BULGARIA-R",
    "ch": "10YCH-SWISSGRIDZ",
    "cz": "10YCZ-CEPS-----N",
    "de": "10Y1001A1001A82H",  # DE-LU
    "dk": "10YDK-1--------W",  # DK1 (Jutland)
    "ee": "10Y1001A1001A39I",
    "es": "10YES-REE------0",
    "fi": "10YFI-1--------U",
    "fr": "10YFR-RTE------C",
    "gr": "10YGR-HTSO-----Y",
    "hr": "10YHR-HEP------M",
    "hu": "10YHU-MAVIR----U",
    "ie": "10Y1001A1001A59C",  # IE-SEM
    "it": "10Y1001A1001A73I",  # IT-North
    "lt": "10YLT-1001A0008Q",
    "lv": "10YLV-1001A00074",
    "me": "10YCS-CG-TSO---S",
    "nl": "10YNL----------L",
    "no": "10YNO-1--------2",  # NO1
    "pl": "10YPL-AREA-----S",
    "pt": "10YPT-REN------W",
    "ro": "10YRO-TEL------P",
    "rs": "10YCS-SERBIATSOV",
    "se": "10Y1001A1001A46L",  # SE3
    "si": "10YSI-ELES-----O",
    "sk": "10YSK-SEPS-----K",
    # Balcãs — mix parcial na ENTSO-E (poucas séries A75), mas com dados.
    "al": "10YAL-KESH-----5",   # Albânia (quase só hídrica; load A65 muito esparso)
    "mk": "10YMK-MEPSO----8",   # Macedónia do Norte (mais completo dos três)
    "xk": "10Y1001C--00100H",   # Kosovo (geração ~só lignite; load + preço OK)
    # Publicam geração (A75) mas não preços day-ahead (A44).
    "ba": "10YBA-JPCC-----D",   # Bósnia-Herzegovina (lignite + hídrica)
    "cy": "10YCY-1001A0003J",   # Chipre (isolado; fuel + solar)
    "ge": "10Y1001A1001B012",   # Geórgia (hídrica dominante)
    "md": "10Y1001A1001A990",   # Moldávia (gás + solar)
}

# Zonas a somar para obter a GERACAO REAL (A75) de cada pais.
#
# O EIC_MAP acima escolhe UMA zona representativa por pais, o que e correto
# para preco (A44), previsoes (A69/A71) e fluxos transfronteiricos — grandezas
# que nao se somam ou que precisam de uma origem unica. Mas para a geracao a
# escolha deixa de fora tudo o resto: com IT-North apanhava-se 10 MW da eolica
# italiana num dia em que IT-South sozinha fazia 964 MW.
#
# So os paises multi-zona aparecem aqui. Para os restantes, a recolha usa o
# EIC_MAP e nada muda. As zonas virtuais de interligacao (IT-SACOAC,
# IT-SACODC, NO2NSL) NAO entram: nao publicam A75, sao pontos de troca.
EIC_ZONAS_GERACAO = {
    "it": [
        "10Y1001A1001A73I",  # IT-North
        "10Y1001A1001A70O",  # IT-Centre-North
        "10Y1001A1001A71M",  # IT-Centre-South
        "10Y1001A1001A788",  # IT-South
        "10Y1001A1001A75E",  # IT-Sicily
        "10Y1001A1001A74G",  # IT-Sardinia
        "10Y1001C--00096J",  # IT-Calabria
    ],
    "no": [
        "10YNO-1--------2",  # NO1
        "10YNO-2--------T",  # NO2
        "10YNO-3--------J",  # NO3
        "10YNO-4--------9",  # NO4
        "10Y1001A1001A48H",  # NO5
    ],
    "se": [
        "10Y1001A1001A44P",  # SE1
        "10Y1001A1001A45N",  # SE2
        "10Y1001A1001A46L",  # SE3
        "10Y1001A1001A47J",  # SE4
    ],
    "dk": [
        "10YDK-1--------W",  # DK1
        "10YDK-2--------M",  # DK2
    ],
}


def zonas_geracao(country):
    """Zonas cuja geracao (A75) soma para o total do pais.

    Devolve sempre uma lista; para paises mono-zona e a zona do EIC_MAP.
    """
    zonas = EIC_ZONAS_GERACAO.get(country)
    if zonas:
        return list(zonas)
    eic = EIC_MAP.get(country)
    return [eic] if eic else []


# Vizinhos (bidding zones) por pais — usado para iterar pares no scheduled exchanges.
# Inclui vizinhos externos (GB, MA, UA, BY, MD, AL, MK, BA, TR) com seus EICs
# para nao perder fluxos relevantes (ex: ES-MA, IE-GB, RO-MD).
EIC_EXTRA = {
    "gb": "10YGB----------A",      # Great Britain
    "ma": "10YMA-MAR-CTL---",       # Morocco (placeholder; ENTSO-E pode nao ter)
    "ua_bei": "10YUA-WEPS-----0",   # Ukraine BEI (Burshtyn island)
    "ua_ips": "10Y1001C--00003F",   # Ukraine IPS
    "by": "10Y1001A1001A51S",       # Belarus
    "md": "10Y1001A1001A990",       # Moldova
    "al": "10YAL-KESH-----5",       # Albania
    "mk": "10YMK-MEPSO----8",       # North Macedonia
    "ba": "10YBA-JPCC-----D",       # Bosnia & Herzegovina
    "tr": "10YTR-TEIAS----W",       # Turkey
    # Zonas adicionais dentro dos paises ja listados (usadas em vizinhanca):
    "dk2": "10YDK-2--------M",
    "no2": "10YNO-2--------T",
    "no3": "10YNO-3--------J",
    "no4": "10YNO-4--------9",
    "no5": "10Y1001A1001A48H",
    "se1": "10Y1001A1001A44P",
    "se2": "10Y1001A1001A45N",
    "se4": "10Y1001A1001A47J",
    "it_centre_north": "10Y1001A1001A70O",
    "it_south": "10Y1001A1001A788",
}

# Vizinhos por pais (lista de chaves do EIC_MAP/EIC_EXTRA).
# Foco no PT primeiro; restantes paises suportados mas com sub-zonas omitidas
# (limitacao razoavel — saldo principal cobre 90%+ do fluxo).
NEIGHBORS = {
    "pt": ["es"],
    "es": ["pt", "fr", "ma"],
    "fr": ["es", "be", "de", "ch", "it", "gb"],
    "be": ["fr", "nl", "de", "gb"],
    "nl": ["be", "de", "no", "gb", "dk"],
    "de": ["fr", "be", "nl", "ch", "at", "cz", "pl", "dk", "se"],
    "ch": ["de", "fr", "it", "at"],
    "at": ["de", "ch", "it", "si", "hu", "cz"],
    "it": ["fr", "ch", "at", "si", "gr"],  # via IT-North/IT-South
    "si": ["at", "it", "hr", "hu"],
    "hr": ["si", "hu", "rs", "ba"],
    "hu": ["at", "sk", "ro", "rs", "hr", "ua_bei"],
    "ro": ["hu", "bg", "rs", "md", "ua_bei"],
    "bg": ["ro", "gr", "rs", "mk", "tr"],
    "gr": ["bg", "it", "al", "mk", "tr"],
    "rs": ["hu", "ro", "bg", "me", "ba", "mk", "al", "hr"],
    "ba": ["hr", "rs", "me"],
    "me": ["al", "rs", "ba", "it"],
    "cz": ["de", "pl", "sk", "at"],
    "sk": ["cz", "at", "hu", "pl", "ua_bei"],
    "pl": ["de", "cz", "sk", "lt", "se", "ua_ips"],
    "dk": ["de", "no", "se", "nl", "dk2"],
    "se": ["fi", "no", "dk", "pl", "lt", "se1", "se2", "se4"],
    # NO2/NO3/NO5 estavam aqui como "vizinhos" da NO1. Desde que a geracao
    # passou a somar as cinco zonas norueguesas, esses fluxos sao INTERNOS ao
    # pais — mante-los faria o saldo transfronteirico contar duas vezes.
    "no": ["se", "dk", "nl"],
    "fi": ["se", "no", "ee"],
    "ee": ["fi", "lv"],
    "lv": ["ee", "lt"],
    "lt": ["lv", "pl", "se"],
    "ie": ["gb"],
}


def _eic(key):
    return EIC_MAP.get(key) or EIC_EXTRA.get(key)


def _fmt_period(dt):
    """Formato ENTSO-E: YYYYMMDDhhmm em UTC."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y%m%d%H%M")


def _get(params, token, retries=3):
    """GET com retry em 429/5xx."""
    params = dict(params)
    params['securityToken'] = token
    url = ENTSOE_BASE + "?" + urllib.parse.urlencode(params)
    for attempt in range(retries):
        if PRAZO is not None and time.monotonic() >= PRAZO:
            raise SemTempo()
        try:
            resp = requests.get(url, timeout=60)
        except Exception as e:
            if attempt == retries - 1:
                raise
            time.sleep(3 * (attempt + 1))
            continue
        if resp.status_code == 429:
            time.sleep(5 * (attempt + 1))
            continue
        if resp.status_code in (400, 404):
            # API devolve 400 quando nao ha dados
            return None
        if resp.status_code >= 500:
            time.sleep(3 * (attempt + 1))
            continue
        return resp.text
    return None


def responde(token):
    """A ENTSO-E está a responder? Faz um só pedido, sem insistir. Um 400 (sem dados) também é uma
    resposta; um erro do servidor, um 429 ou o silêncio, não."""
    fim = datetime.now(timezone.utc) - timedelta(days=1)
    params = {
        'documentType': 'A65',
        'processType': 'A16',
        'outBiddingZone_Domain': EIC_MAP['fr'],
        'periodStart': _fmt_period(fim - timedelta(days=1)),
        'periodEnd': _fmt_period(fim),
        'securityToken': token,
    }
    try:
        resp = requests.get(ENTSOE_BASE + "?" + urllib.parse.urlencode(params), timeout=60)
    except requests.exceptions.RequestException:
        return False
    return resp.status_code < 500 and resp.status_code != 429


def _strip_ns(tag):
    return tag.split('}', 1)[1] if '}' in tag else tag


# Mapeamento PSR type code -> nome canónico (alinhado com Energy-Charts/ficheiros JSON existentes)
PSR_TYPES = {
    'B01': 'Biomass',
    'B02': 'Fossil brown coal / lignite',
    'B03': 'Fossil coal-derived gas',
    'B04': 'Fossil gas',
    'B05': 'Fossil hard coal',
    'B06': 'Fossil oil',
    'B07': 'Fossil oil shale',
    'B08': 'Fossil peat',
    'B09': 'Geothermal',
    'B10': 'Hydro pumped storage',
    'B11': 'Hydro Run-of-River',
    'B12': 'Hydro water reservoir',
    'B13': 'Marine',
    'B14': 'Nuclear',
    'B15': 'Other renewables',
    'B16': 'Solar',
    'B17': 'Waste',
    'B18': 'Wind offshore',
    'B19': 'Wind onshore',
    'B20': 'Others',
    # B21-B24 = AC/DC Link, Substation, Transformer (não são geração).
    # B25 = Energy storage (baterias). Lado de descarga = geração; com
    # _extract_psr_with_direction o consumo (carga) sai como 'Energy storage consumption'.
    'B25': 'Energy storage',
}


def _parse_period_points(period_elem, repor_omitidos=False):
    """Itera Points de um <Period>. Retorna lista (unix_ts, value).

    repor_omitidos: para a curva A03 ("variable sized block"), em que a ENTSO-E não envia o
    ponto cujo valor é igual ao do anterior. Cada posição em falta ENTRE o primeiro e o último
    ponto recebidos fica com o valor da anterior. As do fim não se repõem (o timeInterval pode ir
    além do que já foi publicado): uma semana omitida no fim aparece na corrida seguinte, quando
    já houver outra depois dela.
    """
    time_interval_start = None
    resolution_min = 60
    for child in period_elem:
        tg = _strip_ns(child.tag)
        if tg == 'timeInterval':
            for c2 in child:
                if _strip_ns(c2.tag) == 'start':
                    time_interval_start = c2.text
        elif tg == 'resolution':
            res = (child.text or '').strip()
            if res.startswith('PT') and res.endswith('M'):
                try:
                    resolution_min = int(res[2:-1])
                except ValueError:
                    resolution_min = 60
            elif res == 'PT1H':
                resolution_min = 60
            elif res.startswith('P') and res.endswith('D') and res[1:-1].isdigit():
                # P7D: um valor por semana (albufeiras, A72); P1D: um por dia
                resolution_min = int(res[1:-1]) * 24 * 60
    if not time_interval_start:
        return []
    try:
        start_dt = datetime.strptime(time_interval_start, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
    except ValueError:
        try:
            start_dt = datetime.strptime(time_interval_start, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        except ValueError:
            return []
    pontos = []
    for pt in period_elem:
        if _strip_ns(pt.tag) != 'Point':
            continue
        pos = None
        qty = None
        for c3 in pt:
            tg3 = _strip_ns(c3.tag)
            if tg3 == 'position':
                try:
                    pos = int(c3.text)
                except (TypeError, ValueError):
                    pass
            # quantity (geração/load) ou price.amount (preços A44)
            elif tg3 in ('quantity', 'price.amount'):
                try:
                    qty = float(c3.text)
                except (TypeError, ValueError):
                    pass
        if pos is None or qty is None:
            continue
        pontos.append((pos, qty))
    if repor_omitidos and pontos:
        por_pos = dict(pontos)
        pontos, ultimo = [], None
        for pos in range(min(por_pos), max(por_pos) + 1):
            ultimo = por_pos.get(pos, ultimo)
            pontos.append((pos, ultimo))
    return [(int((start_dt + timedelta(minutes=(pos - 1) * resolution_min)).timestamp()), qty)
            for pos, qty in pontos]


def parse_timeseries_points(xml_text, repor_a03=False):
    """Devolve lista de (unix_ts_utc, value), um valor por timestamp.

    Usado para grandezas ESCALARES por timestamp (A44 preço, A65 load, A71 total
    generation forecast). NÃO somar TimeSeries sobrepostas: a ENTSO-E pode devolver
    várias TimeSeries para o mesmo período (revisões/versões, ou 60min + 15min — caso
    do preço day-ahead de Espanha, que vinha ~3x inflacionado por ser somado). Fica-se
    com o ÚLTIMO valor por timestamp (ordem do documento ≈ revisão mais recente).
    Para séries não-sobrepostas (ex.: 1 TimeSeries/dia) o resultado é idêntico ao de
    antes — cada timestamp aparece uma só vez.

    repor_a03: nas TimeSeries de curva A03, repõe os pontos omitidos por repetirem o valor
    anterior (ver _parse_period_points). Nas outras curvas não muda nada.
    """
    if not xml_text:
        return []
    if "No matching data found" in xml_text or "<Acknowledgement_MarketDocument" in xml_text:
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    by_ts = {}
    for ts_elem in root.iter():
        if _strip_ns(ts_elem.tag) != 'TimeSeries':
            continue
        curva = next(((c.text or '').strip() for c in ts_elem if _strip_ns(c.tag) == 'curveType'), '')
        for period in ts_elem:
            if _strip_ns(period.tag) != 'Period':
                continue
            for k, v in _parse_period_points(period, repor_omitidos=repor_a03 and curva == 'A03'):
                by_ts[k] = v  # último valor por timestamp (não somar sobreposições)
    return sorted(by_ts.items())


def parse_day_ahead_prices(xml_text):
    """Parse robusto de A44 (preço day-ahead), alinhado com atualizar_mapa_precos_entsoe.py:
      - filtra contract_MarketAgreement.type == 'A01' (descarta A07/intradiário — ES, p.ex.,
        devolve A01 *e* A07, o que inflacionava/desfasava o preço);
      - descarta classificationSequence position != '1' (mantém None ou '1' — DE-LU/AT publicam Seq 1+2);
      - forward-fill de posições ausentes (sparse encoding ENTSO-E);
      - normaliza para 15 min (expande PT60M/PT30M em quartos idênticos).
    Devolve [(unix_ts_utc, price), ...] ordenado, 1 valor por timestamp (resolução mais fina vence).
    """
    if not xml_text:
        return []
    if "No matching data found" in xml_text or "<Acknowledgement_MarketDocument" in xml_text:
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []

    _RES_SEC = {"PT15M": 900, "PT30M": 1800, "PT45M": 2700, "PT60M": 3600, "PT1H": 3600}

    def _res_seconds(res):
        if not res:
            return None
        r = res.strip().upper()
        if r in _RES_SEC:
            return _RES_SEC[r]
        if r.startswith("PT"):
            body = r[2:]
            try:
                if body.endswith("M"):
                    return int(body[:-1]) * 60
                if body.endswith("H"):
                    return int(body[:-1]) * 3600
            except ValueError:
                return None
        return None

    def _to_utc(s):
        if not s:
            return None
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

    parsed_ts = []
    has_any_a01 = False
    for ts in root.iter():
        if _strip_ns(ts.tag) != "TimeSeries":
            continue
        seq = None
        contract = None
        for ch in list(ts):
            tag = _strip_ns(ch.tag)
            if tag == "classificationSequence_AttributeInstanceComponent.position":
                seq = (ch.text or "").strip()
            elif tag == "contract_MarketAgreement.type":
                contract = (ch.text or "").strip()
                if contract == "A01":
                    has_any_a01 = True

        ts_points = []
        for period in ts.iter():
            if _strip_ns(period.tag) != "Period":
                continue
            start_s = end_s = resolution = None
            points = []
            for child in period:
                tag = _strip_ns(child.tag)
                if tag == "timeInterval":
                    for sub in child:
                        if _strip_ns(sub.tag) == "start":
                            start_s = sub.text
                        elif _strip_ns(sub.tag) == "end":
                            end_s = sub.text
                elif tag == "resolution":
                    resolution = child.text
                elif tag == "Point":
                    pos = price = None
                    for sub in child:
                        st = _strip_ns(sub.tag)
                        if st == "position":
                            try:
                                pos = int(sub.text)
                            except (TypeError, ValueError):
                                pass
                        elif st == "price.amount":
                            try:
                                price = float(sub.text)
                            except (TypeError, ValueError):
                                pass
                    if pos is not None and price is not None:
                        points.append((pos, price))
            if not (start_s and resolution and points):
                continue
            start_dt = _to_utc(start_s)
            res_sec = _res_seconds(resolution)
            if start_dt is None or not res_sec:
                continue
            points.sort(key=lambda x: x[0])
            max_pos = points[-1][0]
            expected_pos = max_pos
            end_dt = _to_utc(end_s)
            if end_dt is not None:
                dur = (end_dt - start_dt).total_seconds()
                if dur > 0:
                    expected_pos = int(dur // res_sec)
            fill_to = max(max_pos, expected_pos)
            pos_to_price = dict(points)
            res_str = "PT15M" if res_sec == 900 else (resolution or "").strip().upper()
            quarters = max(1, res_sec // 900)
            last = None
            for p in range(1, fill_to + 1):
                if p in pos_to_price:
                    last = pos_to_price[p]
                if last is None:
                    continue
                pt_utc = start_dt + timedelta(seconds=res_sec * (p - 1))
                if quarters > 1:
                    for q in range(quarters):
                        ts_points.append((int((pt_utc + timedelta(minutes=15 * q)).timestamp()), last, "PT15M"))
                else:
                    ts_points.append((int(pt_utc.timestamp()), last, res_str))
        if ts_points:
            parsed_ts.append({"seq": seq, "contract": contract, "points": ts_points})

    if not parsed_ts:
        return []
    kept = parsed_ts
    if has_any_a01:
        kept = [t for t in kept if t["contract"] == "A01"]
    kept = [t for t in kept if (not t["seq"]) or t["seq"] == "1"]

    res_prio = {"PT15M": 3, "PT30M": 2, "PT60M": 1, "PT1H": 1}
    best = {}
    for t in kept:
        for ts_int, price, res in t["points"]:
            pr = res_prio.get(res, 1)
            cur = best.get(ts_int)
            if cur is None or pr >= cur[0]:
                best[ts_int] = (pr, price)
    return sorted((ts, pv[1]) for ts, pv in best.items())


def _is_consumption_ts(ts_elem):
    """Detecta se um TimeSeries representa consumo (ex: bombagem) por presença de outBiddingZone_Domain.mRID."""
    has_in = False
    has_out = False
    for child in ts_elem.iter():
        tg = _strip_ns(child.tag)
        if tg == 'inBiddingZone_Domain.mRID':
            has_in = True
        elif tg == 'outBiddingZone_Domain.mRID':
            has_out = True
    # Pure consumption: só out, sem in
    return has_out and not has_in


def _extract_psr_with_direction(ts_elem):
    """Devolve nome canónico para o TimeSeries. None se não tem psrType."""
    psr_code = None
    for child in ts_elem.iter():
        if _strip_ns(child.tag) == 'psrType':
            psr_code = child.text
            break
    if psr_code is None:
        return None
    name = PSR_TYPES.get(psr_code, psr_code)
    if _is_consumption_ts(ts_elem):
        name = name + ' consumption'
    return name


def parse_typed_timeseries(xml_text, type_extractor):
    """Parse XML com múltiplas TimeSeries categorizadas por tipo.

    type_extractor: função(ts_elem) -> str | None (chave para agrupar)
    Devolve dict {tipo: [(unix_ts, value), ...]}.
    """
    if not xml_text:
        return {}
    if "No matching data found" in xml_text or "<Acknowledgement_MarketDocument" in xml_text:
        return {}
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return {}
    by_type = {}
    for ts_elem in root.iter():
        if _strip_ns(ts_elem.tag) != 'TimeSeries':
            continue
        type_key = type_extractor(ts_elem)
        if type_key is None:
            continue
        if type_key not in by_type:
            by_type[type_key] = {}
        for period in ts_elem:
            if _strip_ns(period.tag) != 'Period':
                continue
            for k, v in _parse_period_points(period):
                by_type[type_key][k] = by_type[type_key].get(k, 0.0) + v
    return {k: sorted(v.items()) for k, v in by_type.items()}


def fetch_scheduled_exchange(in_eic, out_eic, start_dt, end_dt, token):
    """Day-ahead finalised schedule (A09 / A01) entre duas zonas.

    Devolve lista [(unix_ts, mw)] com fluxo de out -> in (ou seja, valor
    positivo = quantidade entregue na in_Domain por out_Domain).
    """
    params = {
        'documentType': 'A09',
        'contract_MarketAgreement.Type': 'A01',
        'in_Domain': in_eic,
        'out_Domain': out_eic,
        'periodStart': _fmt_period(start_dt),
        'periodEnd': _fmt_period(end_dt),
    }
    xml = _get(params, token)
    return parse_timeseries_points(xml)


def fetch_actual_generation(eic, start_dt, end_dt, token):
    """A75 / A16 — Actual generation per type. Multi-PSR.

    Devolve dict {nome_canónico: [(unix_ts, mw)]}.
    Inclui 'Hydro pumped storage consumption' como chave separada quando há outflow.
    """
    params = {
        'documentType': 'A75',
        'processType': 'A16',
        'in_Domain': eic,
        'periodStart': _fmt_period(start_dt),
        'periodEnd': _fmt_period(end_dt),
    }
    xml = _get(params, token)
    return parse_typed_timeseries(xml, _extract_psr_with_direction)


def fetch_total_generation_forecast(eic, start_dt, end_dt, token):
    """A71 / A01 — Total day-ahead generation forecast (uma série única, MW)."""
    params = {
        'documentType': 'A71',
        'processType': 'A01',
        'in_Domain': eic,
        'periodStart': _fmt_period(start_dt),
        'periodEnd': _fmt_period(end_dt),
    }
    xml = _get(params, token)
    return parse_timeseries_points(xml)


def fetch_reservoir_filling(eic, start_dt, end_dt, token):
    """A72 / A16 — Energia guardada nas albufeiras e centrais de bombagem (art. 16.1.D), semanal.

    Uma série por zona, com resolução P7D: um valor (MWh) por semana, carimbado com o início da
    semana. Devolve [(unix_ts, MWh)].

    Vem em curva A03: a semana com o mesmo valor da anterior não vem no XML, e repõe-se aqui (sem
    isso faltavam as semanas 4, 7 e 10 de 2021 de Espanha).
    """
    params = {
        'documentType': 'A72',
        'processType': 'A16',
        'in_Domain': eic,
        'periodStart': _fmt_period(start_dt),
        'periodEnd': _fmt_period(end_dt),
    }
    xml = _get(params, token)
    return parse_timeseries_points(xml, repor_a03=True)


def fetch_wind_solar_forecast(eic, start_dt, end_dt, token):
    """A69 / A01 — Wind & Solar generation forecast day-ahead. Devolve dict por tipo."""
    params = {
        'documentType': 'A69',
        'processType': 'A01',
        'in_Domain': eic,
        'periodStart': _fmt_period(start_dt),
        'periodEnd': _fmt_period(end_dt),
    }
    xml = _get(params, token)
    return parse_typed_timeseries(xml, _extract_psr_with_direction)


def fetch_wind_solar_forecast_intraday(eic, start_dt, end_dt, token):
    """A69 / A40 — Wind & Solar forecast intraday (refrescado várias vezes ao dia).

    Estrutura idêntica à day-ahead — dict {tipo: [(unix_ts, mw), ...]}.
    Nem todos os países publicam; devolve {} silenciosamente se não houver dados.
    """
    params = {
        'documentType': 'A69',
        'processType': 'A40',
        'in_Domain': eic,
        'periodStart': _fmt_period(start_dt),
        'periodEnd': _fmt_period(end_dt),
    }
    xml = _get(params, token)
    return parse_typed_timeseries(xml, _extract_psr_with_direction)


def fetch_total_load(eic, start_dt, end_dt, token, forecast=False):
    """A65 — Total load. forecast=True (A01) day-ahead, False (A16) actual."""
    params = {
        'documentType': 'A65',
        'processType': 'A01' if forecast else 'A16',
        'outBiddingZone_Domain': eic,
        'periodStart': _fmt_period(start_dt),
        'periodEnd': _fmt_period(end_dt),
    }
    xml = _get(params, token)
    return parse_timeseries_points(xml)


def fetch_day_ahead_prices(eic, start_dt, end_dt, token):
    """A44 — Day-ahead auction prices (EUR/MWh). EIC nas duas direcções (in=out)."""
    params = {
        'documentType': 'A44',
        'in_Domain': eic,
        'out_Domain': eic,
        'periodStart': _fmt_period(start_dt),
        'periodEnd': _fmt_period(end_dt),
    }
    xml = _get(params, token)
    # Parser dedicado: filtra A01 (descarta A07/intradiário) + Sequence 1, forward-fill, 15 min.
    return parse_day_ahead_prices(xml)


def fetch_cross_border_physical_flow(in_eic, out_eic, start_dt, end_dt, token):
    """A11 — Cross-border physical flow (actuals) entre duas zonas. Sem processType."""
    params = {
        'documentType': 'A11',
        'in_Domain': in_eic,
        'out_Domain': out_eic,
        'periodStart': _fmt_period(start_dt),
        'periodEnd': _fmt_period(end_dt),
    }
    xml = _get(params, token)
    return parse_timeseries_points(xml)


def get_net_cross_border_actual(country, start_dt, end_dt, token, verbose=False):
    """A11 actuals — saldo importador realizado por país.

    Estrutura igual a get_net_imports_forecast: dict
        {unix_seconds, net_mw, by_neighbor: {nb: [...]}}
    """
    cc = country.lower()
    home_eic = EIC_MAP.get(cc)
    if not home_eic:
        return None
    neighbors = NEIGHBORS.get(cc, [])
    if not neighbors:
        return None

    net_total = {}
    by_neighbor = {}

    for nb in neighbors:
        nb_eic = _eic(nb)
        if not nb_eic:
            continue
        try:
            imports = fetch_cross_border_physical_flow(home_eic, nb_eic, start_dt, end_dt, token)
            time.sleep(0.4)
            exports = fetch_cross_border_physical_flow(nb_eic, home_eic, start_dt, end_dt, token)
            time.sleep(0.4)
        except Exception as e:
            if verbose:
                print(f"  [A11 {cc}-{nb}: {e}]")
            continue

        nb_net = {}
        for ts, mw in imports:
            nb_net[ts] = nb_net.get(ts, 0.0) + mw
        for ts, mw in exports:
            nb_net[ts] = nb_net.get(ts, 0.0) - mw

        if nb_net:
            by_neighbor[nb] = nb_net
            for ts, mw in nb_net.items():
                net_total[ts] = net_total.get(ts, 0.0) + mw

    if not net_total:
        return None

    sorted_ts = sorted(net_total.keys())
    out = {
        'unix_seconds': sorted_ts,
        'net_mw': [round(net_total[t], 1) for t in sorted_ts],
        'by_neighbor': {},
    }
    for nb, nb_net in by_neighbor.items():
        out['by_neighbor'][nb] = [round(nb_net.get(t, 0.0), 1) for t in sorted_ts]
    return out


def get_net_imports_forecast(country, start_dt, end_dt, token, verbose=False):
    """Saldo importador previsto (day-ahead) para um pais.

    Para cada vizinho conhecido faz duas chamadas:
        in=country, out=neighbor  ->  imports
        in=neighbor, out=country  ->  exports
    Net = imports - exports.

    Devolve dict:
        {
            'unix_seconds': [...],          # timestamps UTC ordenados
            'net_mw': [...],                # +import / -export
            'by_neighbor': {                # detalhe por vizinho (em MW liquido)
                'es': [...],
                'fr': [...],
                ...
            }
        }
    """
    cc = country.lower()
    home_eic = EIC_MAP.get(cc)
    if not home_eic:
        return None
    neighbors = NEIGHBORS.get(cc, [])
    if not neighbors:
        return None

    # Mapa ts -> mw acumulado
    net_total = {}
    by_neighbor = {}

    for nb in neighbors:
        nb_eic = _eic(nb)
        if not nb_eic:
            continue
        try:
            imports = fetch_scheduled_exchange(home_eic, nb_eic, start_dt, end_dt, token)
            time.sleep(0.4)
            exports = fetch_scheduled_exchange(nb_eic, home_eic, start_dt, end_dt, token)
            time.sleep(0.4)
        except Exception as e:
            if verbose:
                print(f"  [entsoe {cc}-{nb}: {e}]")
            continue

        nb_net = {}
        for ts, mw in imports:
            nb_net[ts] = nb_net.get(ts, 0.0) + mw
        for ts, mw in exports:
            nb_net[ts] = nb_net.get(ts, 0.0) - mw

        if nb_net:
            by_neighbor[nb] = nb_net
            for ts, mw in nb_net.items():
                net_total[ts] = net_total.get(ts, 0.0) + mw

    if not net_total:
        return None

    sorted_ts = sorted(net_total.keys())
    out = {
        'unix_seconds': sorted_ts,
        'net_mw': [round(net_total[t], 1) for t in sorted_ts],
        'by_neighbor': {},
    }
    for nb, nb_net in by_neighbor.items():
        out['by_neighbor'][nb] = [round(nb_net.get(t, 0.0), 1) for t in sorted_ts]
    return out


if __name__ == '__main__':
    # Smoke test rapido para PT na semana actual
    import os
    tok = os.environ.get('ENTSOE_TOKEN')
    if not tok:
        print("Define ENTSOE_TOKEN no ambiente para testar.")
        raise SystemExit(1)
    now = datetime.now(timezone.utc)
    monday = now - timedelta(days=now.weekday())
    monday = monday.replace(hour=0, minute=0, second=0, microsecond=0)
    next_monday = monday + timedelta(days=7)
    print(f"PT scheduled exchanges {monday} -> {next_monday}")
    res = get_net_imports_forecast('pt', monday, next_monday, tok, verbose=True)
    if res:
        print(f"  {len(res['unix_seconds'])} pontos, vizinhos: {list(res['by_neighbor'].keys())}")
        if res['unix_seconds']:
            t0 = datetime.fromtimestamp(res['unix_seconds'][0], tz=timezone.utc)
            print(f"  primeiro ts: {t0}, net: {res['net_mw'][0]:.1f} MW")
            tlast = datetime.fromtimestamp(res['unix_seconds'][-1], tz=timezone.utc)
            print(f"  ultimo  ts: {tlast}, net: {res['net_mw'][-1]:.1f} MW")
    else:
        print("  Sem dados.")
