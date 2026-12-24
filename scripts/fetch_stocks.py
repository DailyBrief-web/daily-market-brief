"""
Pobiera ostatnia cene i zmiane % dla listy tickerow z Finnhub
(oficjalne darmowe API z kluczem, w przeciwienstwie do Stooq/Yahoo dziala
niezawodnie z serwerow w chmurze typu GitHub Actions - te dwa poprzednie
darmowe zrodla bez klucza blokowaly zapytania z chmury).

Wymaga zmiennej srodowiskowej FINNHUB_API_KEY (darmowy klucz z finnhub.io/register).
Darmowy tier: 60 zapytan/minute, co w zupelnosci wystarcza do ~40 tickerow raz dziennie.

UWAGA: darmowy tier Finnhub najpewniej dziala dla spolek notowanych w USA (w tym
ADR-y takich firm jak ASML, TSM, SAP, BABA, NVO, AZN, TM - one wszystkie maja
notowania na gieldach amerykanskich). Symbole notowane WYLACZNIE na gieldach
pozaamerykanskich (np. londynskie ETF-y, paryskie/szwajcarskie akcje) moga nie
byc dostepne na darmowym planie - wtedy po prostu znikaja z wyniku (bez bledu
calego skryptu), warto to zweryfikowac i ew. podmienic na amerykanskie odpowiedniki.
"""
import json
import re
import time
import urllib.request
import urllib.error
import os

from gemini import GEMINI_URL

# Twoje akcje - tickery Finnhub (przewaznie identyczne z popularnymi symbolami)
MY_STOCK_SYMBOLS = {
    "NVDA": "NVDA", "ASML": "ASML", "AMD": "AMD", "OSCR": "OSCR",
    "ZPRD": "ZPRD", "AMZN": "AMZN", "CNDX": None, "ELF": "ELF",
    "NOW": "NOW", "SXRS": None, "IBCJ": None, "GOOG": "GOOG",
    "TTWO": "TTWO", "BTC": "BINANCE:BTCUSDT", "XRP": "BINANCE:XRPUSDT",
    "META": "META", "SOFI": "SOFI",
}

WORLD_STOCK_SYMBOLS = {
    "TSM": "TSM", "SMSN": None, "MC": None, "NVO": "NVO",
    "NESN": None, "TM": "TM", "SAP": "SAP", "BABA": "BABA",
    "AZN": "AZN", "AAPL": "AAPL", "MSFT": "MSFT", "TSLA": "TSLA",
    "AVGO": "AVGO", "LLY": "LLY", "JPM": "JPM", "WMT": "WMT",
    "PLTR": "PLTR", "NFLX": "NFLX", "ORCL": "ORCL", "COST": "COST",
}

INDEX_NAMES = ["S&P 500", "NASDAQ", "Dow Jones", "WIG20", "DAX"]

BASE_URL = "https://finnhub.io/api/v1/quote"


def _fetch_quote(symbol: str, api_key: str, tries: int = 2):
    url = f"{BASE_URL}?symbol={symbol}&token={api_key}"
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            # Finnhub zwraca c=0 dla nieznanych/niedostepnych symboli
            if data.get("c") not in (None, 0):
                return data
        except Exception:
            pass
        time.sleep(1)
    return None


def _fmt_price(value: float) -> str:
    return f"${value:,.2f}"


def _fetch_group(symbol_map: dict, api_key: str) -> dict:
    out = {}
    for our_symbol, finnhub_symbol in symbol_map.items():
        if not finnhub_symbol:
            continue  # brak wiarygodnego mapowania - pomijamy
        quote = _fetch_quote(finnhub_symbol, api_key)
        if not quote:
            continue
        current = quote["c"]
        pct = quote.get("dp", 0)
        sign = "+" if pct >= 0 else ""
        out[our_symbol] = {
            "change": f"{sign}{pct:.2f}%",
            "price": _fmt_price(current),
        }
        time.sleep(1.1)  # limit Finnhub free: 60/min -> ok. 1 zapytanie/sekunde
    return out


