import json
from pathlib import Path
from datetime import datetime, timedelta
from threading import Lock

LOG_PATH = Path(__file__).resolve().parents[2] / 'data' / 'downloads_log.json'
LIMITS_PATH = Path(__file__).resolve().parents[2] / 'config' / 'secrets' / 'downyouter_limits.json'
_lock = Lock()

def _ensure_paths():
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    LIMITS_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not LOG_PATH.exists():
        LOG_PATH.write_text(json.dumps([]), encoding='utf-8')
    if not LIMITS_PATH.exists():
        # defaults: 0 means unlimited
        defaults = {"per_user_hour": 0, "per_user_day": 0, "per_user_month": 0, "global_hour": 0, "global_day": 0, "global_month": 0}
        LIMITS_PATH.write_text(json.dumps(defaults), encoding='utf-8')


def _load_logs():
    _ensure_paths()
    with LOG_PATH.open('r', encoding='utf-8') as f:
        return json.load(f)


def _save_logs(logs):
    with _lock:
        with LOG_PATH.open('w', encoding='utf-8') as f:
            json.dump(logs, f)


def _load_limits():
    _ensure_paths()
    with LIMITS_PATH.open('r', encoding='utf-8') as f:
        return json.load(f)


def log_download(telegram_id: int):
    logs = _load_logs()
    logs.append({"telegram_id": telegram_id, "ts": datetime.utcnow().isoformat()})
    _save_logs(logs)


def _count_since(delta: timedelta):
    cutoff = datetime.utcnow() - delta
    logs = _load_logs()
    return [l for l in logs if datetime.fromisoformat(l['ts']) >= cutoff]


def user_count_since(telegram_id: int, delta: timedelta) -> int:
    logs = _load_logs()
    cutoff = datetime.utcnow() - delta
    return sum(1 for l in logs if l['telegram_id'] == telegram_id and datetime.fromisoformat(l['ts']) >= cutoff)


def global_count_since(delta: timedelta) -> int:
    return len(_count_since(delta))


def check_user_allowed(telegram_id: int) -> (bool, str):
    limits = _load_limits()
    # Hour
    if limits.get('per_user_hour', 0):
        cnt = user_count_since(telegram_id, timedelta(hours=1))
        if cnt >= limits['per_user_hour']:
            return False, f"محدودیت ساعتی ({limits['per_user_hour']}) عبور شده"
    if limits.get('per_user_day', 0):
        cnt = user_count_since(telegram_id, timedelta(days=1))
        if cnt >= limits['per_user_day']:
            return False, f"محدودیت روزانه ({limits['per_user_day']}) عبور شده"
    if limits.get('per_user_month', 0):
        cnt = user_count_since(telegram_id, timedelta(days=30))
        if cnt >= limits['per_user_month']:
            return False, f"محدودیت ماهانه ({limits['per_user_month']}) عبور شده"
    # global
    if limits.get('global_hour', 0):
        if global_count_since(timedelta(hours=1)) >= limits['global_hour']:
            return False, "محدودیت ساعتی کلی سرور عبور شده"
    if limits.get('global_day', 0):
        if global_count_since(timedelta(days=1)) >= limits['global_day']:
            return False, "محدودیت روزانه کلی سرور عبور کرده"
    if limits.get('global_month', 0):
        if global_count_since(timedelta(days=30)) >= limits['global_month']:
            return False, "محدودیت ماهانه کلی سرور عبور کرده"

    return True, "OK"


def set_limits(new_limits: dict):
    _ensure_paths()
    with LIMITS_PATH.open('w', encoding='utf-8') as f:
        json.dump(new_limits, f)
 