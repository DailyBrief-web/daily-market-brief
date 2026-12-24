"""
Sport do briefu: wszystkie mecze NBA z minionej nocy, Liga Mistrzow oraz
Real Madryt i FC Barcelona.

Wyniki i statystyki pochodza z publicznego API ESPN (darmowe, bez klucza).
Gemini pisze z nich tylko opisy po polsku. Kazda liczba w opisie musi
wystepowac w danych ESPN - zdanie z inna liczba jest usuwane. Gdy Gemini
nie odpowie, mecz i tak ma wynik, statystyki i krotki opis z szablonu.
"""
import json
import re
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fetch_news import _fetch_rss, _google_news_rss
from gemini import ask_json

ESPN = "https://site.api.espn.com/apis/site/v2/sports"
ESPN_TABLE = "https://site.api.espn.com/apis/v2/sports"
WARSAW = ZoneInfo("Europe/Warsaw")

FOOTBALL_LEAGUES = {
    "uefa.champions": "Liga Mistrzów",
    "esp.1": "La Liga",
    "esp.copa_del_rey": "Puchar Króla",
    "esp.super_cup": "Superpuchar Hiszpanii",
}
CLUBS = {"real": ("86", "Real Madryt"), "barca": ("83", "FC Barcelona")}
PL_NAMES = {
    "Real Madrid": "Real Madryt", "Barcelona": "FC Barcelona",
    "Atlético Madrid": "Atlético Madryt", "Bayern Munich": "Bayern Monachium",
    "Internazionale": "Inter Mediolan", "AC Milan": "Milan",
    "Sporting CP": "Sporting", "Shakhtar Donetsk": "Szachtar Donieck",
    "Slavia Prague": "Slavia Praga", "AEK Athens": "AEK Ateny",
}


def _get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _int(value, default=0) -> int:
    try:
        return int(float(str(value).replace("+", "")))
    except (TypeError, ValueError):
        return default


def _sides(event: dict) -> tuple[dict, dict]:
    teams = event["competitions"][0]["competitors"]
    by_side = {t["homeAway"]: t for t in teams}
    return by_side["away"], by_side["home"]


# ---------------------------------------------------------------- NBA

def _player_rows(summary: dict) -> list[dict]:
    """Box score jako lista zawodnikow: liczby pod stalymi nazwami."""
    rows = []
    for block in summary.get("boxscore", {}).get("players", []):
        abbr = block["team"]["abbreviation"]
        for group in block.get("statistics", []):
            labels = group.get("labels") or group.get("names") or []
            for a in group.get("athletes", []):
                stats = dict(zip(labels, a.get("stats") or []))
                made_att = {k: (stats.get(k) or "0-0").split("-") for k in ("FG", "3PT", "FT")}
                rows.append({
                    "name": a["athlete"]["displayName"], "team": abbr,
                    "starter": bool(a.get("starter")), "ejected": bool(a.get("ejected")),
                    "dnp": bool(a.get("didNotPlay")) or not stats,
                    "reason": a.get("reason") or "",
                    "min": _int(stats.get("MIN")), "pts": _int(stats.get("PTS")),
                    "reb": _int(stats.get("REB")), "ast": _int(stats.get("AST")),
                    "stl": _int(stats.get("STL")), "blk": _int(stats.get("BLK")),
                    "to": _int(stats.get("TO")), "pm": _int(stats.get("+/-")),
                    "fgm": _int(made_att["FG"][0]), "fga": _int(made_att["FG"][-1]),
                    "tpm": _int(made_att["3PT"][0]), "tpa": _int(made_att["3PT"][-1]),
                    "ftm": _int(made_att["FT"][0]), "fta": _int(made_att["FT"][-1]),
                })
    return rows


def _game_score(p: dict) -> float:
    return (p["pts"] + 0.4 * p["fgm"] - 0.7 * p["fga"] - 0.4 * (p["fta"] - p["ftm"])
            + 0.5 * p["reb"] + p["stl"] + 0.7 * p["ast"] + 0.7 * p["blk"] - p["to"])


