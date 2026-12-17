import os
import sys
import time as pytime
import requests


# --- Configuration des règles ---
XG_EQUIPE_MIN = 0.40       # Au moins une équipe >= 0.40 d'xG
ECART_XG_MIN = 0.35        # Écart |home_xg - away_xg| >= 0.35
MAX_ECART_BUTS = 1         # Écart de buts au score maximum autorisé (<= 1)
MAX_MINUTES_2MT = 15.0     # Écart max (en minutes) entre l'heure actuelle et le début de la 2e période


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


def elapsed_minutes_since_period_start(item: dict):
    """
    Calcule le nombre de minutes écoulées depuis time.currentPeriodStartTimestamp.
    Retourne un float ou None si le timestamp est absent/invalide.
    """
    time_obj = item.get("time")
    if not isinstance(time_obj, dict):
        return None

    start_ts = to_float(time_obj.get("currentPeriodStartTimestamp"))
    if start_ts is None or start_ts <= 0:
        return None

    elapsed_sec = max(0.0, pytime.time() - start_ts)
    return elapsed_sec / 60.0


def is_second_half(item: dict) -> bool:
    status_desc = str(item.get("statusDescription") or "").strip().lower()
    if any(k in status_desc for k in ("2nd half", "second half", "2st half")):
        return True

    status_obj = item.get("status")
    if isinstance(status_obj, dict):
        s_desc = str(status_obj.get("description") or "").strip().lower()
        s_type = str(status_obj.get("type") or "").strip().lower()
        if any(k in s_desc for k in ("2nd half", "second half")) or s_type == "inprogress":
            for side in ("homeScore", "awayScore"):
                sc = item.get(side)
                if isinstance(sc, dict) and sc.get("period2") is not None:
                    return True
            changes = item.get("changes")
            if isinstance(changes, dict) and isinstance(changes.get("changes"), list):
                if any("period2" in str(c).lower() for c in changes["changes"]):
                    return True
    return False


def match_status_ok(item: dict):
    """
    Retourne (True, "HT") si le match est à la mi-temps,
    (True, "2MT ~XXm (+YYm)") si en 2e mi-temps avec <= MAX_MINUTES_2MT écoulées,
    sinon (False, None).
    """
    status_desc = str(item.get("statusDescription") or "").strip().lower()
    if status_desc == "halftime":
        return True, "HT"

    if is_second_half(item):
        elapsed_min = elapsed_minutes_since_period_start(item)
        if elapsed_min is not None and elapsed_min <= MAX_MINUTES_2MT:
            est_match_min = 45.0 + elapsed_min
            return True, f"2MT ~{est_match_min:.0f}' (+{elapsed_min:.1f}m)"

    return False, None


def extract_expected_goals(statistics, preferred_periods=("1ST", "ALL")):
    if not isinstance(statistics, list) or not statistics:
        return None, None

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


def extract_numeric_scores(item: dict):
    home_score = item.get("homeScore")
    away_score = item.get("awayScore")
    if isinstance(home_score, dict):
        home_score = home_score.get("current") if home_score.get("current") is not None else home_score.get("display")
    if isinstance(away_score, dict):
        away_score = away_score.get("current") if away_score.get("current") is not None else away_score.get("display")

    h = to_float(home_score)
    a = to_float(away_score)
    if h is None or a is None:
        return None, None
    return int(h), int(a)


def get_score_text(item: dict) -> str:
    h_goals, a_goals = extract_numeric_scores(item)
    if h_goals is not None and a_goals is not None:
        return f"{h_goals} - {a_goals}"
    return str(item.get("score") or "N/A")


def ecart_buts_ok(item: dict, max_ecart: int = MAX_ECART_BUTS) -> bool:
    h_goals, a_goals = extract_numeric_scores(item)
    if h_goals is None or a_goals is None:
        return False
    return abs(h_goals - a_goals) <= max_ecart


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
    if home_xg is None or away_xg is None:
        return False

    return (
        max(home_xg, away_xg) >= XG_EQUIPE_MIN
        and abs(home_xg - away_xg) >= ECART_XG_MIN
    )


def fetch_apify_dataset_items(token: str, dataset_id: str = "", actor_id: str = "") -> list:
    headers = {"Authorization": f"Bearer {token}"}

    if dataset_id:
        url = f"https://api.apify.com/v2/datasets/{dataset_id}/items"
        resp = requests.get(url, headers=headers, params={"clean": "true"}, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, list) else []

    if actor_id:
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

    candidate_items = []
    for it in items:
        if not isinstance(it, dict):
            continue
        ok_time, fenetre_label = match_status_ok(it)
        if ok_time:
            candidate_items.append((it, fenetre_label))

    print(f"[INFO] Matchs éligibles (Halftime ou 2MT <= {MAX_MINUTES_2MT:.0f}m depuis début 2MT) : {len(candidate_items)}")

    alerts_sent = 0
    for item, fenetre_label in candidate_items:
        match_id = item.get("id", "N/A")
        home_team = get_team_name(item, "home", "Home")
        away_team = get_team_name(item, "away", "Away")
        tournament = get_tournament_name(item)
        score_text = get_score_text(item)
        status_desc = item.get("statusDescription", fenetre_label)

        home_xg, away_xg = extract_expected_goals(item.get("statistics"))
        print(
            f"[DEBUG] Match {match_id} ({home_team} vs {away_team}) | "
            f"Fenêtre={fenetre_label} ({status_desc}) | Score={score_text} | xG=({home_xg}, {away_xg})"
        )

        if not ecart_buts_ok(item):
            print(f"[SKIP] Match {match_id} ignoré (écart de buts > {MAX_ECART_BUTS} ou score manquant).")
            continue

        if not matches_xg_rules(home_xg, away_xg):
            print(f"[SKIP] Match {match_id} ignoré (xG manquant ou hors règles).")
            continue

        total_val = home_xg + away_xg
        ecart_val = abs(home_xg - away_xg)

        message = (
            f"⚽ <b>ALERTE xG ({fenetre_label})</b>\n"
            f"🏆 <b>Compétition :</b> {tournament}\n"
            f"🆚 <b>Match :</b> {home_team} vs {away_team}\n"
            f"⏱ <b>Statut :</b> {status_desc} ({fenetre_label}) | <b>Score :</b> {score_text}\n"
            f"📊 <b>xG :</b> {home_xg:.2f} - {away_xg:.2f} (Total : <b>{total_val:.2f}</b>)\n"
            f"📈 <b>Écart xG :</b> {ecart_val:.2f}\n"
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
