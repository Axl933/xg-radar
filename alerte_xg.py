import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


def env_str(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return float(raw.strip())


def env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return int(raw.strip())


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def http_json(url: str, method: str = "GET", payload: dict | None = None, timeout: int = 60) -> dict | list:
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body) if body else {}


def start_and_wait_apify_run(token: str, actor_id: str, actor_input: dict, poll_interval: int = 5, max_wait: int = 300) -> tuple[str, str]:
    actor_encoded = urllib.parse.quote(actor_id, safe="")
    start_url = f"https://api.apify.com/v2/acts/{actor_encoded}/runs?token={urllib.parse.quote(token)}"
    print(f"[INFO] Déclenchement du run Apify pour l'Actor : {actor_id}")

    run_resp = http_json(start_url, method="POST", payload=actor_input, timeout=60)
    run_data = run_resp.get("data") if isinstance(run_resp, dict) else {}
    run_id = str(run_data.get("id") or "")
    dataset_id = str(run_data.get("defaultDatasetId") or "")

    if not run_id:
        raise RuntimeError(f"Impossible de récupérer run_id depuis Apify : {run_resp}")

    print(f"[INFO] Run démarré (run_id={run_id}, dataset_id={dataset_id}). Attente de fin...")

    deadline = time.time() + max_wait
    status_url = f"https://api.apify.com/v2/actor-runs/{urllib.parse.quote(run_id)}?token={urllib.parse.quote(token)}"

    while time.time() < deadline:
        status_resp = http_json(status_url, method="GET", timeout=30)
        data = status_resp.get("data") if isinstance(status_resp, dict) else {}
        status = str(data.get("status") or "")
        dataset_id = str(data.get("defaultDatasetId") or dataset_id)

        if status in {"SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT"}:
            if status != "SUCCEEDED":
                raise RuntimeError(f"Run Apify {run_id} terminé avec statut {status}")
            print(f"[OK] Run Apify {run_id} terminé avec succès.")
            return run_id, dataset_id

        time.sleep(poll_interval)

    raise TimeoutError(f"Timeout après {max_wait}s en attendant le run Apify {run_id}")


def fetch_dataset_items(token: str, dataset_id: str, limit: int = 100) -> list[dict]:
    url = (
        f"https://api.apify.com/v2/datasets/{urllib.parse.quote(dataset_id)}/items"
        f"?token={urllib.parse.quote(token)}&clean=true&limit={limit}"
    )
    items = http_json(url, method="GET", timeout=60)
    if not isinstance(items, list):
        return []
    return [x for x in items if isinstance(x, dict)]


def parse_float(value) -> float | None:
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


def extract_match_name(match: dict) -> str:
    if match.get("name"):
        return str(match["name"]).strip()
    home = (match.get("homeTeam") or {}).get("name") if isinstance(match.get("homeTeam"), dict) else match.get("homeTeamName")
    away = (match.get("awayTeam") or {}).get("name") if isinstance(match.get("awayTeam"), dict) else match.get("awayTeamName")
    if home and away:
        return f"{home} vs {away}"
    return str(match.get("id") or "Match inconnu")


def extract_score(match: dict) -> tuple[int | None, int | None]:
    for key in ("homeScore", "awayScore"):
        pass
    home_obj = match.get("homeScore")
    away_obj = match.get("awayScore")

    def _score_val(obj) -> int | None:
        if isinstance(obj, dict):
            for field in ("current", "display", "normaltime", "score"):
                if obj.get(field) is not None:
                    try:
                        return int(obj[field])
                    except (TypeError, ValueError):
                        pass
        elif obj is not None:
            try:
                return int(obj)
            except (TypeError, ValueError):
                pass
        return None

    return _score_val(home_obj), _score_val(away_obj)


