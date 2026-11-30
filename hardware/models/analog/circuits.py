"""Portable ngspice decks for analog mezzanine operating and fault cases."""

from pathlib import Path
from math import log1p
import re
import subprocess
import tempfile

if __package__:
    from .model import SCOPE_FIXED_X10, SCOPE_X10_CAPS
else:
    from model import SCOPE_FIXED_X10, SCOPE_X10_CAPS

MEASURE = re.compile(r"^(\w+)\s*=\s*([-+\d.]+(?:e[-+]?\d+)?)", re.I | re.M)


def simulate(ngspice, deck, required):
    with tempfile.TemporaryDirectory(prefix="fabbit-analog-") as temporary:
        path = Path(temporary) / "model.cir"
        path.write_text(deck)
        proc = subprocess.run([ngspice, "-b", str(path)], capture_output=True, text=True, timeout=20)
    values = {name: float(value) for name, value in MEASURE.findall(proc.stdout) if name in required}
    if proc.returncode or set(values) != set(required) or "aborted" in proc.stderr.lower():
        raise RuntimeError(f"ngspice run failed for {deck.splitlines()[0]}\n{proc.stdout}\n{proc.stderr}")
    return values


def adc_cold_start(avdd_cap_uf, dvdd_rise_ms, trip_v, ct_ms, upstream_release_ms,
                   *, avdd_final=1.8, dvdd_final=1.8, boost_ma=2.1):
    """Equivalent TPS7A94 NR ramp and ideal local monitors with reset timers."""
    # Typical NR current boost turns off when 93% of the setpoint is reached.
    resistance, cap = 12_000, avdd_cap_uf * 1e-6
    boost, run = boost_ma * 1e-3, avdd_final / resistance
    boost_ms = -1000 * resistance * cap * log1p(-.93 * avdd_final / ((boost + run) * resistance))
    avdd_trip_ms = boost_ms
    if trip_v > .93 * avdd_final:
        avdd_trip_ms -= 1000 * resistance * cap * log1p(
            -(trip_v - .93 * avdd_final) / (.07 * avdd_final))
    stop_ms = max(150, avdd_trip_ms + ct_ms + 20)
    return f"""Scope ADC cold start: fast-start current and two rail-sensitive reset timers
Irun 0 avdd DC {run}
Iboost 0 avdd PWL(0 {boost} {boost_ms}m {boost} {boost_ms + 0.00001}m 0)
Rnr avdd 0 {resistance}
Cnr avdd 0 {cap} ic=0
Vdigital dvdd 0 PWL(0 0 {dvdd_rise_ms}m {dvdd_final})
Vup upstream 0 PWL(0 0 {upstream_release_ms - .0001}m 0 {upstream_release_ms}m 1)
* Charging rate normalized to a 1 V CT threshold. Discharge resets each timer.
Iact 0 act DC 1u
Idct 0 dct DC 1u
Cact act 0 {ct_ms * 1e-9} ic=0
Cdct dct 0 {ct_ms * 1e-9} ic=0
Bares ares 0 V={{ {trip_v} - v(avdd) }}
Bdres dres 0 V={{ {trip_v} - v(dvdd) }}
Sa act 0 ares 0 discharge
Sd dct 0 dres 0 discharge
.model discharge SW(Ron=1 Roff=1e12 Vt=0 Vh=0)
Blegacy legacy 0 V={{1-v(upstream)}}
Bnew revised 0 V={{v(upstream) > 0.5 && v(act) > 1 && v(dct) > 1 ? 0 : 1}}
.control
tran 2u {stop_ms}m uic
meas tran legacy_release when v(legacy)=0.5 fall=1
meas tran revised_release when v(revised)=0.5 fall=1
meas tran avdd_trip when v(avdd)={trip_v} rise=1
meas tran dvdd_trip when v(dvdd)={trip_v} rise=1
meas tran legacy_avdd find v(avdd) when v(legacy)=0.5 fall=1
meas tran revised_avdd find v(avdd) when v(revised)=0.5 fall=1
meas tran revised_dvdd find v(dvdd) when v(revised)=0.5 fall=1
quit
.endc
.end
"""


