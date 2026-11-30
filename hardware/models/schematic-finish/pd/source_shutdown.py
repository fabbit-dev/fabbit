"""Check the PP5V fault latch and unloaded rail discharge candidate."""
from argparse import ArgumentParser
from itertools import product
import json
from math import log
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[4]
# C806/C807/C808 assumed +20%; C809 included at the same corner.
CAP_MAX = (22e-6 + 22e-6 + 150e-6 + 1.8e-9) * 1.2
BLEED_MIN = 100 * .99 * (1 - 65e-4)
BLEED_MAX = 100 * 1.01 * (1 + 65e-4)
BOOST_OVP_HIGH = 6
PD_UVLO_LOW = 3.8


def check_latch():
    """Enumerate stable input combinations at every step of a six-step trace."""
    initial = (False, False, False, False)
    states = {initial}
    rows = 0
    for _ in range(6):
        next_states = set()
        for (old_request, old_arm, old_ready, old_fault), event in product(
            states, product((False, True), repeat=4)
        ):
            request, aon_ok, ready, sink = event
            arm = aon_ok and request and (old_arm or not old_request)
            fault = arm and (old_fault or (old_ready and not ready))
            enable = arm and not fault and not sink
            if sink or not aon_ok or not request:
                assert not enable
            if arm and old_arm and old_ready and not ready:
                assert fault and not enable
            if arm and old_fault:
                assert fault and not enable
            if request and not old_arm and old_request:
                assert not enable
            next_states.add((request, arm, ready, fault))
            rows += 1
        states = next_states
    return rows


def simulate(out, stem, content):
    deck = out / (stem + ".cir")
    deck.write_text(content)
    run = subprocess.run(["ngspice", "-b", str(deck)], capture_output=True, text=True, check=True, timeout=30)
    (out / (stem + ".log")).write_text(run.stdout + run.stderr)
    return {name: float(value) for name, value in re.findall(
        r"^([a-z_][a-z_0-9]*)\s+=\s+([-+0-9.eE]+)", run.stdout, re.M
    )}


def check_monitor_spikes(out):
    # Ideal comparators. The nominal Schmitt thresholds act on READY logic,
    # while the 1 nF filters act on the actual PP5V analogue thresholds.
    values = simulate(out, "pp5v-monitor-spikes", """Fabbit PP5V READY at startup and after fast OV injection
Vpp pp5v 0 PWL(0 0 1m 4.9 1.01m 4.99 1.03m 4.99 1.04m 4.9 1.07m 4.9
+ 1.1m 5.18 2m 5.18 2.001m 6 2.002m 6 2.003m 5.18
+ 3m 5.18 3.001m 6 3.021m 6 3.022m 5.18 4m 5.18)
Vaon aon 0 3.3
Ruv pp5v uv 10k
Ruvdown uv 0 10.2k
Cuv uv 0 1n
Rov pp5v ov 11.8k
Rovdown ov 0 10k
Cov ov 0 1n
Rpull aon ready 2.2k
Rpd ready 0 10k
Cload ready 0 25p
Buv uv_bad 0 V=3.3*(v(uv)<2.5)
Bov ov_bad 0 V=3.3*(v(ov)>2.5)
Suv ready 0 uv_bad 0 OD
Sov ready 0 ov_bad 0 OD
.model OD SW(Ron=40 Roff=1e10 Vt=1.65 Vh=.01)
Rlogic aon clk 1k
Slogic clk 0 ready 0 SCHMITT
.model SCHMITT SW(Ron=5 Roff=1e10 Vt=1.45 Vh=.35)
.tran 20n 4m
.measure tran chatter_high find v(ready) at=1.02m
.measure tran chatter_fall when v(clk)=1.65 rise=1
.measure tran short_spike_sense max v(ov) from=2m to=2.02m
.measure tran short_spike_ready min v(ready) from=2m to=2.02m
.measure tran long_spike_fall when v(clk)=1.65 rise=2
.measure tran long_spike_recovery when v(clk)=1.65 fall=3
.end
""")
    assert values["chatter_high"] > 1.8 and 1.03e-3 < values["chatter_fall"] < 1.07e-3
    assert values["short_spike_sense"] < 2.5 and values["short_spike_ready"] > 1.8
    assert 3e-3 < values["long_spike_fall"] < values["long_spike_recovery"] < 3.04e-3
    return values


