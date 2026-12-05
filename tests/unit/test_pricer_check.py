"""Study T1 (pricer vs recorded mids): buckets, bootstrap verdicts, IV-scale correction (synthetic samples)."""

from __future__ import annotations

import math
from datetime import date, time, timedelta

import pytest

from research.pricer_check.registration import BAND, FIT_LAST_SESSION, MONEYNESS
from research.pricer_check.study import (
    Sample,
    atm_strike,
    boot_median,
    dte_bucket,
    dte_group,
    implied_scale,
    moneyness,
    overall,
    quote_ok,
    render,
    run,
    verdict,
)
from volatility.options import price_var

SPOT, R = 26000.0, 0.065


def sample(day: date, *, strike: float = 26000.0, call: bool = True, dte: int = 0, true_k: float = 1.0,
           bucket: str | None = "ATM", at: time = time(9, 20), var: float = 0.0004, years: float = 0.004) -> Sample:
    """A quote whose mid is the model price with the IV scaled by ``true_k`` (so the model is off by that)."""
    model = price_var(SPOT, strike, var, years, R, 0.0, call)
    mid = price_var(SPOT, strike, var * true_k * true_k, years, R, 0.0, call)
    return Sample(day, at, day + timedelta(days=dte), dte, strike, call, SPOT, 15.0, mid - 0.05, mid + 0.05, 0.5,
                  model, var, years, R, 0.0, bucket)


DAYS = [date(2026, 11, 16) + timedelta(days=i) for i in range(16)]  # 9 to the fit cut-off, 7 after


def test_quote_filter_and_atm_tie() -> None:
    assert quote_ok(10.0, 10.5) and not quote_ok(0.0, 1.0) and not quote_ok(10.0, 9.0)
    assert not quote_ok(0.4, 0.6)  # mid 0.5 < Rs 1
    assert not quote_ok(10.0, 13.0)  # spread 26 % of the mid
    assert atm_strike([25950.0, 26050.0, 26000.0], 26000.0) == 26000.0
    assert atm_strike([25950.0, 26050.0], 26000.0) == 25950.0  # tie -> lower strike
    assert atm_strike([], 1.0) is None


def test_moneyness_buckets_use_the_recorded_delta() -> None:
    assert moneyness(True, 26000.0, 26000.0, 0.5) == "ATM"
    assert moneyness(True, 26300.0, 26000.0, 0.25) == "CALL_20_30"
    assert moneyness(False, 25700.0, 26000.0, -0.12) == "PUT_10_20"
    assert moneyness(False, 25700.0, 26000.0, -0.30) is None  # 0.30 is outside [0.20, 0.30)
    assert moneyness(True, 26300.0, 26000.0, None) is None
    assert [dte_bucket(x) for x in (0, 3, 4, 7)] == ["0", "3", "4+", "4+"]
    assert [dte_group(x) for x in (0, 1, 2, 5)] == ["0", "1", "2+", "2+"]


def test_implied_scale_recovers_the_iv_factor() -> None:
    s = sample(DAYS[0], true_k=0.8)
    assert implied_scale(s) == pytest.approx(0.8, abs=0.01)
    assert s.log_error > 0  # the model (k = 1) prices above the mid
    assert implied_scale(sample(DAYS[0], true_k=1.0)) == pytest.approx(1.0, abs=0.01)


def test_verdicts() -> None:
    assert verdict((-0.05, 0.05), 5, 30) == "OK"
    assert verdict((0.12, 0.30), 5, 30) == "MATERIAL" and verdict((-0.4, -0.11), 6, 40) == "MATERIAL"
    assert verdict((0.05, 0.20), 5, 30) == "UNCLEAR"
    assert verdict((0.12, 0.30), 4, 300) == "INSUFFICIENT" and verdict((0.12, 0.3), 9, 29) == "INSUFFICIENT"
    assert verdict(None, 9, 99) == "INSUFFICIENT"


def test_day_block_bootstrap_resamples_sessions() -> None:
    ci = boot_median([DAYS[0]] * 3 + [DAYS[1]] * 3, [1.0, 1.0, 1.0, 3.0, 3.0, 3.0], draws=500, seed=1)
    assert ci is not None and ci[0] == 1.0 and ci[1] == 3.0
    assert boot_median([], []) is None


def test_overall_verdict_from_the_key_buckets() -> None:
    ok = {f"{d}|{m}": {"verdict": "OK"} for d in ("0", "1") for m in MONEYNESS}
    assert overall(ok) == "RELIABLE_0_1_DTE"
    assert overall({**ok, "1|PUT_10_20": {"verdict": "MATERIAL"}}) == "UNRELIABLE_0_1_DTE"
    assert overall({**ok, "0|ATM": {"verdict": "INSUFFICIENT"}}) == "UNDETERMINED"
    assert overall({}) == "UNDETERMINED"


def test_a_model_that_overprices_by_a_constant_iv_factor_is_material_and_the_correction_holds() -> None:
    samples = []
    for d in DAYS:  # half before, half after the fit cut-off (24 Nov)
        for strike in (26000.0, 26050.0, 25950.0):
            for k in range(4):
                samples.append(sample(d, strike=strike, dte=0, true_k=0.75, at=time(9 + k, 20)))
    rep = run(samples, draws=300)
    b = rep["buckets"]["0|ATM"]
    assert b["verdict"] == "MATERIAL" and b["bias"] > BAND and b["iv_scale_k"] == pytest.approx(0.75, abs=0.02)
    assert rep["overall"] == "UNRELIABLE_0_1_DTE"
    c = rep["correction"]["0|ATM"]
    assert c["k"] == pytest.approx(0.75, abs=0.02) and c["holds"] == "HOLDS"
    assert c["fit_sessions"] == sum(1 for d in DAYS if d <= FIT_LAST_SESSION)
    assert abs(c["test"]["bias"]) < 0.01
    lines = render(rep)
    assert "UNRELIABLE_0_1_DTE" in lines[2] and any("0|ATM" in x and "MATERIAL" in x for x in lines)


def test_an_unbiased_model_is_ok_but_thin_buckets_stay_insufficient() -> None:
    samples = [sample(d, true_k=1.0, at=time(10 + k, 0)) for d in DAYS for k in range(4)]
    samples += [sample(DAYS[0], dte=1, true_k=0.5, bucket="CALL_10_20", strike=26300.0)]
    rep = run(samples, draws=300)
    assert rep["buckets"]["0|ATM"]["verdict"] == "OK" and math.isclose(rep["buckets"]["0|ATM"]["bias"], 0.0,
                                                                           abs_tol=1e-6)
    assert rep["buckets"]["1|CALL_10_20"]["verdict"] == "INSUFFICIENT"
    assert rep["buckets"]["3|ATM"] == {"samples": 0, "sessions": 0, "bias": None, "ci95": None,
                                       "verdict": "INSUFFICIENT", "rupee_error_per_lot": None, "median_mid": None,
                                       "iv_scale_k": None}
    assert rep["overall"] == "UNDETERMINED"
