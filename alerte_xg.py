import os
import time
from typing import Any
import requests


APIFY_ACTOR_INPUT: dict[str, Any] = {
    "emitExpired": False,
    "emitUnchanged": False,
    "expandTournamentMatches": False,
    "includeH2H": False,
    "includeIncidents": False,
    "includeLineups": False,
    "includeOdds": False,
    "includePlayerHeatmaps": False,
    "includeShotmap": False,
    "includeSquad": False,
    "includeStandings": False,
    "includeStatistics": True,
    "includeVotes": False,
    "incrementalMode": False,
    "maxItems": 20,
    "mode": "live",
    "notifyOnlyChanges": False,
    "proxy": {
        "useApifyProxy": False,
    },
    "searchType": "match",
    "urls": [
        "https://www.sofascore.com/football/match/athletic-club-londrina/xPsAfMc#id:15526334",
        "https://www.sofascore.com/football/match/athletic-club-londrina/xPsAfMc?tab=statistics#id:15526334",
        "https://www.sofascore.com/event/15526334",
        "https://www.sofascore.com/arsenal-chelsea/RsR#id:12436911",
        "https://www.sofascore.com/team/football/real-madrid/2829",
        "https://www.sofascore.com/football/team/real-madrid/2829",
        "https://www.sofascore.com/football/tournament/england/premier-league/17",
        "https://www.sofascore.com/football/tournament/england/championship/18#id:77347",
        "https://www.sofascore.com/tournament/football/england/premier-league/17#id:61627",
        "https://www.sofascore.com/player/erling-haaland/839956",
        "https://www.sofascore.com/football/player/kylian-mbappe/826643",
        "https://www.sofascore.com/football/2026-10-15",
        "https://m.sofascore.com/team/football/real-madrid/2829",
        "https://www.sofascore.com/football/match/athletic-club-londrina/xPsAfMc",
        "https://www.sofascore.com/tournament/football/england/premier-league/17",
    ],
    "tournamentSeasons": "current",
    "sports": [
        "football",
    ],
    "daysAhead": 0,
    "maxNotifyListings": 50,
    "notificationLimit": 5,
}


def get_env(name: str, required: bool = True) -> str:
    value = os.environ.get(name, "").strip()
    if required and not value:
        raise RuntimeError(f"[ERREUR] Variable d'environnement manquante : {name}")
    return value


def run_apify_actor_and_fetch_items(
    token: str,
    actor_id: str,
    actor_input: dict[str, Any],
    poll_interval_sec: int = 5,
    timeout_sec: int = 300,
) -> list[dict[str, Any]]:
    """Déclenche un run de l'Actor Apify avec l'input configuré, attend sa fin et retourne les items."""
    safe_actor_id = actor_id.replace("/", "~")
    start_url = f"https://api.apify.com/v2/acts/{safe_actor_id}/runs"

    print(f"[INFO] Déclenchement du run Apify pour l'Actor : {safe_actor_id}")
    resp = requests.post(start_url, params={"token": token}, json=actor_input, timeout=30)
    resp.raise_for_status()

    run_data = resp.json().get("data", {})
    run_id = run_data.get("id")
    dataset_id = run_data.get("defaultDatasetId")

    if not run_id or not dataset_id:
        raise RuntimeError(f"[ERREUR] Réponse Apify inattendue au démarrage du run : {run_data}")

    print(f"[INFO] Run démarré (run_id={run_id}, dataset_id={dataset_id}). Attente de fin...")

    status_url = f"https://api.apify.com/v2/actor-runs/{run_id}"
    deadline = time.time() + timeout_sec

    while time.time() < deadline:
        s_resp = requests.get(status_url, params={"token": token}, timeout=30)
        s_resp.raise_for_status()
        status_data = s_resp.json().get("data", {})
        status = status_data.get("status", "")

        if status == "SUCCEEDED":
            print(f"[OK] Run Apify {run_id} terminé avec succès.")
            break

        if status in {"FAILED", "ABORTED", "TIMED-OUT", "TIMED_OUT"}:
            raise RuntimeError(f"[ERREUR] Le run Apify {run_id} s'est arrêté avec le statut : {status}")

        time.sleep(poll_interval_sec)
    else:
        raise TimeoutError(f"[ERREUR] Délai dépassé ({timeout_sec}s) en attendant la fin du run {run_id}.")

    items_url = f"https://api.apify.com/v2/datasets/{dataset_id}/items"
    i_resp = requests.get(items_url, params={"token": token, "clean": "true"}, timeout=60)
    i_resp.raise_for_status()

    items = i_resp.json()
    if not isinstance(items, list):
        raise RuntimeError(f"[ERREUR] Format inattendu des items du dataset : {type(items)}")

    print(f"[INFO] Total d'items récupérés depuis Apify : {len(items)}")
    return items


