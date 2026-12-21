import numpy as np
import pandas as pd
from scipy.interpolate import interp1d


params = {
    "m_fahrzeug": 1560.0,
    "lambda_rot": 1.06,
    "c_w": 0.31,
    "A_stirn": 2.17,
    "rho_luft": 1.204,
    "f_roll": 0.011,
    "g": 9.81,
    "eta_antrieb": 0.87,
    "eta_rekup": 0.72,

    "P_basis": 280.0,
    "T_komfort_min": 18.0,
    "T_komfort_max": 23.0,
    "k_heiz": 90.0,
    "k_kuehl": 120.0,
    "P_klima_max": 1700.0,
    "P_tms": 200.0,
    "T_tms_schwelle": 30.0,

    "n_seriell": 96,
    "n_parallel": 2,
    "C_zelle_Ah": 78.0,
    "R0_25C": 0.085,
    "R1_25C": 0.045,
    "C1": 1500.0,
    "T_ref_K": 298.15,
    "E_act_R": 1800.0,

    "soh_start": 100.0,
    "k_fec": 0.098,
}

soc_stuetzstellen = [0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 95, 100]
u_zelle_stuetz    = [3.30, 3.48, 3.56, 3.62, 3.67, 3.73, 3.80, 3.88, 3.97, 4.07, 4.13, 4.18]
ocv_interp = interp1d(soc_stuetzstellen, u_zelle_stuetz, kind="cubic", fill_value="extrapolate")


def calc_ocv(soc_prozent: float) -> float:
    return params["n_seriell"] * float(ocv_interp(soc_prozent))


class SoHContainer:
    def __init__(self, soh_init: float = 100.0, k_fec: float = 0.098):
        self.soh_init = soh_init
        self.soh_aktuell = soh_init
        self.k_fec = k_fec
        self.fec_gesamt = 0.0
        self.ladungsdurchsatz_Ah = 0.0

    def update_schritt(self, i_bat_A: float, dt_sec: float, c_pack_nenn_As: float) -> float:
        if np.isfinite(i_bat_A) and np.isfinite(dt_sec) and dt_sec > 0 and c_pack_nenn_As > 0:
            dq_As = abs(i_bat_A) * dt_sec
            d_fec = dq_As / (2.0 * c_pack_nenn_As)
            d_c_loss = self.k_fec * d_fec

            self.ladungsdurchsatz_Ah += dq_As / 3600.0
            self.fec_gesamt += d_fec
            self.soh_aktuell = max(0.0, self.soh_aktuell - d_c_loss)

        return self.soh_aktuell


def calc_nebenverbraucher(df_daten: pd.DataFrame, p: dict):
    n_steps = len(df_daten)
    p_basis = np.full(n_steps, p.get("P_basis", 280.0))

    if "UDS_AMBIENT_AIR_TEMPERATURE" in df_daten.columns:
        t_amb = df_daten["UDS_AMBIENT_AIR_TEMPERATURE"].values
    else:
        t_amb = np.full(n_steps, 20.0)

    if "UDS_HV_BATTERY_TEMPERATURE" in df_daten.columns:
        t_bat = df_daten["UDS_HV_BATTERY_TEMPERATURE"].values
    else:
        t_bat = np.full(n_steps, 20.0)

    t_min = p.get("T_komfort_min", 18.0)
    t_max = p.get("T_komfort_max", 23.0)

    p_klima = np.where(
        t_amb < t_min,
        (t_min - t_amb) * p.get("k_heiz", 90.0),
        np.where(
            t_amb > t_max,
            (t_amb - t_max) * p.get("k_kuehl", 120.0),
            0.0
        )
    )
    p_klima = np.clip(p_klima, 0.0, p.get("P_klima_max", 1700.0))
    p_tms = np.where(t_bat > p.get("T_tms_schwelle", 30.0), p.get("P_tms", 200.0), 0.0)

    return p_basis, p_klima, p_tms


