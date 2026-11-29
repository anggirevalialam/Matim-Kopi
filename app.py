import html, json, os, urllib.parse
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from zoneinfo import ZoneInfo
import numpy as np
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="MATIM Coffee", page_icon="☕", layout="centered", initial_sidebar_state="collapsed")

# ------------------------------------------------------------------ konstanta
LAT, LON = -6.8837749, 107.7737657
TEMPLATE_XLSX = "SPK_MATIM_Coffee_AHP_TOPSIS.xlsx"  # taruh file Excel ini sejajar dengan app.py
ADDRESS = "Dusun Haur Kuning, RT.04/RW.08, Nanggerang, Kec. Sukasari, Kabupaten Sumedang, Jawa Barat 45366."
CRITERIA = {
    "K1": ("Cuaca & Curah Hujan", "benefit"),
    "K2": ("Biaya Operasional & Tenaga Kerja (HPP)", "cost"),
    "K3": ("Lama Waktu Pengeringan", "cost"),
    "K4": ("Kesesuaian Mutu & Permintaan Pembeli", "benefit"),
}
ALTS = ["Natural", "Honey", "Full Wash"]
DEFAULT_AHP = np.array([[1, .5, 2, 4], [2, 1, 3, 5], [.5, 1/3, 1, 3], [.25, .2, 1/3, 1]], float)
PAGES = ["Dashboard", "Analisis Cuaca", "Input Batch Kopi", "Analisis Keputusan", "Buyer & Tempo", "Hasil & Riwayat", "Pengaturan"]
AHP_PAIRS = [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)]
AHP_CELLS = {"01": "D7", "02": "E7", "03": "F7", "12": "E8", "13": "F8", "23": "F9"}  # sel input matriks AHP di Excel
TX_FILE = "matim_buyers.json"
APPROVALS = ["Belum disetujui", "Disetujui Pak Asep", "Ditolak / perlu revisi"]
MONTHS = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober", "November", "Desember"]


def today():
    return datetime.now(ZoneInfo("Asia/Jakarta")).date()


def num(x, nd=0):
    s = f"{float(x):,.{nd}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


# ------------------------------------------------------------------ data
def db():
    try:
        from supabase import create_client
        return create_client(st.secrets["SUPABASE_URL"], st.secrets["SUPABASE_KEY"])
    except Exception:
        return None


