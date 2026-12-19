"""Whether a use's model can be asked, without asking it: a real question would load the model, and costs money when
it is hosted. The answer is fixed words or a status code, never the provider's text (as in `error_map.py`)."""

from __future__ import annotations

import requests

from assistant.shared.model_adapter.settings import CLOUDFLARE, ModelSettings


def check_model(settings: ModelSettings, timeout: float) -> str | None:
    """What is wrong, or None. Local: Ollama answers and has the model. Hosted: Cloudflare answers and accepts the
    token for this account; it does not prove the model's name."""
    hosted = settings.provider == CLOUDFLARE
    try:
        if hosted:
            r = requests.get(
                f"https://api.cloudflare.com/client/v4/accounts/{settings.cloudflare_account_id}/ai/models/search",
                params={"per_page": 1},
                headers={"Authorization": f"Bearer {settings.cloudflare_api_token}"},
                timeout=timeout,
            )
        else:
            url = f"{settings.ollama_url.rstrip('/')}/api/show"
            r = requests.post(url, json={"model": settings.model}, timeout=timeout)
    except requests.RequestException as e:
        return type(e).__name__
    if r.status_code == 200:
        return None
    return "model missing" if r.status_code == 404 and not hosted else f"HTTP {r.status_code}"
