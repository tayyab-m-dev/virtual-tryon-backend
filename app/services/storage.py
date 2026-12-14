import os

import requests

BUCKET = "uploads"


def _headers() -> dict[str, str]:
    secret = os.environ["SUPABASE_SERVICE_KEY"]
    return {"apikey": secret, "Authorization": f"Bearer {secret}"}


def upload_file(local_path: str, key: str) -> None:
    with open(local_path, "rb") as fh:
        res = requests.post(
            f"{os.environ['SUPABASE_URL']}/storage/v1/object/{BUCKET}/{key}",
            headers={**_headers(), "Content-Type": "application/octet-stream"},
            data=fh,
            timeout=30,
        )
    res.raise_for_status()


def ensure_local(key: str, local_path: str) -> None:
    """Download a file from Storage if this server instance doesn't have it."""
    if os.path.exists(local_path):
        return
    res = requests.get(
        f"{os.environ['SUPABASE_URL']}/storage/v1/object/authenticated/{BUCKET}/{key}",
        headers=_headers(),
        timeout=30,
    )
    if res.status_code != 200:
        print(f"Storage download failed: {res.status_code} {res.text}")
        return
    os.makedirs(os.path.dirname(local_path), exist_ok=True)
    tmp = f"{local_path}.part"
    with open(tmp, "wb") as fh:
        fh.write(res.content)
    os.replace(tmp, local_path)