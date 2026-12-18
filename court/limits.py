"""轻量的请求配额与限流：优先使用 Redis，异常时回退到进程内计数。

注意：进程内计数只对单进程部署有效，仅作为 Redis 不可用时的降级保护；
多进程部署仍应依赖 Redis。
"""
from collections import defaultdict, deque
from hashlib import sha256
import os
import threading
import time

from fastapi import HTTPException
from redis.exceptions import RedisError

from .storage import cache

_LOCK = threading.Lock()
_BUCKETS: dict[str, deque] = defaultdict(deque)
_MAX_KEYS = 5000


def digest(value) -> str:
    return sha256(str(value).encode("utf-8")).hexdigest()


def hit(key: str, maximum: int, window: int = 300, message: str = "请求过于频繁，请稍后重试。"):
    """在 window 秒内最多允许 maximum 次操作；超限抛出 429。"""
    if os.getenv("COURT_TEST_DATABASES") == "1":
        return 0
    redis = cache()
    if redis is not None:
        try:
            full = "court:rate:" + key
            with redis.pipeline() as pipe:
                count, _ = pipe.incr(full).expire(full, window, nx=True).execute()
            if count > maximum:
                raise HTTPException(429, message)
            return count
        except RedisError:
            pass
    now = time.monotonic()
    with _LOCK:
        bucket = _BUCKETS[key]
        while bucket and bucket[0] <= now - window:
            bucket.popleft()
        if len(bucket) >= maximum:
            raise HTTPException(429, message)
        bucket.append(now)
        if len(_BUCKETS) > _MAX_KEYS:
            for stale in [name for name, item in _BUCKETS.items() if not item or item[-1] <= now - window]:
                _BUCKETS.pop(stale, None)
        return len(bucket)


def client_ip(request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def limit_request(request, action: str, maximum: int, window: int = 300, subject: str = ""):
    """按来源 IP 限流；subject（如登录邮箱）存在时再叠加主体维度限流。"""
    ip = client_ip(request)
    hit(f"ip:{action}:{digest(ip)}", maximum, window)
    if subject:
        hit(f"{action}:{digest(subject)}", max(3, maximum // 2), window)