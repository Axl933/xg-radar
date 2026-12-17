import os
import sys
import requests


# --- Configuration des seuils xG à la mi-temps (à ajuster selon vos règles) ---
MIN_TOTAL_XG = 1.5      # Somme xG domicile + xG extérieur minimum (mettre 0.0 pour désactiver)
MIN_SINGLE_XG = 0.0     # xG minimum pour au moins une des deux équipes (mettre 0.0 pour désactiver)
REQUIRE_BOTH_XG = True  # True = exige que home_xg et away_xg soient tous deux présents


def get_env_var(name: str, required: bool = True) -> str:
    val = os.getenv(name, "").strip()
    if required and not val:
        print(f"[ERREUR] Variable d'environnement manquante : {name}", file=sys.stderr)
        sys.exit(1)
    return val


def to_float(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace(",", ".")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def is_halftime(item: dict) -> bool:
    status_desc = str(item.get("statusDescription") or "").strip().lower()
    return status_desc == "halftime"


def extract_expected_goals(statistics, preferred_periods=("1ST", "ALL")):
    """
    Parcourt item['statistics'] pour extraire (home_xg, away_xg) depuis 'Expected goals'.
    Priorise les périodes dans preferred_periods ('1ST' puis 'ALL'), avec repli sur toute période.
    """
    if not isinstance(statistics, list) or not statistics:
        return None, None

    # Indexer les blocs de statistiques par période
    period_blocks = []
    for block in statistics:
        if isinstance(block, dict):
            period_name = str(block.get("period") or "").strip().upper()
            period_blocks.append((period_name, block))

    ordered_blocks = []
    seen_ids = set()

    for target_period in preferred_periods:
        for p_name, block in period_blocks:
            if p_name == target_period and id(block) not in seen_ids:
                ordered_blocks.append(block)
                seen_ids.add(id(block))

    for _, block in period_blocks:
        if id(block) not in seen_ids:
            ordered_blocks.append(block)
            seen_ids.add(id(block))

    for block in ordered_blocks:
        groups = block.get("groups")
        if not isinstance(groups, list):
            continue
        for group in groups:
            if not isinstance(group, dict):
                continue
            items = group.get("statisticsItems")
            if not isinstance(items, list):
                continue
            for stat in items:
                if not isinstance(stat, dict):
                    continue
                name = str(stat.get("name") or "").strip().lower()
                key = str(stat.get("key") or "").strip().lower()
                if name == "expected goals" or key in ("expectedgoals", "expected_goals", "xg"):
                    home_raw = stat.get("homeValue") if stat.get("homeValue") is not None else stat.get("home")
                    away_raw = stat.get("awayValue") if stat.get("awayValue") is not None else stat.get("away")
                    home_xg = to_float(home_raw)
                    away_xg = to_float(away_raw)
                    if home_xg is not None or away_xg is not None:
                        return home_xg, away_xg

    return None, None


def get_team_name(item: dict, side: str, fallback: str) -> str:
    if side == "home":
        candidates = [
            item.get("homeTeam"),
            (item.get("homeTeam") or {}).get("name") if isinstance(item.get("homeTeam"), dict) else None,
            item.get("home_team"),
        ]
    else:
        candidates = [
            item.get("awayTeam"),
            (item.get("awayTeam") or {}).get("name") if isinstance(item.get("awayTeam"), dict) else None,
            item.get("away_team"),
        ]
    for c in candidates:
        if isinstance(c, str) and c.strip():
            return c.strip()
    return fallback


def get_score_text(item: dict) -> str:
    home_score = item.get("homeScore")
    away_score = item.get("awayScore")
    if isinstance(home_score, dict):
        home_score = home_score.get("current") or home_score.get("display")
    if isinstance(away_score, dict):
        away_score = away_score.get("current") or away_score.get("display")

    if home_score is not None and away_score is not None:
        return f"{home_score} - {away_score}"
    return str(item.get("score") or "N/A")


def get_tournament_name(item: dict) -> str:
    tournament = item.get("tournament")
    if isinstance(tournament, dict):
        name = tournament.get("name")
        if name:
            return str(name)
    elif isinstance(tournament, str) and tournament.strip():
        return tournament.strip()
    return "Compétition inconnue"


def matches_xg_rules(home_xg, away_xg) -> bool:
    if REQUIRE_BOTH_XG and (home_xg is None or away_xg is None):
        return False

    h = home_xg if home_xg is not None else 0.0
    a = away_xg if away_xg is not None else 0.0
    total_xg = h + a

    if MIN_TOTAL_XG > 0 and total_xg < MIN_TOTAL_XG:
        return False

    if MIN_SINGLE_XG > 0 and max(h, a) < MIN_SINGLE_XG:
        return False

    return True


def fetch_apify_dataset_items(token: str, dataset_id: str = "", actor_id: str = "") -> list:
    headers = {"Authorization": f"Bearer {token}"}

    if dataset_id:
        url = f"https://api.apify.com/v2/datasets/{dataset_id}/items"
        resp = requests.get(url, headers=headers, params={"clean": "true"}, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, list) else []

    if actor_id:
        # Récupère le dernier run de l'Actor puis lit son defaultDatasetId
        last_run_url = f"https://api.apify.com/v2/acts/{actor_id}/runs/last"
        run_resp = requests.get(last_run_url, headers=headers, timeout=30)
        run_resp.raise_for_status()
        run_data = run_resp.json().get("data") or {}
        ds_id = run_data.get("defaultDatasetId")
        if not ds_id:
            print("[INFO] Aucun defaultDatasetId trouvé sur le dernier run Apify.")
            return []

        items_url = f"https://api.apify.com/v2/datasets/{ds_id}/items"
        items_resp = requests.get(items_url, headers=headers, params={"clean": "true"}, timeout=30)
        items_resp.raise_for_status()
        items_data = items_resp.json()
        return items_data if isinstance(items_data, list) else []

    print("[ERREUR] Renseignez APIFY_DATASET_ID ou APIFY_ACTOR_ID dans les variables d'environnement.", file=sys.stderr)
    sys.exit(1)


def send_telegram_message(bot_token: str, chat_id: str, text: str) -> None:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    resp = requests.post(url, json=payload, timeout=20)
    resp.raise_for_status()


def main():
    apify_token = get_env_var("APIFY_TOKEN")
    apify_dataset_id = os.getenv("APIFY_DATASET_ID", "").strip()
    apify_actor_id = os.getenv("APIFY_ACTOR_ID", "").strip()
    telegram_token = get_env_var("TELEGRAM_BOT_TOKEN")
    telegram_chat_id = get_env_var("TELEGRAM_CHAT_ID")

    items = fetch_apify_dataset_items(
        token=apify_token,
        dataset_id=apify_dataset_id,
        actor_id=apify_actor_id,
    )
    print(f"[INFO] Total d'items récupérés depuis Apify : {len(items)}")

    halftime_items = [it for it in items if isinstance(it, dict) and is_halftime(it)]
    print(f"[INFO] Matchs avec statusDescription == 'Halftime' : {len(halftime_items)}")

    alerts_sent = 0
    for item in halftime_items:
        match_id = item.get("id", "N/A")
        home_team = get_team_name(item, "home", "Home")
        away_team = get_team_name(item, "away", "Away")
        tournament = get_tournament_name(item)
        score_text = get_score_text(item)
        status_desc = item.get("statusDescription", "Halftime")

        home_xg, away_xg = extract_expected_goals(item.get("statistics"))
        print(
            f"[DEBUG] Match {match_id} ({home_team} vs {away_team}) | "
            f"Status={status_desc} | Score={score_text} | xG=({home_xg}, {away_xg})"
        )

        if not matches_xg_rules(home_xg, away_xg):
            print(f"[SKIP] Match {match_id} ignoré (xG manquant ou sous le seuil).")
            continue

        h_str = f"{home_xg:.2f}" if home_xg is not None else "N/A"
        a_str = f"{away_xg:.2f}" if away_xg is not None else "N/A"
        total_val = (home_xg or 0.0) + (away_xg or 0.0)

        message = (
            f"⚽ <b>ALERTE xG MI-TEMPS (HT)</b>\n"
            f"🏆 <b>Compétition :</b> {tournament}\n"
            f"🆚 <b>Match :</b> {home_team} vs {away_team}\n"
            f"⏱ <b>Statut :</b> {status_desc} | <b>Score :</b> {score_text}\n"
            f"📊 <b>xG :</b> {h_str} - {a_str} (Total : <b>{total_val:.2f}</b>)\n"
            f"🆔 <b>ID :</b> <code>{match_id}</code>"
        )

        try:
            send_telegram_message(telegram_token, telegram_chat_id, message)
            alerts_sent += 1
            print(f"[OK] Alerte Telegram envoyée pour le match {match_id}.")
        except requests.RequestException as exc:
            print(f"[ERREUR TELEGRAM] Match {match_id} : {exc}", file=sys.stderr)

    print(f"[FIN] Terminé. Alertes envoyées : {alerts_sent}")


if __name__ == "__main__":
    main()
