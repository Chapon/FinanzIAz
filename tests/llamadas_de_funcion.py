"""Las llamadas que hace una función de un archivo, en el orden del código, leídas con el AST (tarea 510).

Para los guards que verifican que ``main`` llame a algo, y en qué orden. Buscar el texto dejaba pasar la
llamada comentada (``# _relanzar_con_el_venv()``): las mutaciones de la 501 dieron verde en la 432 y en
la 433. **Lo que no ve:** una llamada que nunca se ejecuta (``if False: f()``) cuenta igual.
"""

from __future__ import annotations

import ast
from pathlib import Path


def llamadas(ruta: Path, funcion: str) -> list[tuple[str, ast.Call]]:
    """``(nombre, nodo)`` de cada llamada de ``funcion`` (``f(...)`` o ``x.f(...)``), en el orden del código."""
    arbol = ast.parse(ruta.read_text(encoding="utf-8"))
    (fn,) = [n for n in ast.walk(arbol) if isinstance(n, ast.FunctionDef) and n.name == funcion]
    nodos = sorted(
        (n for n in ast.walk(fn) if isinstance(n, ast.Call)), key=lambda c: (c.lineno, c.col_offset)
    )
    out = []
    for c in nodos:
        f = c.func
        nombre = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
        out.append((nombre, c))
    return out


def nombres(ruta: Path, funcion: str) -> list[str]:
    return [n for n, _ in llamadas(ruta, funcion)]
