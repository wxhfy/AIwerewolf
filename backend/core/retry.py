"""A bounded delay and safe failure codes for durable jobs."""

import random
import re


def retry_delay(attempts: int, ceiling: float = 300) -> float:
    bound = min(ceiling, 2 ** min(10, max(1, attempts)))
    return random.uniform(bound / 2, bound)


def failure_code(value: str) -> str:
    return value if re.fullmatch(r"[A-Za-z]{1,48}(Error|Exception|Timeout)", value) else "JobFailed"
