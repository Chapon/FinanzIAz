"""Lo que ``scripts/run_regime_power_t46.py`` le presta a otros runners (tarea 462).

Mudado tal cual desde el runner, que lo re-exporta: ``from scripts.run_regime_power_t46 import ...``
sigue andando. Cambiar algo acá cambia a todos los runners que lo usan.
"""

from __future__ import annotations


def _delta_samples(xs: list[float], ys: list[float], *, n_resamples: int, seed: int) -> list[float]:
    """Distribución bootstrap de la **diferencia de medias** entre dos brazos.

    Los brazos no comparten trades (cambian cuáles se toman), así que la
    diferencia **no es pareada trade a trade**: se remuestrea cada brazo por
    separado y se resta.
    """
    import numpy as np

    a = np.asarray(xs, dtype=float)
    b = np.asarray(ys, dtype=float)
    rng = np.random.default_rng(seed)
    ia = rng.integers(0, a.size, size=(n_resamples, a.size))
    ib = rng.integers(0, b.size, size=(n_resamples, b.size))
    return list(b[ib].mean(axis=1) - a[ia].mean(axis=1))


def _summarise_samples(samples: list[float], observed: float) -> dict:
    """IC95% + fracción de resamples que conserva el signo de lo observado."""
    import numpy as np

    arr = np.asarray(samples, dtype=float)
    same = float(np.mean(np.sign(arr) == np.sign(observed))) if observed != 0 else 0.5
    return {
        "n": int(arr.size),
        "mean": observed,
        "ci_low": float(np.percentile(arr, 2.5)),
        "ci_high": float(np.percentile(arr, 97.5)),
        "p_same_sign": same,
    }
