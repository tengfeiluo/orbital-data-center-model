"""space_dc_model_v6.3.py — v6.3 (2026-09-24). Adds, from UM workshop discussions (9/24): (1) solar-array operating temperature and
efficiency derating, solved per orbit from the array energy balance (AZUR 3G30C-Advanced datasheet: absorptivity <=0.91, power
temperature coefficient -0.23%/K from dVmp/dT and dImp/dT at BOL, 28 C reference); (2) radiation shielding of the compute
enclosures (10 mm Al equivalent, the Suncatcher dose basis), which depends on how many nodes the 10 MW is split into.
With --pvtemp 0 --shield_mm 0 every v6.2 number is reproduced exactly.
space_dc_model_v6.2.py — versioned model for the Joule Perspective, v6.2 (2026-09-22).
v6.2 adds the operating-life and amortization parameters and the ANNUALIZED cost comparison (Prof. Luo, 2026-09-22): launch cost of one
deployment (1+replace)·M·price is spread over life_years (baseline 5, sensitivity 10) and compared with the terrestrial ANNUAL budget
(construction amortized over capex_amort_years, baseline 10, sensitivity 15; + electricity + maintenance). Masses, areas and every v6.1
quantity are unchanged and are reproduced exactly (verified by verify_v6.2_masses.py). Legacy ten-year-total fields are kept for reference.
v6.1 added (per the 2026-09-20 focused review): a 5% radiator-sizing allowance (10.71 MW sizing load; electrical demand unchanged),
v6.1 adds (per the 2026-09-20 focused review): a 5% radiator-sizing allowance (10.71 MW sizing load; electrical demand unchanged),
explicit pump-power assumptions, coating/direct-solar/matched-DoD/loss-heat sensitivities, capacity-convention statement, figure labels in the JSON.
Single source of truth: every table/figure number in v6 is generated from the JSON this writes.
Rebuilt after the 2026-09-19 audits: seasonal SSO eclipses from J2 dawn-dusk geometry, worst-event
storage sizing with stated depth of discharge (DoD) and round-trip efficiency, recharge-closed PV
sizing, housekeeping storage for the curtailed policy, overhead heat in the radiator load, one
structure convention, launch-cost ALLOWANCE framing (no total cost of ownership), duty-normalized
ceilings, a lumped transient for the isolated radiator field in eclipse, and programmatic sensitivities.
Stdlib only.  Usage: python3 space_dc_model_v6.py [--servers KG_PER_KW] [--rad KG_M2] [--lhp 0|1] [--epack WH_KG]
"""
import json, math as m, argparse, hashlib, datetime, os

ap = argparse.ArgumentParser()
ap.add_argument("--servers", type=float, default=5.0, help="compute hardware kg per kW excl. server-level LHPs (2.5 bare boards, 12.8 DGX H100)")
ap.add_argument("--rad", type=float, default=5.0, help="radiator kg per m2 of PLANFORM area (15.4 = ISS assembly heritage, Oren & Howell 1995)")
ap.add_argument("--lhp", type=int, default=1, help="1 = count 3,333 server-level LHPs at 3.5 kg each in the transport line")
ap.add_argument("--epack", type=float, default=190.0, help="battery pack-level Wh/kg (150 conservative)")
ap.add_argument("--rad_margin", type=float, default=1.05, help="radiator sizing allowance on the nominal 10.2 MW heat load (1.05 = agreed 5 percent)")
ap.add_argument("--life", type=float, default=5.0, help="operating life of one orbital deployment in years over which its launch cost is annualized (5 baseline; 10 sensitivity)")
ap.add_argument("--amort", type=float, default=10.0, help="straight-line amortization period of the terrestrial construction cost in years (10 baseline; 15 sensitivity)")
ap.add_argument("--pvtemp", type=int, default=1, help="1 = derate PV efficiency to the array equilibrium temperature (v6.3); 0 = v6.2 behaviour")
ap.add_argument("--nodes", type=int, default=1, help="number of nodes the IT load is split into, for the shielding surface area (1 = monolith)")
ap.add_argument("--shield_mm", type=float, default=0.0, help="aluminium-equivalent shield thickness in the BASELINE, mm (0 = baseline: shielding is reported separately by architecture, see architecture_totals_t)")
ap.add_argument("--out", default="space_dc_results_v6.3.json")
args = ap.parse_args()