def _line(p: dict) -> str:
    parts = [f"{p['pts']} pkt"]
    for key, label, least in (("reb", "zb.", 4), ("ast", "as.", 4), ("stl", "prz.", 2), ("blk", "bl.", 2)):
        if p[key] >= least:
            parts.append(f"{p[key]} {label}")
    parts.append(f"{p['fgm']}/{p['fga']} z gry")
    if p["tpa"] >= 3:
        parts.append(f"{p['tpm']}/{p['tpa']} za 3")
    if p["to"] >= 4:
        parts.append(f"{p['to']} strat")
    return ", ".join(parts)


def _is_weak(p: dict) -> bool:
    if not p["starter"] or p["min"] < 20:
        return False
    cold = p["fga"] >= 9 and p["fgm"] / p["fga"] <= 0.34
    quiet = p["min"] >= 26 and p["fga"] >= 7 and p["pts"] <= 6
    return cold or quiet or p["to"] >= 6


def _flow(summary: dict, away: str, home: str) -> dict:
    """Prowadzenia, serie, odrobione straty i koncowka z play-by-play."""
    plays = [p for p in summary.get("plays", []) if p.get("scoringPlay")]
    if not plays:
        return {}
    lead = {away: 0, home: 0}
    changes, leader, prev = 0, None, (0, 0)
    run_team, run, best_run = None, 0, (None, 0)
    late = []
    for p in plays:
        a, h = _int(p.get("awayScore")), _int(p.get("homeScore"))
        scorer, pts = (away, a - prev[0]) if a > prev[0] else (home, h - prev[1])
        run_team, run = (scorer, run + pts) if scorer == run_team else (scorer, pts)
        if run > best_run[1]:
            best_run = (run_team, run)
        lead[away], lead[home] = max(lead[away], a - h), max(lead[home], h - a)
        now = away if a > h else home if h > a else leader
        if leader and now != leader:
            changes += 1
        leader, prev = now, (a, h)
        clock = p.get("clock", {}).get("displayValue", "")
        period = p.get("period", {}).get("number", 0)
        minutes = _int(clock.split(":")[0]) if ":" in clock else 0
        if period >= 4 and minutes < 2:
            late.append(f"Q{period} {clock} {p.get('text', '')} ({away} {a}:{h} {home})")
    winner, loser = (away, home) if prev[0] > prev[1] else (home, away)
    out = {
        "najwieksze_prowadzenie": lead, "zmiany_prowadzenia": changes,
        "najdluzsza_seria_punktow": {"druzyna": best_run[0], "punkty": best_run[1]},
        "zwyciezca_odrobil_strate": lead[loser],
    }
    if abs(prev[0] - prev[1]) <= 8:
        out["koncowka"] = late[-12:]
    return out


def _team_stats(summary: dict) -> list[dict]:
    wanted = [("fieldGoalPct", "Skuteczność z gry", "%"), ("threePointFieldGoalPct", "Skuteczność za 3", "%"),
              ("totalRebounds", "Zbiórki", ""), ("assists", "Asysty", ""),
              ("totalTurnovers", "Straty", ""), ("pointsInPaint", "Punkty z pomalowanego", "")]
    by_side = {}
    for t in summary.get("boxscore", {}).get("teams", []):
        by_side[t.get("homeAway")] = {s["name"]: s.get("displayValue") for s in t.get("statistics", [])}
    a, h = by_side.get("away", {}), by_side.get("home", {})
    return [{"label": label, "away": f"{a[k]}{unit}", "home": f"{h[k]}{unit}"}
            for k, label, unit in wanted if a.get(k) and h.get(k)]


def _events(rows: list[dict], periods: int) -> list[str]:
    out = []
    if periods > 4:
        out.append("Dogrywka" if periods == 5 else f"Dogrywki: {periods - 4}")
    for p in rows:
        if p["ejected"]:
            out.append(f"Wykluczenie: {p['name']} ({p['team']})")
        tens = sum(p[k] >= 10 for k in ("pts", "reb", "ast", "stl", "blk"))
        if p["pts"] >= 40:
            out.append(f"{p['pts']} punktów: {p['name']} ({p['team']})")
        if tens >= 3:
            out.append(f"Triple-double: {p['name']} ({p['pts']}/{p['reb']}/{p['ast']})")
        elif p["reb"] >= 20 or p["ast"] >= 15:
            out.append(f"{p['name']} ({p['team']}): {p['reb']} zbiórek, {p['ast']} asyst")
        if p["tpm"] >= 8:
            out.append(f"{p['tpm']} trójek: {p['name']} ({p['team']})")
    return out


