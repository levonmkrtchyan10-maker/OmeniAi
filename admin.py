def _prune_models(app, admin=None):
    changed = False
    for attr in ("MODELS", "models", "ITEMS", "DATA", "CACHE"):
        cur = getattr(app, attr, None)
        if isinstance(cur, (list, dict)):
            if _clean_container(cur):
                changed = True

    if isinstance(getattr(app, "DEAD", None), dict):
        for k in [k for k in app.DEAD if _is_blocked_name(k)]:
            app.DEAD.pop(k, None)

    models_list = None
    if hasattr(app, "load") and callable(app.load):
        try:
            loaded = app.load()
            if isinstance(loaded, list):
                filtered = [x for x in loaded if not is_blocked_model(x)]
                if len(filtered) != len(loaded):
                    models_list = filtered
                    changed = True
        except Exception:
            pass

    if admin is not None:
        lock = getattr(admin, "LOCK", None)
        ctx = lock if lock is not None else threading.Lock()
        with ctx:
            for attr in ("MODELS", "models", "ITEMS", "DATA", "CACHE", "PROVIDER_MODELS"):
                cur = getattr(admin, attr, None)
                if isinstance(cur, (list, dict)):
                    if _clean_container(cur):
                        changed = True

            data_obj = getattr(admin, "DATA", None)
            if isinstance(data_obj, dict) and isinstance(data_obj.get("disabled"), list):
                new_dis = [x for x in data_obj["disabled"] if not _is_blocked_name(x)]
                if len(new_dis) != len(data_obj["disabled"]):
                    data_obj["disabled"][:] = new_dis
                    changed = True

            for metrics_obj in (getattr(admin, "MODEL_METRICS", None),
                                (getattr(admin, "STATS", None) or {}).get("models")):
                if isinstance(metrics_obj, dict):
                    for k in [k for k in metrics_obj if _is_blocked_name(k)]:
                        metrics_obj.pop(k, None)
                        changed = True

        if models_list is not None and hasattr(admin, "_write_models") and callable(admin._write_models):
            try:
                admin._write_models(models_list)
            except Exception:
                pass

        if changed and hasattr(admin, "_save") and callable(admin._save):
            try:
                admin._save()
            except Exception:
                pass