P = dict(
    pv_temp_model=bool(args.pvtemp), pv_alpha=0.91, pv_eps_front=0.85, pv_eps_back=0.85, pv_alpha_back=0.90,
    pv_gamma_per_K=-0.0023, pv_Tref_K=301.15,          # AZUR 3G30C-Adv. (2026): alpha<=0.91; dP/P/dT = -6.7/2395 + 0.62/1284 = -0.23%/K; 28 C reference
    shield_mm=args.shield_mm, rho_Al=2700.0, n_nodes=args.nodes, rack_kW=125.0, rack_m3=1.6, enclosure_pack=1.3,   # GB200 NVL72-class rack; enclosure = 1.3 x rack volume

    Q_IT=10.0e6, overhead_frac=0.02,             # 10 MW IT + 2% pumps/controls/margin = 10.2 MW, all rejected as heat
    sigma=5.670374419e-8, eps=0.90, alpha=0.12, S=1361.0, IR=240.0, albedo=0.30, T_rad=340.0,
    R=6378.137, mu=398600.4418, J2=1.08262668e-3, R_view=6371.0,
    albedo_k={"LEO":0.35, "SSO":0.20, "GEO":0.35},  # orbit-average albedo weighting (approximation carried from v4/v5; stated)
    pv_eta=0.30, pv_kgm2=2.5, eta_rt=0.90,
    e_pack=args.epack, servers_kg_per_kW=args.servers, rad_kgm2=args.rad,
    n_lhp=3333, lhp_kg=3.5, pumped_loop_t=2.0, lhp_counted=bool(args.lhp),
    struct_frac=0.20,                            # 20% of subsystem subtotal (= 16.7% of total); one convention everywhere
    ground_capex_M=125e6, elec_price=0.07, PUE_ground=1.30, maint_frac=0.02, years=10, replace_launch=0.20,
    life_years=args.life, capex_amort_years=args.amort,   # v6.2: annualized comparison
    prices={"LEO":[1400,200], "SSO":[1400,200], "GEO":[3000,1000]},
    DoD={"LEO":0.25, "SSO_A":0.50, "SSO_B":0.50, "GEO":0.80},   # scenario assumptions, NOT validated life data
    P_hk_frac=0.02,                              # housekeeping load carried through eclipse under the curtailed policy
    cp_Al=900.0, T_freeze_NH3=195.4, rad_margin=args.rad_margin,
    pump=dict(m_dot_kg_s=211.0, rho_NH3=600.0, dP_kPa=150.0, eta_pump=0.60),   # single-phase NH3 reference: 10 MW / (cp*10 K); P = dP*Vdot/eta
)
P["transport_t"] = P["pumped_loop_t"] + (P["n_lhp"]*P["lhp_kg"]/1000 if P["lhp_counted"] else 0.0)
P_total = P["Q_IT"]*(1+P["overhead_frac"]); Q_rej = P_total*P["rad_margin"]   # radiator SIZING load; electrical load stays P_total
P_pump_kW = P["pump"]["dP_kPa"]*1e3*(P["pump"]["m_dot_kg_s"]/P["pump"]["rho_NH3"])/P["pump"]["eta_pump"]/1e3

# ---------------- orbit geometry ----------------
def orbit(h):
    a=P["R"]+h; n=m.sqrt(P["mu"]/a**3); T=2*m.pi/n/60; bcrit=m.asin(P["R"]/a); return a,n,T,bcrit
def ecl_frac(a,beta,bcrit):
    return 0.0 if beta>=bcrit else m.acos(m.sqrt(1-(P["R"]/a)**2)/m.cos(beta))/m.pi
def sso_dawn_dusk(h=600.0):
    """J2 sun-synchronous inclination; RAAN = sun RA + 90 deg (ascending node at 18:00 local time).
    Solar beta angle and eclipse fraction evaluated daily over one year."""
    a,n,T,bcrit=orbit(h); rate=2*m.pi/(365.2422*86400)
    inc=m.acos(-rate/(1.5*P["J2"]*n*(P["R"]/a)**2)); eps=m.radians(23.44)
    fmax=0; days=[]; sun=0.0; bmin=99
    for d in range(365):
        L=2*m.pi*d/365.2422; s=(m.cos(L), m.sin(L)*m.cos(eps), m.sin(L)*m.sin(eps))
        Om=m.atan2(s[1],s[0])+m.pi/2; nv=(m.sin(inc)*m.sin(Om), -m.sin(inc)*m.cos(Om), m.cos(inc))
        beta=m.asin(abs(sum(x*y for x,y in zip(s,nv)))); f=ecl_frac(a,beta,bcrit); bmin=min(bmin,beta)
        fmax=max(fmax,f); sun+=1-f
        if f>0: days.append(d)
    return dict(alt_km=h, inc_deg=m.degrees(inc), period_min=T, beta_crit_deg=m.degrees(bcrit), beta_min_deg=m.degrees(bmin),
                ecl_max_min=fmax*T, ecl_frac_max=fmax, eclipse_days=len(days), sun_fraction=sun/365,
                cycles_per_yr=len(days)*1440/T, season_days_from_vernal_equinox=[min(days),max(days)],
                note="eclipse season centres on one solstice; which one depends on the 06:00/18:00 choice of ascending node")
