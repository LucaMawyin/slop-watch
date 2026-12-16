
import redis
import json
import hashlib
import time
import threading
from services.json import json_safe
from config.cache import REDIS_URL

ACTIVE_VERSION_KEY = "slop-watch:active-data-version"
DATASET_SLOT_PREFIX = "slop-watch:dataset-slot:"
MODEL_VERSIONS_PREFIX = "slop-watch:model-versions:"
LATEST_MODEL_VERSIONS_KEY = "slop-watch:latest-model-versions"

redis_pool = redis.BlockingConnectionPool.from_url(
    REDIS_URL,
    decode_responses=True,
    max_connections=50,
    timeout=5,
    socket_connect_timeout=2,
    socket_timeout=2,
    health_check_interval=30,
)

cache = redis.Redis(connection_pool=redis_pool)

MODEL_VERSIONS_CACHE = {}
MODEL_VERSIONS_LOCK = threading.Lock()
MODEL_VERSIONS_CACHE_MAX = 128

def debug_redis_connection():
    try:
        info = cache.info("server")
        dbsize = cache.dbsize()

        print("========== REDIS CONNECTION DEBUG ==========", flush=True)
        print(f"Redis version: {info.get('redis_version')}", flush=True)
        print(f"Redis run ID: {info.get('run_id')}", flush=True)
        print(f"Redis DB size: {dbsize}", flush=True)
        print(f"Redis client: {cache.connection_pool.connection_kwargs}", flush=True)
        print("=============================================", flush=True)

    except Exception as e:
        print(f"REDIS CONNECTION DEBUG FAILED: {e}", flush=True)

def make_cache_key(endpoint: str, version: int, params: dict):

    normalized = json.dumps(
        params,
        sort_keys=True,
        default=str,
        separators=(",", ":"),
    )

    digest = hashlib.sha256(
        normalized.encode()
    ).hexdigest()

    return f"slop-watch:v{version}:{endpoint}:{digest}"


def get_cached(key: str):
    try:
        result = cache.get(key)

        if result is None:
            return None

        return json.loads(result)

    except (redis.RedisError, json.JSONDecodeError) as e:
        print(f"Redis read failed: {e}", flush=True)
        return None

def get_cached_many(keys: list[str]) -> list:

    try:
        with cache.pipeline(transaction=False) as pipe:
            for key in keys:
                pipe.get(key)

            results = pipe.execute()

        return [
            json.loads(result) if result is not None else None
            for result in results
        ]

    except (redis.RedisError, json.JSONDecodeError) as e:
        print(f"Redis bulk read failed: {e}", flush=True)
        return [None] * len(keys)


def set_cached(key: str, content, ttl: int = 86400) -> bool:
    try:
        safe_content = json_safe(content)

        return bool(
            cache.set(
                key,
                json.dumps(safe_content, allow_nan=False),
                ex=max(1, ttl),
            )
        )

    except (redis.RedisError, TypeError, ValueError) as e:
        print(f"Redis write failed: {e}", flush=True)
        return False

def get_active_version() -> int:
    try:
        version = cache.get(ACTIVE_VERSION_KEY)

        # Existing active version
        if version is not None:
            return int(version)

        # Initialize a new version if Redis has no version yet.
        # NX ensures only one process initializes it.
        initial_version = time.time_ns()

        cache.set(
            ACTIVE_VERSION_KEY,
            str(initial_version),
            nx=True,
        )

        version = cache.get(ACTIVE_VERSION_KEY)

        if version is None:
            raise RuntimeError("Could not initialize active cache version")

        return int(version)

    except (redis.RedisError, ValueError) as e:
        raise RuntimeError(
            f"Could not retrieve active cache version: {e}"
        ) from e


def set_active_version(version: int):
    try:
        model_versions = get_model_versions(version)

        with cache.pipeline(transaction=True) as pipe:
            pipe.set(
                ACTIVE_VERSION_KEY,
                str(version),
            )

            # Only promote model mappings belonging to successfully activated cache version
            if model_versions:
                pipe.delete(LATEST_MODEL_VERSIONS_KEY)
                pipe.hset(
                    LATEST_MODEL_VERSIONS_KEY,
                    mapping=model_versions,
                )

            pipe.execute()

        print(
            f"ACTIVE CACHE VERSION: {version}",
            flush=True,
        )

        if model_versions:
            print(
                "UPDATED LAST-KNOWN-GOOD MODEL VERSIONS:\n"
                + json.dumps(model_versions, indent=4, default=str),
                flush=True,
            )
        else:
            print(
                f"WARNING: No model versions registered for "
                f"version {version}. Keeping previous fallback.",
                flush=True,
            )

    except redis.RedisError as e:
        raise RuntimeError(
            f"Could not activate cache version: {e}"
        ) from e
    