def scope_ac(evt, direct, *, source_ohm=50, switch_pf=16, input_pf=3.4,
             top_scale=1, bottom_scale=1, coupling="dc", revision="legacy",
             trim_pf=None):
    # Both channels have the same model. Native DNP opens the input and both ADC legs.
    upper = "1" if direct else "900k"
    lower = "1Meg" if direct else "100k"
    divider_cap = "1e-18" if direct else f"{8.2 * top_scale}p"
    shunt_cap = "1e-18" if direct else f"{(56 if evt else 91) * bottom_scale}p"
    fda_gain = 1
    gain_resistance = 715
    inactive_arm = ""
    if revision in SCOPE_X10_CAPS:
        x10_top, x10_coarse, x10_fine = SCOPE_X10_CAPS[revision]
        x10_arm = (976e3, 32.4e3, x10_top, x10_coarse + x10_fine)
        x1_arm = (665e3, 332e3, 14, 7.5)
        upper, lower, ct, cb = x1_arm if direct else x10_arm
        if revision == SCOPE_FIXED_X10 and not direct:
            if trim_pf is not None:
                raise ValueError("The fixed ×10 arm cannot use a trim override")
            # The callers pass the historic scale corners; the fixed top and
            # fine capacitors have absolute tolerance and the coarse cap ±1%.
            ct += .1 * (top_scale - 1) / .05
            cb += (x10_coarse * .01 + .1) * (bottom_scale - 1) / .01
        else:
            ct *= top_scale
            cb = cb * bottom_scale if trim_pf is None else trim_pf
        divider_cap = f"{ct:g}p"
        shunt_cap = f"{cb:g}p"
        fda_gain = 402 / 178
        gain_resistance += 15
        ru, rl, cu, cl = x10_arm if direct else x1_arm
        inactive_arm = f"""Coffin raw unused_top 0.5p
Runused_top unused_top unused_tap {ru}
Cunused_top unused_top unused_tap {cu}p
Runused_lower unused_tap 0 {rl}
Cunused_lower unused_tap 0 {cl}p
Coffout unused_tap div 0.5p"""
    conn = "4.5" if evt else "1e12"
    front = "15" if evt else "1e12"
    relay_coupling = "Rcoupling sma raw 1e-3" if coupling == "dc" else "Ccoupling sma raw 20n"
    bandwidth = """meas ac lf_ref find gain_db at=1k
let droop=gain_db-lf_ref
meas ac bw_hz when droop=-3 fall=1""" if evt else ""
    return f"""Scope source through passive network, buffers, FDA and ADC pins
Vsource vs 0 ac 1
Rsource vs sma {source_ohm}
{relay_coupling}
Rtop raw div {upper}
Rbottom div 0 {lower}
Ctop raw div {divider_cap}
Cbottom div 0 {shunt_cap}
{inactive_arm}
Rfront div sw {front}
Cswitch div 0 {switch_pf}p
Rlimiter sw input 270
Cinput input 0 {input_pf}p
Rinput input 0 50g
Ebuf buf_src 0 input 0 .98
Rbuf buf_src buf 1
Cbuf buf 0 132p
Eamp amp_src 0 buf 0 {-499 / gain_resistance}
Ramp amp_src amp 1
Camp amp 0 82p
Efda_p p_src 0 amp 0 {fda_gain / 2}
Efda_m n_src 0 amp 0 {-fda_gain / 2}
Rp p_src padp 40.2
Rn n_src padn 40.2
Rterm_p padp 0 53.6
Rterm_n padn 0 53.6
Riso_p padp adcp {conn}
Riso_n padn adcn {conn}
Rbleed_p adcp 0 2200
Rbleed_n adcn 0 2200
Cpin_p adcp 0 7p
Cpin_n adcn 0 7p
Cdifferential adcp adcn 6p
.control
ac dec 180 1 400meg
let gain_db=db(v(adcp)-v(adcn))
let input_z=mag(v(sma)/i(vsource))
let cin_pf=imag(-i(vsource)/v(sma))/(2*pi*frequency)*1e12
meas ac cin_pf_1m find cin_pf at=1meg
meas ac db_lf find gain_db at=1k
meas ac db_40m find gain_db at=40meg
meas ac db_70m find gain_db at=70meg
meas ac db_10 find gain_db at=10
meas ac zin_1k find input_z at=1k
meas ac zin_70m find input_z at=70meg
{bandwidth}
quit
.endc
.end
"""


def clock_ac():
    return """312.5 and 375 MHz, 25 MHz reference and locked LMX assumed
Vpos inp 0 ac .945
Vneg inn 0 ac .945 180
Rpos inp left 50
Rneg inn right 50
C120p left clkp 1n
C120n right clkn 1n
R706 clkp cm 49.9
R707 clkn cm 49.9
Vbias cm 0 dc .9
Cpad_p clkp 0 1p
Cpad_n clkn 0 1p
.control
ac lin 101 300meg 400meg
let diffpp=2*mag(v(clkp)-v(clkn))
meas ac clock_312_vpp find diffpp at=312.5meg
meas ac clock_375_vpp find diffpp at=375meg
quit
.endc
.end
"""