def read_local():
    try:
        with open("matim_local_data.json", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def write_local(data):
    with open("matim_local_data.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, default=str, indent=2)


def records():
    client = db()
    if client:
        try:
            return client.table("batches").select("*").order("created_at", desc=True).execute().data or [], "Supabase online"
        except Exception as e:
            st.warning(f"Supabase belum dapat diakses: {e}")
    return read_local(), "Lokal (uji coba)"


def save(row):
    client = db()
    if client:
        client.table("batches").insert(row).execute()
        return "Batch tersimpan di Supabase."
    data = read_local()
    data.insert(0, row)
    write_local(data)
    return "Tersimpan lokal untuk uji coba. Hubungkan Supabase agar permanen di cloud."


def update_batch(row, patch):
    client = db()
    if client and row.get("id") is not None:
        client.table("batches").update(patch).eq("id", row["id"]).execute()
        return
    data = read_local()
    for r in data:
        if r.get("created_at") == row.get("created_at"):
            r.update(patch)
    write_local(data)


# ------------------------------------------------------------------ transaksi buyer (tempo)
def tx_records():
    client = db()
    if client:
        try:
            return client.table("buyer_transactions").select("*").order("created_at", desc=True).execute().data or [], "Supabase online"
        except Exception:
            pass
    try:
        with open(TX_FILE, encoding="utf-8") as f:
            return json.load(f), "Lokal (uji coba)"
    except Exception:
        return [], "Lokal (uji coba)"


def _tx_write_local(data):
    with open(TX_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, default=str, indent=2)


def tx_save(row):
    client = db()
    if client:
        try:
            client.table("buyer_transactions").insert(row).execute(); return
        except Exception:
            pass
    data, _ = tx_records(); data.insert(0, row); _tx_write_local(data)


def tx_update(row, patch):
    client = db()
    if client and row.get("id") is not None:
        try:
            client.table("buyer_transactions").update(patch).eq("id", row["id"]).execute(); return
        except Exception:
            pass
    data, _ = tx_records()
    for r in data:
        if r.get("kode") == row.get("kode"):
            r.update(patch)
    _tx_write_local(data)


def tx_due(x):
    try:
        return date.fromisoformat(str(x.get("due_date"))[:10])
    except Exception:
        return None


def tx_sisa(x):
    return max(float(x.get("amount") or 0) - float(x.get("paid") or 0), 0)


def tx_status(x):
    if tx_sisa(x) <= 0: return "Lunas"
    d = tx_due(x)
    if d and d < today(): return "Terlambat"
    return "Dibayar sebagian" if float(x.get("paid") or 0) > 0 else "Belum lunas"


def wa_link(x):
    n = "".join(ch for ch in str(x.get("wa") or "") if ch.isdigit())
    if not n: return None
    n = "62" + n[1:] if n.startswith("0") else n
    msg = (f"Halo {x.get('buyer')}, mengingatkan pembayaran transaksi {x.get('kode')} sebesar Rp {num(tx_sisa(x))}, "
           f"jatuh tempo {x.get('due_date')}. Terima kasih. - MATIM Coffee")
    return f"https://wa.me/{n}?text={urllib.parse.quote(msg)}"


# ------------------------------------------------------------------ AHP, TOPSIS
def ahp(M):
    vals, vecs = np.linalg.eig(M)
    i = np.argmax(vals.real)
    w = np.abs(vecs[:, i].real); w /= w.sum()
    lm = float(vals[i].real)
    ci = (lm - 4) / 3
    ri = .90
    return w, lm, ci, ri, ci / ri


def topsis(df, w):
    x = df.to_numpy(dtype=float)
    norm = np.sqrt((x * x).sum(axis=0)); norm[norm == 0] = 1
    v = (x / norm) * w
    ideal_p, ideal_n = [], []
    for j, k in enumerate(CRITERIA):
        if CRITERIA[k][1] == "benefit":
            ideal_p.append(v[:, j].max()); ideal_n.append(v[:, j].min())
        else:
            ideal_p.append(v[:, j].min()); ideal_n.append(v[:, j].max())
    dp = np.sqrt(((v - np.array(ideal_p)) ** 2).sum(axis=1))
    dn = np.sqrt(((v - np.array(ideal_n)) ** 2).sum(axis=1))
    ci = np.divide(dn, dp + dn, out=np.zeros_like(dn), where=(dp + dn) != 0)
    out = pd.DataFrame({"Alternatif": df.index, "Ci": ci, "D+": dp, "D-": dn}).sort_values("Ci", ascending=False).reset_index(drop=True)
    out.insert(0, "Ranking", range(1, len(out) + 1))
    return out


W0 = ahp(DEFAULT_AHP)[0]


def scores_df(r):
    try:
        df = pd.DataFrame([[r["scores"][a][k] for k in CRITERIA] for a in ALTS], index=ALTS, columns=list(CRITERIA))
    except Exception:
        return None
    return df if (not df.isna().any().any() and df.isin([1, 2, 3, 4, 5]).all().all()) else None


# ------------------------------------------------------------------ cuaca
@st.cache_data(ttl=1800)
def weather():
    params = {
        "latitude": LAT, "longitude": LON, "timezone": "Asia/Jakarta", "forecast_days": 7,
        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m,wind_direction_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum",
    }
    r = requests.get("https://api.open-meteo.com/v1/forecast", params=params, timeout=15)
    r.raise_for_status()
    return r.json()


def weather_name(code):
    if code == 0: return "Cerah"
    if code in (1, 2): return "Cerah berawan"
    if code == 3: return "Berawan"
    if code in (45, 48): return "Berkabut"
    if code in (51, 53, 55, 61, 63, 65, 80, 81, 82): return "Hujan"
    if code in (95, 96, 99): return "Badai petir"
    return "Bervariasi"


def weather_alerts(w):
    c, d = w["current"], w["daily"]
    prob = d["precipitation_probability_max"][0] or 0
    rain, wind, hum = c["precipitation"] or 0, c["wind_speed_10m"], c["relative_humidity_2m"]
    out = []
    if rain > 0 or prob >= 50:
        out.append(("critical", "Tunda penjemuran dan aktivitas luar ruangan",
                    f"Peluang hujan {num(prob)}% dan curah hujan saat ini {num(rain, 1)} mm.",
                    "Pindahkan cherry dan kopi yang dikeringkan ke area terlindung."))
    if wind >= 30:
        out.append(("high", "Amankan area penjemuran",
                    f"Angin {num(wind, 1)} km/jam.", "Pastikan terpal dan rak penjemuran terikat kuat."))
    if hum >= 80:
        out.append(("high", "Sesuaikan jadwal penjemuran",
                    f"Kelembapan saat ini {num(hum)}%.", "Pantau kelembapan dan gunakan area pengeringan terlindung."))
    if not out:
        out.append(("normal", "Aktivitas normal", "Tidak ada pemicu cuaca dari ambang aplikasi.", "Lanjutkan jadwal penjemuran seperti biasa."))
    return out


# ------------------------------------------------------------------ ekspor Excel & CSV buyer
def build_excel(tpl, rows, src, tx=None):
    """Isi workbook SPK dari data aplikasi. Rumus asli Excel tetap utuh dan dihitung ulang saat file dibuka."""
    import openpyxl
    wb = openpyxl.load_workbook(BytesIO(tpl))
    res = src.get("result") or {}
    approved = res.get("approval") == APPROVALS[1]
    code = src.get("batch_code", "")

    ws = wb["AHP"]  # bobot AHP (segitiga atas matriks)
    for key, cell in AHP_CELLS.items():
        if key in (res.get("ahp") or {}):
            ws[cell] = res["ahp"][key]

    ws = wb["PENILAIAN ALTERNATIF"]  # skor + status + alasan
    sc = src.get("scores") or {}
    for a, alt in enumerate(ALTS):
        for k, col in zip(CRITERIA, "CDEF"):
            if alt in sc:
                ws[f"{col}{13 + a}"] = sc[alt][k]
        ws[f"G{13 + a}"] = "Penilaian Pak Asep" if approved else "SIMULASI (belum disetujui Pak Asep)"
        if approved:
            for ki in range(4):
                ws[f"D{20 + a * 4 + ki}"] = f"Dinilai Pak Asep melalui aplikasi MATIM Coffee (batch {code})"

    d = wb["DATA DBMS"]  # tabel T1-T5 (maksimal 6 batch terbaru, sesuai rentang rumus di template)
    batches = list(reversed(rows[:6]))
    for i in range(6):
        r2, r1, r3, r4, r5 = 32 + i, 43 + i, 54 + i, 66 + i, 77 + i
        if i < len(batches):
            b = batches[i]
            ops = b.get("operations") or {}
            cost, wt, rm, q, pr = (ops.get(x) or {} for x in ("cost", "weather", "raw_material", "quality", "process"))
            by, rs = b.get("buyer") or {}, b.get("result") or {}
            method = rs.get("final") or rs.get("best") or None
            status = "Data nyata" if b.get("validation_status") == "Data aktual" else "SIMULASI"
            try:
                start = datetime.strptime(str(b.get("date"))[:10], "%Y-%m-%d")
            except Exception:
                start = None
            end = start + timedelta(days=float(pr.get("drying_days") or 0)) if start else None
            d[f"A{r2}"], d[f"B{r2}"], d[f"C{r2}"] = b.get("batch_code"), method, rm.get("weight_kg")
            d[f"D{r2}"] = float(cost.get("water") or 0) + float(cost.get("energy") or 0) + float(cost.get("other") or 0)
            d[f"E{r2}"], d[f"H{r2}"] = cost.get("labor"), status
            d[f"C{r1}"], d[f"D{r1}"], d[f"E{r1}"], d[f"F{r1}"], d[f"G{r1}"], d[f"H{r1}"] = start, wt.get("condition"), wt.get("rainfall"), wt.get("humidity"), wt.get("temperature"), status
            d[f"C{r3}"], d[f"D{r3}"], d[f"F{r3}"] = start, end, status
            d[f"C{r4}"], d[f"D{r4}"], d[f"F{r4}"] = q.get("moisture"), q.get("defect"), status
            note = " | ".join(x for x in [f"Kode buyer: {by['code']}" if by.get("code") else "", b.get("note") or ""] if x)
            d[f"C{r5}"], d[f"D{r5}"], d[f"E{r5}"], d[f"F{r5}"] = by.get("name"), by.get("fit"), note, status
        else:
            for ref in (f"A{r2}", f"B{r2}", f"C{r2}", f"D{r2}", f"E{r2}", f"H{r2}", f"C{r1}", f"D{r1}", f"E{r1}", f"F{r1}", f"G{r1}", f"H{r1}",
                        f"C{r3}", f"D{r3}", f"F{r3}", f"C{r4}", f"D{r4}", f"F{r4}", f"C{r5}", f"D{r5}", f"E{r5}", f"F{r5}"):
                d[ref] = None

    ws = wb["DASHBOARD"]  # keputusan akhir Pak Asep
    from openpyxl.styles import Font
    ws["A26"] = "KEPUTUSAN AKHIR PAK ASEP (dari aplikasi)"; ws["A26"].font = Font(bold=True)
    for n, (lab, val) in enumerate([("Batch sumber", code), ("Metode keputusan akhir", res.get("final") or res.get("best") or "—"),
                                    ("Rekomendasi sistem (TOPSIS)", res.get("best") or "—"), ("Status persetujuan", res.get("approval", APPROVALS[0])),
                                    ("Diekspor pada", today().strftime("%d-%m-%Y"))]):
        ws[f"A{27 + n}"], ws[f"D{27 + n}"] = lab, val
    if tx:  # sheet transaksi buyer (tempo)
        from openpyxl.styles import Font
        if "BUYER_TEMPO" in wb.sheetnames: del wb["BUYER_TEMPO"]
        bt = wb.create_sheet("BUYER_TEMPO")
        bt.append(["Kode transaksi", "Buyer", "No. WhatsApp", "Kode batch", "Berat (kg)", "Tanggal transaksi", "Tempo (hari)", "Jatuh tempo", "Total (Rp)", "Dibayar (Rp)", "Sisa (Rp)", "Status", "Catatan"])
        for c in bt[1]: c.font = Font(bold=True)
        for n, x in enumerate(tx, start=2):
            bt.append([x.get("kode"), x.get("buyer"), x.get("wa"), x.get("batch_code"), x.get("kg"), x.get("trx_date"), x.get("tempo_days"), x.get("due_date"),
                       x.get("amount"), x.get("paid"), f"=I{n}-J{n}", tx_status(x), x.get("note")])
        for col, wd in zip("ABCDEFGHIJKLM", [20, 22, 16, 12, 10, 16, 12, 14, 14, 14, 14, 16, 30]): bt.column_dimensions[col].width = wd
    wb.calculation.fullCalcOnLoad = True
    out = BytesIO(); wb.save(out)
    return out.getvalue()


def buyer_csv(rows):
    data = []
    for r in rows:
        by, rs, cost, rm = r.get("buyer") or {}, r.get("result") or {}, (r.get("operations") or {}).get("cost") or {}, (r.get("operations") or {}).get("raw_material") or {}
        data.append({"Kode batch": r.get("batch_code"), "Tanggal": r.get("date"), "Nama buyer": by.get("name", ""), "Kode pembayaran / pesanan buyer": by.get("code", ""),
                     "Kesesuaian mutu (1-5)": by.get("fit", ""), "Berat cherry (kg)": rm.get("weight_kg", ""), "Total biaya (Rp)": cost.get("total", ""),
                     "Metode keputusan akhir": rs.get("final") or rs.get("best") or "", "Status persetujuan": rs.get("approval", ""), "Status data": r.get("validation_status", "")})
    return pd.DataFrame(data).to_csv(index=False).encode("utf-8-sig")


# ------------------------------------------------------------------ gaya
CSS = """
@import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;700&family=Fraunces:opsz,wght@9..144,500;600;700&display=swap');
html, body, .stApp, [class*="st-"] { font-family: 'DM Sans', system-ui, sans-serif; }
.stApp { background:#faf7f1; color:#2b1d14; }
header[data-testid="stHeader"], [data-testid="stToolbar"], [data-testid="stSidebar"],
[data-testid="stSidebarCollapsedControl"], [data-testid="collapsedControl"], footer { display:none !important; }
.block-container { max-width:860px; padding:0 1rem 3rem !important; }
h1,h2,h3 { font-family:'Fraunces',Georgia,serif !important; color:#2b1d14 !important; letter-spacing:-.01em; }

/* bar atas + navigasi pill */
.st-key-topbar { background:#3b2a1e; border-radius:0 0 20px 20px; padding:20px 18px 12px; margin:0 -1rem 18px; }
.brand { font-family:'Fraunces',serif; color:#fff; font-weight:700; font-size:1rem; letter-spacing:.02em; }
.tag { color:#d9cbb9; font-size:.8rem; margin:2px 0 12px; }
.st-key-topbar div[role="radiogroup"] { gap:8px; flex-wrap:nowrap; overflow-x:auto; padding-bottom:6px; }
.st-key-topbar div[role="radiogroup"] label { border-radius:999px; padding:8px 16px; margin:0; white-space:nowrap; cursor:pointer; }
.st-key-topbar div[role="radiogroup"] label > div:first-child { display:none; }
.st-key-topbar div[role="radiogroup"] label p { color:#f3e9dc; font-size:.85rem; font-weight:500; margin:0; }
.st-key-topbar div[role="radiogroup"] label:has(input:checked) { background:#4f6a4a; }

/* kartu */
div[class*="st-key-card-"], [data-testid="stForm"] { background:#fff; border:1px solid #e6ded0 !important; border-radius:18px; padding:18px 18px 12px; margin-bottom:14px; }
.metaline { display:flex; justify-content:space-between; color:#6b5d52; font-size:.8rem; padding:4px 0 10px; border-bottom:1px solid #e6ded0; margin-bottom:14px; }
.eyebrow { letter-spacing:.14em; font-size:.72rem; color:#6b5d52; margin-top:6px; }
.ptitle { font-family:'Fraunces',serif; font-weight:700; font-size:1.9rem; line-height:1.15; color:#2b1d14; margin:2px 0 4px; }
.psub { color:#6b5d52; font-size:.88rem; margin-bottom:14px; }
.addr { background:#efe6d8; border-radius:12px; padding:12px 14px; font-size:.82rem; color:#4a3a2e; margin-bottom:14px; }
.ct { font-family:'Fraunces',serif; font-weight:600; font-size:1.2rem; color:#2b1d14; }
.cs { font-size:.74rem; color:#6b5d52; margin:2px 0 6px; }
.badge { display:inline-block; font-size:.7rem; font-weight:700; letter-spacing:.06em; padding:4px 12px; border-radius:999px; margin:4px 0 8px; }
.badge.ok { background:#e3ebdc; color:#3f5a3a; }
.badge.sim { background:#f6ddd4; color:#a2452c; }
.grid2 { display:grid; grid-template-columns:1fr 1fr; gap:12px; margin:8px 0 12px; }
.stat { background:#fff; border:1px solid #e6ded0; border-radius:16px; padding:16px; }
.stat .tl, .tile .tl { font-size:.76rem; color:#6b5d52; }
.stat .tv { font-weight:700; font-size:1.5rem; color:#3f5a3a; margin-top:6px; }
.tile { background:#f6ede2; border-radius:14px; padding:14px; }
.tile .tv { font-weight:700; font-size:1.3rem; color:#2b1d14; margin-top:4px; }
.box { border-radius:12px; padding:12px 14px; font-size:.86rem; margin:8px 0; }
.box.alert-critical { background:#fdeee8; border:1px solid #f1cdbf; }
.box.alert-high { background:#fff6e8; border:1px solid #f1dfbf; }
.box.alert-normal { background:#eef3e8; border:1px solid #d5e0c9; }
.box .lvl { font-size:.68rem; font-weight:700; letter-spacing:.06em; text-transform:uppercase; color:#6b5d52; }
.box b { display:block; margin:2px 0; }
.box .act { color:#3f5a3a; font-weight:600; margin-top:4px; }
.empty { border:1.5px dashed #d9cfbe; background:#fdfbf6; border-radius:14px; padding:16px; font-size:.86rem; color:#6b5d52; margin:8px 0; }
.rec { border-left:3px solid #4f6a4a; background:#f6f2ea; padding:10px 14px; font-size:.86rem; margin:8px 0; color:#4a3a2e; }
.rt { width:100%; border-collapse:collapse; font-size:.86rem; margin-top:6px; }
.rt th { background:#f1e6d6; text-align:left; padding:10px; color:#4a3a2e; }
.rt td { padding:10px; border-top:1px solid #eee5d6; }
.bar { background:#efe6d8; border-radius:8px; height:10px; margin-top:4px; }
.bar i { display:block; height:10px; border-radius:8px; background:#b0623f; }
.foot { border-left:4px solid #c8923a; background:#faefd9; border-radius:8px; padding:12px 14px; font-size:.8rem; color:#4a3a2e; margin-top:6px; }
.sec { font-family:'Fraunces',serif; font-weight:600; font-size:1.05rem; margin:14px 0 6px; color:#2b1d14; }
.sec span { color:#4f6a4a; margin-right:6px; }

/* input & tombol */
[data-baseweb="input"], [data-baseweb="base-input"], [data-baseweb="select"] > div, textarea { border-radius:12px !important; background:#fff !important; }
[data-testid^="stBaseButton"] { border-radius:999px; border:0; background:#ece4d8; color:#3b2a1e; font-weight:500; padding:.4rem 1.1rem; }
[data-testid="stBaseButton-primary"], [data-testid="stBaseButton-primaryFormSubmit"] { background:#4f6a4a; color:#fff; }
[data-testid="stDataFrame"] { border-radius:12px; overflow:hidden; }
"""
st.markdown(f"<style>{CSS}</style>", unsafe_allow_html=True)


def E(x): return html.escape(str(x))
def H(s): st.markdown(s, unsafe_allow_html=True)
def card(name): return st.container(key=f"card-{name}")


def head(eyebrow, title, sub=""):
    H(f'<div class="eyebrow">{E(eyebrow)}</div><div class="ptitle">{E(title)}</div><div class="psub">{E(sub)}</div>')


def ctitle(title, sub="", badge=None):
    b = f'<span class="badge {badge[0]}">{E(badge[1])}</span>' if badge else ""
    H(f'<div class="ct">{E(title)}</div>' + (f'<div class="cs">{E(sub)}</div>' if sub else "") + b)


def grid(items, cls):
    H('<div class="grid2">' + "".join(f'<div class="{cls}"><div class="tl">{E(l)}</div><div class="tv">{E(v)}</div></div>' for l, v in items) + "</div>")


def alert_box(level, title, detail, action):
    H(f'<div class="box alert-{level}"><div class="lvl">{E(level)}</div><b>{E(title)}</b><div>{E(detail)}</div><div class="act">{E(action)}</div></div>')


def empty(text): H(f'<div class="empty">{E(text)}</div>')
def sec(n, t): H(f'<div class="sec"><span>{E(n)}</span>{E(t)}</div>')


def go(p):
    st.session_state["page"] = p


# ------------------------------------------------------------------ kerangka
with st.container(key="topbar"):
    H('<div class="brand">MATIM COFFEE</div><div class="tag">Smart Post-Harvest Decision Support System</div>')
    page = st.radio("Navigasi", PAGES, horizontal=True, key="page", label_visibility="collapsed")

rows, storage = records()
t = today()
H(f'<div class="metaline"><span>MATIM Coffee · Sukasari, Sumedang, Jawa Barat</span><span>{t.day} {MONTHS[t.month-1]} {t.year}</span></div>')


# ------------------------------------------------------------------ halaman
def page_dashboard():
    head("PUSAT OPERASIONAL", "Selamat Datang di MATIM Coffee", "Pantau kondisi pengolahan kopi dan tentukan metode pascapanen dengan lebih terstruktur.")
    H(f'<div class="addr">{E(ADDRESS)}</div>')
    kg = sum(float(((r.get("operations") or {}).get("raw_material") or {}).get("weight_kg") or 0) for r in rows)
    last = rows[0] if rows else None
    last_best = ((last or {}).get("result") or {}).get("best", "—")
    grid([("Total Batch yang Tercatat", num(len(rows))), ("Total Berat Cherry (kg)", num(kg, 1) if rows else "0"),
          ("Batch yang Sedang Diproses", num(sum(r.get("status") == "Diproses" for r in rows))), ("Rekomendasi Terakhir", last_best)], "stat")

    try:
        w = weather()
    except Exception:
        w = None

    with card("alert"):
        ctitle("Peringatan dan Rekomendasi Operasional Cuaca", "Tindakan operasional berdasarkan Open-Meteo; bukan peringkat alternatif AHP–TOPSIS.",
               ("ok", "DATA AKTUAL · OPEN-METEO") if w else None)
        if w:
            for a in weather_alerts(w): alert_box(*a)
        else:
            empty("Data cuaca belum dapat diambil. Coba muat ulang beberapa saat lagi.")

    ranking, res, simulated = None, None, True
    if last:
        res = last.get("result") or {}
        if res.get("ranking"):
            ranking = res["ranking"]
        else:
            df = scores_df(last)
            if df is not None:
                ranking = json.loads(topsis(df, W0).to_json(orient="records"))
        simulated = "simulasi" in str(last.get("validation_status", "")).lower()

    with card("rank"):
        ctitle("Peringkat Alternatif Metode Pascapanen", "Hasil AHP–TOPSIS batch terpilih; tampil hanya jika persyaratan perhitungan terpenuhi.",
               ("sim", "DATA SIMULASI") if (ranking and simulated) else None)
        if ranking:
            body = "".join(f"<tr><td>#{int(x['Ranking'])}</td><td>{E(x['Alternatif'])}</td><td>{num(x['Ci'], 4)}</td></tr>" for x in ranking)
            H(f'<table class="rt"><tr><th>Ranking</th><th>Alternatif</th><th>Nilai preferensi (Ci)</th></tr>{body}</table>')
        else:
            empty("Belum ada hasil peringkat. Simpan batch di Input Batch Kopi dan lengkapi 12 skor alternatif (bilangan bulat 1–5) serta enam perbandingan berpasangan AHP.")

    with card("final"):
        ctitle("Rekomendasi Akhir Pak Asep")
        if ranking:
            best = ranking[0]
            final = (res or {}).get("final", best["Alternatif"])
            H(f'<div class="rec">Alternatif terbaik sistem: {E(best["Alternatif"])}</div>'
              f'<div class="rec">Nilai preferensi: {num(best["Ci"], 4)}</div>'
              f'<div class="rec">Alasan: nilai preferensi TOPSIS tertinggi dari {len(ranking)} alternatif pada batch {E(last.get("batch_code"))}.</div>'
              f'<div class="rec">Metode keputusan akhir: {E(final)}</div>'
              f'<div class="rec">Status persetujuan: {E((res or {}).get("approval", "Belum disetujui"))}</div>')
        else:
            H('<div class="rec">Alternatif terbaik: belum tersedia.</div><div class="rec">Nilai preferensi: —</div>'
              '<div class="rec">Alasan: data batch, AHP, atau 12 skor belum memenuhi syarat.</div><div class="rec">Status persetujuan: belum disetujui.</div>')
        st.button("Tinjau rekomendasi dan persetujuan", on_click=go, args=("Hasil & Riwayat",), key="b_review")

    with card("weather"):
        ctitle("Kondisi cuaca", "", ("ok", "DATA AKTUAL · API ESTIMASI WILAYAH") if w else None)
        if w:
            c, d = w["current"], w["daily"]
            grid([("Kondisi", weather_name(c["weather_code"])), ("Suhu", f"{num(c['temperature_2m'], 1)} °C"),
                  ("Kelembapan", f"{num(c['relative_humidity_2m'])} %"), ("Curah hujan", f"{num(c['precipitation'], 1)} mm"),
                  ("Peluang hujan", f"{num(d['precipitation_probability_max'][0] or 0)} %"), ("Angin", f"{num(c['wind_speed_10m'], 1)} km/jam")], "tile")
        else:
            empty("Data cuaca belum tersedia.")
        st.button("Lihat grafik cuaca", on_click=go, args=("Analisis Cuaca",), key="b_chart")

    decided = [r for r in rows if (r.get("result") or {}).get("approval") == APPROVALS[1]]
    with card("dist"):
        ctitle("Distribusi keputusan akhir Pak Asep")
        if decided:
            counts = {a: sum((r["result"].get("final") or r["result"].get("best")) == a for r in decided) for a in ALTS}
            mx = max(counts.values()) or 1
            H("".join(f'<div style="margin:8px 0;font-size:.86rem">{E(a)} · {n} keputusan<div class="bar"><i style="width:{n/mx*100:.0f}%"></i></div></div>' for a, n in counts.items()))
        else:
            empty("Belum ada keputusan tersimpan.")

    with card("latest"):
        ctitle("Keputusan terbaru")
        if decided:
            r = decided[0]
            st.write(f"Batch {r.get('batch_code')} · {r['result'].get('final') or r['result'].get('best')} · {r.get('date')}")
        else:
            st.write("Belum ada keputusan tersimpan.")
        st.button("Buka Keputusan yang Diambil", on_click=go, args=("Hasil & Riwayat",), key="b_open")

    txs, _ = tx_records()
    due_soon = sorted([x for x in txs if tx_sisa(x) > 0 and tx_due(x) and (tx_due(x) - today()).days <= 7], key=lambda x: tx_due(x))
    with card("tempo"):
        ctitle("Pengingat pembayaran buyer", "Tagihan tempo yang terlambat atau jatuh tempo dalam 7 hari.")
        if due_soon:
            for x in due_soon[:3]:
                late = tx_due(x) < today()
                alert_box("critical" if late else "high", f"{x.get('buyer')} · {x.get('kode')}",
                          f"Sisa Rp {num(tx_sisa(x))} · jatuh tempo {x.get('due_date')}" + (" (terlambat)" if late else ""), "Kirim pengingat lewat tombol WhatsApp di menu Buyer & Tempo.")
        else:
            st.write("Tidak ada tagihan buyer yang mendekati jatuh tempo.")
        st.button("Buka Buyer & Tempo", on_click=go, args=("Buyer & Tempo",), key="b_tempo")

    with card("warn"):
        ctitle("Peringatan operasional batch")
        msgs = []
        if last:
            ops = last.get("operations") or {}
            if float((ops.get("quality") or {}).get("defect") or 0) > 5: msgs.append(f"Defect {num(ops['quality']['defect'], 1)}% melebihi target ≤ 5%.")
            rk = ops.get("risk") or {}
            if (rk.get("score") or 0) >= 4 or "Tinggi" in [rk.get("rot"), rk.get("fermentation"), rk.get("weather"), rk.get("drying")]: msgs.append("Ada risiko kerusakan tinggi pada batch terbaru.")
            if (ops.get("weather") or {}).get("forecast_rain") == "Ya": msgs.append("Prakiraan hujan tercatat pada batch terbaru.")
        if msgs:
            for m in msgs: alert_box("high", "Perlu perhatian", m, "Tinjau batch di Hasil & Riwayat.")
        else:
            st.write("Belum ada peringatan dari data batch yang terisi.")

    H('<div class="foot">Cuaca membantu tindakan operasional; AHP–TOPSIS membandingkan metode. Keputusan akhir tetap di tangan Pak Asep.</div>')


def page_weather():
    head("ANALISIS CUACA", "Cuaca Lokasi Pengolahan", "Dusun Haur Kuning, Nanggerang, Sukasari, Sumedang · Open-Meteo")
    try:
        w = weather()
    except Exception as e:
        empty(f"Gagal mengambil cuaca: {e}")
        return
    c, d = w["current"], w["daily"]
    with card("wnow"):
        ctitle("Kondisi saat ini", "", ("ok", "DATA API · ESTIMASI WILAYAH"))
        grid([("Kondisi", weather_name(c["weather_code"])), ("Suhu", f"{num(c['temperature_2m'], 1)} °C"),
              ("Terasa seperti", f"{num(c['apparent_temperature'], 1)} °C"), ("Kelembapan", f"{num(c['relative_humidity_2m'])} %"),
              ("Angin", f"{num(c['wind_speed_10m'], 1)} km/jam"), ("Arah angin", f"{num(c['wind_direction_10m'])}°"),
              ("Curah hujan", f"{num(c['precipitation'], 1)} mm"), ("Peluang hujan", f"{num(d['precipitation_probability_max'][0] or 0)} %")], "tile")
        st.caption(f"Waktu data: {c['time']} WIB · diperbarui otomatis tiap 30 menit. Bukan sensor kebun.")
    with card("wfc"):
        ctitle("Prakiraan 7 hari")
        df = pd.DataFrame({"Tanggal": d["time"], "Suhu maks (°C)": d["temperature_2m_max"], "Suhu min (°C)": d["temperature_2m_min"],
                           "Peluang hujan (%)": d["precipitation_probability_max"], "Hujan (mm)": d["precipitation_sum"]})
        st.bar_chart(df.set_index("Tanggal")[["Peluang hujan (%)"]], color="#b0623f")
        st.dataframe(df, width="stretch", hide_index=True)
    with card("wrule"):
        ctitle("Aturan peringatan")
        st.caption("Hujan aktif atau peluang ≥ 50%; angin ≥ 30 km/jam; kelembapan ≥ 80%. Bila tidak ada pemicu, aktivitas normal.")
        for a in weather_alerts(w): alert_box(*a)


def page_input():
    head("INPUT DATA", "Input Batch Kopi", "Enam kelompok berikut adalah data operasional, bukan enam kriteria TOPSIS.")
    with st.form("batch"):
        sec("", "Identitas batch")
        a, b = st.columns(2); code = a.text_input("Kode batch *"); received = b.date_input("Tanggal penerimaan", today())
        note = st.text_area("Catatan pengelola")
        sec("01", "Kondisi Cuaca")
        a, b, c = st.columns(3); wc = a.selectbox("Kondisi cuaca", ["Cerah", "Berawan", "Mendung", "Hujan"]); temp = b.number_input("Suhu (°C)", 0., 60., 25.); hum = c.number_input("Kelembapan (%)", 0., 100., 75.)
        a, b = st.columns(2); rain = a.number_input("Curah hujan (mm)", 0., 500., 0.); forecast = b.selectbox("Prakiraan hujan", ["Tidak", "Ya"])
        sec("02", "Kondisi Bahan Baku")
        a, b, c = st.columns(3); ripe = a.selectbox("Kematangan cherry", ["Belum merata", "Matang merata", "Terlalu matang"]); kg = b.number_input("Berat cherry (kg) *", .1, 100000., 10.); muc = c.selectbox("Mucilage", ["Baik", "Perlu evaluasi"])
        a, b = st.columns(2); uniform = a.selectbox("Keseragaman", ["Seragam", "Campuran"]); physical = b.text_input("Kondisi fisik buah")
        sec("03", "Kualitas Hasil Pengolahan")
        a, b = st.columns(2); moisture = a.number_input("Kadar air (%)", 0., 100., 0.); defect = b.number_input("Defect (%)", 0., 100., 0.)
        a, b = st.columns(2); cupping = a.text_input("Hasil cupping"); flavor = b.text_input("Profil cita rasa")
        sec("04", "Risiko Kerusakan")
        a, b = st.columns(2); rot = a.selectbox("Risiko pembusukan", ["Rendah", "Sedang", "Tinggi"]); ferment = b.selectbox("Risiko fermentasi", ["Rendah", "Sedang", "Tinggi"])
        a, b = st.columns(2); wrisk = a.selectbox("Risiko gangguan cuaca", ["Rendah", "Sedang", "Tinggi"]); dryrisk = b.selectbox("Risiko kegagalan pengeringan", ["Rendah", "Sedang", "Tinggi"])
        risk = st.slider("Skor risiko (1–5)", 1, 5, 3)
        sec("05", "Biaya Operasional")
        a, b = st.columns(2); labor = a.number_input("Tenaga kerja (Rp)", 0, 1_000_000_000, 0, 1000); water = b.number_input("Air (Rp)", 0, 1_000_000_000, 0, 1000)
        a, b = st.columns(2); energy = a.number_input("Energi (Rp)", 0, 1_000_000_000, 0, 1000); other = b.number_input("Biaya lain (Rp)", 0, 1_000_000_000, 0, 1000)
        sec("06", "Waktu dan Tahapan Proses")
        a, b, c = st.columns(3); fermh = a.number_input("Fermentasi (jam)", 0., 10000., 0.); dryd = b.number_input("Pengeringan (hari)", 0., 365., 0.); washh = c.number_input("Pencucian (jam)", 0., 10000., 0.)
        a, b = st.columns(2); hull = a.number_input("Hulling (jam)", 0., 10000., 0.); sortt = b.number_input("Sortasi (jam)", 0., 10000., 0.)
        sec("07", "Data Buyer")
        a, b = st.columns(2); buyer_name = a.text_input("Nama buyer"); buyer_code = b.text_input("Kode transaksi buyer (opsional)")
        buyer_fit = st.select_slider("Kesesuaian mutu dengan permintaan buyer (1–5)", [1, 2, 3, 4, 5], value=3)
        actual = st.checkbox("Data ini adalah data aktual (bukan simulasi)")
        sec("", "Skor alternatif TOPSIS (1–5)")
        st.caption("Skor diisi berdasarkan penilaian yang disepakati dengan Pak Asep. Belum otomatis diturunkan dari data operasional.")
        scores = {}
        for alt in ALTS:
            st.markdown(f"**{alt}**"); cols = st.columns(4)
            scores[alt] = {k: cols[i].select_slider(f"{k}", [1, 2, 3, 4, 5], value=3, key=f"{alt}{k}") for i, k in enumerate(CRITERIA)}
        submit = st.form_submit_button("Simpan Data Batch", type="primary", width="stretch")
    if submit:
        if not code.strip():
            st.error("Kode batch wajib diisi.")
        else:
            total = labor + water + energy + other
            row = {"batch_code": code.strip(), "date": str(received), "note": note, "status": "Diproses",
                   "created_at": datetime.now(timezone.utc).isoformat(), "validation_status": "Data aktual" if actual else "Simulasi / belum divalidasi",
                   "buyer": {"name": buyer_name.strip(), "code": buyer_code.strip(), "fit": buyer_fit},
                   "operations": {"weather": {"condition": wc, "temperature": temp, "humidity": hum, "rainfall": rain, "forecast_rain": forecast},
                                  "raw_material": {"ripeness": ripe, "weight_kg": kg, "mucilage": muc, "uniformity": uniform, "physical": physical},
                                  "quality": {"moisture": moisture, "defect": defect, "cupping": cupping, "flavor": flavor},
                                  "risk": {"rot": rot, "fermentation": ferment, "weather": wrisk, "drying": dryrisk, "score": risk},
                                  "cost": {"labor": labor, "water": water, "energy": energy, "other": other, "total": total, "per_kg": total / kg},
                                  "process": {"fermentation_hours": fermh, "drying_days": dryd, "washing_hours": washh, "hulling_hours": hull, "sorting_hours": sortt}},
                   "scores": scores}
            try:
                st.success(save(row))
            except Exception as e:
                st.error(f"Gagal menyimpan batch: {e}")


def apply_excel(data):
    """Baca angka AHP dan skor dari Excel yang diunggah, lalu terapkan ke aplikasi."""
    try:
        import openpyxl
        wb = openpyxl.load_workbook(BytesIO(data), data_only=True)
        for key, cell in AHP_CELLS.items():
            v = wb["AHP"][cell].value
            if isinstance(v, (int, float)): st.session_state[f"m{key}"] = float(min(9, max(.111, v)))
        sc = [[wb["PENILAIAN ALTERNATIF"][f"{c}{13 + i}"].value for c in "CDEF"] for i in range(3)]
        if all(isinstance(x, (int, float)) for r_ in sc for x in r_): st.session_state["excel_scores"] = sc
        st.session_state["excel_msg"] = "Angka dari Excel diterapkan. Pilih sumber skor 'Dari Excel (diunggah)' lalu hitung."
    except Exception as e:
        st.session_state["excel_msg"] = f"Excel tidak dapat dibaca: {e}"


def page_decision():
    head("ANALISIS KEPUTUSAN", "Analisis Keputusan AHP–TOPSIS", "AHP menentukan bobot empat kriteria. TOPSIS menghitung peringkat tiga alternatif.")
    keys = list(CRITERIA)
    with card("xl"):
        ctitle("Ambil angka dari Excel", "Ubah angka di Excel (sel kuning), unggah di sini, dan angkanya ikut berubah di web.")
        up = st.file_uploader("Unggah SPK_MATIM_Coffee_AHP_TOPSIS.xlsx", type="xlsx", key="xl_up")
        if up: st.button("Terapkan angka dari Excel", on_click=apply_excel, args=(up.getvalue(),), key="xl_apply")
        if st.session_state.get("excel_msg"): st.info(st.session_state.pop("excel_msg"))
    with card("ahp"):
        ctitle("Matriks perbandingan AHP")
        M = DEFAULT_AHP.copy()
        cols = st.columns(3)
        for n, (i, j) in enumerate([(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)]):
            val = cols[n % 3].number_input(f"{keys[i]} vs {keys[j]}", .111, 9., float(M[i, j]), .1, key=f"m{i}{j}")
            M[i, j] = val; M[j, i] = 1 / val
        w, lm, ci, ri, cr = ahp(M)
        st.dataframe(pd.DataFrame({"Kode": keys, "Kriteria": [v[0] for v in CRITERIA.values()], "Jenis": [v[1].upper() for v in CRITERIA.values()], "Bobot": w}),
                     width="stretch", hide_index=True)
        grid([("λ maks", f"{lm:.4f}"), ("CI", f"{ci:.4f}"), ("RI", f"{ri:.2f}"), ("CR", f"{cr:.4f} · " + ("Konsisten" if cr <= .1 else "Perlu revisi"))], "tile")
        if cr > .1:
            st.error("CR > 0,10. Perbaiki matriks AHP sebelum menghitung ranking.")

    sources = [("Simulasi contoh", None)]
    if st.session_state.get("excel_scores"): sources.append(("Dari Excel (diunggah)", "excel"))
    sources += [(f"{r['batch_code']} · {r.get('date')}", r) for r in rows]
    with card("alt"):
        ctitle("Penilaian alternatif")
        labels = [x[0] for x in sources]
        selected = st.selectbox("Sumber skor", labels)
        src = sources[labels.index(selected)][1]
        if src is None:
            initial = pd.DataFrame([[2, 2, 5, 4], [3, 3, 4, 4], [4, 4, 2, 3]], index=ALTS, columns=keys)
        elif src == "excel":
            initial = pd.DataFrame(st.session_state["excel_scores"], index=ALTS, columns=keys)
        else:
            initial = scores_df(src)
            if initial is None:
                initial = pd.DataFrame(np.nan, index=ALTS, columns=keys)
        edited = st.data_editor(initial, width="stretch", key=f"ed_{selected}",
                                column_config={k: st.column_config.NumberColumn(k, min_value=1, max_value=5, step=1, required=True) for k in keys})
        if st.button("Hitung Peringkat Alternatif", type="primary"):
            if cr > .1:
                st.error("Ranking tidak dihitung karena AHP belum konsisten.")
            elif edited.isna().any().any() or not edited.isin([1, 2, 3, 4, 5]).all().all():
                st.error("Lengkapi semua skor dengan angka 1–5.")
            else:
                result = topsis(edited, w)
                st.session_state["ranking"] = json.loads(result.to_json(orient="records"))
                st.session_state["score_source"] = selected
                st.session_state["weights"] = [float(x) for x in w]
                st.session_state["cr"] = float(cr)
                st.session_state["scores_used"] = {alt: {k: int(edited.loc[alt, k]) for k in keys} for alt in ALTS}
                st.session_state["ahp_used"] = {f"{i}{j}": float(M[i, j]) for i, j in AHP_PAIRS}

    if st.session_state.get("ranking") and st.session_state.get("score_source") == selected:
        ranking = st.session_state["ranking"]
        with card("res"):
            is_sim = not isinstance(src, dict) or "simulasi" in str(src.get("validation_status", "")).lower()
            ctitle("Peringkat alternatif", "", ("sim", "DATA SIMULASI") if is_sim else None)
            body = "".join(f"<tr><td>#{x['Ranking']}</td><td>{E(x['Alternatif'])}</td><td>{num(x['Ci'], 4)}</td><td>{num(x['D+'], 4)}</td><td>{num(x['D-'], 4)}</td></tr>" for x in ranking)
            H(f'<table class="rt"><tr><th>Ranking</th><th>Alternatif</th><th>Ci</th><th>D+</th><th>D−</th></tr>{body}</table>')
            st.success(f"Alternatif peringkat pertama: {ranking[0]['Alternatif']}")
            st.caption("Hasil berdasarkan skor yang dimasukkan. Data simulasi wajib divalidasi bersama Pak Asep.")
            if rows:
                tl = [f"{r['batch_code']} · {r.get('date')}" for r in rows]
                default = rows.index(src) if isinstance(src, dict) else 0
                target = st.selectbox("Simpan ke batch", tl, index=default)
                st.caption("Skor dan matriks AHP yang tampil di sini ikut disimpan ke batch, sehingga Excel yang diunduh berisi angka yang sama.")
                if st.button("Simpan sebagai rekomendasi batch"):
                    update_batch(rows[tl.index(target)], {"scores": st.session_state["scores_used"],
                                 "result": {"best": ranking[0]["Alternatif"], "ci": ranking[0]["Ci"], "ranking": ranking, "weights": st.session_state["weights"],
                                            "cr": st.session_state["cr"], "final": ranking[0]["Alternatif"], "approval": APPROVALS[0], "ahp": st.session_state["ahp_used"]}})
                    st.success("Rekomendasi, skor, dan matriks AHP tersimpan. Buka Hasil & Riwayat untuk persetujuan Pak Asep.")
            else:
                st.caption("Simpan minimal satu batch di Input Batch Kopi untuk menyimpan rekomendasi.")


def page_buyer():
    head("BUYER & TEMPO", "Catatan Buyer dan Pembayaran Tempo", "Catat siapa pembelinya, berapa tagihannya, dan kapan jatuh tempo, jadi tidak perlu mencari di WhatsApp.")
    txs, store = tx_records()
    open_tx = [x for x in txs if tx_sisa(x) > 0]
    grid([("Total piutang (Rp)", num(sum(tx_sisa(x) for x in open_tx))), ("Transaksi belum lunas", num(len(open_tx))),
          ("Jatuh tempo ≤ 7 hari", num(sum(1 for x in open_tx if tx_due(x) and 0 <= (tx_due(x) - today()).days <= 7))),
          ("Terlambat", num(sum(1 for x in open_tx if tx_status(x) == "Terlambat")))], "stat")
    with card("txform"):
        ctitle("Tambah transaksi buyer")
        known = sorted({x.get("buyer") for x in txs if x.get("buyer")})
        if known: st.caption("Buyer tersimpan: " + ", ".join(known))
        with st.form("tx", clear_on_submit=True):
            a, b = st.columns(2); buyer = a.text_input("Nama buyer *"); wa = b.text_input("No. WhatsApp buyer", placeholder="0812xxxxxxx")
            a, b = st.columns(2)
            kode = a.text_input("Kode transaksi", value=f"TRX-{today():%Y%m%d}-{len(txs) + 1:02d}")
            batch = b.selectbox("Kode batch terkait", ["—"] + [r["batch_code"] for r in rows])
            a, b, c = st.columns(3); kg = a.number_input("Berat (kg)", 0., 100000., 0.); amount = b.number_input("Total tagihan (Rp) *", 0, 10_000_000_000, 0, 10000); tempo = c.number_input("Tempo (hari)", 0, 365, 30)
            trx_date = st.date_input("Tanggal transaksi", today())
            note = st.text_input("Catatan (mis. kesepakatan harga, permintaan buyer)")
            ok = st.form_submit_button("Simpan transaksi", type="primary", width="stretch")
        if ok:
            if not buyer.strip() or amount <= 0:
                st.error("Nama buyer dan total tagihan wajib diisi.")
            elif any(x.get("kode") == kode.strip() for x in txs):
                st.error("Kode transaksi sudah dipakai. Ganti kodenya.")
            else:
                tx_save({"kode": kode.strip(), "buyer": buyer.strip(), "wa": wa.strip(), "batch_code": None if batch == "—" else batch, "kg": kg,
                         "amount": amount, "paid": 0, "tempo_days": tempo, "trx_date": str(trx_date), "due_date": str(trx_date + timedelta(days=int(tempo))),
                         "note": note, "created_at": datetime.now(timezone.utc).isoformat()})
                st.success("Transaksi tersimpan."); st.rerun()
    if not txs:
        empty("Belum ada transaksi buyer.")
    else:
        st.download_button("Unduh semua transaksi buyer (CSV)", pd.DataFrame([{**x, "status": tx_status(x), "sisa": tx_sisa(x)} for x in txs]).drop(columns=["id"], errors="ignore").to_csv(index=False).encode("utf-8-sig"),
                           file_name=f"transaksi_buyer_{today():%Y%m%d}.csv", mime="text/csv")
        order = {"Terlambat": 0, "Belum lunas": 1, "Dibayar sebagian": 1, "Lunas": 2}
        for i, x in enumerate(sorted(txs, key=lambda x: (order[tx_status(x)], str(x.get("due_date"))))):
            stt = tx_status(x)
            with card(f"tx{i}"):
                ctitle(f"{x.get('buyer')} · {x.get('kode')}", f"Batch {x.get('batch_code') or '—'} · {num(x.get('kg') or 0, 1)} kg · transaksi {x.get('trx_date')}",
                       ("ok", stt.upper()) if stt == "Lunas" else ("sim", stt.upper()))
                H(f'<div class="rec">Total Rp {num(x.get("amount") or 0)} · dibayar Rp {num(x.get("paid") or 0)} · sisa Rp {num(tx_sisa(x))}</div>'
                  f'<div class="rec">Jatuh tempo: {E(x.get("due_date"))} (tempo {E(x.get("tempo_days"))} hari)</div>' + (f'<div class="rec">Catatan: {E(x.get("note"))}</div>' if x.get("note") else ""))
                a, b = st.columns(2)
                paid = a.number_input("Total sudah dibayar (Rp)", 0, 10_000_000_000, int(x.get("paid") or 0), 10000, key=f"paid{i}")
                if a.button("Simpan pembayaran", key=f"pay{i}"):
                    tx_update(x, {"paid": paid}); st.rerun()
                link = wa_link(x)
                if link and stt != "Lunas": b.link_button("Kirim pengingat via WhatsApp", link)
    st.caption(f"Penyimpanan: {store}. Di hosting gratis, file lokal bisa hilang saat aplikasi restart; pakai Supabase agar permanen.")


def page_history():
    head("RIWAYAT", "Hasil & Riwayat Batch", "Tinjau rekomendasi sistem dan catat keputusan akhir Pak Asep.")
    if not rows:
        empty("Belum ada batch.")
    else:
        with card("export"):
            ctitle("Unduh data", "Excel SPK diisi otomatis dari keputusan Pak Asep; kode buyer diunduh sebagai CSV.")
            tpl = open(TEMPLATE_XLSX, "rb").read() if os.path.exists(TEMPLATE_XLSX) else None
            if tpl is None:
                up = st.file_uploader("Template Excel SPK tidak ditemukan di folder aplikasi. Unggah SPK_MATIM_Coffee_AHP_TOPSIS.xlsx", type="xlsx")
                tpl = up.getvalue() if up else None
            withres = [r for r in rows if r.get("result")]
            if withres:
                withres.sort(key=lambda r: (r["result"].get("approval") != APPROVALS[1]))
                labels = [f"{r['batch_code']} · {r.get('date')} · {r['result'].get('approval', APPROVALS[0])}" for r in withres]
                pick = st.selectbox("Batch sumber keputusan untuk Excel", labels)
                if tpl:
                    st.download_button("Unduh Excel SPK (terisi keputusan Pak Asep)", build_excel(tpl, rows, withres[labels.index(pick)], tx_records()[0]),
                                       file_name=f"SPK_MATIM_Coffee_{today():%Y%m%d}.xlsx",
                                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary")
            else:
                st.caption("Excel bisa diunduh setelah ada rekomendasi tersimpan (Analisis Keputusan → Simpan sebagai rekomendasi batch).")
            st.download_button("Unduh data buyer per batch (CSV)", buyer_csv(rows), file_name=f"kode_buyer_{today():%Y%m%d}.csv", mime="text/csv")
    for i, r in enumerate(rows):
        res = r.get("result") or {}
        with card(f"hist{i}"):
            ctitle(f"{r.get('batch_code')} · {r.get('date')}", str(r.get("validation_status", "")))
            st.write(r.get("note") or "Tanpa catatan.")
            by = r.get("buyer") or {}
            if by.get("name") or by.get("code"):
                H(f'<div class="rec">Buyer: {E(by.get("name") or "—")} · Kode: {E(by.get("code") or "—")} · Kesesuaian {E(by.get("fit", "—"))}/5</div>')
            if res:
                H(f'<div class="rec">Rekomendasi sistem: {E(res.get("best"))} · Ci {num(res.get("ci", 0), 4)}</div>')
                cur_final = res.get("final", res.get("best"))
                final = st.selectbox("Metode keputusan akhir", ALTS, index=ALTS.index(cur_final) if cur_final in ALTS else 0, key=f"fin{i}")
                cur = res.get("approval", APPROVALS[0])
                appr = st.radio("Status persetujuan", APPROVALS, index=APPROVALS.index(cur) if cur in APPROVALS else 0, key=f"app{i}")
                if st.button("Simpan keputusan", key=f"sv{i}"):
                    update_batch(r, {"result": {**res, "final": final, "approval": appr}})
                    st.success("Keputusan tersimpan."); st.rerun()
            else:
                st.caption("Belum ada rekomendasi tersimpan. Hitung di Analisis Keputusan lalu simpan.")
            with st.expander("Data lengkap batch"):
                st.json(r.get("operations", {})); st.json(r.get("scores", {}))


def page_settings():
    head("PENGATURAN", "Pengaturan Sistem")
    with card("set1"):
        ctitle("Koordinat cuaca")
        st.code(f"Latitude: {LAT}\nLongitude: {LON}")
        st.caption(f"Penyimpanan data: {storage}")
    with card("set2"):
        ctitle("Kriteria TOPSIS")
        st.dataframe(pd.DataFrame([{"Kode": k, "Kriteria": v[0], "Jenis": v[1]} for k, v in CRITERIA.items()]), hide_index=True, width="stretch")
    st.warning("Mode tanpa Supabase hanya untuk uji coba. Penyimpanan lokal di hosting gratis tidak dijamin permanen. Untuk riwayat online, konfigurasi Supabase.")


{"Dashboard": page_dashboard, "Analisis Cuaca": page_weather, "Input Batch Kopi": page_input,
 "Analisis Keputusan": page_decision, "Buyer & Tempo": page_buyer, "Hasil & Riwayat": page_history, "Pengaturan": page_settings}[page]()
