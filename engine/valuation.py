"""DCF primitives: issuer-specific inputs required."""
from math import isfinite

def dcf(cashflows, discount_rate, terminal_growth, diluted_shares, *, kind, net_debt=None):
    cf=list(cashflows)
    if not 5 <= len(cf) <= 10 or not all(isfinite(x) for x in [*cf,discount_rate,terminal_growth,diluted_shares]):
        raise ValueError("require 5-10 finite annual cash flows and assumptions")
    if discount_rate <= max(terminal_growth,0) or terminal_growth <= -1 or diluted_shares <= 0 or cf[-1] <= 0:
        raise ValueError("invalid terminal or capital assumptions")
    if kind=="FCFF" and net_debt is not None and isfinite(net_debt):
        adjustment=net_debt
    elif kind=="FCFE" and net_debt is None:
        adjustment=0
    else:
        raise ValueError("FCFF requires net debt; FCFE must not subtract it")
    pv=sum(v/(1+discount_rate)**i for i,v in enumerate(cf,1))
    tv=cf[-1]*(1+terminal_growth)/(discount_rate-terminal_growth)
    value=(pv+tv/(1+discount_rate)**len(cf)-adjustment)/diluted_shares
    if value<=0:
        raise ValueError("nonpositive equity value; separate assessment needed")
    return value

def margin_of_safety(value,price):
    if not all(isfinite(x) and x>0 for x in (value,price)):
        raise ValueError("positive finite values required")
    return (value-price)/value