def leo_worst(h=400.0):
    a,n,T,bcrit=orbit(h); f=ecl_frac(a,0.0,bcrit)
    return dict(alt_km=h, period_min=T, ecl_max_min=f*T, ecl_frac_max=f, cycles_per_yr=1440/T*365.25,
                note="storage sized to the beta=0 worst-case eclipse (inclination-independent bound); eclipses occur every orbit")
def geo():
    return dict(alt_km=35786.0, period_min=1436.1, ecl_max_min=72.0, ecl_frac_max=72/1436.1, cycles_per_yr=90,
                note="72-min maximum eclipse at equinox; ~45-day seasons twice per year (~90 eclipses/yr)")
orb={"LEO":leo_worst(),"SSO":sso_dawn_dusk(),"GEO":geo()}

# ---------------- thermal ----------------
def thermal(name,h):
    F=(P["R_view"]/(P["R_view"]+h))**2; k=P["albedo_k"][name]
    q_env=P["eps"]*F*P["IR"]+P["alpha"]*P["albedo"]*P["S"]*F*k
    z=P["eps"]*P["sigma"]*P["T_rad"]**4; q2=2*z-q_env
    return dict(F=F, q_env_Wm2=q_env, T_sink_nadir_K=(q_env/(P["eps"]*P["sigma"]))**0.25,
                T_sink_whole_panel_K=(q_env/(2*P["eps"]*P["sigma"]))**0.25, q_double_Wm2=q2,
                q_deepspace_double_Wm2=2*z, area_planform_m2=Q_rej/q2, rad_mass_t=Q_rej/q2*P["rad_kgm2"]/1000)
th={n:thermal(n,orb[n]["alt_km"]) for n in orb}

# ---------------- scenarios ----------------
pv_ideal=P["S"]*P["pv_eta"]
elec_annual=P["Q_IT"]*P["PUE_ground"]/1e3*8760*P["elec_price"]; maint_annual=P["maint_frac"]*P["ground_capex_M"]
ground=P["ground_capex_M"]+P["years"]*(elec_annual+maint_annual)          # legacy v6.1 ten-year total ($229.7M), kept for reference only
def ground_annual_of(amort): return P["ground_capex_M"]/amort+elec_annual+maint_annual
ground_annual=ground_annual_of(P["capex_amort_years"])                      # v6.2 baseline: $12.5M + $7.97M + $2.5M = $23.0M/yr at 10-yr amortization
def pv_operating(orbname):
    """array equilibrium temperature and derated output (W/m2 while sunlit). Front: sun at normal incidence, emits at eps_front.
    Back: emits at eps_back and (conservatively) sees Earth with the same view factor as a nadir-facing radiator."""
    eta0=P["pv_eta"]
    if not P["pv_temp_model"]: return P["S"]*eta0, None, eta0
    F=th[orbname]["F"]; env=P["pv_eps_back"]*F*P["IR"]+P["pv_alpha_back"]*P["albedo"]*P["S"]*F*P["albedo_k"][orbname]
    T=320.0
    for _ in range(60):
        eta=eta0*(1+P["pv_gamma_per_K"]*(T-P["pv_Tref_K"]))
        T=((P["pv_alpha"]*P["S"]-eta*P["S"]+env)/((P["pv_eps_front"]+P["pv_eps_back"])*P["sigma"]))**0.25
    eta=eta0*(1+P["pv_gamma_per_K"]*(T-P["pv_Tref_K"])); return P["S"]*eta, T, eta
def shield_t():
    """10 mm Al-equivalent box around each node's compute enclosure; enclosure volume = IT kW / rack kW x rack m3 x packing"""
    n=max(1,int(P["n_nodes"])); V=(P["Q_IT"]/1e3/n)/P["rack_kW"]*P["rack_m3"]*P["enclosure_pack"]
    return n*6*V**(2/3)*P["rho_Al"]*P["shield_mm"]/1000/1000
