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
import time
import urllib.request
import urllib.error
import os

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

# Nazwy indeksow, o ktore pytamy Gemini (z wlaczonym wyszukiwaniem w internecie -
# patrz fetch_indices() i _ask_gemini_for_index() nizej). Nie probujemy juz
# pobierac ich z Finnhub, bo darmowy plan i tak zwykle ich nie obejmuje.
INDEX_SYMBOLS = {
    "S&P 500": None,
    "NASDAQ": None,
    "WIG20": None,
}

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


GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "gemini-3.6-flash:generateContent?key={api_key}"
)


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


# Symbole indeksow na Stooq (darmowe CSV bez klucza) oraz zapasowe ETF-y z Finnhub
# (SPY/QQQ sledza S&P 500/NASDAQ-100 - zmiana % jest niemal identyczna, ale
# wartosc w punktach jest inna, wiec dla ETF-ow pokazujemy tylko procent).
STOOQ_INDEX = {"S&P 500": "^spx", "NASDAQ": "^ndq", "WIG20": "wig20"}
FINNHUB_INDEX_PROXY = {"S&P 500": "SPY", "NASDAQ": "QQQ"}


def _stooq_index(symbol: str):
    """Ostatnie dwa zamkniecia ze Stooq -> (wartosc, zmiana %) albo None."""
    import csv, io
    url = f"https://stooq.com/q/d/l/?s={symbol}&i=d"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            rows = list(csv.DictReader(io.StringIO(resp.read().decode("utf-8", "replace"))))
        rows = [r for r in rows if r.get("Close") not in (None, "", "null")]
        if len(rows) < 2:
            return None
        last, prev = float(rows[-1]["Close"]), float(rows[-2]["Close"])
        return last, (last / prev - 1) * 100
    except Exception as err:
        print(f"INFO (Stooq {symbol}): {err}")
        return None


def _index_entry(name: str, value, pct: float) -> dict:
    sign = "+" if pct >= 0 else ""
    return {
        "name": name,
        "value": value,
        "change": f"{sign}{pct:.2f}%",
        "type": "up" if pct >= 0 else "down",
    }


def fetch_indices() -> list[dict]:
    """Indeksy BEZ Gemini (jego limit zuzywaja newsy): 1) Stooq, 2) ETF z Finnhub,
    3) dopiero na koncu Gemini z wyszukiwaniem - tylko dla brakujacych indeksow."""
    out, missing = {}, []
    finnhub_key = os.environ.get("FINNHUB_API_KEY")
    for name in INDEX_SYMBOLS:
        res = _stooq_index(STOOQ_INDEX[name])
        if res:
            out[name] = _index_entry(name, f"{res[0]:,.2f}", res[1])
            continue
        proxy = FINNHUB_INDEX_PROXY.get(name)
        if proxy and finnhub_key:
            q = _fetch_quote(proxy, finnhub_key)
            if q:
                out[name] = _index_entry(name, f"ETF {proxy}", q.get("dp", 0) or 0)
                continue
        missing.append(name)

    gemini_key = os.environ.get("GEMINI_API_KEY")
    if missing and gemini_key:
        data = _ask_gemini_for_all_indices(missing, gemini_key)
        for name in missing:
            entry = data.get(name)
            if entry and entry.get("value") is not None:
                out[name] = _index_entry(name, f"{entry['value']:,.2f}", entry.get("change_pct") or 0)
            else:
                print(f"INFO (indeks '{name}'): brak wiarygodnych danych.")
    return [out[n] for n in INDEX_SYMBOLS if n in out]


if __name__ == "__main__":
    key = os.environ.get("FINNHUB_API_KEY")
    if not key:
        print("Ustaw zmienna FINNHUB_API_KEY przed testem.")
    else:
        print(json.dumps(_fetch_group(MY_STOCK_SYMBOLS, key), indent=2, ensure_ascii=False))
