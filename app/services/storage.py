import os
import requests

BUCKET = "uploads"

def upload_file(local_path: str, key: str) -> None:
    secret = os.environ["SUPABASE_SERVICE_KEY"]
    with open(local_path, "rb") as fh:
        res = requests.post(
            f"{os.environ['SUPABASE_URL']}/storage/v1/object/{BUCKET}/{key}",
            headers={
                "apikey": secret,
                "Authorization": f"Bearer {secret}",
                "Content-Type": "application/octet-stream",
            },
            data=fh,
            timeout=30,
        )
    res.raise_for_status()  