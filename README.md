# MATIM Coffee — Python Web App

## Menjalankan lokal
```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

## Deploy publik gratis
1. Buat repository GitHub dan unggah seluruh isi folder.
2. Buka https://share.streamlit.io/ dan hubungkan GitHub.
3. Pilih repository, branch `main`, file `app.py`, lalu Deploy.
4. Bagikan URL `*.streamlit.app`.

## Database online
Tanpa Supabase, aplikasi memakai JSON lokal untuk pengujian. Penyimpanan lokal di cloud tidak permanen. Untuk riwayat batch online:
1. Buat project Supabase.
2. Jalankan `supabase_schema.sql` di SQL Editor.
3. Tambahkan `SUPABASE_URL` dan `SUPABASE_KEY` di Streamlit Cloud → App settings → Secrets.
4. Jangan pernah mengunggah service-role key ke GitHub atau membagikannya.

## Catatan penting
- AHP menghitung bobot dari matriks perbandingan.
- TOPSIS memeringkat Natural, Honey, dan Full Wash.
- K1 dan K4 benefit; K2 dan K3 cost.
- Skor 1–5 masih diinput manual dan perlu divalidasi dengan Pak Asep.
- Enam kelompok input batch adalah data operasional, bukan enam kriteria TOPSIS.
- Rekomendasi cuaca dipisahkan dari peringkat alternatif.
- Aplikasi ini prototipe awal. Belum ada login, pengaturan hak akses, atau konversi otomatis variabel operasional menjadi skor.

## Tampilan baru (mengikuti desain Canva)
- Tema krem–cokelat, navigasi pill di bagian atas (sidebar dihilangkan), kartu dengan sudut membulat.
- Font Fraunces (judul) dan DM Sans (isi) dimuat dari Google Fonts.
- Dashboard: statistik, peringatan cuaca, peringkat alternatif, rekomendasi akhir Pak Asep, kondisi cuaca, distribusi dan keputusan terbaru, peringatan batch.
- Alur persetujuan: Analisis Keputusan → "Simpan sebagai rekomendasi batch" → Hasil & Riwayat → Pak Asep menentukan metode akhir dan status persetujuan. Disimpan di kolom `result` (jsonb), tanpa perubahan skema.
- Warna dan CSS ada di variabel `CSS` pada `app.py`.