def extract_xg_from_period(period_block: dict) -> tuple[float, float] | None:
    groups = period_block.get("groups")
    if not isinstance(groups, list):
        return None

    for group in groups:
        if not isinstance(group, dict):
            continue
        items = group.get("statisticsItems")
        if not isinstance(items, list):
            continue

        for item in items:
            if not isinstance(item, dict):
                continue
            key = str(item.get("key") or "").strip().lower()
            name = str(item.get("name") or "").strip().lower()
            if key == "expectedgoals" or name == "expected goals":
                home_val = parse_float(item.get("homeValue"))
                if home_val is None:
                    home_val = parse_float(item.get("home"))
                away_val = parse_float(item.get("awayValue"))
                if away_val is None:
                    away_val = parse_float(item.get("away"))
                if home_val is not None or away_val is not None:
                    return (home_val or 0.0), (away_val or 0.0)

    return None


def extract_xg(match: dict) -> tuple[float, float, str]:
    stats_list = match.get("statistics")
    if not isinstance(stats_list, list) or not stats_list:
        return 0.0, 0.0, "none"

    periods_by_name = {
        str(p.get("period") or "").upper(): p
        for p in stats_list
        if isinstance(p, dict)
    }

    for period_name in ("ALL", "1ST", "2ND"):
        block = periods_by_name.get(period_name)
        if block:
            xg = extract_xg_from_period(block)
            if xg is not None:
                return xg[0], xg[1], period_name

    for block in stats_list:
        if isinstance(block, dict):
            xg = extract_xg_from_period(block)
            if xg is not None:
                return xg[0], xg[1], str(block.get("period") or "other")

    return 0.0, 0.0, "missing"


def extract_period_start_ts(match: dict) -> int | None:
    time_obj = match.get("time")
    if isinstance(time_obj, dict):
        raw = time_obj.get("currentPeriodStartTimestamp")
        if raw is not None:
            try:
                return int(raw)
            except (TypeError, ValueError):
                pass
    raw_root = match.get("currentPeriodStartTimestamp")
    if raw_root is not None:
        try:
            return int(raw_root)
        except (TypeError, ValueError):
            pass
    return None


def extract_minute(match: dict) -> int | None:
    time_obj = match.get("time")
    if isinstance(time_obj, dict) and time_obj.get("initial") is not None:
        pass
    start_ts = extract_period_start_ts(match)
    status = str(match.get("status") or "").lower()
    if start_ts and "2nd" in status:
        elapsed_min = max(0, int((time.time() - start_ts) // 60))
        return 45 + elapsed_min
    for key in ("minute", "currentMinute"):
        if match.get(key) is not None:
            try:
                return int(match[key])
            except (TypeError, ValueError):
                pass
    return None


def load_seen_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return {str(x) for x in data}
    except Exception:
        pass
    return set()


def save_seen_ids(path: Path, seen: set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sorted(seen)[-500:], indent=2), encoding="utf-8")


def send_telegram_message(token: str, chat_id: str, text: str) -> None:
    url = f"https://api.telegram.org/bot{urllib.parse.quote(token)}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
    }
    http_json(url, method="POST", payload=payload, timeout=20)


