import time
import hashlib
import csv
from pathlib import Path
from .http import session

ROOT = Path(__file__).resolve().parent.parent
MRF_FILE = ROOT / "data" / "discovery" / "hospital_mrfs.csv"
DOWNLOAD_DIR = Path.home() / "hospital-downloads"
CHUNK_SIZE = 1024 * 1024
MANIFEST = DOWNLOAD_DIR / "manifest.csv"

FIELDS = [
    "ccn",
    "mrf_url",
    "path",
    "bytes",
    "sha256",
    "http_status",
    "seconds",
    "error",
]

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

def calculate_sha256(path):
    sha256 = hashlib.sha256()

    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(CHUNK_SIZE), b""):
            sha256.update(chunk)

    return sha256.hexdigest()

def write_manifest(record):
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

    new_file = not MANIFEST.exists() or MANIFEST.stat().st_size == 0

    with MANIFEST.open("a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)

        if new_file:
            writer.writeheader()

        writer.writerow(record)

def is_downloaded(url, destination):
    if not destination.exists() or not MANIFEST.exists():
        return False

    saved_hash = None

    with MANIFEST.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)

        for row in reader:
            if (
                row["mrf_url"] == url
                and row["path"] == str(destination)
                and row["sha256"]
                and not row["error"]
            ):
                saved_hash = row["sha256"]

    if not saved_hash:
        return False

    return calculate_sha256(destination) == saved_hash

def download_file(url, filename):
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

def download_mrf(ccn, url, filename):
    destination = DOWNLOAD_DIR / filename

    if is_downloaded(url, destination):
        print(f"Skipping verified file: {filename}")
        return destination
    
    start = time.perf_counter()

    record = {
        "ccn": ccn,
        "mrf_url": url,
        "path": str(DOWNLOAD_DIR / filename),
        "bytes": 0,
        "sha256": "",
        "http_status": "",
        "seconds": 0,
        "error": "",
    }

    try:

        path = download_file(url, filename)

        record["bytes"] = path.stat().st_size
        record["sha256"] = calculate_sha256(path)
        record["http_status"] = 200

        return path

    except Exception as error:
        record["error"] = str(error)

        if getattr(error, "response", None) is not None:
            record["http_status"] = error.response.status_code

        raise

    finally:
        record["seconds"] = round(time.perf_counter() - start, 3)
        write_manifest(record)