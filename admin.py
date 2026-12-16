def _blocked_set():
    raw = os.environ.get("BLOCKED_MODELS", "")
    return {x.strip().lower() for x in raw.split(",") if x.strip()}


def _is_blocked_item(item, blocked):
    if not blocked:
        return False
    if isinstance(item, dict):
        name = str(item.get("name") or "").strip().lower()
        mid = str(item.get("id") or "").strip().lower()
        return name in blocked or mid in blocked
    return str(item or "").strip().lower() in blocked


def _clean_model_container(obj, blocked):
    if not blocked:
        return False
    changed = False
    if isinstance(obj, list):
        filtered = [x for x in obj if not _is_blocked_item(x, blocked)]
        if len(filtered) != len(obj):
            obj[:] = filtered
            changed = True
    elif isinstance(obj, dict):
        keys = [k for k, v in obj.items() if _is_blocked_item(k, blocked) or _is_blocked_item(v, blocked)]
        for k in keys:
            obj.pop(k, None)
            changed = True
    return changed


def _prune_models(app, admin=None, persist=False):
    blocked = _blocked_set()
    if not blocked:
        return False

    changed = False
    for attr in ("MODELS", "models", "ITEMS", "CACHE"):
        cur = getattr(app, attr, None)
        if isinstance(cur, (list, dict)) and _clean_model_container(cur, blocked):
            changed = True

    if isinstance(getattr(app, "DEAD", None), dict):
        for k in [k for k in app.DEAD if _is_blocked_item(k, blocked)]:
            app.DEAD.pop(k, None)
            changed = True

    if admin is not None:
        lock = getattr(admin, "LOCK", None) or threading.RLock()
        with lock:
            for attr in ("MODELS", "models", "ITEMS", "CACHE", "PROVIDER_MODELS"):
                cur = getattr(admin, attr, None)
                if isinstance(cur, (list, dict)) and _clean_model_container(cur, blocked):
                    changed = True

            data_obj = getattr(admin, "DATA", None)
            if isinstance(data_obj, dict) and isinstance(data_obj.get("disabled"), list):
                new_dis = [x for x in data_obj["disabled"] if not _is_blocked_item(x, blocked)]
                if len(new_dis) != len(data_obj["disabled"]):
                    data_obj["disabled"][:] = new_dis
                    changed = True

            for metrics_obj in (
                getattr(admin, "MODEL_METRICS", None),
                (getattr(admin, "STATS", None) or {}).get("models"),
            ):
                if isinstance(metrics_obj, dict):
                    for k in [k for k in metrics_obj if _is_blocked_item(k, blocked)]:
                        metrics_obj.pop(k, None)
                        changed = True

        if persist and changed and hasattr(admin, "_save") and callable(admin._save):
            try:
                admin._save()
            except Exception:
                pass

    return changed