def _nba_game(event: dict) -> tuple[dict, dict]:
    """Zwraca (mecz dla strony, fakty dla Gemini)."""
    summary = _get(f"{ESPN}/basketball/nba/summary?event={event['id']}")
    away, home = _sides(event)

    def side(c):
        record = next((r["summary"] for r in c.get("records", []) if r.get("summary")), "")
        return {"abbr": c["team"]["abbreviation"], "name": c["team"]["displayName"],
                "score": _int(c["score"]), "record": record,
                "periods": [_int(q.get("value", q.get("displayValue"))) for q in c.get("linescores", [])]}

    a, h = side(away), side(home)
    rows = _player_rows(summary)
    played = [p for p in rows if not p["dnp"]]
    best = sorted(played, key=_game_score, reverse=True)
    top = [p for p in best if p["team"] == a["abbr"]][:2] + [p for p in best if p["team"] == h["abbr"]][:2]
    top.sort(key=_game_score, reverse=True)
    weak = sorted((p for p in played if _is_weak(p) and p not in top), key=_game_score)[:3]
    absent = [f"{p['name']} ({p['team']})" for p in rows
              if p["dnp"] and p["reason"] and "COACH" not in p["reason"].upper()]
    note = lambda p: {"name": p["name"], "team": p["team"], "line": _line(p)}
    game = {
        "id": event["id"], "away": a, "home": h,
        "headline": "", "recap": [],
        "top": [note(p) for p in top], "weak": [note(p) for p in weak],
        "stats": _team_stats(summary), "events": _events(played, len(a["periods"])),
        "absent": absent[:10],
    }
    winner, loser = (a, h) if a["score"] > h["score"] else (h, a)
    margin = winner["score"] - loser["score"]
    ot = " po dogrywce" if len(a["periods"]) > 4 else ""
    game["headline"] = f"{winner['name']} pokonuje {loser['name']}{ot}"
    lead = next((p for p in top if p["team"] == winner["abbr"]), None)
    game["recap"] = [f"{winner['name']} wygrywa {winner['score']}:{loser['score']}{ot}, różnicą {margin} pkt."
                     + (f" Najlepszy w zwycięskiej drużynie był {lead['name']}: {_line(lead)}." if lead else "")]
    facts = {**{k: game[k] for k in ("away", "home", "top", "weak", "stats", "events", "absent")},
             "roznica": margin, "przebieg": _flow(summary, a["abbr"], h["abbr"]),
             "do_przerwy": [sum(a["periods"][:2]), sum(h["periods"][:2])],
             "relacja_agencyjna": re.sub(r"<[^>]+>", " ", summary.get("article", {}).get("story", ""))[:3500]}
    return game, facts


NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


def keep_verified(text: str, facts) -> str:
    """Usuwa zdania z liczba, ktorej nie ma w danych zrodlowych."""
    norm = lambda n: n.replace(",", ".")
    known = {norm(n) for n in NUMBER.findall(json.dumps(facts, ensure_ascii=False))}
    kept = [s for s in re.split(r"(?<=[.!?])\s+(?=[A-ZĄĆĘŁŃÓŚŹŻ])", text)
            if all(norm(n) in known for n in NUMBER.findall(s))]
    return " ".join(kept).strip()


