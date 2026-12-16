"""Banda de abstención neutra y estable para expertos."""

from __future__ import annotations

import numpy as np
from fenix_engine.expertos import _umbrales_por_riesgo


def test_banda_abstencion_neutra_evita_abstener_clase_positiva_completa():
    probs = np.array([0.01, 0.05, 0.78, 0.80, 0.95])
    y = np.array([0.0, 0.0, 1.0, 1.0, 1.0])
    banda = _umbrales_por_riesgo(probs, y)
    assert banda == {"baja": 0.42, "alta": 0.58}
    # Una probabilidad positiva clara (0.78) queda fuera de la banda de duda.
    assert not (banda["baja"] < 0.78 < banda["alta"])