def fetch_all_stocks(symbols: list[str]) -> dict:
    """Zachowuje ten sam interfejs co poprzednie wersje (lista symboli) -
    lista jest ignorowana na rzecz wewnetrznych map (MY/WORLD), bo Finnhub
    wymaga osobnego mapowania na jego wlasne tickery."""
    api_key = os.environ.get("FINNHUB_API_KEY")
    if not api_key:
        raise RuntimeError("Brak FINNHUB_API_KEY w zmiennych srodowiskowych")

    if set(symbols) <= set(MY_STOCK_SYMBOLS.keys()):
        return _fetch_group(MY_STOCK_SYMBOLS, api_key)
    return _fetch_group(WORLD_STOCK_SYMBOLS, api_key)


def _ask_gemini_for_all_indices(names: list[str], gemini_api_key: str):
    """Jedno zapytanie o WSZYSTKIE indeksy naraz, zamiast osobnego zapytania
    na kazdy. Wazne, bo funkcja wyszukiwania w internecie (google_search) ma
    wlasny, dużo bardziej restrykcyjny darmowy limit dzienny niz normalne
    zapytania do Gemini - 3 osobne zapytania x 3 uruchomienia dziennie = 9
    zapytan/dzien szybko wyczerpywalo ten limit (blad 429 RESOURCE_EXHAUSTED).
    Jedno polaczone zapytanie redukuje to zuzycie 3-krotnie.
    WAZNE: model NIE zgaduje - uzywa wyszukiwania w Google, wiec faktycznie
    sprawdza aktualne zrodla, a nie halucynuje liczby."""
    names_list = ", ".join(f'"{n}"' for n in names)
    prompt = f"""Wyszukaj w internecie AKTUALNE wartosci zamkniecia dzisiejszej
sesji gieldowej dla nastepujacych indeksow: {names_list}.
Dla kazdego podaj wartosc zamkniecia oraz procentowa zmiane wzgledem
poprzedniej sesji. Uzyj wyszukiwarki, nie zgaduj i nie szacuj z pamieci.
Jesli dla ktoregos indeksu nie znajdziesz wiarygodnych, aktualnych danych -
zwroc dla niego null w obu polach (nie pomijaj go w JSON, zwroc null).
Zwroc WYLACZNIE czysty JSON (bez markdown, bez ```), w formacie:
{{"S&P 500": {{"value": <liczba lub null>, "change_pct": <liczba lub null>}}, ...}}
(dokladnie z takimi kluczami jak podane nazwy indeksow powyzej)"""

    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "tools": [{"google_search": {}}],
        "generationConfig": {"temperature": 0.0},
    }).encode("utf-8")

    req = urllib.request.Request(
        GEMINI_URL.format(api_key=gemini_api_key),
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            result = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        body_text = err.read().decode("utf-8", errors="replace")
        print(f"UWAGA (indeksy): Gemini HTTP {err.code}: {body_text[:500]}")
        return {}
    except Exception as err:
        print(f"UWAGA (indeksy): blad polaczenia z Gemini: {err}")
        return {}

    try:
        text = result["candidates"][0]["content"]["parts"][0]["text"].strip()
    except (KeyError, IndexError) as err:
        print(f"UWAGA (indeksy): nieoczekiwana struktura odpowiedzi Gemini: {err}")
        print(f"Pelna odpowiedz: {json.dumps(result, ensure_ascii=False)[:800]}")
        return {}

    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    try:
        data = json.loads(text)
    except json.JSONDecodeError as err:
        print(f"UWAGA (indeksy): odpowiedz Gemini nie jest poprawnym JSON: {err}")
        print(f"Otrzymany tekst: {text[:500]}")
        return {}

    return data


# Indeksy: CNBC (jedno zapytanie o wszystkie) -> Yahoo -> Gemini z wyszukiwarka.
# WIG20 czytamy z naglowkow w Google News: polskie serwisy codziennie publikuja
# depesze "WIG20 na zamknieciu wyniosl 4116,81 pkt (1,00%)".
CNBC_URL = (
    "https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol"
    "?symbols={symbols}&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json"
)
CNBC_INDEX = {"S&P 500": ".SPX", "NASDAQ": ".IXIC", "Dow Jones": ".DJI", "DAX": ".GDAXI"}
YAHOO_INDEX = {"S&P 500": "%5EGSPC", "NASDAQ": "%5EIXIC", "Dow Jones": "%5EDJI",
               "DAX": "%5EGDAXI", "WIG20": "WIG20.WA"}
WIG20_HEADLINE = re.compile(
    r"WIG20 na zamkni\w+ wyni\w+\s+([\d\s\u00a0]+,\d+)\s*pkt\s*\(\s*([+-]?\d+,\d+)\s*%?\s*\)", re.I)


def _get_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.read().decode("utf-8", "replace")


def _number(text: str) -> float:
    return float(re.sub(r"[%+,\s]", "", str(text)))


def _cnbc_indices() -> dict:
    """{nazwa: (wartosc, zmiana %)} dla indeksow, ktore CNBC zwrocil."""
    data = json.loads(_get_text(CNBC_URL.format(symbols="%7C".join(CNBC_INDEX.values()))))
    quotes = data["FormattedQuoteResult"]["FormattedQuote"]
    by_symbol = {q.get("symbol"): q for q in quotes}
    out = {}
    for name, symbol in CNBC_INDEX.items():
        q = by_symbol.get(symbol) or {}
        try:
            pct = 0.0 if q["change_pct"] == "UNCH" else _number(q["change_pct"])
            out[name] = (_number(q["last"]), pct)
        except (KeyError, ValueError):
            print(f"INFO (CNBC): brak danych dla {name}")
    return out


def _yahoo_index(name: str) -> tuple[float, float]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{YAHOO_INDEX[name]}?range=5d&interval=1d"
    result = json.loads(_get_text(url))["chart"]["result"][0]
    closes = [c for c in result["indicators"]["quote"][0]["close"] if c]
    return closes[-1], (closes[-1] / closes[-2] - 1) * 100


def _wig20_from_headlines() -> tuple[float, float] | None:
    from fetch_news import _fetch_rss, _google_news_rss
    for headline in _fetch_rss(_google_news_rss('"WIG20 na zamknięciu wyniósł"')):
        found = WIG20_HEADLINE.search(headline)
        if found:
            to_float = lambda t: float(re.sub(r"\s", "", t).replace(",", "."))
            return to_float(found[1]), to_float(found[2])
    return None


def _index_entry(name: str, value: float, pct: float) -> dict:
    return {
        "name": name,
        "value": f"{value:,.2f}".replace(",", " ").replace(".", ","),
        "change": f"{pct:+.2f}%".replace(".", ","),
        "type": "up" if pct >= 0 else "down",
    }


def missing_indices(existing: list | None) -> list[str]:
    """Indeksy bez prawdziwej wartosci (stare wpisy "ETF SPY" tez sie licza jako brak)."""
    have = {i["name"] for i in existing or [] if not str(i["value"]).startswith("ETF")}
    return [n for n in INDEX_NAMES if n not in have]


def fetch_indices(existing: list | None = None) -> list[dict]:
    out = {i["name"]: i for i in existing or [] if not str(i["value"]).startswith("ETF")}
    try:
        cnbc = _cnbc_indices()
    except Exception as err:
        print(f"INFO (CNBC): {err}")
        cnbc = {}
    for name in missing_indices(existing):
        found = cnbc.get(name)
        try:
            if not found and name == "WIG20":
                found = _wig20_from_headlines()
            if not found:
                found = _yahoo_index(name)
        except Exception as err:
            print(f"INFO (indeks {name}): {err}")
        if found:
            out[name] = _index_entry(name, *found)

    left = [n for n in INDEX_NAMES if n not in out]
    gemini_key = os.environ.get("GEMINI_API_KEY")
    if left and gemini_key:
        data = _ask_gemini_for_all_indices(left, gemini_key)
        for name in left:
            entry = data.get(name) or {}
            if entry.get("value") is not None and entry.get("change_pct") is not None:
                out[name] = _index_entry(name, float(entry["value"]), float(entry["change_pct"]))
            else:
                print(f"INFO (indeks {name}): brak wiarygodnych danych.")
    return [out[n] for n in INDEX_NAMES if n in out]


if __name__ == "__main__":
    key = os.environ.get("FINNHUB_API_KEY")
    if not key:
        print("Ustaw zmienna FINNHUB_API_KEY przed testem.")
    else:
        print(json.dumps(_fetch_group(MY_STOCK_SYMBOLS, key), indent=2, ensure_ascii=False))
