"""Validación común de objetos JSON del kit."""


def sin_duplicados(pairs):
    """Para object_pairs_hook de json.loads. Cada objeto tiene sus propias claves."""
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError("Clave duplicada")
        data[key] = value
    return data
