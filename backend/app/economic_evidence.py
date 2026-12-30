"""User-supplied quote assumptions, stored with evidence; no prescribed prices."""
from typing import Literal

from pydantic import BaseModel,ConfigDict,Field


class CostItem(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    name:str=Field(min_length=1,max_length=180)
    amount:float|None=Field(default=None,ge=0,le=1e12)


class EconomicAssumptions(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    costs:list[CostItem]=Field(max_length=30)
    contingency_pct:float|None=Field(default=None,ge=0,le=100)
    markup_pct:float|None=Field(default=None,ge=0,le=500)
    vat_pct:float|None=Field(default=None,ge=0,le=100)
    self_use_pct:float|None=Field(default=None,ge=0,le=100)
    buy_price:float|None=Field(default=None,ge=0,le=1e9)
    sell_price:float|None=Field(default=None,ge=0,le=1e9)
    maintenance_year:float|None=Field(default=None,ge=0,le=1e12)
    degradation_pct:float|None=Field(default=None,ge=0,le=100)
    price_growth_pct:float|None=Field(default=None,ge=0,le=100)
    discount_pct:float|None=Field(default=None,ge=0,le=100)
    years:int=Field(default=25,ge=1,le=40)
    replacement_year:int=Field(default=12,ge=1,le=40)
    replacement_cost:float|None=Field(default=None,ge=0,le=1e12)
    loan_amount:float|None=Field(default=None,ge=0,le=1e12)
    loan_rate_pct:float|None=Field(default=None,ge=0,le=100)
    loan_years:int=Field(default=5,ge=1,le=40)
    daytime_use_kwh_month:float|None=Field(default=None,ge=0,le=1e9)
    # 'per_kwp': one all-in installed price (EPC, tax included) times kWp, for early estimates before itemised quotes.
    cost_mode:Literal['itemized','per_kwp']='itemized'
    capex_million_per_kwp:float|None=Field(default=None,ge=0,le=200)
    # Empty assumptions take the market reference for this customer type (frontend economics.ts).
    customer_type:Literal['residential','business','industrial']|None=None
    # Pessimistic / optimistic changes from the base case, keyed like economics.ts Spread.
    spread_low:dict[str,float]|None=Field(default=None,max_length=12)
    spread_high:dict[str,float]|None=Field(default=None,max_length=12)
    # Consumption for hour-by-hour self-use (frontend loadProfiles.ts): monthly kWh, or the bill it comes from.
    monthly_use_kwh:float|None=Field(default=None,ge=0,le=1e8)
    monthly_bill_vnd:float|None=Field(default=None,ge=0,le=1e12)
    load_profile:Literal['home_day','away_day','shop','factory_1','factory_2','continuous']|None=None
    voltage:Literal['low','medium']|None=None
    extra_daytime_kwh_month:float|None=Field(default=None,ge=0,le=1e7)
    battery_kwh:float|None=Field(default=None,ge=0,le=10000)
    battery_dod_pct:float|None=Field(default=None,ge=1,le=100)
    battery_efficiency_pct:float|None=Field(default=None,ge=50,le=100)
    battery_reserve_pct:float|None=Field(default=None,ge=0,le=95)
    battery_power_kw:float|None=Field(default=None,gt=0,le=10000)
    battery_price_kwh:float|None=Field(default=None,ge=0,le=1e9)
    battery_life_years:int|None=Field(default=None,ge=1,le=40)
    battery_fade_pct:float|None=Field(default=None,ge=0,le=20)
    # False: the customer does not sell surplus (anti-reverse-power meter, no export revenue).
    sell_surplus:bool|None=None
    source:str=Field(default='',max_length=4000)


class LayoutDatum(BaseModel):
    model_config=ConfigDict(extra='forbid')
    vertex_index:int=Field(default=0,ge=0,le=200)
    description:str=Field(default='',max_length=500)
