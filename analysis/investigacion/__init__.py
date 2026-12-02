"""Lo que los runners de investigación comparten (tarea 462).

Cada módulo es lo que **un** runner le prestaba a otros, mudado tal cual desde
``scripts/run_<nombre>.py``: mismo código, mismos nombres. El runner de origen los
re-exporta, así que ``from scripts.run_<nombre> import X`` sigue andando; lo que no se
hace más es que un runner importe de otro (lo fija ``tests/test_investigacion_t462.py``).
"""
