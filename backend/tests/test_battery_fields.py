import pytest
from pydantic import ValidationError
from app.economic_evidence import EconomicAssumptions

FIELDS = {
    'battery_kwh': (0, 10000),
    'battery_dod_pct': (1, 100),
    'battery_efficiency_pct': (50, 100),
    'battery_reserve_pct': (0, 95),
    'battery_power_kw': (.001, 10000),
    'battery_price_kwh': (0, 1e9),
    'battery_life_years': (1, 40),
    'battery_fade_pct': (0, 20),
}

def test_old_payload_has_no_battery_fields_when_unset():
    value = EconomicAssumptions(costs=[])
    assert not set(FIELDS).intersection(value.model_dump(exclude_unset=True))

@pytest.mark.parametrize('key,bounds', FIELDS.items())
def test_battery_bounds_and_nullable_roundtrip(key, bounds):
    for value in [*bounds, None]:
        result = EconomicAssumptions(costs=[], **{key: value})
        assert result.model_dump()[key] == value
    for value in [-1, 1e12, float('nan'), float('inf')]:
        with pytest.raises(ValidationError):
            EconomicAssumptions(costs=[], **{key: value})

@pytest.mark.parametrize('values', [{'battery_life_years': 0}, {'battery_life_years': 1.5}, {'battery_power_kw': 0}, {'battery_dod_pct': 0}, {'battery_efficiency_pct': 49}, {'battery_reserve_pct': 96}])
def test_battery_strict_ranges(values):
    with pytest.raises(ValidationError):
        EconomicAssumptions(costs=[], **values)