def scenario(key, orbname, policy):
    pvq, T_pv, eta_pv = pv_operating(orbname)
    o=orb[orbname]; T=o["period_min"]; Tecl=o["ecl_max_min"]; Tsun=T-Tecl
    if policy=="curtail": P_ecl=P_total*P["P_hk_frac"]; duty=o["sun_fraction"]
    else: P_ecl=P_total; duty=1.0
    DoD=P["DoD"][key]
    E_ecl_kWh=P_ecl*Tecl/60/1e3; E_store=E_ecl_kWh/P["eta_rt"]
    M_batt=E_store*1000/(P["e_pack"]*DoD)/1000
    A_pv=(P_total*Tsun/60 + E_store*1e3)/(pvq*Tsun/60); M_pv=A_pv*P["pv_kgm2"]/1000
    P_recharge_kW=E_store/(Tsun/60)
    M_serv=P["servers_kg_per_kW"]*P["Q_IT"]/1e3/1000; M_rad=th[orbname]["rad_mass_t"]; M_tr=P["transport_t"]
    M_sh=shield_t()
    sub=M_serv+M_rad+M_pv+M_batt+M_tr+M_sh; M_tot=sub*(1+P["struct_frac"])
    econ=[]; L=P["life_years"]
    for price in P["prices"][orbname]:
        launch=(1+P["replace_launch"])*M_tot*1e3*price            # one deployment incl. the replacement/servicing allowance
        la=launch/L                                               # annualized over the operating life
        econ.append(dict(price=price, launch_M=launch/1e6, launch_annual_M=la/1e6, annual_budget_M=ground_annual/1e6,
                         launch_share_annual=la/ground_annual, residual_annual_M=(ground_annual-la)/1e6,
                         residual_annual_duty_M=(ground_annual*duty-la)/1e6,
                         launch_share_annual_life10=(launch/10)/ground_annual, residual_annual_life10_M=(ground_annual-launch/10)/1e6,
                         launch_share_annual_amort15=la/ground_annual_of(15.0), residual_annual_amort15_M=(ground_annual_of(15.0)-la)/1e6,
                         launch_over_budget=launch/ground, allowable_nonlaunch_M=(ground-launch)/1e6))   # legacy 10-yr-total fields (v6.1)
    ceiling=ground_annual*L/((1+P["replace_launch"])*M_tot*1e3)   # price at which annualized launch = annual budget
    ceiling_life10=ground_annual*10/((1+P["replace_launch"])*M_tot*1e3)
    ceiling_amort15=ground_annual_of(15.0)*L/((1+P["replace_launch"])*M_tot*1e3)
    return dict(key=key, orbit=orbname, policy=policy, ecl_load_MW=P_ecl/1e6, ecl_max_min=Tecl, sunlit_arc_min=Tsun, DoD=DoD,
                duty_fraction=duty, downtime_h_per_yr=(1-duty)*8760, E_eclipse_kWh=E_ecl_kWh, E_stored_kWh=E_store,
                battery_t=M_batt, pv_area_m2=A_pv, pv_t=M_pv, pv_recharge_kW=P_recharge_kW,
                pv_area_no_recharge_m2=P_total/pvq, pv_T_K=T_pv, pv_eta_operating=eta_pv, shield_t=M_sh, n_nodes=P["n_nodes"], servers_t=M_serv, radiator_t=M_rad,
                radiator_area_m2=th[orbname]["area_planform_m2"], transport_t=M_tr, subtotal_t=sub,
                structure_t=sub*P["struct_frac"], total_t=M_tot, kg_per_kW_IT=M_tot*1000/(P["Q_IT"]/1e3),
                fractions={k:v/M_tot for k,v in dict(servers=M_serv,radiator=M_rad,pv=M_pv,battery=M_batt,transport=M_tr,shield=M_sh,structure=sub*P["struct_frac"]).items()},
                launch_ceiling_per_kg=ceiling, launch_ceiling_duty_normalized_per_kg=ceiling*duty,
                launch_ceiling_per_kg_life10=ceiling_life10, launch_ceiling_duty_normalized_per_kg_life10=ceiling_life10*duty,
                launch_ceiling_per_kg_amort15=ceiling_amort15, launch_ceiling_per_kg_10yr_total_legacy=ground/((1+P["replace_launch"])*M_tot*1e3),
                economics=econ)
def run_all():
    return {"LEO":scenario("LEO","LEO","full"), "SSO_A":scenario("SSO_A","SSO","curtail"), "SSO_B":scenario("SSO_B","SSO","full"), "GEO":scenario("GEO","GEO","full")}
S=run_all()

