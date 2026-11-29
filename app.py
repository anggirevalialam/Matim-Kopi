import html, json, os
from datetime import datetime, timedelta, timezone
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
PAGES = ["Dashboard", "Analisis Cuaca", "Input Batch Kopi", "Analisis Keputusan", "Hasil & Riwayat", "Pengaturan"]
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
def build_excel(tpl, rows, src):
    """Isi workbook SPK dari data aplikasi. Rumus asli Excel tetap utuh dan dihitung ulang saat file dibuka."""
    import openpyxl
    wb = openpyxl.load_workbook(BytesIO(tpl))
    res = src.get("result") or {}
    approved = res.get("approval") == APPROVALS[1]
    code = src.get("batch_code", "")

    ws = wb["AHP"]  # bobot AHP (segitiga atas matriks)
    for key, cell in {"01": "D7", "02": "E7", "03": "F7", "12": "E8", "13": "F8", "23": "F9"}.items():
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
        a, b = st.columns(2); buyer_name = a.text_input("Nama buyer"); buyer_code = b.text_input("Kode pembayaran / pesanan buyer")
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


def page_decision():
    head("ANALISIS KEPUTUSAN", "Analisis Keputusan AHP–TOPSIS", "AHP menentukan bobot empat kriteria. TOPSIS menghitung peringkat tiga alternatif.")
    keys = list(CRITERIA)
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

    with card("alt"):
        ctitle("Penilaian alternatif")
        labels = ["Simulasi contoh"] + [f"{r['batch_code']} · {r.get('date')}" for r in rows]
        selected = st.selectbox("Sumber skor", labels)
        sel = labels.index(selected)
        if sel == 0:
            initial = pd.DataFrame([[2, 2, 5, 4], [3, 3, 4, 4], [4, 4, 2, 3]], index=ALTS, columns=keys)
        else:
            initial = scores_df(rows[sel - 1])
            if initial is None:
                initial = pd.DataFrame(np.nan, index=ALTS, columns=keys)
        edited = st.data_editor(initial, width="stretch",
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

    if st.session_state.get("ranking") and st.session_state.get("score_source") == selected:
        ranking = st.session_state["ranking"]
        with card("res"):
            is_sim = sel == 0 or "simulasi" in str(rows[sel - 1].get("validation_status", "")).lower()
            ctitle("Peringkat alternatif", "", ("sim", "DATA SIMULASI") if is_sim else None)
            body = "".join(f"<tr><td>#{x['Ranking']}</td><td>{E(x['Alternatif'])}</td><td>{num(x['Ci'], 4)}</td><td>{num(x['D+'], 4)}</td><td>{num(x['D-'], 4)}</td></tr>" for x in ranking)
            H(f'<table class="rt"><tr><th>Ranking</th><th>Alternatif</th><th>Ci</th><th>D+</th><th>D−</th></tr>{body}</table>')
            st.success(f"Alternatif peringkat pertama: {ranking[0]['Alternatif']}")
            st.caption("Hasil berdasarkan skor yang dimasukkan. Data simulasi wajib divalidasi bersama Pak Asep.")
            if sel > 0 and st.button("Simpan sebagai rekomendasi batch"):
                update_batch(rows[sel - 1], {"result": {"best": ranking[0]["Alternatif"], "ci": ranking[0]["Ci"], "ranking": ranking,
                                                        "weights": st.session_state["weights"], "cr": st.session_state["cr"],
                                                        "final": ranking[0]["Alternatif"], "approval": APPROVALS[0],
                                                        "ahp": {f"{i}{j}": float(M[i, j]) for i, j in [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)]}}})
                st.success("Rekomendasi tersimpan. Buka Hasil & Riwayat untuk persetujuan Pak Asep.")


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
                    st.download_button("Unduh Excel SPK (terisi keputusan Pak Asep)", build_excel(tpl, rows, withres[labels.index(pick)]),
                                       file_name=f"SPK_MATIM_Coffee_{today():%Y%m%d}.xlsx",
                                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary")
            else:
                st.caption("Excel bisa diunduh setelah ada rekomendasi tersimpan (Analisis Keputusan → Simpan sebagai rekomendasi batch).")
            st.download_button("Unduh kode pembayaran buyer (CSV)", buyer_csv(rows), file_name=f"kode_buyer_{today():%Y%m%d}.csv", mime="text/csv")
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
 "Analisis Keputusan": page_decision, "Hasil & Riwayat": page_history, "Pengaturan": page_settings}[page]()
