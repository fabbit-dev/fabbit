#!/usr/bin/env python3
"""Static and timing screen for the Kelvin fast continuity daughter.

The electronic delay and parasitic capacitance bounds are design and
qualification targets. This is not a measured hardware result.
"""
from itertools import product
from math import exp, inf, log
import json
from spice import measure

native_values = {
    "C3": "470pF 50V C0G 5%",
    "C109": "33nF 50V C0G 5%",
    "R1": "300R 0.1%",
    "R110": "750k 0.1%",
    "R118": "750k 0.1%",
    "R138": "22k 1%",
    "R139": "10k 1%",
    "R140": "10k 1%",
    "U101": "OPA2392DR",
    "U102": "OPA392DBVR",
    "U103": "OPA387DBVR",
    "U104": "OPA2387DGKR",
    "U105": "OPA2387DGKR",
    "U111": "TLV9031DBVR",
    "U112": "TPS3808G30DBVR",
    "U113": "LM7705MM/NOPB",
    "Q101": "BSS138P,215",
    "Q102": "BSS138P,215",
}

_CHILD = "/Fast continuity/"
native_pins = {
    "J2.3": "GND",
    "J2.9": "DMM_FAST_CONT_N",
    "Q102.3": "DMM_FAST_CONT_N",
    "TP102.1": "DMM_FAST_CONT_N",
    "U1.7": "AIN2_P",
    "C3.1": "AIN2_P",
    "R143.1": "AIN2_P",
    "U1.6": "AIN3_N",
    "C3.2": "AIN3_N",
    "R144.1": "AIN3_N",
    "R1.1": "SHUNT_H",
    "R145.1": "SHUNT_H",
    "R1.2": "SHUNT_L",
    "R146.1": "SHUNT_L",
    "U109.3": "COIL_ALLOW",
    "U109.6": "IDAC2_COIL_GATE",
    "U104.1": _CHILD + "LIMIT_POS",
    "U104.7": _CHILD + "LIMIT_NEG",
    "U109.4": _CHILD + "RAW_CONT_OK",
    "U110.2": _CHILD + "RAW_CONT_OK",
    "U110.4": _CHILD + "CONT_CLEAR",
    "Q101.1": _CHILD + "CONT_CLEAR",
    "Q101.3": _CHILD + "DEGLITCH_CAP",
    "R138.2": _CHILD + "DEGLITCH_CAP",
    "C109.1": _CHILD + "DEGLITCH_CAP",
    "U111.3": _CHILD + "DEGLITCH_CAP",
    "U111.4": _CHILD + "HALF_3V3",
    "U112.1": _CHILD + "CONT_DRIVE",
    "Q102.1": _CHILD + "CONT_DRIVE",
    "U113.6": _CHILD + "BUF_NEG",
}

# Incremental settled stress estimates at +5.25 V and +3.465 V.
# +5V_A covers the three 392 inputs and 387 (5.2 mA), rail bleed
# (0.54 mA), comparators and AVDD divider (0.41 mA), and the
# buffered current into the worst-case summing resistor loads (3.05 mA).
# 3V3 includes charge-pump operating allowance (12 mA) for returning
# the split-rail buffer load, four 2387 channels (2.8 mA), and the
# power checks, timing/logic and other output loads (3.2 mA).
incremental_load_ma = {"5V_A": 9.20, "3V3": 18.0}
BUFFERED_OP_AMP_MA = 2.80


def fitted_incremental_load_ma(daughter):
    """Allocate the OPA2387 quiescent budget to its fitted supply."""
    load = incremental_load_ma.copy()
    net = daughter.pins["U104.8"]
    if net not in ("+3V3", _CHILD + "BUF_5V"):
        raise ValueError(f"U104.8: uncharacterized bias rail {net}")
    for pin in ("U105.8", "C110.1", "C111.1"):
        daughter.require_pin(pin, net)
    if net == _CHILD + "BUF_5V":
        load["5V_A"] += BUFFERED_OP_AMP_MA
        load["3V3"] -= BUFFERED_OP_AMP_MA
    if "U120" in daughter.parts:
        # Bleeder, hot reservoir leakage and controller at the upper supply.
        load["5V_A"] += 5.25 / 2178 * 1000 + 3.96 + .25
    if "U124" in daughter.parts:
        # Local LDO, logic, supervisors and pull resistors. Static load envelope.
        load["5V_A"] += 1.5
        load["3V3"] += 1.5
    return load

# Host/link timing uses the upper test envelope, with margin over this
# calculation. The assembled path must meet this limit with its probes.
contact_to_qualified_low_us = 1050.0