# ---------------- transient: isolated radiator field during the SSO eclipse (SSO-A, compute off, loop bypassed) --------
def eclipse_transient(orbname="SSO", minutes=None):
    t=th[orbname]; o=orb[orbname]; minutes=minutes or o["ecl_max_min"]
    A=t["area_planform_m2"]; C=t["rad_mass_t"]*1000*P["cp_Al"]                    # lumped aluminium panel field, J/K
    q_ir=P["eps"]*t["F"]*P["IR"]                                                   # eclipse: Earth IR only, no albedo
    T=P["T_rad"]; dt=1.0; hist=[]
    for s in range(int(minutes*60)):
        q=2*P["eps"]*P["sigma"]*T**4-q_ir; T-=q*A/C*dt
        if s%60==0: hist.append(round(T,1))
    T_eq=(t["F"]*P["IR"]/(2*P["sigma"]))**0.25
    reheat_MJ=C*(P["T_rad"]-T)/1e6
    return dict(model="lumped aluminium radiator field, cp 900 J/kg/K, both faces radiating, Earth IR on nadir face, no fluid mass, no fin gradients",
                C_MJ_per_K=C/1e6, area_m2=A, T_start_K=P["T_rad"], T_end_K=T, minutes=minutes, T_eq_eclipse_K=T_eq,
                T_freeze_NH3_K=P["T_freeze_NH3"], margin_K=T-P["T_freeze_NH3"], reheat_MJ=reheat_MJ, reheat_min_at_full_load=reheat_MJ*1e6/P_total/60,
                housekeeping_heat_MJ=P_total*P["P_hk_frac"]*minutes*60/1e6, T_per_minute=hist,
                caveat="thin fin regions and fluid headers cool faster than the lumped average; a distributed model must demonstrate the margin")
trans=eclipse_transient()

# ---------------- sensitivities (regenerated from the same architecture) ----------------
def rerun(**over):
    saved={k:P[k] for k in over}; P.update(over)
    if "lhp_counted" in over or "pumped_loop_t" in over: P["transport_t"]=P["pumped_loop_t"]+(P["n_lhp"]*P["lhp_kg"]/1000 if P["lhp_counted"] else 0.0)
    for n in th: th[n]=thermal(n,orb[n]["alt_km"])
    out={k:v["total_t"] for k,v in run_all().items()}
    P.update(saved); P["transport_t"]=P["pumped_loop_t"]+(P["n_lhp"]*P["lhp_kg"]/1000 if P["lhp_counted"] else 0.0)
    for n in th: th[n]=thermal(n,orb[n]["alt_km"])
    return out
sens={
 "servers_kg_per_kW":{str(v):rerun(servers_kg_per_kW=v) for v in (2.5,5.0,12.8)},
 "rad_kgm2":{str(v):rerun(rad_kgm2=v) for v in (1.0,5.0,15.4)},
 "e_pack":{str(v):rerun(e_pack=v) for v in (150.0,190.0)},
 "transport_t":{"pumped loop only (2.0 t)":rerun(lhp_counted=False), "baseline":rerun(), "x2 (27.3 t)":rerun(pumped_loop_t=P["transport_t"]*2-P["n_lhp"]*P["lhp_kg"]/1000)},
 "DoD":{"LEO 50%":rerun(DoD={**P["DoD"],"LEO":0.50}), "SSO_B 25%":rerun(DoD={**P["DoD"],"SSO_B":0.25}), "GEO 50%":rerun(DoD={**P["DoD"],"GEO":0.50})},
 "advanced (LDR 1 kg/m2 + PV 1000 W/kg)":{"adv":rerun(rad_kgm2=1.0, pv_kgm2=pv_ideal/1000.0)},
}
# --- reviewer-requested extras (v6.1) ---
def coating_loss(orb,alpha_new):
    t=th[orb]; F=t["F"]; k=P["albedo_k"][orb]; z=P["eps"]*P["sigma"]*P["T_rad"]**4
    q0=2*z-(P["eps"]*F*P["IR"]+P["alpha"]*P["albedo"]*P["S"]*F*k); q1=2*z-(P["eps"]*F*P["IR"]+alpha_new*P["albedo"]*P["S"]*F*k); return 100*(1-q1/q0)
