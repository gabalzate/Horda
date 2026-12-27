"""Calculadora local fija de P30 para un proceso de ensayo sin conversación."""
from decimal import Decimal
from hashlib import sha256
import json
import sys


def recalculate(raw):
    data = json.loads(raw)
    if type(data) is not dict:
        raise ValueError("La ficha debe ser un objeto")
    price, hourly = data.get("b_per_shift"), data.get("a_per_hour")
    if (not all(type(v) is int and 1 <= v <= 999999999 for v in (price, hourly))
            or data.get("tariff_version") not in ("V4", "V5")
            or raw != json.dumps(dict(a_per_hour=hourly, b_per_shift=price,
            question="P30", tariff_version=data["tariff_version"], method="single_shift",
            currency="EUR", clauses={"A": "E123/1", "B": "E124/2"}, full_shift_hours=4, usage_hours=[1, 2, 4]),
            sort_keys=True, separators=(",", ":")).encode()):
        raise ValueError("Insumos fuera del ejercicio de tarifas")
    hours = data["usage_hours"]
    return dict(inputs_sha256=sha256(raw).hexdigest(),
                totals={"A": {str(h): str(hourly * h) for h in hours},
                        "B": {str(h): str(price) for h in hours}},
                four_hours=str(Decimal(price) / 4), two_hours=str(Decimal(price) / 2))


if __name__ == "__main__":
    print(json.dumps(recalculate(sys.stdin.buffer.read())))
