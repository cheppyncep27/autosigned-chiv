# ✍️ AutoSigned by chiv

Aplikasi desktop berbasis Python untuk membantu proses penandatanganan dokumen PDF secara massal (*batch PDF signing*) secara otomatis, cepat, dan aman.

> *"Kerja sesimple mungkin dan tuntaskan pulang tenggo."*

---

## ✨ Fitur Utama
* **Deteksi Area Tanda Tangan Otomatis:** Mencari posisi tanda tangan bagian kiri dan kanan berdasarkan kata kunci (*Scanner Rules*) yang dapat disesuaikan.
* **Dukungan OCR (Tesseract):** Tetap mampu membaca nama pada dokumen PDF hasil *scan*/gambar menggunakan bahasa Indonesia dan Inggris (`ind+eng`).
* **Pratinjau Sebelum Simpan (*Live Preview*):** Menampilkan letak kotak tanda tangan di setiap halaman lengkap dengan fitur *zoom* sebelum dokumen diproses permanen.
* **Keamanan Integritas File:** Dilengkapi pengecekan *hash* SHA-256, proteksi agar tidak menimpa file PDF asli, serta melewati PDF yang sudah memiliki tanda tangan digital resmi atau kata sandi.
* **Laporan Otomatis:** Mencatat status setiap dokumen dan mendukung ekspor laporan ke format `.csv`.

---

## 🚀 Cara Penggunaan
1. **Siapkan Folder:**
   * **Folder PDF:** Berisi file `.pdf` yang akan ditandatangani (maksimal 50 file per *batch*).
   * **Folder PNG TTD:** Berisi file gambar tanda tangan berformat `.png` transparan. **Penting:** Nama file `.png` harus sama dengan nama lengkap yang tertera pada dokumen PDF (contoh: `BUDI SANTOSO.png`).
   * **Folder Hasil:** Folder kosong tempat menyimpan PDF yang sudah ditandatangani.
2. **Atur Ukuran & Posisi:** Sesuaikan lebar, tinggi, serta pergeseran koordinat (`X` dan `Y`) jika diperlukan.
3. **Baca & Buat Pratinjau:** Klik tombol untuk memindai seluruh dokumen dan periksa hasilnya pada layar pratinjau.
4. **Setujui & Simpan:** Klik **Setujui / Batalkan file** untuk dokumen berstatus `Siap`, lalu klik **Simpan PDF Disetujui**.

---

## 🛠️ Menjalankan dari Kode Sumber (*Source Code*)
Jika Anda ingin menjalankan aplikasi langsung menggunakan Python:

1. Pastikan **Python 3.10+** sudah terpasang.
2. *(Opsional)* Pasang **Tesseract OCR** jika memproses PDF hasil *scan*, lalu arahkan pengaturan ke folder `tessdata`.
3. Pasang *library* yang dibutuhkan:
   ```bash
   pip install pymupdf pillow
   ```
4. Jalankan aplikasi:
   ```bash
   python autosigned_chiv_release_1_0.py
   ```

---

## ☕ Dukungan Pengembangan
Jika aplikasi ini membantu mempercepat pekerjaan Anda, dukungan secangkir kopi sangat berarti untuk pengembangan fitur selanjutnya melalui **Trakteer**:
* 🔗 [trakteer.id/officialchivers]([https://trakteer.id](https://trakteer.id/officialchivers/gift)) *(ganti dengan link Trakteer Anda)*

---

## 📄 Lisensi
Proyek ini dilisensikan di bawah **GNU Affero General Public License v3.0 (GNU AGPLv3)** — lihat file [LICENSE](LICENSE) untuk detail lengkapnya.

Copyright © 2026 **Chiv** (`officials.chivers@gmail.com`)
