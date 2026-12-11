"""``ix_news_url``: el índice sobre ``news_events.url`` que necesita el dedup del harvest (tarea 509).

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-11

Por qué
-------
``insert_news_if_new`` (``data/guardar_recolectado.py``) busca cada noticia por su URL antes de
insertarla. Sin índice, la consulta recorría la tabla entera: 53 ms por noticia con las 148.404 filas
del 2026-12-11. Lo paga cada noticia que pasa el hash, **adentro** de la transacción de su ticker y con
el lock tomado desde la primera inserción. La fase 2 del harvest del 2026-12-09 tuvo la base unos
4 minutos, y la opinión de AV, pedida en el medio, no pudo guardar lo que bajó (la 498).

Con el índice, esa fase 2 repetida contra una copia de la base pasa de 338 s a 5 s, y la transacción
más larga (AAPL, 225 noticias) de 15,8 s a 0,29 s. Crearlo sobre la copia tardó 0,34 s; lo hace
``init_db`` al arrancar la app. Idempotente por objeto, como la 0022.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLA = "news_events"
IX = "ix_news_url"


def _has_table(table: str) -> bool:
    return table in sa.inspect(op.get_bind()).get_table_names()


def _has_index(table: str, nombre: str) -> bool:
    return any(i["name"] == nombre for i in sa.inspect(op.get_bind()).get_indexes(table))


def upgrade() -> None:
    if _has_table(TABLA) and not _has_index(TABLA, IX):
        op.create_index(IX, TABLA, ["url"])


def downgrade() -> None:
    if _has_table(TABLA) and _has_index(TABLA, IX):
        op.drop_index(IX, table_name=TABLA)