def dmm_high_r_network(dut_ohm=20e6, pcb_leak_ohm=1e15):
    """DMM high-R divider and one equivalent grounded surface path."""
    return f"""Rdut dut 0 {dut_ohm}
Rpcb dut 0 {pcb_leak_ohm}
Rleak1 dut l1 1gig
Rleak2 l1 l2 1gig
Rscope l2 0 1meg
Vcurrent c 0 2.5
R1001 dut rmid 4.87meg
R1014 rmid ainp 4.87meg
Rdivn ainp c 249k
Eop buf 0 ainp 0 1
V5 avdd 0 5
Rtop1 avdd adc1 2k
Rtop2 avdd adc2 2k
Rbottom1 adc1 0 2.1k
Rbottom2 adc2 0 2.1k
Rs1 buf adc1 39.2k
Rs2 c adc2 39.2k"""


def dmm_leakage_acquisition(dut_ohm, pcb_leak_ohm):
    return f"""DMM 2.5 V excitation, 20 MOhm range leakage
{dmm_high_r_network(dut_ohm, pcb_leak_ohm)}
.control
dc Vcurrent 2.499 2.501 0.001
let dmm_diff=v(adc1)-v(adc2)
let excitation=(v(c)-v(dut))/9989000
meas dc differential_v find dmm_diff at=2.5
meas dc excitation_a find excitation at=2.5
quit
.endc
.end
"""


def relay_dmm():
    return f"""Relay timeout, AC capacitor residue, and 20 MOhm DMM in one deck
Vbridge vbr 0 PULSE(0 3.3 100u 1u 1u 33m 100m)
Rcoil vbr coil 90.8
Lcoil coil 0 20m
Rdis cap 0 101.66k
Ccouple cap 0 21n ic=80
{dmm_high_r_network()}
.control
tran 10u 40m uic
let coil_a = -i(Vbridge)
let dmm_v = v(adc1)-v(adc2)
meas tran coil_peak_a max coil_a from=100u to=30m
meas tran coil_late_a find coil_a at=39m
meas tran discharge_v find v(cap) at=15m
meas tran dmm_v find dmm_v at=20m
quit
.endc
.end
"""


def control_bus():
    return """J101 I2C SYS open drain and analog TCA9802 current-source side
V33 v33 0 3.3
Ra v33 a 1.40k
Ca a 0 180p
Cb b 0 180p
Bsource v33 b I=0.0022*min(1,max(0,(v(v33)-v(b))*50))
Vpull pull 0 PULSE(3.3 0 1u 1n 1n 10u 15u)
Sa a 0 pull 0 OD
Sb b 0 pull 0 OD
.model OD SW(Ron=20 Roff=1e12 Vt=1.5)
.control
tran 1n 2u
meas tran rise_a_s trig v(a) val=.99 rise=1 targ v(a) val=2.31 rise=1
meas tran rise_b_s trig v(b) val=.99 rise=1 targ v(b) val=2.31 rise=1
quit
.endc
.end
"""


def generator_ac_deck(evt, ron=10, dac_scale=1.0, load=50, *, clamp_pf=12.0):
    gain = 1 + 806 / (133 if evt else 154)
    return f"""DAC sample-equivalent through reconstruction and three output branches
Vdac dac 0 ac {1.749 * dac_scale}
Rs dac l0 49.9
L850 l0 l1 270n
C1 l1 0 82p
L851 l1 l2 470n
C2 l2 0 82p
L852 l2 l3 470n
C3 l3 0 82p
L853 l3 l4 270n
Rt l4 0 49.9
Cs l4 0 24p
Rin_sw l4 d {ron}
Cd d 0 24p
Rbias d 0 4990
Rfanin d fanin {220 / 3}
Cfanin fanin 0 3.6p
Eamp amp 0 fanin 0 {gain}
Riso amp d_out {20.2 / 3}
Cclamp d_out 0 {3 * (24 + clamp_pf)}p
Rsw d_out s_out {ron / 3}
Csout s_out 0 72p
Rbal s_out port {121 / 3}
Cport port 0 10p
Rrelay port sma 0.1
Rload sma 0 {load}
.control
ac dec 100 1k 100meg
let amp_pp=2*mag(v(amp))
let sma_pp=2*mag(v(sma))
meas ac amp_lf_vpp find amp_pp at=100k
meas ac sma_lf_vpp find sma_pp at=100k
meas ac sma_40_raw_vpp find sma_pp at=40meg
quit
.endc
.end
"""