def reset_drive_screen(daughter):
    # Include resistor initial tolerance and 100 ppm/°C over the larger
    # 65°C excursion. Use the full datasheet gate-charge test to screen
    # charging time, not as a guaranteed timing limit for this application.
    series = daughter.resistor('R141')
    bias = daughter.resistor('R142')
    low, high = .99 * .9935, 1.01 * 1.0065
    current = (2.960 - 2.5) / (series * high) - 2.5 / (bias * low) - 10.3e-6
    gate_min = (2.960 - series * high * 10.3e-6) / (1 + series * high / (bias * low))
    reset_a = 3.465 / (series * low)
    reset_low_a = 1.8 / (series * low)
    assert series * low >= 10000 and reset_a <= .001 and reset_low_a <= .0004
    assert gate_min > 2.5 and current > 0
    return {'minimum_series_ohm': series * low, 'gate_high_floor_v': gate_min,
            'reset_max_ma': reset_a * 1000, 'reset_max_ma_1p3_to_1p8_v': reset_low_a * 1000,
            'gate_charge_screen_us': .7e-9 / current * 1e6,
            'absolute_partial_reset_guarantee': False}

def sum_error(ohms, sign, current, r_shunt, return_v, lead_r, bias,
              resistor_errors, offset_direction, sense_bias=None):
    # R+ and RF are independent +/- part tolerances and thermal drift.
    rs, rh, rf = 0.00075, 0.001725, 0.002625
    ideal = (1e4, 1e5, 750e3, 1e4, 1e5, 750e3, 1e4, 1e4)
    tolerances = (rs, rh, rf, rs, rh, rf, rs, rs)
    rp,hp,br,rn,hn,fb,gp,gn = (r * (1 + t * e)
                              for r,t,e in zip(ideal,tolerances,resistor_errors))
    shunt_l = return_v + current * (ohms + lead_r)
    shunt_h = shunt_l + current * r_shunt
    # 392 envelope at low common mode includes independent PSRR. The
    # grounded Sense-N path uses the lower offset 387 and series tap.
    offsets = (0.000150, 0.000022)
    sense_l = return_v
    sense_h = return_v + current * ohms
    p = sense_h
    n = sense_l
    if sense_bias is not None:
        held_avdd, upper_error = sense_bias
        r2 = 100 * (1 + upper_error*.001)
        r3 = 13 * (1 - upper_error*.00165)
        r4 = 4.7e6 * (1 - upper_error*.001)
        r5 = 22100 * (1 + upper_error*.01)
        r13 = 95300 * (1 - upper_error*.001)
        r14 = 4020 * (1 + upper_error*.001)
        p += r2 * (held_avdd - p) / (r4 + r2)
        n += r3 * (held_avdd*r14/(r13+r14) - n) / (r5 + r13*r14/(r13+r14) + r3)
    pa = p + offset_direction * offsets[0 if sign == 1 else 1]
    na = n - offset_direction * offsets[1 if sign == 1 else 0]
    high = shunt_h - offset_direction * 0.000150
    low = shunt_l + offset_direction * 0.000150
    plus=(pa/rp + low/hp + bias/br) / (1/rp + 1/hp + 1/br + 1/gp)
    result = plus + fb * ((plus-na)/rn + (plus-high)/hn + plus/gn)
    return result-bias

def bounds(held=False):
    answer={}
    sense_corners = tuple(product((4.782, 5.25), (-1, 1))) if held else (None,)
    for ohms in (29.4, 30.6):
        for sign in (-1,1):
            lo,hi=inf,-inf
            for errors in product((-1,1), repeat=8):
                for args in product((0.00082,0.00106),(299.2125,300.7875),
                                     (0.0,0.012),(0,10),(0.119,0.137),(-1,1),
                                     sense_corners):
                    *stimulus,offset,sense_bias=args
                    r=sum_error(ohms,sign,*stimulus,errors,offset,sense_bias)
                    lo,hi=min(lo,r),max(hi,r)
            answer[(ohms,sign)]=(lo,hi)
    return answer

def half_delay():
    r0, c0 = 22e3, 33e-9
    limits=[]
    for r,c,v,top,bottom,v_offset in product(
        (0.9835,1.0165),(0.94805,1.05195),(3.135,3.465),
        (0.9835,1.0165),(0.9835,1.0165),(-0.003,0.003)
    ):
        threshold=v*bottom/(top+bottom)+v_offset
        limits.append(-r0*r*c0*c*log(1-threshold/v))
    return min(limits),max(limits)