def to_float(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def to_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def get_nested_name(item: dict[str, Any], key: str) -> str | None:
    val = item.get(key)
    if isinstance(val, dict):
        name = val.get("name")
        return str(name) if name is not None else None
    if isinstance(val, str) and val.strip():
        return val.strip()
    return None


def extract_xg_from_statistics(item: dict[str, Any]) -> tuple[float | None, float | None]:
    """Tente d'extraire les xG depuis un bloc statistics (dict ou liste) si présent."""
    stats = item.get("statistics")
    if isinstance(stats, dict):
        for k_home, k_away in (
            ("expectedGoalsHome", "expectedGoalsAway"),
            ("homeExpectedGoals", "awayExpectedGoals"),
            ("home_xg", "away_xg"),
            ("homeXg", "awayXg"),
        ):
            if k_home in stats or k_away in stats:
                return to_float(stats.get(k_home)), to_float(stats.get(k_away))
    elif isinstance(stats, list):
        for entry in stats:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or entry.get("key") or "").lower()
            if "expected goals" in name or name in {"xg", "expectedgoals"}:
                h = entry.get("homeValue") if entry.get("homeValue") is not None else entry.get("home")
                a = entry.get("awayValue") if entry.get("awayValue") is not None else entry.get("away")
                return to_float(h), to_float(a)
    return None, None


def extract_match_fields(item: dict[str, Any]) -> dict[str, Any]:
    """Extrait les champs utiles avec repli souple selon la structure retournée par le scraper."""
    home_team = (
        item.get("homeTeamName")
        or item.get("home_team")
        or get_nested_name(item, "homeTeam")
        or "Home"
    )
    away_team = (
        item.get("awayTeamName")
        or item.get("away_team")
        or get_nested_name(item, "awayTeam")
        or "Away"
    )

    status_raw = (
        item.get("statusDescription")
        or item.get("status")
        or item.get("matchStatus")
        or item.get("period")
        or get_nested_name(item, "statusDetail")
        or ""
    )
    status = str(status_raw).strip()

    home_score_detail = item.get("homeScoreDetail") if isinstance(item.get("homeScoreDetail"), dict) else {}
    away_score_detail = item.get("awayScoreDetail") if isinstance(item.get("awayScoreDetail"), dict) else {}

    home_score = to_int(
        item.get("homeScore")
        if item.get("homeScore") is not None
        else (item.get("home_score") if item.get("home_score") is not None else home_score_detail.get("current"))
    )
    away_score = to_int(
        item.get("awayScore")
        if item.get("awayScore") is not None
        else (item.get("away_score") if item.get("away_score") is not None else away_score_detail.get("current"))
    )

    stat_home_xg, stat_away_xg = extract_xg_from_statistics(item)

    home_xg = to_float(
        item.get("home_xg")
        if item.get("home_xg") is not None
        else (
            item.get("homeXg")
            if item.get("homeXg") is not None
            else (item.get("homeXG") if item.get("homeXG") is not None else stat_home_xg)
        )
    )
    away_xg = to_float(
        item.get("away_xg")
        if item.get("away_xg") is not None
        else (
            item.get("awayXg")
            if item.get("awayXg") is not None
            else (item.get("awayXG") if item.get("awayXG") is not None else stat_away_xg)
        )
    )

    start_ts_raw = item.get("currentPeriodStartTimestamp") or item.get("periodStartTimestamp")
    start_ts = to_float(start_ts_raw, default=-1.0)
    if start_ts > 1e11:
        start_ts = start_ts / 1000.0

    tournament = (
        item.get("tournamentName")
        or item.get("league")
        or get_nested_name(item, "tournament")
        or ""
    )

    return {
        "home_team": str(home_team),
        "away_team": str(away_team),
        "status": status,
        "home_score": home_score,
        "away_score": away_score,
        "home_xg": home_xg,
        "away_xg": away_xg,
        "period_start_ts": start_ts,
        "tournament": str(tournament),
    }