def main() -> None:
    apify_token = env_str("APIFY_TOKEN")
    actor_id = env_str("APIFY_ACTOR_ID", "abotapi~sofascore-scraper")[cite: 5]
    dataset_override = env_str("APIFY_DATASET_ID")

    telegram_token = env_str("TELEGRAM_BOT_TOKEN")
    telegram_chat_id = env_str("TELEGRAM_CHAT_ID")

    min_xg = env_float("MIN_XG", 0.40)[cite: 5]
    min_xg_spread = env_float("MIN_XG_SPREAD", 0.35)
    max_score_gap = env_int("MAX_SCORE_GAP", 1)
    max_2nd_half_minute = env_int("MAX_2ND_HALF_MINUTE", 65)
    allow_missing_2nd_ts = env_bool("ALLOW_MISSING_2ND_TS", True)
    dry_run = env_bool("DRY_RUN", False)
    seen_file = Path(env_str("SEEN_FILE", ".state/seen_alerts.json"))

    if not apify_token:
        raise RuntimeError("Variable d'environnement APIFY_TOKEN manquante.")

    allowed_statuses = {
        s.strip().lower()
        for s in env_str("ALLOWED_STATUSES", "halftime,2nd half").split(",")
        if s.strip()
    }

    if dataset_override:
        dataset_id = dataset_override
        print(f"[INFO] Utilisation du dataset existant : {dataset_id}")
    else:
        actor_input_raw = env_str("APIFY_INPUT_JSON")
        actor_input = json.loads(actor_input_raw) if actor_input_raw else {}
        _, dataset_id = start_and_wait_apify_run(apify_token, actor_id, actor_input)

    items = fetch_dataset_items(apify_token, dataset_id, limit=env_int("DATASET_LIMIT", 100))
    print(f"[INFO] Total d'items récupérés depuis Apify : {len(items)}")

    seen_ids = load_seen_ids(seen_file)
    alerts_sent = 0

    for match in items:
        match_id = str(match.get("id") or match.get("eventId") or extract_match_name(match))
        name = extract_match_name(match)
        status = str(match.get("status") or "").strip()
        status_lower = status.lower()

        if status_lower not in allowed_statuses:
            print(f"[SKIP] {name} -> statut ignoré ({status or 'inconnu'})")
            continue

        start_ts = extract_period_start_ts(match)
        minute = extract_minute(match)

        if "2nd" in status_lower:
            if start_ts is None and not allow_missing_2nd_ts:
                print(f"[SKIP] {name} -> currentPeriodStartTimestamp manquant en 2nd half")
                continue
            if minute is not None and minute > max_2nd_half_minute:
                print(f"[SKIP] {name} -> hors fenêtre 2nd half (minute ~{minute} > {max_2nd_half_minute})")
                continue

        home_score, away_score = extract_score(match)
        if home_score is not None and away_score is not None:
            score_gap = abs(home_score - away_score)
            if score_gap > max_score_gap:
                print(f"[SKIP] {name} -> écart de score trop grand ({home_score}:{away_score})")
                continue
        else:
            score_str = "?"
        score_str = f"{home_score}:{away_score}" if (home_score is not None and away_score is not None) else "?"

        home_xg, away_xg, xg_period = extract_xg(match)
        max_xg = max(home_xg, away_xg)
        xg_spread = abs(home_xg - away_xg)

        if max_xg < min_xg:
            print(f"[SKIP] {name} -> max xG < {min_xg:.2f} ({max_xg:.2f}, period={xg_period})")
            continue

        if xg_spread < min_xg_spread:
            print(f"[SKIP] {name} -> écart xG < {min_xg_spread:.2f} ({xg_spread:.2f})")
            continue

        alert_key = f"{match_id}:{status_lower}"
        if alert_key in seen_ids:
            print(f"[SKIP] {name} -> déjà alerté ({alert_key})")
            continue

        min_label = f"{minute}'" if minute is not None else status
        message = (
            f"🚨 Alerte xG ({status} / {min_label})\n"
            f"⚽ {name} ({score_str})\n"
            f"📊 xG : {home_xg:.2f} - {away_xg:.2f} (écart {xg_spread:.2f}, source={xg_period})"
        )

        if dry_run or not telegram_token or not telegram_chat_id:
            print(f"[DRY-RUN / NO-TG] {message.replace(chr(10), ' | ')}")
        else:
            send_telegram_message(telegram_token, telegram_chat_id, message)
            print(f"[SENT] Alerte envoyée pour {name}")

        seen_ids.add(alert_key)
        alerts_sent += 1

    save_seen_ids(seen_file, seen_ids)
    print(f"[FIN] Terminé. Alertes envoyées : {alerts_sent}")


if __name__ == "__main__":
    main()
