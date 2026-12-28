from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.ai_usage import Permission, cost, load_price
from app.full_reading import BUDGET_USD, INPUT, MODEL, OUTPUT, VERSION


def test_full_reading_output_budget():
    assert VERSION == "full-reading-9"
    assert str(BUDGET_USD) == "5.00"
    assert all(OUTPUT[k] == 50000 for k in ("part", "merge", "essay"))
    assert OUTPUT["discussion"] == 1024
    _, _, rates = load_price(MODEL, "responses")
    assert cost(INPUT, OUTPUT["part"], 0, rates) > 0
    assert 91 * cost(INPUT, OUTPUT["part"], 0, rates) == Decimal("2.639")
    assert 91 * cost(INPUT, OUTPUT["part"], 0, rates) < BUDGET_USD
    assert 173 * cost(INPUT, OUTPUT["part"], 0, rates) > BUDGET_USD


def test_permission_accepts_new_limit_only():
    fields = dict(operation="full_reading", model=MODEL, max_input_tokens=INPUT,
                  max_output_tokens=50000, max_cost_usd="0.02", payload_hashes=["a" * 64])
    assert Permission(**fields).max_output_tokens == 50000
    with pytest.raises(ValidationError):
        Permission(**(fields | {"max_output_tokens": 50001}))