def is_match_eligible(match: dict[str, Any], now_ts: float) -> tuple[bool, str]:
    status_lower = match["status"].lower()

    is_halftime = status_lower in {"halftime", "ht", "half time"}
    is_second_half = status_lower in {"2nd half", "second half", "2h", "2mt"}

    if not (is_halftime or is_second_half):
        return False, f"statut ignoré ({match['status']})"

    elapsed_min = None
    if is_second_half:
        start_ts = match["period_start_ts"]
        if start_ts <= 0:
            return False, "currentPeriodStartTimestamp manquant en 2nd half"
        elapsed_sec = now_ts - start_ts
        elapsed_min = elapsed_sec / 60.0
        if elapsed_sec < 0 or elapsed_sec > 15 * 60:
            return False, f"hors fenêtre 15 min 2MT ({elapsed_min:.1f} min)"

    max_xg = max(match["home_xg"], match["away_xg"])
    xg_spread = abs(match["home_xg"] - match["away_xg"])
    score_gap = abs(match["home_score"] - match["away_score"])

    if max_xg < 0.40:
        return False, f"max xG < 0.40 ({max_xg:.2f})"

    if xg_spread < 0.35:
        return False, f"écart xG < 0.35 ({xg_spread:.2f})"

    if score_gap > 1:
        return False, f"écart score > 1 ({score_gap})"

    if is_halftime:
        return True, "Halftime"
    return True, f"2nd half ({elapsed_min:.1f} min)"


def send_telegram_alert(bot_token: str, chat_id: str, match: dict[str, Any], window_label: str) -> None:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    xg_spread = abs(match["home_xg"] - match["away_xg"])
    tournament_line = f"🏆 *Compétition :* {match['tournament']}\n" if match["tournament"] else ""

    message = (
        f"⚽ *ALERTE xG LIVE*\n"
        f"{tournament_line}"
        f"🏟 *{match['home_team']}* vs *{match['away_team']}*\n"
        f"📊 *Score :* {match['home_score']} - {match['away_score']}\n"
        f"⏱ *Moment :* {window_label}\n"
        f"📈 *xG :* {match['home_xg']:.2f} - {match['away_xg']:.2f} (écart : {xg_spread:.2f})"
    )

    resp = requests.post(
        url,
        json={
            "chat_id": chat_id,
            "text": message,
            "parse_mode": "Markdown",
        },
        timeout=20,
    )
    resp.raise_for_status()


def main() -> None:
    apify_token = get_env("APIFY_TOKEN")
    apify_actor_id = get_env("APIFY_ACTOR_ID")
    telegram_bot_token = get_env("TELEGRAM_BOT_TOKEN")
    telegram_chat_id = get_env("TELEGRAM_CHAT_ID")

    items = run_apify_actor_and_fetch_items(
        token=apify_token,
        actor_id=apify_actor_id,
        actor_input=APIFY_ACTOR_INPUT,
    )

    now_ts = time.time()
    alerts_sent = 0

    for item in items:
        if not isinstance(item, dict):
            continue
        match = extract_match_fields(item)
        eligible, reason = is_match_eligible(match, now_ts)
        label = f"{match['home_team']} vs {match['away_team']}"

        if not eligible:
            print(f"[SKIP] {label} -> {reason}")
            continue

        send_telegram_alert(
            bot_token=telegram_bot_token,
            chat_id=telegram_chat_id,
            match=match,
            window_label=reason,
        )
        alerts_sent += 1
        print(f"[OK] Alerte Telegram envoyée pour {label} ({reason})")

    print(f"[FIN] Terminé. Alertes envoyées : {alerts_sent}")


if __name__ == "__main__":
    main()
