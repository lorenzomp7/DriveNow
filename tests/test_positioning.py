import random

from drivenow.positioning import Phone


def _drive(phone, v=12.0, seconds=120, dt=0.2, start=0.0):
    """A car at constant speed; returns the errors of the estimate (estimated minus true) once per step."""
    errors = []
    t = start
    for _ in range(int(seconds / dt)):
        t += dt
        s = v * t
        phone.tick(t, s, v)
        est = phone.estimate(t)
        if est is not None and t > 10:
            errors.append(est[0] - s)
    return errors


def _no_dropouts(mode, seed=1):
    return Phone(random.Random(seed), mode=mode, dropout_rate=0.0)


def test_filter_carries_the_estimate_across_the_delay():
    raw = _drive(_no_dropouts("raw"))
    filt = _drive(_no_dropouts("filtered"))
    mean = lambda xs: sum(xs) / len(xs)
    # The last fix describes the car 1-2 s ago: at 12 m/s the raw position lags by 12-24 m.
    assert mean(raw) < -10
    # The filter moves it forward to "now".
    assert abs(mean(filt)) < 2
    assert mean([abs(e) for e in filt]) < mean([abs(e) for e in raw]) / 3


def test_filter_averages_the_noise():
    filt = _drive(_no_dropouts("filtered"), v=0.0)
    raw = _drive(_no_dropouts("raw"), v=0.0)
    rms = lambda xs: (sum(x * x for x in xs) / len(xs)) ** 0.5
    assert rms(filt) < 0.7 * rms(raw)


def test_uncertainty_grows_during_a_dropout():
    phone = _no_dropouts("filtered")
    _drive(phone, seconds=60)
    t = 60.0
    sigma_before = phone.estimate(t)[2]
    phone._silent_until = t + 20          # the signal goes away for 20 s
    for _ in range(50):                   # 10 s without a fix
        t += 0.2
        phone.tick(t, 12.0 * t, 12.0)
    sigma_during = phone.estimate(t)[2]
    assert sigma_during > 3 * sigma_before
    assert sigma_during > 15              # enough to suspend the advice with the default threshold
    for _ in range(100):                  # the signal is back
        t += 0.2
        phone.tick(t, 12.0 * t, 12.0)
    assert phone.estimate(t)[2] < 6


def test_no_estimate_before_the_first_fix():
    phone = _no_dropouts("filtered")
    assert phone.estimate(0.0) is None
    phone.tick(0.0, 0.0, 10.0)
    assert phone.estimate(0.0) is not None


def test_passo_kalman_puro_uguale_a_phone():
    """Le funzioni pure estratte (usate anche dal server, voce 79) danno gli stessi numeri di Phone."""
    import pytest
    from drivenow import positioning as pos

    phone = Phone(random.Random(3), mode="filtered", dropout_rate=0.0)
    fixes = []
    originale = phone._fix

    def registra(tm, z_s, z_v):
        fixes.append((tm, z_s, z_v))
        originale(tm, z_s, z_v)

    phone._fix = registra
    t = 0.0
    for _ in range(300):
        t += 0.2
        phone.tick(t, 12.0 * t, 12.0)
    assert len(fixes) > 50

    stato = None
    for tm, z_s, z_v in fixes:
        if stato is None:
            stato = pos.kalman_inizia(tm, z_s, z_v, phone.sigma_pos, phone.sigma_speed)
        else:
            stato = pos.kalman_correggi(stato, tm, z_s, z_v, phone.sigma_pos, phone.sigma_speed, phone.accel_noise)
    assert stato.t == phone._t
    assert stato.s == pytest.approx(phone._s, abs=1e-9) and stato.v == pytest.approx(phone._v, abs=1e-9)
    for i in range(2):
        for j in range(2):
            assert stato.P[i][j] == pytest.approx(phone._P[i][j], abs=1e-9)
    s, v, P = pos.kalman_predici(stato, t, phone.accel_noise)
    s2, v2, P2 = phone._predict(t)
    assert (s, v) == pytest.approx((s2, v2), abs=1e-9) and P[0][0] == pytest.approx(P2[0][0], abs=1e-9)


def test_kalman_correggi_solo_posizione_senza_velocita():
    from drivenow import positioning as pos
    st = pos.kalman_inizia(0.0, 0.0, 10.0, 8.0, 0.5)
    nuovo = pos.kalman_correggi(st, 1.0, 12.0, None, 8.0, 0.5, 1.5)
    assert 9.0 < nuovo.s < 12.0 and nuovo.t == 1.0
    assert nuovo.P[0][0] < pos.kalman_predici(st, 1.0, 1.5)[2][0][0]
