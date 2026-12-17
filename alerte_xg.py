import os
import requests
from dotenv import load_dotenv

load_dotenv()

APIFY_TOKEN = os.getenv("APIFY_TOKEN", "").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

ACTOR_ID = "abotapi~sofascore-scraper"
MAX_ITEMS = int(os.getenv("MAX_ITEMS", "25"))
XG_MINIMUM = float(os.getenv("XG_MINIMUM", "0.50"))
ECART_XG_MINIMUM = float(os.getenv("ECART_XG_MINIMUM", "0.30"))
# Si True, envoie aussi une alerte HT si xG chiffré absent mais hasXg=True (ou score HT intéressant)
ALERTER_SANS_XG_CHIFFRE = os.getenv("ALERTER_SANS_XG_CHIFFRE", "true").lower() == "true"


def _to_float(val):
    if val is None or isinstance(val, bool):
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def _to_int(val, default=0):
    if val is None or isinstance(val, bool):
        return default
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


def lancer_et_recuperer_apify():
    if not APIFY_TOKEN:
        raise ValueError("APIFY_TOKEN manquant dans l'environnement.")

    url = f"https://api.apify.com/v2/acts/{ACTOR_ID}/run-sync-get-dataset-items"
    params = {
        "token": APIFY_TOKEN,
        "limit": MAX_ITEMS,
    }
    payload = {
        "useApifyProxy": False,
        "includeStatistics": True,
        "maxItems": MAX_ITEMS,
    }

    resp = requests.post(url, params=params, json=payload, timeout=180)
    resp.raise_for_status()
    data = resp.json()
    return data if isinstance(data, list) else []


def _extraire_xg(item, raw):
    sources = [d for d in (item, raw) if isinstance(d, dict)]
    home_keys = ["homeXg", "homeExpectedGoals", "xgHome", "home_xg"]
    away_keys = ["awayXg", "awayExpectedGoals", "xgAway", "away_xg"]

    home_xg = None
    away_xg = None

    for src in sources:
        for k in home_keys:
            if home_xg is None and k in src:
                home_xg = _to_float(src.get(k))
        for k in away_keys:
            if away_xg is None and k in src:
                away_xg = _to_float(src.get(k))

    # Recherche éventuelle dans un dictionnaire statistics s'il existe
    for src in sources:
        stats = src.get("statistics")
        if isinstance(stats, dict):
            for k in home_keys:
                if home_xg is None and k in stats:
                    home_xg = _to_float(stats.get(k))
            for k in away_keys:
                if away_xg is None and k in stats:
                    away_xg = _to_float(stats.get(k))

    return home_xg, away_xg


def est_mitemps_ou_fin_ht(item, raw):
    status_obj = raw.get("status") if isinstance(raw.get("status"), dict) else {}
    status_type = str(
        status_obj.get("type")
        or item.get("statusType")
        or raw.get("statusType")
        or ""
    ).lower()
    status_code = _to_int(
        status_obj.get("code")
        if status_obj.get("code") is not None
        else item.get("statusCode", raw.get("statusCode")),
        default=-1,
    )
    status_desc = str(
        status_obj.get("description")
        or item.get("status")
        or raw.get("status")
        or ""
    ).lower()

    # Code 31 sur SofaScore correspond généralement à la mi-temps (HT)
    if status_code == 31 or "halftime" in status_desc or "ht" in status_desc.split():
        return True

    # Si le match est en cours (inprogress), vérifier la minute si disponible
    if status_type == "inprogress":
        time_obj = raw.get("time") if isinstance(raw.get("time"), dict) else {}
        minute = _to_int(
            item.get("minute")
            if item.get("minute") is not None
            else raw.get("minute", time_obj.get("played")),
            default=-1,
        )
        if 44 <= minute <= 50:
            return True

    return False


def convertir_item_sofascore(item):
    if not isinstance(item, dict):
        return None

    raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}

    home_team = (
        item.get("homeTeam")
        or (raw.get("homeTeam", {}).get("name") if isinstance(raw.get("homeTeam"), dict) else raw.get("homeTeam"))
        or "Équipe Domicile"
    )
    away_team = (
        item.get("awayTeam")
        or (raw.get("awayTeam", {}).get("name") if isinstance(raw.get("awayTeam"), dict) else raw.get("awayTeam"))
        or "Équipe Extérieur"
    )

    home_score = (
        item.get("homeScore")
        if item.get("homeScore") is not None
        else (raw.get("homeScore", {}).get("current") if isinstance(raw.get("homeScore"), dict) else raw.get("homeScore"))
    )
    away_score = (
        item.get("awayScore")
        if item.get("awayScore") is not None
        else (raw.get("awayScore", {}).get("current") if isinstance(raw.get("awayScore"), dict) else raw.get("awayScore"))
    )

    home_score_num = _to_int(home_score, default=0)
    away_score_num = _to_int(away_score, default=0)

    has_xg = bool(item.get("hasXg") if item.get("hasXg") is not None else raw.get("hasXg", False))
    home_xg, away_xg = _extraire_xg(item, raw)

    return {
        "id": item.get("id") or raw.get("id"),
        "home_team": str(home_team),
        "away_team": str(away_team),
        "home_score": home_score_num,
        "away_score": away_score_num,
        "has_xg": has_xg,
        "home_xg": home_xg,
        "away_xg": away_xg,
        "is_ht": est_mitemps_ou_fin_ht(item, raw),
    }


def match_eligible(match):
    if not match or not match["is_ht"]:
        return False

    h_xg = match["home_xg"]
    a_xg = match["away_xg"]

    if h_xg is not None and a_xg is not None:
        max_xg = max(h_xg, a_xg)
        ecart_xg = abs(h_xg - a_xg)
        return max_xg >= XG_MINIMUM and ecart_xg >= ECART_XG_MINIMUM

    if ALERTER_SANS_XG_CHIFFRE and match["has_xg"]:
        return True

    return False


def formater_alerte(match):
    xg_txt = (
        f"{match['home_xg']:.2f} - {match['away_xg']:.2f}"
        if match["home_xg"] is not None and match["away_xg"] is not None
        else f"non chiffré (hasXg={match['has_xg']})"
    )
    return (
        f"⏱️ <b>RADAR HT</b>\n"
        f"⚽ <b>{match['home_team']}</b> vs <b>{match['away_team']}</b>\n"
        f"📊 Score : <b>{match['home_score']} - {match['away_score']}</b>\n"
        f"🎯 xG : <b>{xg_txt}</b>"
    )


def envoyer_telegram(texte):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise ValueError("TELEGRAM_BOT_TOKEN ou TELEGRAM_CHAT_ID manquant.")

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": texte,
        "parse_mode": "HTML",
    }
    resp = requests.post(url, json=payload, timeout=30)
    resp.raise_for_status()


def main():
    items = lancer_et_recuperer_apify()
    print(f"Items reçus d'Apify : {len(items)}")

    alertes_envoyees = 0
    for item in items:
        match = convertir_item_sofascore(item)
        if not match:
            continue
        print(
            f"Match lu: {match['home_team']} vs {match['away_team']} | "
            f"Score: {match['home_score']}-{match['away_score']} | "
            f"HT: {match['is_ht']} | xG: {match['home_xg']}/{match['away_xg']} (hasXg={match['has_xg']})"
        )
        if match_eligible(match):
            envoyer_telegram(formater_alerte(match))
            alertes_envoyees += 1

    print(f"Alertes Telegram envoyées : {alertes_envoyees}")


if __name__ == "__main__":
    main()