NBA_PROMPT = """Jestes polskim dziennikarzem koszykarskim. Ponizej fakty z meczow NBA (JSON, klucz = id meczu).
Dla KAZDEGO meczu napisz po polsku:
- "headline": jedno zdanie, maksymalnie 9 slow, bez kropki na koncu. Ma mowic, CO sie wydarzylo:
  bohater, zwrot akcji albo rekord. Dobrze: "Tatum ratuje Boston, dziesiata wygrana z rzedu",
  "Pacers odrabiaja 19 punktow i wygrywaja o 29". Zle: "Denver Nuggets pokonali Los Angeles Lakers";
- "recap": 2-3 akapity (lista tekstow). Przebieg meczu: kto prowadzil, kluczowe serie, odrabianie strat,
  koncowka i rzuty na zwyciestwo; potem najlepsi zawodnicy z liczbami; potem kto zawiodl i co to pokazuje w liczbach;
- "events": lista krotkich faktow z relacji agencyjnej: rekordy, kamienie milowe, serie zwyciestw lub porazek,
  kontuzje odniesione w meczu, game-winnery. Nie powtarzaj tego, co juz jest w polu "events".
  Pusta lista, jesli nic takiego nie ma.
Zasady: uzywaj WYLACZNIE podanych faktow i liczb, niczego nie dopowiadaj ani nie licz samodzielnie.
O "zacietej koncowce" pisz tylko przy roznicy do 6 punktow. Nie pisz o brakujacych danych
ani o nazwach pol, po prostu pomin temat. Zawodnicy zdobywaja punkty, ale zbiorki i asysty "maja" lub "dokladaja".
Uzywaj potocznych nazw druzyn (Boston, Celtics), nie pelnych za kazdym razem.
Nie kopiuj zdan z relacji agencyjnej, pisz wlasnymi slowami. Nazwiska w oryginalnej pisowni.
Zwroc WYLACZNIE JSON: {"<id>": {"headline": "...", "recap": ["..."], "events": ["..."]}}

Fakty:
"""


def fetch_nba(night: date) -> dict:
    """night = data meczow wedlug czasu w USA (w Polsce: noc z tego dnia na nastepny)."""
    board = _get(f"{ESPN}/basketball/nba/scoreboard?dates={night:%Y%m%d}")
    events = [e for e in board.get("events", [])
              if e["status"]["type"].get("name") not in ("STATUS_POSTPONED", "STATUS_CANCELED")]
    done = [e for e in events if e["status"]["type"].get("completed")]
    games, facts = [], {}
    for event in done:
        try:
            game, fact = _nba_game(event)
        except Exception as err:
            print(f"UWAGA (NBA {event.get('shortName')}): {err}")
            continue
        games.append(game)
        facts[game["id"]] = fact

    described = 0
    # Dopoki mecze trwaja, nie zuzywamy limitu Gemini - opisy powstana, gdy skonczy sie ostatni.
    ready = games if len(done) == len(events) else []
    for i in range(0, len(ready), 8):  # partiami, zeby odpowiedz sie nie urwala
        batch = ready[i:i + 8]
        try:
            texts = ask_json(NBA_PROMPT + json.dumps({g["id"]: facts[g["id"]] for g in batch}, ensure_ascii=False),
                             tries=3)
        except Exception as err:
            print(f"UWAGA (NBA, opisy): {err}")
            continue
        for g in batch:
            t, fact = texts.get(g["id"]) or {}, facts[g["id"]]
            recap = [r for r in (keep_verified(p, fact) for p in t.get("recap", [])) if r]
            if not recap:
                continue
            g["recap"] = recap
            g["headline"] = keep_verified(t.get("headline", ""), fact).rstrip(".") or g["headline"]
            extra = [e for e in (keep_verified(x, fact) for x in t.get("events", [])) if e]
            g["events"] += [e for e in extra if e not in g["events"]]
            described += 1

    out = {"night": night.isoformat(), "games": games, "next": [],
           "complete": len(games) == len(events) == described}
    for offset in range(1, 8):
        day = night + timedelta(days=offset)
        upcoming = _get(f"{ESPN}/basketball/nba/scoreboard?dates={day:%Y%m%d}").get("events", [])
        if upcoming:
            out["next"] = [_fixture(e, "NBA") for e in upcoming]
            break
    return out


# ---------------------------------------------------------------- pilka

def _name(team: dict) -> str:
    return PL_NAMES.get(team["displayName"], team["displayName"])


def _local(event: dict) -> datetime:
    return datetime.fromisoformat(event["date"].replace("Z", "+00:00")).astimezone(WARSAW)


def _fixture(event: dict, league: str) -> dict:
    away, home = _sides(event)
    return {"league": league, "kickoff": _local(event).isoformat(timespec="minutes"),
            "home": _name(home["team"]), "away": _name(away["team"])}


