"""进程内登录限流：按（客户端 IP + 用户 ID）做滑动窗口计数。

多 worker / 多实例部署时每个进程独立计数；生产可换成 Redis 计数器，接口保持不变。
"""

import threading
import time
from collections import defaultdict, deque


class LoginRateLimiter:
    def __init__(self, max_attempts=5, window_seconds=300):
        self.max_attempts = max(1, int(max_attempts))
        self.window_seconds = max(1, int(window_seconds))
        self._failures = defaultdict(deque)
        self._lock = threading.Lock()

    @staticmethod
    def _key(ip, user_id):
        return f"{ip or 'unknown'}|{user_id or ''}"

    def check(self, ip, user_id):
        """返回 (是否允许, Retry-After 秒数)。"""
        key = self._key(ip, user_id)
        now = time.monotonic()
        with self._lock:
            attempts = self._failures[key]
            while attempts and now - attempts[0] >= self.window_seconds:
                attempts.popleft()
            if len(attempts) < self.max_attempts:
                return True, 0
            retry_after = max(1, int(self.window_seconds - (now - attempts[0])))
            return False, retry_after

    def record_failure(self, ip, user_id):
        key = self._key(ip, user_id)
        with self._lock:
            self._failures[key].append(time.monotonic())

    def reset(self, ip, user_id):
        with self._lock:
            self._failures.pop(self._key(ip, user_id), None)
