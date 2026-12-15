import os
import time
import requests
from dotenv import load_dotenv

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
APIFY_TOKEN = os.getenv("APIFY_TOKEN", "").strip()

ACTOR_ID = "abotapi~sofascore-scraper"
APIFY_START_URL = f"https://api.apify.com/v2/acts/{ACTOR_ID}/runs"

XG_MINIMUM = 0.50
ECART_XG_MINIMUM = 0.30
MAX_ITEMS = 10


def envoyer_telegram(message: str) -> None:
    print(message)
    print("-" * 45)

    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("Identifiants Telegram manquants (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID)")
        return

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
    }
    try:
        reponse = requests.post(url, json=payload, timeout=15)
        if not reponse.ok:
            print(f"Erreur Telegram ({reponse.status_code}) : {reponse.text}")
    except requests.RequestException as err:
        print(f"Erreur réseau Telegram : {err}")


def est_mitemps_terminee(match: dict) -> bool:
    statut = str(match.get("statut", "")).upper().strip()
    minute = match.get("minute")
    return statut in {"HT", "MI-TEMPS", "MITEMPS", "HALFTIME"} or minute == 45


def analyser_match_ht(match: dict) -> str | None:
    if not est_mitemps_terminee(match):
        return None

    dom = match["domicile"]
    ext = match["exterieur"]
    buts_dom = int(match["buts_dom"])
    buts_ext = int(match["buts_ext"])
    xg_dom = float(match["xg_dom"])
    xg_ext = float(match["xg_ext"])

    if max(xg_dom, xg_ext) < XG_MINIMUM:
        return None

    ecart_xg = abs(xg_dom - xg_ext)
    if ecart_xg < ECART_XG_MINIMUM:
        return None

    leader_xg = dom if xg_dom > xg_ext else ext

    return (
        f"⏱️ RADAR HT ({dom} vs {ext})\n"
        f"Score HT : {dom} {buts_dom} - {buts_ext} {ext}\n"
        f"xG HT : {dom} {xg_dom:.2f} | {ext} {xg_ext:.2f}\n"
        f"Écart xG : {ecart_xg:.2f} (avantage {leader_xg})"
    )


def convertir_item_sofascore(item: dict) -> dict | None:
    try:
        dom = (
            item.get("homeTeam")
            or item.get("home_team")
            or item.get("homeName")
            or item.get("domicile")
        )
        ext = (
            item.get("awayTeam")
            or item.get("away_team")
            or item.get("awayName")
            or item.get("exterieur")
        )
        if not dom or not ext:
            return None

        xg_dom = (
            item.get("homeXg")
            or item.get("xgHome")
            or item.get("xg_home")
            or item.get("xg_dom")
        )
        xg_ext = (
            item.get("awayXg")
            or item.get("xgAway")
            or item.get("xg_away")
            or item.get("xg_ext")
        )
        if xg_dom is None or xg_ext is None:
            return None

        return {
            "id": str(item.get("id") or item.get("eventId") or item.get("matchId") or f"{dom}_{ext}_HT"),
            "statut": item.get("status") or item.get("statusText") or item.get("statut") or "",
            "minute": item.get("minute") or item.get("currentMinute"),
            "domicile": dom,
            "exterieur": ext,
            "buts_dom": item.get("homeScore") if item.get("homeScore") is not None else (item.get("buts_dom") or 0),
            "buts_ext": item.get("awayScore") if item.get("awayScore") is not None else (item.get("buts_ext") or 0),
            "xg_dom": float(xg_dom),
            "xg_ext": float(xg_ext),
        }
    except (TypeError, ValueError):
        return None


def recuperer_matchs_live() -> list[dict]:
    if not APIFY_TOKEN:
        print("APIFY_TOKEN manquant.")
        return []

    input_payload = {
        "mode": "live",
        "includeStatistics": True,
        "maxItems": MAX_ITEMS,
        "proxy": {
            "useApifyProxy": False,
        },
    }
    params = {"token": APIFY_TOKEN}

    try:
        start_resp = requests.post(
            APIFY_START_URL,
            params=params,
            json=input_payload,
            timeout=30,
        )
        if not start_resp.ok:
            print(f"Erreur démarrage Apify ({start_resp.status_code}) : {start_resp.text}")
            return []

        run_data = (start_resp.json() or {}).get("data") or {}
        run_id = run_data.get("id")
        dataset_id = run_data.get("defaultDatasetId")
        if not run_id or not dataset_id:
            print("Réponse Apify incomplète (run_id ou dataset_id manquant).")
            return []

        status = run_data.get("status", "RUNNING")
        elapsed = 0
        while status in {"READY", "RUNNING"} and elapsed < 120:
            time.sleep(5)
            elapsed += 5
            status_resp = requests.get(
                f"https://api.apify.com/v2/actor-runs/{run_id}",
                params=params,
                timeout=20,
            )
            if status_resp.ok:
                status = ((status_resp.json() or {}).get("data") or {}).get("status", status)

        print(f"Run {run_id} terminé avec statut : {status}")

        items_resp = requests.get(
            f"https://api.apify.com/v2/datasets/{dataset_id}/items",
            params={"token": APIFY_TOKEN, "clean": "true"},
            timeout=30,
        )
        if not items_resp.ok:
            print(f"Erreur lecture dataset ({items_resp.status_code}) : {items_resp.text}")
            return []

        data = items_resp.json()
        print(f"Items reçus : {len(data) if isinstance(data, list) else 0}")
        if not isinstance(data, list):
            return []

        matchs_utiles = []
        for item in data:
            if isinstance(item, dict):
                match = convertir_item_sofascore(item)
                if match:
                    matchs_utiles.append(match)
        return matchs_utiles
    except requests.RequestException as err:
        print(f"Erreur réseau Apify : {err}")
        return []


def scanner_une_fois() -> None:
    matchs = recuperer_matchs_live()
    for m in matchs:
        alerte = analyser_match_ht(m)
        if alerte:
            envoyer_telegram(alerte)


if __name__ == "__main__":
    print("Radar HT (1 passage) démarré...")
    scanner_une_fois()
    print("Scan terminé.")