def run_deck(out):
    times = simulate(out, "pp5v-discharge", f"""Fabbit PP5V true shutdown and bleed with no connector load
Vfault held 0 PWL(0 5.18 1m 5.18 1.1m 6 3m 6 4m 5.18 20m 5.18)
Vctrl gate 0 PWL(0 3.3 2m 3.3 2.001m 0 20m 0)
Vref ref 0 2.5
Sboost held pp5v gate 0 BOOST
.model BOOST SW(Ron=0.01 Roff=1e10 Vt=1.2 Vh=.05)
Cpp pp5v 0 {CAP_MAX}
Rbleed pp5v 0 {BLEED_MAX}
Rfb pp5v 0 93.2k
Ruv pp5v uv 10k
Ruvdown uv 0 10.2k
Cuv uv 0 1n
Rov pp5v ov 11.8k
Rovdown ov 0 10k
Cov ov 0 1n
.tran .5u 20m
.measure tran monitor_ov_trip when v(ov)=2.5 rise=1
.measure tran peak_pp5v max v(pp5v)
.measure tran boost_disconnect when v(gate)=1.2 fall=1
.measure tran pp5v_uvlo when v(pp5v)=3.8 fall=1
.end
""")
    assert times["monitor_ov_trip"] < times["boost_disconnect"] < times["pp5v_uvlo"]
    assert times["peak_pp5v"] > 5.5
    return times


def connector_discharge(out):
    """Budget J601 discharge from the instant that the PP5V switch has opened."""
    capacitance = (4.7 * 1.10 + 1 + 100) * 1e-6  # C601, board reserve, attached Sink.
    resistor = 2200 * 1.01
    initial, safe, deadline = 5.5, .8, .650
    leakage = (0, 15e-6, 100e-6)

    def rc_time(current):
        final = current * resistor
        return resistor * capacitance * log((initial - final) / (safe - final))

    analytical = [rc_time(current) for current in leakage]
    measures = simulate(out, "j601-discharge", f"""Fabbit J601 with attached Sink after source switch opens
Ikeep 0 vbus DC {leakage[-1]}
Cport vbus 0 {capacitance} IC={initial}
Rbleed vbus 0 {resistor}
.tran .1m .65 0 .1m uic
.measure tran safe_at when v(vbus)={safe} fall=1
.end
""")
    assert abs(measures['safe_at'] - analytical[-1]) < .0002
    assert all(time < deadline for time in analytical)
    always_on_ma = initial / (2200 * .99) * 1e3
    assert always_on_ma > 2.5  # Whole-port iSnkSwapStdby limit.
    return {
        'capacitance_upper_f': capacitance,
        'modeled_source_leakage_a': leakage,
        'switched_2k2_discharge_s': analytical,
        'max_event_to_switch_open_s': [deadline - value for value in analytical],
        'always_on_2k2_draw_ma': always_on_ma,
        'ngspice_worst_case_s': measures['safe_at'],
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "build/schematic-finish/pd")
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    report = {
        "logic_input_combinations": check_latch(),
        "pp5v_capacitance_max_F": CAP_MAX,
        "bleed_resistance_ohm": [BLEED_MIN, BLEED_MAX],
        "bleed_only_to_uvlo_s": BLEED_MAX * CAP_MAX * log(BOOST_OVP_HIGH / PD_UVLO_LOW),
        "bleed_at_5_5V_W": 5.5 ** 2 / BLEED_MIN,
        "bleed_at_6V_W": BOOST_OVP_HIGH ** 2 / BLEED_MIN,
        "hypothetical_slow_disconnect_ngspice": run_deck(out),
        "monitor_spikes_ngspice": check_monitor_spikes(out),
        "vbus_at_j601": connector_discharge(out),
    }
    (out / "source-shutdown.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