def _match(event: dict, league: str) -> dict:
    away, home = _sides(event)
    ids = {home["team"]["id"]: "home", away["team"]["id"]: "away"}
    goals, cards = [], []
    for d in event["competitions"][0].get("details", []):
        who = ", ".join(a["displayName"] for a in d.get("athletesInvolved", [])[:1])
        item = {"side": ids.get(d.get("team", {}).get("id"), ""), "who": who,
                "min": d.get("clock", {}).get("displayValue", "")}
        if d.get("scoringPlay"):
            item["note"] = "samobójczy" if d.get("ownGoal") else "rzut karny" if d.get("penaltyKick") else ""
            goals.append(item)
        elif d.get("redCard"):
            cards.append(item)
    stats = {side: {s["name"]: s.get("displayValue") for s in c.get("statistics", [])}
             for side, c in (("home", home), ("away", away))}
    wanted = [("possessionPct", "Posiadanie piłki", "%"), ("totalShots", "Strzały", ""),
              ("shotsOnTarget", "Strzały celne", "")]
    return {**_fixture(event, league), "id": event["id"],
            "homeScore": _int(home["score"]), "awayScore": _int(away["score"]),
            "goals": goals, "red": cards, "recap": [],
            "stats": [{"label": l, "home": stats["home"][k] + u, "away": stats["away"][k] + u}
                      for k, l, u in wanted if stats["home"].get(k) and stats["away"].get(k)]}


def _table(league: str, limit: int) -> list[dict]:
    data = _get(f"{ESPN_TABLE}/soccer/{league}/standings")
    rows = []
    for e in data["children"][0]["standings"]["entries"]:
        s = {x["name"]: x.get("value") for x in e["stats"]}
        rows.append({"pos": _int(s.get("rank")), "team": _name(e["team"]),
                     "played": _int(s.get("gamesPlayed")), "pts": _int(s.get("points"))})
    return sorted(rows, key=lambda r: r["pos"])[:limit]


FOOTBALL_PROMPT = """Jestes polskim dziennikarzem pilkarskim. Ponizej JSON z meczami (fakty) i naglowkami o klubach.
1. "matches": dla kazdego id meczu lista 1-2 akapitow po polsku o przebiegu: bramki, minuty, kartki, statystyki.
   Tylko podane fakty i liczby.
2. "real" i "barca": do 4 najwazniejszych, swiezych wiadomosci o klubie z naglowkow, kazda jako
   {"title": "jedno krotkie zdanie, do 9 slow", "text": "2-4 zdania z konkretami i nazwiskami"}.
   Plotki transferowe oznaczaj wprost ("wedlug ..."), nie podawaj ich jako faktow. Pomijaj sekcje kobiet,
   koszykowke, zapowiedzi transmisji i typy bukmacherskie. Nie dopowiadaj szczegolow spoza naglowkow.
   Pomijaj naglowki, ktore nie mowia, o kogo chodzi ("gwiazda", "jeden z zawodnikow"). Lepiej dwie konkretne
   wiadomosci niz cztery ogolne. Tytul ma podawac fakt: "Bernal podpisal kontrakt do 2031 roku".
Zwroc WYLACZNIE JSON: {"matches": {"<id>": ["..."]}, "real": [...], "barca": [...]}

Dane:
"""


def _football_events(code: str, day: date) -> list[dict]:
    """Mecze ligi od 21 dni wstecz do 35 dni naprzod. ESPN odrzuca czesc zapisow
    zakresu dat (HTTP 400), wiec probujemy kolejno: zakres, miesiace, pojedyncze dni."""
    start, end = day - timedelta(days=21), day + timedelta(days=35)
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    variants = {
        "zakres": [f"{start:%Y%m%d}-{end:%Y%m%d}"],
        "miesiace": sorted({f"{d:%Y%m}" for d in days}),
        "dni": [f"{d:%Y%m%d}" for d in days],
    }
    last_error = None
    for name, dates in variants.items():
        try:
            found = {}
            for value in dates:
                for e in _get(f"{ESPN}/soccer/{code}/scoreboard?dates={value}").get("events", []):
                    if start <= _local(e).date() <= end:
                        found[e["id"]] = e
            print(f"INFO ({code}): {len(found)} meczow, zapis dat: {name}")
            return list(found.values())
        except Exception as err:
            last_error = err
    raise RuntimeError(last_error)


