"""Independent lock digest for tests: sha256 of canonical JSON of every key except digest."""
import hashlib, json
def digest(lock):
    body = {k: v for k, v in lock.items() if k != "digest"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