extras=dict(
 coating_alpha_0p25_net_loss_pct={o:coating_loss(o,0.25) for o in ("LEO","SSO")},
 direct_solar_bound_SSO=dict(absorbed_Wm2_planform=P["alpha"]*P["S"]*m.cos(m.radians(orb["SSO"]["beta_min_deg"])),
     area_increase_pct=100*(th["SSO"]["q_double_Wm2"]/(th["SSO"]["q_double_Wm2"]-P["alpha"]*P["S"]*m.cos(m.radians(orb["SSO"]["beta_min_deg"])))-1),
     note="geometric bound for a radial-normal double-sided panel at beta_min with alpha 0.12; the baseline assumes both faces edge-on to the Sun (no direct solar)"),
 loss_heat_worst_orbit_kW={k:(v["E_stored_kWh"]-v["E_eclipse_kWh"])/(orb[v["orbit"]]["period_min"]/60) for k,v in S.items()},
 battery_t_if_sqrt_split={k:v["E_eclipse_kWh"]/m.sqrt(P["eta_rt"])*1000/(P["e_pack"]*v["DoD"])/1000 for k,v in S.items()},
 capacity_convention="installed capacity = E_eclipse / eta_rt (all round-trip loss assigned to discharge; conservative)",
 matched_DoD=dict(SSO_B_at_25pct_t=rerun(DoD={**P["DoD"],"SSO_B":0.25})["SSO_B"], LEO_at_50pct_t=rerun(DoD={**P["DoD"],"LEO":0.50})["LEO"]),
 pump_power_kW=P_pump_kW, radiator_sizing_load_MW=Q_rej/1e6, nominal_heat_load_MW=P_total/1e6,
 heritage_radiator_t={k:v["radiator_area_m2"]*15.4/1000 for k,v in S.items()},
 kg_per_kW_PV_output={k:v["total_t"]*1000/(v["pv_area_m2"]*pv_ideal/1e3) for k,v in S.items()},
)
extras["matched_DoD"]["SSO_B_25_vs_LEO_25_saving_pct"]=100*(1-extras["matched_DoD"]["SSO_B_at_25pct_t"]/S["LEO"]["total_t"])
extras["matched_DoD"]["SSO_B_50_vs_LEO_50_saving_pct"]=100*(1-S["SSO_B"]["total_t"]/extras["matched_DoD"]["LEO_at_50pct_t"])
labels=dict(servers=f"{P['servers_kg_per_kW']:g} kg/kW", radiator=f"{P['rad_kgm2']:g} kg/m² planform", battery=f"{P['e_pack']:g} Wh/kg", transport=("LHPs + pumped loops" if P["lhp_counted"] else "pumped loops only"), structure=f"{100*P['struct_frac']:.0f}% of subsystems", sizing=f"{Q_rej/1e6:.2f} MW ({P_total/1e6:.1f} nominal + {100*(P['rad_margin']-1):.0f}%)")
base={k:v["total_t"] for k,v in S.items()}
sens_pct={cat:{val:{sc:100*(t[sc]/base[sc]-1) for sc in base} for val,t in d.items()} for cat,d in sens.items()}
adv=sens["advanced (LDR 1 kg/m2 + PV 1000 W/kg)"]["adv"]
adv_ceiling={k:ground_annual*P["life_years"]/((1+P["replace_launch"])*v*1e3) for k,v in adv.items()}
adv_ceiling_life10={k:ground_annual*10/((1+P["replace_launch"])*v*1e3) for k,v in adv.items()}
rad_ceiling={str(r):{k:ground_annual*P["life_years"]/((1+P["replace_launch"])*v*1e3) for k,v in sens["rad_kgm2"][str(r)].items()} for r in (1.0,5.0,15.4)}
rad_ceiling_life10={str(r):{k:ground_annual*10/((1+P["replace_launch"])*v*1e3) for k,v in sens["rad_kgm2"][str(r)].items()} for r in (1.0,5.0,15.4)}
T380=2*P["eps"]*P["sigma"]*380**4-th["LEO"]["q_env_Wm2"]

cost_basis=dict(life_years=P["life_years"], capex_amort_years=P["capex_amort_years"],
    annual_budget_M=ground_annual/1e6, annual_budget_items_M=dict(construction_amortized=P["ground_capex_M"]/P["capex_amort_years"]/1e6, electricity=elec_annual/1e6, maintenance=maint_annual/1e6),
    annual_budget_amort15_M=ground_annual_of(15.0)/1e6, annual_budget_amort10_M=ground_annual_of(10.0)/1e6,
    ten_year_total_legacy_M=ground/1e6,
    note="launch cost of ONE deployment = (1+replace_launch) x M x price; annualized = that / life_years; compared with the terrestrial ANNUAL budget = capex/capex_amort_years + electricity + maintenance. Over a 10-year horizon the 5-year baseline is equivalent to two deployments against 10 years of terrestrial budget.")