def fetch_football(day: date) -> dict:
    """day = wczorajsza data w Polsce."""
    events, ok = [], True
    for code, label in FOOTBALL_LEAGUES.items():
        try:
            events += [(e, label) for e in _football_events(code, day)]
        except Exception as err:
            print(f"UWAGA ({label}): {err}")
            ok = False
    events.sort(key=lambda x: x[0]["date"])
    done = [(e, l) for e, l in events if e["status"]["type"].get("completed") and _local(e).date() <= day]
    ahead = [(e, l) for e, l in events if e["status"]["type"].get("state") == "pre"]

    ucl_done = [e for e, l in done if l == "Liga Mistrzów"]
    ucl_ahead = [e for e, l in ahead if l == "Liga Mistrzów"]
    today = [e for e in ucl_done if _local(e).date() == day]
    last_day = _local(ucl_done[-1]).date() if ucl_done else None
    recent = [e for e in ucl_done if last_day and (last_day - _local(e).date()).days <= 1]
    next_day = _local(ucl_ahead[0]).date() if ucl_ahead else None
    ucl = {
        "matches": [_match(e, "Liga Mistrzów") for e in today],
        "last": [] if today else [_match(e, "Liga Mistrzów") for e in recent],
        "next": [_fixture(e, "Liga Mistrzów") for e in ucl_ahead if (_local(e).date() - next_day).days <= 1],
        "table": [],
    }
    clubs, headlines = {}, {}
    for key, (team_id, name) in CLUBS.items():
        mine = lambda e: team_id in [c["team"]["id"] for c in e["competitions"][0]["competitors"]]
        last = [(e, l) for e, l in done if mine(e)]
        nxt = [(e, l) for e, l in ahead if mine(e)]
        clubs[key] = {"name": name, "last": _match(*last[-1]) if last else None,
                      "next": [_fixture(*x) for x in nxt[:3]], "news": []}
        headlines[key] = _fetch_rss(_google_news_rss(f'"{name}" piłka nożna'), limit=20)
    tables = {}
    for code, limit in (("esp.1", 6), ("uefa.champions", 8)):
        try:
            tables[code] = _table(code, limit)
        except Exception as err:
            print(f"INFO (tabela {code}): {err}")
    ucl["table"] = tables.get("uefa.champions", [])

    matches = {m["id"]: m for m in ucl["matches"]}
    for c in clubs.values():
        if c["last"]:
            matches.setdefault(c["last"]["id"], c["last"])
    try:
        text = ask_json(FOOTBALL_PROMPT + json.dumps({"mecze": matches, "naglowki": headlines}, ensure_ascii=False), tries=3)
        for c in clubs.values():  # ten sam mecz moze byc i w LM, i u klubu
            if c["last"]:
                c["last"] = matches[c["last"]["id"]]
        for mid, m in matches.items():
            m["recap"] = [r for r in (keep_verified(p, m) for p in text.get("matches", {}).get(mid, [])) if r]
        for key in clubs:
            clubs[key]["news"] = [{"title": n["title"].rstrip("."), "text": n["text"]}
                                  for n in text.get(key, []) if n.get("title") and n.get("text")][:4]
    except Exception as err:
        print(f"UWAGA (pilka, opisy): {err}")
        ok = False
    return {"ucl": ucl, "clubs": clubs, "laliga": tables.get("esp.1", []), "complete": ok}


def build_sports(today: date, existing: dict | None = None) -> dict:
    """Pobiera tylko to, czego jeszcze brakuje w dzisiejszym briefie."""
    out = dict(existing or {})
    yesterday = today - timedelta(days=1)
    for key, fetch in (("nba", fetch_nba), ("football", fetch_football)):
        if (out.get(key) or {}).get("complete"):
            continue
        try:
            out[key] = fetch(yesterday)
        except Exception as err:
            print(f"UWAGA (sport, {key}): {err}")
    return out


if __name__ == "__main__":
    print(json.dumps(build_sports(datetime.now(WARSAW).date()), ensure_ascii=False, indent=2))