def set_dataset_slot(cache_version: int, slot: str):
    if slot not in ("primary", "candidate"):
        raise ValueError(f"Invalid dataset slot: {slot}")

    try:
        result = cache.set(
            f"{DATASET_SLOT_PREFIX}{cache_version}",
            slot,
        )

        if not result:
            raise RuntimeError(
                "Redis did not confirm dataset slot update"
            )

    except redis.RedisError as e:
        raise RuntimeError(
            f"Could not save dataset slot: {e}"
        ) from e


def get_dataset_slot(cache_version: int) -> str:
    try:
        slot = cache.get(
            f"{DATASET_SLOT_PREFIX}{cache_version}"
        )

        # Existing versions created before dataset-slot
        # management use the original primary files.
        if slot is None:
            return "primary"

        if slot not in ("primary", "candidate"):
            raise RuntimeError(
                f"Invalid dataset slot registered for "
                f"version {cache_version}: {slot}"
            )

        return slot

    except redis.RedisError as e:
        raise RuntimeError(
            f"Could not retrieve dataset slot: {e}"
        ) from e


def set_model_versions(cache_version: int, model_versions: dict):
    key = f"slop-watch:model-versions:{cache_version}"

    try:
        if not isinstance(model_versions, dict) or not model_versions:
            raise ValueError("Model versions cannot be empty")

        if any(
            not league or version is None
            for league, version in model_versions.items()
        ):
            raise ValueError("Invalid model version mapping")

        mapping = {
            league: str(version)
            for league, version in model_versions.items()
        }

        with cache.pipeline(transaction=True) as pipe:
            pipe.delete(key)
            pipe.hset(key, mapping=mapping)
            pipe.execute()

        with MODEL_VERSIONS_LOCK:
            MODEL_VERSIONS_CACHE.pop(cache_version, None)

    except redis.RedisError as e:
        raise RuntimeError(
            f"Could not save model versions: {e}"
        ) from e


def get_model_versions(cache_version: int):
    key = f"{MODEL_VERSIONS_PREFIX}{cache_version}"

    with MODEL_VERSIONS_LOCK:

        # Return the in-memory mapping if already loaded
        cached = MODEL_VERSIONS_CACHE.get(cache_version)

        if cached is not None:
            return cached.copy()

        try:
            versions = cache.hgetall(key)

            if not versions:
                return None

            # Keep the cache bounded
            if len(MODEL_VERSIONS_CACHE) >= MODEL_VERSIONS_CACHE_MAX:
                oldest = next(iter(MODEL_VERSIONS_CACHE))
                MODEL_VERSIONS_CACHE.pop(oldest)

            MODEL_VERSIONS_CACHE[cache_version] = versions

            return versions.copy()

        except redis.RedisError as e:
            raise RuntimeError(
                f"Could not retrieve model versions: {e}"
            ) from e


def get_model_version(cache_version: int, league: str):
    versions = get_model_versions(cache_version)

    if versions and versions.get(league):
        return versions[league]

    print(
        f"MODEL VERSION MISSING: league={league}, "
        f"cache_version={cache_version}, "
        f"available_versions={versions}",
        flush=True,
    )

    try:
        fallback_versions = cache.hgetall(
            LATEST_MODEL_VERSIONS_KEY
        )

        fallback = fallback_versions.get(league)

        if fallback:
            print(
                f"MODEL VERSION FALLBACK: {league} -> {fallback}",
                flush=True,
            )
            return fallback

        print(
            f"NO FALLBACK MODEL: {league}. "
            f"Available fallback mappings: {fallback_versions}",
            flush=True,
        )

    except redis.RedisError as e:
        print(
            f"Could not retrieve fallback model versions: {e}",
            flush=True,
        )

    raise RuntimeError(
        f"No model version available for {league}. "
        f"Cache version: {cache_version}"
    )


def copy_cached(source_key: str, destination_key: str) -> bool:
    try:
        with cache.pipeline(transaction=True) as pipe:
            pipe.dump(source_key)
            pipe.pttl(source_key)

            value, ttl = pipe.execute()

        if value is None or ttl == -2:
            return False

        if ttl == -1:
            ttl = 0

        cache.restore(
            destination_key,
            ttl,
            value,
            replace=True,
        )

        return True

    except redis.RedisError as e:
        print(f"Redis cache copy failed: {e}", flush=True)
        return False
    

def delete_cached(key: str) -> bool:
    try:
        deleted = cache.delete(key)

        if deleted:
            print(
                f"REDIS CACHE INVALIDATED: {key}",
                flush=True,
            )

        return deleted > 0

    except redis.RedisError as e:
        print(
            f"Redis cache deletion failed: {e}",
            flush=True,
        )
        return False