SHIELD_ARCH_MM=10.0
arch={str(n):rerun(n_nodes=n, shield_mm=SHIELD_ARCH_MM) for n in (1,81,360,1000)}
arch_shield_t={str(n):(lambda sv: (P.update(n_nodes=n, shield_mm=SHIELD_ARCH_MM), shield_t(), P.update(sv))[1])({"n_nodes":P["n_nodes"],"shield_mm":P["shield_mm"]}) for n in (1,81,360,1000)}
EOL_ETA=P["pv_eta"]*26.9/29.0   # AZUR 3G30C-Adv.: 29.0% BOL -> 26.9% at 5e14 e/cm2 (1 MeV equivalent), 28 C
eol=rerun(pv_eta=EOL_ETA)
pv_temps={k:dict(T_C=(v["pv_T_K"] or 0)-273.15, eta=v["pv_eta_operating"]) for k,v in S.items()}
arch_ceiling={nn:{k:ground_annual*P["life_years"]/((1+P["replace_launch"])*v*1e3) for k,v in d.items()} for nn,d in arch.items()}
res=dict(version="v6.3", architecture_totals_t=arch, architecture_shield_t=arch_shield_t, shield_arch_mm=SHIELD_ARCH_MM, eol_cell_totals_t=eol, eol_eta=EOL_ETA, pv_operating=pv_temps, architecture_ceiling_per_kg=arch_ceiling, extras=extras, labels=labels, generated=datetime.datetime.now().isoformat(timespec="seconds"),
         script_sha256=hashlib.sha256(open(__file__,"rb").read()).hexdigest(), params=P, P_total_W=P_total,
         ground_budget_M=ground/1e6, cost_basis=cost_basis, orbits=orb, thermal=th, scenarios=S, eclipse_transient_SSO_A=trans,
         sensitivity_totals_t=sens, sensitivity_pct=sens_pct, advanced_case_totals_t=adv, advanced_case_ceiling_per_kg=adv_ceiling,
         advanced_case_ceiling_per_kg_life10=adv_ceiling_life10, rad_density_ceiling_per_kg=rad_ceiling, rad_density_ceiling_per_kg_life10=rad_ceiling_life10,
         area_reduction_340_to_380K_pct=100*(1-th["LEO"]["q_double_Wm2"]/T380),
         savings_vs_LEO_pct={k:100*(1-S[k]["total_t"]/S["LEO"]["total_t"]) for k in ("SSO_A","SSO_B","GEO")})
json.dump(res, open(args.out,"w"), indent=1, default=float)

# ---------------- summary ----------------
print(f"v6.3 | PV temp model {P['pv_temp_model']} | nodes {P['n_nodes']} | shield {P['shield_mm']:g} mm Al -> {shield_t():.1f} t")
for k,v in S.items(): print(f"  {k:6s} PV at {(v['pv_T_K'] or 0)-273.15:5.1f} C, eta {100*v['pv_eta_operating']:.2f}%")
print('shield t by nodes:', {k:round(v,1) for k,v in arch_shield_t.items()}); print('EOL totals:', {k:round(v,1) for k,v in eol.items()})
print('architecture totals t:', {n:{k:round(x,1) for k,x in d.items()} for n,d in arch.items()})
print('architecture ceilings $/kg:', {n:{k:round(x) for k,x in d.items()} for n,d in arch_ceiling.items()})
print(f"v6.2 | life {P['life_years']:g} yr | capex amortized over {P['capex_amort_years']:g} yr | annual budget ${ground_annual/1e6:.2f}M/yr (construction {P['ground_capex_M']/P['capex_amort_years']/1e6:.2f} + electricity {elec_annual/1e6:.2f} + maintenance {maint_annual/1e6:.2f}); 15-yr amortization ${ground_annual_of(15)/1e6:.2f}M/yr")
print(f"v6 | servers {P['servers_kg_per_kW']} kg/kW | radiator {P['rad_kgm2']} kg/m2 planform | LHPs counted {P['lhp_counted']} (transport {P['transport_t']:.2f} t) | pack {P['e_pack']} Wh/kg | P_total {P_total/1e6:.2f} MW | ground budget ${ground/1e6:.1f}M")
o=orb["SSO"]; print(f"SSO 600 km: i={o['inc_deg']:.2f} deg, T={o['period_min']:.2f} min, beta_min {o['beta_min_deg']:.1f} < beta_crit {o['beta_crit_deg']:.1f}, max eclipse {o['ecl_max_min']:.2f} min, {o['eclipse_days']} days (d{o['season_days_from_vernal_equinox'][0]}-{o['season_days_from_vernal_equinox'][1]} after vernal equinox), sunlit {o['sun_fraction']*100:.2f}%, {o['cycles_per_yr']:.0f} cycles/yr")
print(f"LEO 400 km: T={orb['LEO']['period_min']:.1f} min, worst eclipse {orb['LEO']['ecl_max_min']:.1f} min ({orb['LEO']['ecl_frac_max']*100:.1f}%), {orb['LEO']['cycles_per_yr']:.0f} cycles/yr")
hdr=f"{'':7s}{'sinkK':>6s}{'q':>6s}{'Arad':>6s}{'rad':>6s}{'Apv':>7s}{'PV':>6s}{'rechg':>7s}{'batt':>6s}{'serv':>5s}{'tr':>5s}{'str':>6s}{'TOTAL':>7s}{'kg/kW':>6s}{'duty':>6s}{'ceil':>6s}{'c*d':>6s}"
print(hdr)
for k,s in S.items():
    t=th[s["orbit"]]; print(f"{k:7s}{t['T_sink_nadir_K']:6.1f}{t['q_double_Wm2']:6.0f}{s['radiator_area_m2']:6.0f}{s['radiator_t']:6.1f}{s['pv_area_m2']:7.0f}{s['pv_t']:6.1f}{s['pv_recharge_kW']:7.0f}{s['battery_t']:6.1f}{s['servers_t']:5.0f}{s['transport_t']:5.1f}{s['structure_t']:6.1f}{s['total_t']:7.1f}{s['kg_per_kW_IT']:6.1f}{s['duty_fraction']:6.3f}{s['launch_ceiling_per_kg']:6.0f}{s['launch_ceiling_duty_normalized_per_kg']:6.0f}")
