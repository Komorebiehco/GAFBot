def telegram_text(value):
    if value is None:
        return None
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def apply_api_overrides(
    api,
    api_id,
    api_hash,
    *,
    device_model=None,
    app_version=None,
    system_lang_code=None,
    system_version=None,
    lang_pack=None,
):
    api.api_id = int(api_id)
    api.api_hash = telegram_text(api_hash)
    values = {
        "device_model": device_model,
        "app_version": app_version,
        "system_lang_code": system_lang_code,
        "system_version": system_version,
    }
    for field, value in values.items():
        normalized = telegram_text(value)
        if normalized:
            setattr(api, field, normalized)
    normalized_lang_pack = telegram_text(lang_pack)
    if normalized_lang_pack:
        api.lang_pack = normalized_lang_pack
        api.lang_code = normalized_lang_pack
    return api
