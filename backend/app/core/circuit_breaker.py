"""
K² FRS — Production Circuit Breaker.
Protects downstream dependencies (Cloudinary storage, external webhooks, Langfuse telemetry)
from cascading failures, enforcing strict fail-closed and graceful fallback states.
"""

import asyncio
from datetime import datetime, timezone
from enum import Enum
import functools
import logging
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple, Type

logger = logging.getLogger(__name__)


class CircuitState(str, Enum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class CircuitBreakerOpenException(Exception):
    """Raised when an operation is attempted while the circuit is OPEN."""
    def __init__(self, breaker_name: str, retry_after: float):
        super().__init__(f"Circuit breaker '{breaker_name}' is OPEN. Retry after {retry_after:.1f}s.")
        self.breaker_name = breaker_name
        self.retry_after = retry_after


class CircuitBreaker:
    """
    Thread-safe & async-compatible Circuit Breaker pattern implementation.
    Transitions: CLOSED -> (failures >= threshold) -> OPEN -> (timeout expired) -> HALF_OPEN -> (successes >= threshold) -> CLOSED
    """

    def __init__(
        self,
        name: str,
        failure_threshold: int = 5,
        recovery_timeout: float = 30.0,
        half_open_success_threshold: int = 2,
        expected_exceptions: Tuple[Type[Exception], ...] = (Exception,),
    ):
        self.name = name
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.half_open_success_threshold = half_open_success_threshold
        self.expected_exceptions = expected_exceptions

        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._success_count = 0
        self._last_failure_time: Optional[float] = None
        self._last_state_change: float = time.time()
        self._lock = threading.Lock()
        # HALF_OPEN admits exactly one probe at a time; concurrent callers are
        # rejected (fallback/OPEN) until the probe records success/failure.
        self._half_open_probe_in_flight = False

    @property
    def state(self) -> CircuitState:
        with self._lock:
            self._evaluate_state()
            return self._state

    def _evaluate_state(self) -> None:
        """Internal state evaluation. Must be called while holding self._lock."""
        now = time.time()
        if self._state == CircuitState.OPEN:
            if self._last_failure_time and (now - self._last_failure_time) >= self.recovery_timeout:
                logger.info(
                    "Circuit breaker '%s' transition: OPEN -> HALF_OPEN (probing downstream recovery)",
                    self.name,
                )
                self._state = CircuitState.HALF_OPEN
                self._success_count = 0
                self._half_open_probe_in_flight = False
                self._last_state_change = now

    def _acquire_half_open_probe(self) -> bool:
        """Must be called under lock, after _evaluate_state. True = caller is the probe."""
        if self._state != CircuitState.HALF_OPEN:
            return False
        if self._half_open_probe_in_flight:
            return True
        self._half_open_probe_in_flight = True
        return False

    def record_success(self) -> None:
        with self._lock:
            self._half_open_probe_in_flight = False
            if self._state == CircuitState.HALF_OPEN:
                self._success_count += 1
                if self._success_count >= self.half_open_success_threshold:
                    logger.info(
                        "Circuit breaker '%s' transition: HALF_OPEN -> CLOSED (downstream service recovered)",
                        self.name,
                    )
                    self._state = CircuitState.CLOSED
                    self._failure_count = 0
                    self._success_count = 0
                    self._last_state_change = time.time()
            elif self._state == CircuitState.CLOSED:
                self._failure_count = 0

    def record_failure(self, exc: Exception) -> None:
        if not isinstance(exc, self.expected_exceptions):
            with self._lock:
                self._half_open_probe_in_flight = False
            return

        with self._lock:
            now = time.time()
            self._half_open_probe_in_flight = False
            self._failure_count += 1
            self._last_failure_time = now

            if self._state == CircuitState.CLOSED:
                if self._failure_count >= self.failure_threshold:
                    logger.warning(
                        "Circuit breaker '%s' transition: CLOSED -> OPEN (tripped after %d consecutive failures: %s)",
                        self.name,
                        self._failure_count,
                        exc,
                    )
                    self._state = CircuitState.OPEN
                    self._last_state_change = now
            elif self._state == CircuitState.HALF_OPEN:
                logger.warning(
                    "Circuit breaker '%s' transition: HALF_OPEN -> OPEN (downstream probe failed: %s)",
                    self.name,
                    exc,
                )
                self._state = CircuitState.OPEN
                self._last_state_change = now

    def reset(self) -> None:
        """Manually forces the circuit breaker back to CLOSED state."""
        with self._lock:
            self._state = CircuitState.CLOSED
            self._half_open_probe_in_flight = False
            self._failure_count = 0
            self._success_count = 0
            self._last_failure_time = None
            self._last_state_change = time.time()
            logger.info("Circuit breaker '%s' manually reset to CLOSED", self.name)

    def trip(self) -> None:
        """Manually forces the circuit breaker into OPEN state."""
        with self._lock:
            self._state = CircuitState.OPEN
            self._last_failure_time = time.time()
            self._last_state_change = time.time()
            logger.warning("Circuit breaker '%s' manually tripped to OPEN", self.name)

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            self._evaluate_state()
            now = time.time()
            retry_after = 0.0
            if self._state == CircuitState.OPEN and self._last_failure_time:
                retry_after = max(0.0, self.recovery_timeout - (now - self._last_failure_time))

            return {
                "name": self.name,
                "state": self._state.value,
                "failure_count": self._failure_count,
                "success_count": self._success_count,
                "failure_threshold": self.failure_threshold,
                "recovery_timeout": self.recovery_timeout,
                "retry_after_seconds": round(retry_after, 2),
                "last_failure_iso": (
                    datetime.fromtimestamp(self._last_failure_time, tz=timezone.utc).isoformat()
                    if self._last_failure_time
                    else None
                ),
            }

    def call(self, func: Callable, *args, fallback: Optional[Callable] = None, **kwargs) -> Any:
        """Synchronously invokes func protected by the circuit breaker."""
        with self._lock:
            self._evaluate_state()
            if self._half_open_probe_in_flight and self._state == CircuitState.HALF_OPEN:
                # Another thread is already probing recovery; do not pile on.
                if fallback:
                    return fallback(*args, **kwargs)
                raise CircuitBreakerOpenException(self.name, 1.0)
            self._acquire_half_open_probe()
            if self._state == CircuitState.OPEN:
                retry_after = 0.0
                if self._last_failure_time:
                    retry_after = max(0.0, self.recovery_timeout - (time.time() - self._last_failure_time))
                if fallback:
                    return fallback(*args, **kwargs)
                raise CircuitBreakerOpenException(self.name, retry_after)

        try:
            result = func(*args, **kwargs)
            self.record_success()
            return result
        except Exception as exc:
            self.record_failure(exc)
            if fallback and isinstance(exc, self.expected_exceptions):
                return fallback(*args, **kwargs)
            raise

    async def call_async(self, func: Callable, *args, fallback: Optional[Callable] = None, **kwargs) -> Any:
        """Asynchronously invokes func protected by the circuit breaker."""
        with self._lock:
            self._evaluate_state()
            if self._half_open_probe_in_flight and self._state == CircuitState.HALF_OPEN:
                if fallback:
                    if asyncio.iscoroutinefunction(fallback):
                        return await fallback(*args, **kwargs)
                    return fallback(*args, **kwargs)
                raise CircuitBreakerOpenException(self.name, 1.0)
            self._acquire_half_open_probe()
            if self._state == CircuitState.OPEN:
                retry_after = 0.0
                if self._last_failure_time:
                    retry_after = max(0.0, self.recovery_timeout - (time.time() - self._last_failure_time))
                if fallback:
                    if asyncio.iscoroutinefunction(fallback):
                        return await fallback(*args, **kwargs)
                    return fallback(*args, **kwargs)
                raise CircuitBreakerOpenException(self.name, retry_after)

        try:
            if asyncio.iscoroutinefunction(func):
                result = await func(*args, **kwargs)
            else:
                result = func(*args, **kwargs)
            self.record_success()
            return result
        except Exception as exc:
            self.record_failure(exc)
            if fallback and isinstance(exc, self.expected_exceptions):
                if asyncio.iscoroutinefunction(fallback):
                    return await fallback(*args, **kwargs)
                return fallback(*args, **kwargs)
            raise


# Global registry of circuit breakers
_REGISTRY: Dict[str, CircuitBreaker] = {}
_REGISTRY_LOCK = threading.Lock()


def get_circuit_breaker(
    name: str,
    failure_threshold: int = 5,
    recovery_timeout: float = 30.0,
    half_open_success_threshold: int = 2,
    expected_exceptions: Tuple[Type[Exception], ...] = (Exception,),
) -> CircuitBreaker:
    with _REGISTRY_LOCK:
        if name not in _REGISTRY:
            _REGISTRY[name] = CircuitBreaker(
                name=name,
                failure_threshold=failure_threshold,
                recovery_timeout=recovery_timeout,
                half_open_success_threshold=half_open_success_threshold,
                expected_exceptions=expected_exceptions,
            )
        return _REGISTRY[name]


def get_all_circuit_breakers() -> Dict[str, Dict[str, Any]]:
    with _REGISTRY_LOCK:
        return {name: breaker.get_status() for name, breaker in _REGISTRY.items()}
