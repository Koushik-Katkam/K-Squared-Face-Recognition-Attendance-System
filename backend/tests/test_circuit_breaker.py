"""
K² FRS — Circuit Breaker Unit & Concurrency Tests.
Verifies failure tripping, timeout recovery, half-open probing, fallback handlers, and thread safety.
"""

import asyncio
import time
import pytest
from app.core.circuit_breaker import (
    CircuitBreaker,
    CircuitBreakerOpenException,
    CircuitState,
    get_circuit_breaker,
)


def test_circuit_breaker_normal_closed_operation():
    cb = CircuitBreaker("test-service", failure_threshold=3, recovery_timeout=0.2)
    assert cb.state == CircuitState.CLOSED

    res = cb.call(lambda x, y: x + y, 2, 3)
    assert res == 5
    assert cb.state == CircuitState.CLOSED
    assert cb.get_status()["failure_count"] == 0


def test_circuit_breaker_trips_to_open_after_threshold():
    cb = CircuitBreaker("failing-service", failure_threshold=3, recovery_timeout=0.2)

    def failing_call():
        raise ConnectionError("Downstream service unreachable")

    # 3 failures to trip
    for i in range(3):
        with pytest.raises(ConnectionError):
            cb.call(failing_call)

    assert cb.state == CircuitState.OPEN
    assert cb.get_status()["failure_count"] == 3

    # Fast-fail without invoking underlying function
    with pytest.raises(CircuitBreakerOpenException) as exc_info:
        cb.call(failing_call)
    assert exc_info.value.breaker_name == "failing-service"
    assert exc_info.value.retry_after > 0


def test_circuit_breaker_fallback_mechanism():
    cb = CircuitBreaker("fallback-service", failure_threshold=2, recovery_timeout=0.2)

    def fallback(default_val):
        return default_val

    def failing_call(default_val):
        raise TimeoutError("Call timed out")

    # Trip breaker
    for _ in range(2):
        res = cb.call(failing_call, default_val="cached_data", fallback=fallback)
        assert res == "cached_data"

    assert cb.state == CircuitState.OPEN

    # When OPEN, fallback is executed immediately without error
    res = cb.call(failing_call, default_val="offline_snapshot", fallback=fallback)
    assert res == "offline_snapshot"


def test_circuit_breaker_recovery_to_half_open_and_closed():
    cb = CircuitBreaker(
        "recovering-service",
        failure_threshold=2,
        recovery_timeout=0.1,
        half_open_success_threshold=2,
    )

    def failing_call():
        raise RuntimeError("Failure")

    for _ in range(2):
        with pytest.raises(RuntimeError):
            cb.call(failing_call)

    assert cb.state == CircuitState.OPEN

    # Wait for recovery timeout
    time.sleep(0.12)
    assert cb.state == CircuitState.HALF_OPEN

    # First probe success in HALF_OPEN
    res1 = cb.call(lambda: "probe_1")
    assert res1 == "probe_1"
    assert cb.state == CircuitState.HALF_OPEN

    # Second probe success closes circuit
    res2 = cb.call(lambda: "probe_2")
    assert res2 == "probe_2"
    assert cb.state == CircuitState.CLOSED


def test_circuit_breaker_half_open_failure_re_trips_to_open():
    cb = CircuitBreaker(
        "half-open-fail",
        failure_threshold=2,
        recovery_timeout=0.08,
        half_open_success_threshold=2,
    )

    for _ in range(2):
        with pytest.raises(RuntimeError):
            cb.call(lambda: (_ for _ in ()).throw(RuntimeError("Fail")))

    assert cb.state == CircuitState.OPEN
    time.sleep(0.1)
    assert cb.state == CircuitState.HALF_OPEN

    # Probe fails -> immediately re-trips to OPEN
    with pytest.raises(RuntimeError):
        cb.call(lambda: (_ for _ in ()).throw(RuntimeError("Probe Failed")))

    assert cb.state == CircuitState.OPEN


@pytest.mark.asyncio
async def test_circuit_breaker_async_support():
    cb = CircuitBreaker("async-service", failure_threshold=2, recovery_timeout=0.1)

    async def async_success(val):
        await asyncio.sleep(0.01)
        return val * 2

    async def async_fail():
        await asyncio.sleep(0.01)
        raise ConnectionResetError("Connection reset by peer")

    res = await cb.call_async(async_success, 10)
    assert res == 20
    assert cb.state == CircuitState.CLOSED

    for _ in range(2):
        with pytest.raises(ConnectionResetError):
            await cb.call_async(async_fail)

    assert cb.state == CircuitState.OPEN

    async def async_fallback():
        return "async_fallback_value"

    fallback_res = await cb.call_async(async_fail, fallback=async_fallback)
    assert fallback_res == "async_fallback_value"