print("fractions LEO:", {k:f"{v*100:.1f}%" for k,v in S["LEO"]["fractions"].items()})
print("savings vs LEO:", {k:f"{v:.1f}%" for k,v in res["savings_vs_LEO_pct"].items()}, "| SSO_B/SSO_A", f"{S['SSO_B']['total_t']/S['SSO_A']['total_t']:.3f}", "| GEO/SSO_B", f"{S['GEO']['total_t']/S['SSO_B']['total_t']:.3f}", "GEO/SSO_A", f"{S['GEO']['total_t']/S['SSO_A']['total_t']:.3f}")
for k in S:
    for e in S[k]["economics"]: print(f"  {k:6s} @ ${e['price']:>4}/kg: one deployment ${e['launch_M']:6.1f}M -> ${e['launch_annual_M']:6.2f}M/yr = {100*e['launch_share_annual']:5.1f}% of ${e['annual_budget_M']:.2f}M/yr; residual ${e['residual_annual_M']:6.2f}M/yr (duty-normalized ${e['residual_annual_duty_M']:6.2f}); 10-yr life {100*e['launch_share_annual_life10']:.1f}%; 15-yr amort {100*e['launch_share_annual_amort15']:.1f}%  [legacy 10-yr total: {e['launch_over_budget']:.2f}x]")
    print(f"  {k:6s} ceiling $/kg: {S[k]['launch_ceiling_per_kg']:.0f} (duty-norm {S[k]['launch_ceiling_duty_normalized_per_kg']:.0f}); 10-yr life {S[k]['launch_ceiling_per_kg_life10']:.0f}; 15-yr amort {S[k]['launch_ceiling_per_kg_amort15']:.0f}")
print("SSO-A downtime h/yr:", f"{S['SSO_A']['downtime_h_per_yr']:.0f}")
print("transient SSO-A:", {k:(round(v,1) if isinstance(v,float) else v) for k,v in trans.items() if k not in ('model','caveat','T_per_minute')})
print("  T per minute:", trans["T_per_minute"])
print("sensitivity (% of total):")
for cat,sp in sens_pct.items(): print(f"  {cat}: "+" | ".join(f"{val}: "+"/".join(f"{sc} {pc:+.0f}%" for sc,pc in d.items()) for val,d in sp.items()))
print("advanced totals t:", {k:round(v,1) for k,v in adv.items()}, "ceilings $/kg (5-yr):", {k:round(v) for k,v in adv_ceiling.items()}, "(10-yr):", {k:round(v) for k,v in adv_ceiling_life10.items()})
print("radiator-density ceilings $/kg (5-yr):", {r:{k:round(v) for k,v in d.items()} for r,d in rad_ceiling.items()})
print(f"area reduction 340->380 K: {res['area_reduction_340_to_380K_pct']:.1f}%")
print("extras:", {k:(round(v,2) if isinstance(v,float) else v) for k,v in extras.items() if k in ("coating_alpha_0p25_net_loss_pct","loss_heat_worst_orbit_kW","matched_DoD","pump_power_kW","radiator_sizing_load_MW","heritage_radiator_t","kg_per_kW_PV_output")}); print("direct solar bound:", {k:(round(v,1) if isinstance(v,float) else v) for k,v in extras["direct_solar_bound_SSO"].items() if k!="note"})
print("wrote", args.out, "| script sha256", res["script_sha256"][:16])
