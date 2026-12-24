"""Wspolne zapytanie do Gemini, ktore zwraca JSON. Uzywaja go newsy i sport."""
import json
import os
import time
import urllib.request

GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "gemini-3.6-flash:generateContent?key={api_key}"
)
WAITS = [10, 30, 60, 90, 120]  # 503/429 zwykle mijaja po minucie-dwoch


def ask_json(prompt: str, tries: int = 6, temperature: float = 0.4) -> dict:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("Brak GEMINI_API_KEY w zmiennych srodowiskowych")
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": temperature, "responseMimeType": "application/json"},
    }).encode("utf-8")
    req = urllib.request.Request(
        GEMINI_URL.format(api_key=api_key), data=body,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    last_error = None
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                result = json.loads(resp.read().decode("utf-8"))
            return json.loads(result["candidates"][0]["content"]["parts"][0]["text"])
        except Exception as err:
            last_error = err
            if attempt < tries - 1:
                time.sleep(WAITS[min(attempt, len(WAITS) - 1)])
    raise RuntimeError(f"Gemini nie odpowiedzial po {tries} probach: {last_error}")