def bounce(on_delay, drop_delay, close_delay, reset_delay):
    capacitor=0.0
    qualifies=[]
    tick=1e-6
    reset_time=reset_delay/4.605
    # A step at on_delay yields 50% with the slow charging time constant.
    charge_time=on_delay/log(2.0)
    for us in range(6500):
        now=us*tick
        raw=now>=0.0035 + close_delay
        for cycle in range(7):
            edge=cycle*0.0005
            raw |= edge+close_delay <= now < edge+0.00025+drop_delay
        if raw:
            capacitor = 1 - (1-capacitor)*exp(-tick/charge_time)
        else:
            capacitor *= exp(-tick/reset_time)
        if capacitor>=0.5:
            qualifies.append(us)
    return qualifies[0]*tick if qualifies else inf

def held_contact_times(executable, output):
    """Recheck independent Sense wires with the split filter at held-supply corners."""
    times = {False: [], True: []}
    for index, (opened, wire, dut, rail, current, lead) in enumerate(product(
            (False, True), ('p', 'n', 'pn'), (.1, 29.4), (4.782, 5.25),
            (.00082, .00106), (.24, 12))):
        wave = f'PWL(0 {int(opened)} 1m {int(opened)} 1.00001m {int(not opened)})'
        deck = f"""Kelvin split-filter continuity transition
Vav av 0 {rail}
Iexc 0 shh {current}
Rload shh 0 3160
Rsh shh shl 300
Rfplus shl dp {lead}
Rdut dp dn {dut}
Rfminus dn 0 {lead}
Vcp sp 0 {wave if 'p' in wire else 1}
Vcn sn 0 {wave if 'n' in wire else 1}
Sp tp dp sp 0 CON
Sn tn dn sn 0 CON
.model CON SW(Ron=.12 Roff=1e13 Vt=.5 Vh=0)
R2 tp p 100
R3 tn n 13.02145
Cd tp tn 750p
Cstrayp tp 0 100p
Cstrayn tn 0 100p
R4 av p 4704700
R13 av bias 95395.3
R14 bias 0 4015.98
R5 bias n 22321
Cp p 0 494p
Cn n 0 15800p
Cpair p n 10p
Berr err 0 V={{abs(v(p)-v(n))-(v(shh)-v(shl))*.1}}
.tran .25u 6m
.meas tran tfirst WHEN v(err)={.00020 if opened else -.00020} {'RISE' if opened else 'FALL'}=1 FROM=1.00002m
.end
"""
        event = measure(executable, output, f'held-continuity-{index:02d}', deck, {'tfirst'})
        times[opened].append(event['tfirst'] - .001)
    return max(times[True]), max(times[False]), sum(map(len, times.values()))


def screen(daughter=None, *, executable=None, output=None):
    held = daughter is not None and "U120" in daughter.parts
    r=bounds(held)
    assert min(r[(30.6,s)][0] for s in (-1,1)) > 0.0075
    assert max(r[(29.4,s)][1] for s in (-1,1)) < -0.0075
    tmin,tmax=half_delay()
    # 470 pF fitted capacitor plus budget for PCB, converter and cable
    # is 750 pF. Both-open is the slowest bidirectional release.
    cd_max=750e-12
    if held:
        release, close_max, contact_cases = held_contact_times(executable, output)
        release += 26e-6
        close_max += 26e-6
    else:
        rb_max=2*4.7e6*1.05+25e3
        release=-rb_max*cd_max*log(1-0.034/1.6)+26e-6
        close_max = 200e-6
        contact_cases = 0
    assert release<0.00020
    assert tmin>0.00025+release
    # Component dynamic response in compliance and external capacitance
    # are measured against these bounds on the first assembly.
    valid_after=[]
    for td,drop,close,reset in product((tmin,tmax),(1e-6,release),(0,close_max),(0.2e-6,2e-6)):
        result=bounce(td,drop,close,reset)
        assert 0.0035 <= result < 0.00455
        valid_after.append(result*1e6)
    return {
        "static_limit_error_mV": {str(k): [1000*t for t in v] for k,v in r.items()},
        "deglitch_min_us": tmin*1e6, "deglitch_max_us":tmax*1e6,
        "modeled_release_max_us":release*1e6,
        "minimum_raw_invalid_gap_us":250-release*1e6,
        "first_valid_from_first_contact_us": [min(valid_after),max(valid_after)],
        "margin_from_first_contact_to_5_ms_with_450_us_host":5000-max(valid_after)-450,
        "assumed_max_contact_to_qualified_low_us": contact_to_qualified_low_us,
        "incremental_load_ma": (fitted_incremental_load_ma(daughter)
                                if daughter is not None else incremental_load_ma.copy()),
        "modeled_max_total_sense_capacitance_pf": cd_max * 1e12,
        "modeled_max_close_settle_us": 1e6*close_max,
        "split_filter_contact_cases": contact_cases,
    }


if __name__=="__main__":
    print(json.dumps(screen(), indent=2))