def simuliere_fahrt(df_fahrt, p, soh_container=None, strategie=None):
    df_sim = df_fahrt.copy()

    if soh_container is None:
        soh_init_val = df_sim["UDS_HV_BATTERY_SOH_MESS"].iloc[0] if "UDS_HV_BATTERY_SOH_MESS" in df_sim.columns else p.get("soh_start", 100.0)
        soh_container = SoHContainer(soh_init=soh_init_val, k_fec=p.get("k_fec", 0.098))

    v_kmh = df_sim["UDS_CURRENT_SPEED"].values
    v = v_kmh / 3.6
    dt = df_sim["dt"].values

    a = np.zeros_like(v)
    a[1:] = np.where(dt[1:] > 0, (v[1:] - v[:-1]) / dt[1:], 0.0)

    F_roll = np.where(v > 0.1, p["m_fahrzeug"] * p["g"] * p["f_roll"], 0.0)
    F_luft = 0.5 * p["rho_luft"] * p["c_w"] * p["A_stirn"] * (v ** 2)
    F_beschl = p["m_fahrzeug"] * p["lambda_rot"] * a
    P_rad = (F_roll + F_luft + F_beschl) * v

    P_antrieb_roh = np.where(
        P_rad >= 0,
        P_rad / p["eta_antrieb"],
        P_rad * p["eta_rekup"]
    )

    p_basis_roh, p_klima_roh, p_tms_roh = calc_nebenverbraucher(df_sim, p)

    n_steps = len(df_sim)
    T_bat_C = df_sim["UDS_HV_BATTERY_TEMPERATURE"].values if "UDS_HV_BATTERY_TEMPERATURE" in df_sim.columns else np.full(n_steps, 20.0)
    T_amb_C = df_sim["UDS_AMBIENT_AIR_TEMPERATURE"].values if "UDS_AMBIENT_AIR_TEMPERATURE" in df_sim.columns else np.full(n_steps, 20.0)

    soc_start = df_sim["UDS_HV_BATTERY_STATE_OF_CHARGE_SOC"].iloc[0]
    C_pack_nenn_Ah = p["C_zelle_Ah"] * p["n_parallel"]
    C_pack_nenn_As = C_pack_nenn_Ah * 3600.0

    soc_sim = np.zeros(n_steps)
    u_bat_sim = np.zeros(n_steps)
    i_bat_sim = np.zeros(n_steps)
    soh_sim = np.zeros(n_steps)
    fec_sim = np.zeros(n_steps)
    c_eff_Ah_sim = np.zeros(n_steps)

    p_antrieb_eff = np.zeros(n_steps)
    p_basis_eff   = np.zeros(n_steps)
    p_klima_eff   = np.zeros(n_steps)
    p_tms_eff     = np.zeros(n_steps)
    P_bat_el      = np.zeros(n_steps)

    u_rc = 0.0
    soc_sim[0] = soc_start
    soh_sim[0] = soh_container.soh_aktuell
    fec_sim[0] = soh_container.fec_gesamt
    c_eff_Ah_sim[0] = C_pack_nenn_Ah * (soh_container.soh_aktuell / 100.0)

    for k in range(n_steps - 1):
        pb_k = p_basis_roh[k]
        pk_k = p_klima_roh[k]
        pt_k = p_tms_roh[k]
        pa_k = P_antrieb_roh[k + 1]

        if strategie is not None:
            zustand = {
                "soc": soc_sim[k],
                "soh": soh_sim[k],
                "fec": fec_sim[k],
                "t_amb": T_amb_C[k],
                "t_bat": T_bat_C[k],
                "u_letzte": u_bat_sim[k - 1] if k else calc_ocv(soc_start),
                "dt": dt[k + 1],
                "v_kmh": v_kmh[k + 1],
                "p_antrieb_roh": pa_k,
                "p_basis_roh": pb_k,
                "p_klima_roh": pk_k,
                "p_tms_roh": pt_k,
            }
            pb_k, pk_k, pt_k, pa_k = strategie(zustand)

        p_basis_eff[k]   = pb_k
        p_klima_eff[k]   = pk_k
        p_tms_eff[k]     = pt_k
        p_antrieb_eff[k] = pa_k
        P_bat_el[k]      = pa_k + pb_k + pk_k + pt_k

        T_K = T_bat_C[k] + 273.15
        if not np.isfinite(T_K):
            T_K = p["T_ref_K"]

        temp_faktor = np.exp(p["E_act_R"] * (1.0 / T_K - 1.0 / p["T_ref_K"]))
        R0 = p["R0_25C"] * temp_faktor
        R1 = p["R1_25C"] * temp_faktor

        u_ocv = calc_ocv(soc_sim[k])
        u_eff = u_ocv - u_rc
        P = P_bat_el[k]

        if np.isfinite(P):
            diskriminante = max(0.0, u_eff**2 - 4 * R0 * P)
            i_entlade = (u_eff - np.sqrt(diskriminante)) / (2 * R0)
        else:
            i_entlade = 0.0

        u_bat_sim[k] = u_eff - R0 * i_entlade
        i_bat_sim[k] = -i_entlade

        delta_t = dt[k + 1]

        aktueller_soh = soh_container.update_schritt(i_entlade, delta_t, C_pack_nenn_As)
        soh_sim[k + 1] = aktueller_soh
        fec_sim[k + 1] = soh_container.fec_gesamt

        C_pack_eff_Ah = C_pack_nenn_Ah * (aktueller_soh / 100.0)
        C_pack_eff_As = C_pack_eff_Ah * 3600.0
        c_eff_Ah_sim[k + 1] = C_pack_eff_Ah

        soc_sim[k + 1] = soc_sim[k] - (i_entlade * delta_t / C_pack_eff_As) * 100.0

        tau = R1 * p["C1"]
        if tau > 0 and delta_t > 0:
            u_rc = u_rc * np.exp(-delta_t / tau) + R1 * (1.0 - np.exp(-delta_t / tau)) * i_entlade

    df_sim["P_antrieb_kW"] = p_antrieb_eff / 1000.0
    df_sim["P_basis_kW"] = p_basis_eff / 1000.0
    df_sim["P_klima_kW"] = p_klima_eff / 1000.0
    df_sim["P_tms_kW"] = p_tms_eff / 1000.0
    df_sim["P_bat_sim_kW"] = P_bat_el / 1000.0
    df_sim["P_bat_mess_kW"] = -(df_sim["UDS_HV_BATTERY_VOLTAGE"] * df_sim["UDS_HV_BATTERY_CURRENT"]) / 1000.0

    df_sim["U_bat_sim"] = u_bat_sim
    df_sim["I_bat_sim"] = i_bat_sim
    df_sim["SOC_sim"] = soc_sim

    df_sim["SOH_sim"] = soh_sim
    df_sim["FEC_kumuliert"] = fec_sim
    df_sim["C_pack_eff_Ah"] = c_eff_Ah_sim

    df_sim["C_rate_mess"] = df_sim["UDS_HV_BATTERY_CURRENT"] / C_pack_nenn_Ah
    df_sim["C_rate_sim"] = df_sim["I_bat_sim"] / c_eff_Ah_sim

    return df_sim

