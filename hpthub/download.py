import csv
from pathlib import Path
from .http import session

ROOT = Path(__file__).resolve().parent.parent
MRF_FILE = ROOT / "data" / "discovery" / "hospital_mrfs.csv"
DOWNLOAD_DIR = Path.home() / "hospital-downloads"
CHUNK_SIZE = 1024 * 1024

def get_mrf_urls(ccn):
    urls = []
    
    with MRF_FILE.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        
        for row in reader:
            if row["ccn"] != ccn:
                continue

            if not row["match_status"].startswith("matched"):
                continue

            url = row["mrf_url"].strip()
 
            if url and url not in urls:
                urls.append(url)
  
    return urls

def download_mrf(url, filename):
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

    destination = DOWNLOAD_DIR / filename
    temporary = destination.with_name(filename + ".part")

    with session() as client:
        with client.get(url, stream=True, timeout=60,
                        headers={"Accept-Encoding": "identity"}) as response:
            response.raise_for_status()

            if response.status_code !=200:
                raise ValueError("Unexpected download response")

            if "html" in response.headers.get("Content-Type", "").lower():
                raise ValueError("Received an HTML page instead of an MRF")

            expected_size = response.headers.get("Content-Length")

            with temporary.open("wb") as file:
                for chunk in response.iter_content(chunk_size=CHUNK_SIZE):
                    if chunk:
                        file.write(chunk)
    actual_size = temporary.stat().st_size

    if actual_size == 0:
        raise ValueError("Downloaded file is empty")

    if expected_size and actual_size != int(expected_size):
        raise ValueError("Downloaded file size does not match Content-Length")

    temporary.replace(destination)

    return destination