def generator_fault(sign, hard_short=False):
    # One branch; other two are symmetric at the bounded, stiff SMA stimulus.
    short = f"Sfail {'p' if sign > 0 else 'n'} 0 injected 0 RAILSHORT" if hard_short else ""
    command = sign * (4.8 if hard_short else -4.8)
    decay = "1.9n" if hard_short else "680p"
    return f"""SMA load-line, delayed comparator/latch/ADG release and optional hard rail short
Vpos srcp 0 9
Vneg srcn 0 -9
Rp srcp p 1
Rn srcn n 1
Cp p 0 20u
Cn n 0 20u
{short}
.model RAILSHORT SW(Ron=.02 Roff=1e12 Vt=1.5)
Vinject injected 0 PWL(0 0 1u 0 1.002u 3.3)
Vexternal external 0 PWL(0 0 1u 0 1.002u {25*sign})
Sext external port injected 0 RAILSHORT
Rload port 0 150
Cport port 0 10p
Bamp cmd 0 V=max(min(v(n)+1.7,0),min(max(v(p)-1.7,0),{command}))
Rdrive cmd amp .2
Riso amp drain 20
Rball source port 121
Vmeasure sense source 0
Soutput drain sense enable 0 ADG
.model ADG SW(Ron=5 Roff=500meg Vt=1.5)
Cdrain drain 0 24p
Csource source 0 24p
Btrip trip 0 V=3.3*u(time-1u)*max(u(abs(v(port)-v(amp))-3.15),1-u(min(v(p),-v(n))-8.095))
Rdelay trip filtered 1k
Cdelay filtered 0 {decay}
Benable enable 0 V=3.3-v(filtered)
Bxp drain p I=max(v(drain,p)-.7,0)
Bxn n drain I=max(v(n,drain)-.7,0)
Bip drain p I=max(v(drain,p)-.39,0)/2
Bin n drain I=max(v(n,drain)-.39,0)/2
.control
tran 1n 4u
let branch=abs(i(Vmeasure))
let excess=max(v(drain)-v(p),v(n)-v(drain))
meas tran release_s when v(enable)=1.5 fall=1
meas tran branch_a max branch from=1u to=3u
meas tran rail_excess_v max excess from=1u to=3u
meas tran post_a find branch at=3u
quit
.endc
.end
"""


def port_power():
    """Startup and independent AUX dropout with the module port held up."""
    return """Analog port ramps, rails and ADS/PLL/GEN readiness
Vsys sys 0 PWL(0 0 500u 0 2m 4.04)
V3v3 v33 0 PWL(0 0 1m 0 2m 3.3)
Vaux aux 0 PWL(0 0 10m 0 15m 12.0 60m 12.0 60.001m 0)
Bbase5 p5g 0 V=5*u(v(sys)-2.75)
Rpos p5g p5 1k
Cpos p5 0 1u
Rneg p5g n5 1k
Cneg n5 0 1u
B1v8 adcsrc 0 V=1.8*u(v(sys)-2.75)
Ravdd adcsrc avdd 1k
Cavdd avdd 0 3u
Rdvdd adcsrc dvdd 1k
Cdvdd dvdd 0 1u
Blmx pll_src 0 V=min(3.3,max(v(sys)-.145,0))
Rlmx pll_src lmx 1k
Clmx lmx 0 1u
Braw rawsrc 0 V=10.67*u(v(aux)-11.6)
Rraw rawsrc raw 1k
Craw raw 0 2.5u
Bn9 nsrc 0 V=9*u(v(raw)-9.7)
Bp9 psrc 0 V=9*u(v(raw)-10.0)
Rn9 nsrc n9 1k
Cn9 n9 0 1u
Rp9 psrc p9 1k
Cp9 p9 0 10.9u
Bbase base 0 V=3.3*u(v(v33)-2.79)*u(v(p5)-4.73)*u(v(n5)-4.838)*u(time-22m)
Bpll pll 0 V=3.3*u(v(lmx)-3.194)*u(time-24m)
Badc adc_pd 0 V=1.8*(1-u(v(sys)-3.34)*u(v(avdd)-1.70)*u(v(dvdd)-1.70)*u(time-31m))
Bdrv drv_pg 0 V=3.3*u(min(v(p9),v(n9))-8.095)*u(v(aux)-11.6)
Ramp drv_pg amp_timer 1k
Camp amp_timer 0 12n
Bgen gen_ok 0 V=min(v(base),v(drv_pg))*u(v(amp_timer)-1.65)
.control
tran 1u 70m
meas tran adc_release_s when v(adc_pd)=.9 fall=1
meas tran pll_start_s when v(pll)=1.65 rise=1
meas tran gen_ok_s when v(gen_ok)=1.65 rise=1
meas tran gen_loss_s when v(gen_ok)=1.65 fall=1
meas tran base_after_v find v(base) at=65m
quit
.endc
.end
"""
