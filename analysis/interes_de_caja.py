"""Tarea 470 — lo que la caja habría cobrado a la tasa de las letras a 13 semanas (``^IRX``).

La cuenta paper deja la caja al 0%: ni el motor ni el harness acreditan interés. Un broker paga la
tasa corta sobre esa caja, y con el régimen y el overlay encadenados la cuenta 2 llegó a tener el
60% en caja. Esto lo **mide**, para mostrarlo al lado del rendimiento (display-only, regla 3: no
se acredita en la cuenta), y le da al harness una tasa con la que acreditarlo en los dos lados de
una comparación (``simulate_portfolio(tasa_caja=...)``, apagado por defecto).

Las convenciones son decisiones, y van dichas acá:

* **La tasa es el cierre de ``^IRX``**, en % anual. Un día sin dato (fin de semana, feriado, o
  uno que el QA de ``clean_ohlcv`` vació) toma el último anterior.
* **Base actual/360**: la de las letras y la de la caja en dólares de un broker. El interés de un
  día es ``caja × tasa / 360``.
* **Piso en 0.** Un broker no cobra por tener caja; ``^IRX`` estuvo en 0 o debajo siete días de
  2020 (el QA los vacía y se arrastra el anterior, de 0,003%: la diferencia no llega a un centavo
  cada US$10.000 de caja).
* **El saldo del cierre de un día rinde hasta la observación siguiente**, en días calendario: la
  caja del viernes cobra viernes, sábado y domingo. El último día no devenga, así que el interés
  llega «hasta el dd/mm», como la equity.
* **Una caja negativa no cobra** (un sobregiro pagaría otra tasa). La cuenta 2 no la tuvo nunca.
* **Es el techo, no lo que paga un broker**: un broker paga la tasa corta menos un margen, y a
  veces sólo por encima de un mínimo de caja.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import pairwise

TICKER_TASA = "^IRX"
PERIODO_TASA = "max"  # el mismo frame largo que el de SPY: cubre cualquier ventana del harness
BASE_DIAS = 360
# Una tasa de cache vieja no se arrastra en silencio: más allá de esto, ``SinTasa``. Un fin de
# semana largo son 4 días; una semana sin actualizar ya es un cache que no se está refrescando.
MAX_ARRASTRE_DIAS = 7
# El job diario del frame largo baja de nuevo el ``max`` de ``^IRX`` si su último día tiene más
# de esto. Es un pedido por día como mucho: el job corre 1×/día.
TASA_MAX_EDAD_DIAS = 1


class SinTasa(ValueError):
    """La serie de la tasa no cubre la fecha pedida."""


def _ordinal(d: date | str) -> int:
    if isinstance(d, str):
        return date.fromisoformat(d[:10]).toordinal()
    return d.toordinal()


class TasaDeCaja:
    """La tasa diaria de la caja, en días calendario, y su acumulado para devengar por tramos."""

    def __init__(self, observaciones: Iterable[tuple[date | str, float | None]]):
        obs: dict[int, float] = {}
        for d, v in observaciones:
            if v is None:
                continue
            v = float(v)
            if math.isfinite(v):
                obs[_ordinal(d)] = v
        if not obs:
            raise SinTasa("sin ninguna observación de la tasa")
        self._o0, self._o1 = min(obs), max(obs)
        diarias: list[float] = []
        ultima = obs[self._o0]
        for o in range(self._o0, self._o1 + 1):
            ultima = obs.get(o, ultima)
            diarias.append(max(ultima, 0.0) / 100.0)
        self._diarias = diarias
        # _acum[i] = Σ de las tasas/360 de los días anteriores al día o0 + i.
        acum = [0.0]
        for r in diarias:
            acum.append(acum[-1] + r / BASE_DIAS)
        self._acum = acum

    @property
    def desde(self) -> date:
        """La primera observación."""
        return date.fromordinal(self._o0)

    @property
    def hasta(self) -> date:
        """La última observación: después se arrastra, hasta ``MAX_ARRASTRE_DIAS``."""
        return date.fromordinal(self._o1)

    def _chequear(self, o: int) -> None:
        if o < self._o0:
            raise SinTasa(f"la tasa empieza el {self.desde} y se pidió el {date.fromordinal(o)}")
        if o > self._o1 + MAX_ARRASTRE_DIAS:
            raise SinTasa(
                f"la tasa termina el {self.hasta} y se pidió el {date.fromordinal(o)}: "
                f"más de {MAX_ARRASTRE_DIAS} días de arrastre"
            )

    def tasa(self, d: date | str) -> float:
        """La tasa anual del día ``d``, como fracción (0,042 = 4,2%), con el piso en 0."""
        o = _ordinal(d)
        self._chequear(o)
        return self._diarias[min(o, self._o1) - self._o0]

    def _acumulado(self, o: int) -> float:
        tope = self._o1 + 1
        if o <= tope:
            return self._acum[o - self._o0]
        return self._acum[-1] + (o - tope) * self._diarias[-1] / BASE_DIAS

    def factor(self, desde: date | str, hasta: date | str) -> float:
        """Lo que rinde un dólar de caja en los días ``[desde, hasta)``, sin capitalizar.

        ``Σ tasa(c) / 360`` sobre los días calendario de ese tramo; 0 si el tramo está vacío.
        """
        oa, ob = _ordinal(desde), _ordinal(hasta)
        if ob <= oa:
            return 0.0
        self._chequear(oa)
        self._chequear(ob - 1)
        return self._acumulado(ob) - self._acumulado(oa)


def tasa_desde_frame(df) -> TasaDeCaja | None:
    """La tasa a partir de un frame OHLCV de ``^IRX`` (la columna ``Close``). ``None`` si no hay."""
    if df is None or getattr(df, "empty", True) or "Close" not in df:
        return None
    cierres = df["Close"]
    if getattr(cierres, "ndim", 1) > 1:  # columnas MultiIndex de yf.download
        cierres = cierres.iloc[:, 0]
    try:
        return TasaDeCaja((ts.date(), v) for ts, v in cierres.items())
    except SinTasa:
        return None


def tasa_del_cache() -> TasaDeCaja | None:
    """La tasa del frame ``max`` de ``^IRX`` en el cache Parquet, sin red. ``None`` si no está.

    Lo baja el job diario del frame largo (``data.historical_series.refrescar_benchmark_largo``,
    desde el scheduler): Home no sale a la red desde el hilo de la GUI.
    """
    from data import parquet_cache

    return tasa_desde_frame(parquet_cache.read(TICKER_TASA, PERIODO_TASA, "1d", None))


@dataclass(frozen=True)
class InteresDeCaja:
    """Lo que habría cobrado una caja diaria (tarea 470). No se acredita: es una medición."""

    interes: float  # US$, sin capitalizar
    caja_media: float  # US$, media por día calendario, con el piso en 0
    tasa_media: float  # % anual, media por día calendario
    desde: date
    hasta: date  # el último día de la caja: no devenga
    dias: int  # días calendario que devengaron
    por_mes: dict[str, float] = field(default_factory=dict)  # 'AAAA-MM' → US$


def interes_de_la_caja(caja_diaria: Sequence[tuple[date, float]], tasa: TasaDeCaja) -> InteresDeCaja | None:
    """El interés de ``[(día, caja al cierre)]``, día calendario por día calendario.

    La caja de cada observación rinde hasta la siguiente; el último día no devenga. Se recorre
    día por día —y no por tramos con ``factor``— para que el número de un mes se pueda
    reproducir a mano: ``Σ max(caja, 0) × tasa del día / 360``. ``None`` con menos de dos días.
    Lanza ``SinTasa`` si la tasa no cubre algún día.
    """
    serie = sorted(caja_diaria)
    if len(serie) < 2:
        return None
    interes = caja_dias = tasa_dias = 0.0
    dias = 0
    por_mes: dict[str, float] = {}
    for (d, caja), (d_sig, _) in pairwise(serie):
        saldo = max(float(caja), 0.0)
        c = d
        while c < d_sig:
            r = tasa.tasa(c)
            i = saldo * r / BASE_DIAS
            interes += i
            mes = f"{c:%Y-%m}"
            por_mes[mes] = por_mes.get(mes, 0.0) + i
            caja_dias += saldo
            tasa_dias += r
            dias += 1
            c += timedelta(days=1)
    return InteresDeCaja(
        interes=interes,
        caja_media=caja_dias / dias,
        tasa_media=100.0 * tasa_dias / dias,
        desde=serie[0][0],
        hasta=serie[-1][0],
        dias=dias,
        por_mes=por_mes,
    )
