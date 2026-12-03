# Peta Tutupan Lahan Palu dan Evaluasi Data

Proyek Tahap 2 Materi 13–14, Dr. Syahriol Sitorus, M.IT. Wilayah studi: **dua cuplikan citra Palu, Sulawesi Tengah, Indonesia**. Proyek memakai data baru OpenEarthMap dan hasil klasifikasi Random Forest. Data taman Medan tidak digunakan dalam analisis ini.

Seluruh metrik dihitung dari data nyata: **100 poligon klasifikasi dan 50 pasangan pusat bangunan**, bukan angka contoh atau koordinat yang sengaja digeser.

## Membuka hasil

Website: [Peta Tutupan Lahan Palu](https://elainekeishamp.github.io/peta-taman-medan/). Evaluasi langsung: [Evaluasi Data](https://elainekeishamp.github.io/peta-taman-medan/#evaluasi).

Buka `index.html` di browser. Menu **Peta** menampilkan poligon hasil model Palu dengan filter kelas, pencarian ID objek, dan unduhan GeoJSON sesuai citra/filter. Menu **Evaluasi Data** menampilkan hasil OA, PA, UA, Kappa, RMSE, CE90, serta bukti sampel pada peta yang sama. Kedua fitur membaca satu berkas `hasil-palu.js`, sehingga tidak ada data taman Medan yang bercampur dengan evaluasi Palu. Filter peta tidak mengubah angka evaluasi dari 100/50 sampel tetap.

Tabel, perhitungan, dan citra sumber tersedia dalam folder proyek; pustaka Leaflet untuk peta membutuhkan internet. Jika Leaflet gagal dimuat, tabel dan tautan laporan tetap tersedia. Tautan `evaluasi.html` tetap berfungsi dan mengarah ke `index.html#evaluasi`.

Server lokal opsional: `python -m http.server 8000 --bind 127.0.0.1`, lalu buka [localhost:8000](http://127.0.0.1:8000/).

- `laporan-evaluasi.docx`: laporan Word yang dapat diedit.
- `laporan-evaluasi.pdf`: laporan PDF dengan isi yang sama.
- Kedua laporan menggunakan Times New Roman: isi 12 pt, judul 14 pt bold, subjudul 13 pt bold.

Atas permintaan pemilik, versi Palu dipublikasikan ke branch **main** untuk menggantikan judul, data spasial, dan isi website taman Medan. Versi sebelumnya tetap tersedia dalam riwayat Git; branch `codex/evaluasi-kualitas-data` menyimpan hasil tahap sebelumnya. URL repository tetap bernama `peta-taman-medan` agar alamat website yang sudah dibagikan tetap berlaku.

## Data sumber dan alasan pemilihan

[OpenEarthMap oleh Xia dkk.](https://zenodo.org/records/7223446) menyediakan label tutupan lahan yang [dianotasi manual](https://open-earth-map.org/overview_oem). Wilayah [Palu berasal dari citra xBD/Maxar](https://open-earth-map.org/attribution.html). Label manual dipakai sebagai referensi; model menghasilkan klasifikasi sendiri dari citra RGB.

RGB diperoleh dari [salinan OpenEarthMap oleh ISP Universitat de Valencia](https://huggingface.co/datasets/isp-uv-es/openearthmap-taco). Koordinat, dimensi, dan pasangan citra/label telah dicocokkan. Label diambil dari arsip Zenodo resmi menggunakan HTTP Range; setiap berkas yang diekstrak diperiksa CRC. SHA-256 setiap sumber dan commit salinan RGB disimpan dalam `sumber.json` di `data-palu.zip`.

Arsip sumber hanya memuat tujuh citra dan tujuh label yang dipakai, sehingga tidak diperlukan unduhan seluruh dataset 9 GB. Tanggal pengunduhan/analisis 3 Desember 2026. Dataset bersifat historis; tidak diklaim menggambarkan keadaan Palu saat ini.

| Penggunaan | Citra |
|---|---|
| Latihan resmi | palu_2, palu_3, palu_10, palu_14, palu_16 |
| Validasi resmi untuk pengujian proyek | palu_12, palu_17 |

Seluruh tapak latihan tidak bertumpang tindih dengan tapak pengujian. Anotasi kedua citra uji tidak digunakan melatih model. “Validasi resmi” adalah nama pembagian dataset; pada proyek ini fungsinya sebagai data uji terpisah. Parameter model tidak dituning terhadap hasil uji ini.

## Metode dan sampel

Label asli dikelompokkan sebagai berikut:

| Kelas proyek | Label asli OpenEarthMap |
|---|---|
| Bangunan | 8: building |
| Vegetasi | 2: rangeland; 5: tree; 7: agriculture land |
| Lahan lainnya | 1: bareland; 3: developed space; 4: road; 6: water |
| Dikecualikan | 0: unknown/tanpa label |

Random Forest menggunakan 80 pohon, kedalaman maksimum 20, minimum 3 piksel per daun, `max_features=0.7`, dan seed 1314. Model dilatih dari **90.000 piksel** (6.000 per kelas per citra latihan). Ciri: RGB, rerata dan simpangan baku jendela 7 dan 21 piksel, proporsi hijau, excess green, rentang kanal dan kecerahan. Sesudah prediksi diterapkan median 3×3 untuk mengurangi bintik kelas. Tidak ada label uji yang dipakai sebagai ciri prediksi.

Poligon berasal dari komponen terhubung 4 tetangga pada raster referensi/hasil. Poligon di bawah 4 m² tidak dipakai sebagai sampel agar fragmen kecil tidak mendominasi. Geometri yang tidak valid dibetulkan dengan `make_valid`; batas tidak digeser untuk mengejar angka akurasi.

**Klasifikasi:** 100 poligon referensi dipilih acak berstrata (40 bangunan, 30 vegetasi, 30 lahan lainnya). Label hasil adalah kelas dominan prediksi di dalam poligon referensi. Ini penilaian kelas poligon; bukan akurasi per piksel atau persentase luas kota. Sample frame terdiri dari 728 poligon referensi pada dua citra.

**Posisi:** pusat poligon bangunan hasil ekstraksi dibandingkan dengan pusat poligon referensi manual. Pasangan harus saling menjadi kecocokan IoU terbaik, memiliki IoU ≥ 0,25, dan tidak menyentuh tepi citra. Ada 191 pasangan yang memenuhi aturan dari 383 bangunan referensi. Sampel dipilih acak 25 per citra, tanpa menyortir besar error. Sampel dan pasangan satu-ke-satu, tidak berulang.

RMSE ini **mengukur posisi pusat hasil ekstraksi terhadap anotasi citra**, termasuk pengaruh bentuk poligon. Ini bukan uji georegistrasi absolut terhadap titik kontrol GPS. Bangunan yang gagal berpasangan tidak masuk RMSE; 191/383 bukan angka recall deteksi bangunan karena ada aturan penyaringan pasangan.

Koordinat sumber EPSG:4326. Koordinat hitung posisi **EPSG:32750, WGS84 / UTM zona 50 Selatan, meter**. Poligon pada tampilan sedikit disederhanakan; perhitungan memakai geometri asli hasil konversi raster.

## Hasil perhitungan

Baris matriks = referensi; kolom = hasil model:

| Referensi / hasil | Bangunan | Vegetasi | Lahan lainnya | Jumlah |
|---|---:|---:|---:|---:|
| Bangunan | 35 | 0 | 5 | 40 |
| Vegetasi | 1 | 25 | 4 | 30 |
| Lahan lainnya | 4 | 13 | 13 | 30 |
| Jumlah | 40 | 38 | 22 | 100 |

- OA = (35 + 25 + 13)/100 = **73%**.
- Pe = (40×40 + 30×38 + 30×22)/100² = **0,34**.
- Kappa = (0,73 − 0,34)/(1 − 0,34) = **0,590909**.

| Kelas | PA (diagonal/jumlah baris) | UA (diagonal/jumlah kolom) |
|---|---:|---:|
| Bangunan | 87,50% | 87,50% |
| Vegetasi | 83,33% | 65,79% |
| Lahan lainnya | 43,33% | 59,09% |

| Metrik posisi | Hasil |
|---|---:|
| Jumlah dx² | 759,694004 m² |
| Jumlah dy² | 478,268702 m² |
| RMSE X | 3,897933 m |
| RMSE Y | 3,092794 m |
| RMSE 2D | 4,975867 m |
| CE90 menurut rumus materi | 7,550878 m |
| Persentil radial empiris 90% (nearest-rank) | 8,099856 m |
| Bias X / Y | −0,271129 m / −0,234307 m |
| Error maksimum sampel | 20,193845 m |
| Moran I besar error radial | −0,094861 |
| p uji pengacakan Moran I | 0,327 |

dx = X hasil − X referensi; dy = Y hasil − Y referensi. RMSE 2D = √(Σ(dx²+dy²)/50). CE90 = 1,5175 × RMSE 2D, sesuai materi. Faktor tersebut mengasumsikan normal sirkular tanpa bias, sehingga persentil empiris turut diberikan; tidak diklaim sebagai jaminan cakupan 90% GPS.

Moran I memakai graf 4 tetangga terdekat yang disimetriskan, bobot biner, diagonal nol. Uji dua sisi terhadap ekspektasi −1/(n−1), 999 permutasi, seed 1314; p = (jumlah permutasi setidaknya sama ekstrem + 1)/1000. Pada 0,05, belum cukup bukti pengelompokan; hasil tidak membuktikan semua error acak. Korelasi dx-dy sekitar −0,168, juga tersimpan dalam ringkasan.

Contoh ambang materi OA ≥ 85% dan Kappa ≥ 0,80 belum terpenuhi. Contoh toleransi posisi tugas pada skala 1:2.500 adalah 0,0005×2.500 = 1,25 m; RMSE 2D juga belum memenuhi contoh ini. **Nilai rendah adalah temuan evaluasi, bukan alasan mengubah hasil.** Perbaikan diarahkan pada salah klasifikasi lahan lainnya menjadi vegetasi dan bentuk bangunan yang menyatu/terpecah.

## Reproduksi

Gunakan Python 3.12 dan dependensi `requirements.txt`. Letakkan lingkungan di luar folder proyek, lalu jalankan:

```powershell
python -m venv "$env:TEMP\sig-palu-venv"
& "$env:TEMP\sig-palu-venv\Scripts\python.exe" -m pip install -r requirements.txt
& "$env:TEMP\sig-palu-venv\Scripts\python.exe" analisis.py
```

Program memeriksa SHA-256 sumber, melatih ulang model, memilih sampel dengan seed tetap, menghitung semua metrik, lalu membuat data website, CSV, PDF dan DOCX. Hanya membuat ulang laporan dari hasil yang sudah ada:

```powershell
& "$env:TEMP\sig-palu-venv\Scripts\python.exe" analisis.py --report-only
```

Times New Roman diambil dari `C:/Windows/Fonts`. Tidak diperlukan model `.pkl` atau folder `node_modules`; model dapat dibuat ulang. `data-palu.zip` adalah sumber analisis yang diperlukan, bukan berkas pengujian sementara.

## Berkas yang dikumpulkan

Website (`index.html` dan berkas data/citranya), `laporan-evaluasi.pdf` atau `laporan-evaluasi.docx`, kedua CSV bukti pengujian, arsip sumber, `analisis.py`, dan README. Tautan repository menunjuk `main`. GitHub Pages yang menggunakan `main` akan menampilkan web Palu setelah publikasi selesai. Laporan dan perhitungan tetap memakai data Palu yang sama dengan peta utama.

## Atribusi dan lisensi

OpenEarthMap: Junshi Xia, Naoto Yokoya, Bruno Adriano, Clifford Broni-Bediako (2023), DOI [10.1109/WACV56688.2023.00619](https://doi.org/10.1109/WACV56688.2023.00619). Sumber citra Palu: xBD/Maxar. Salinan RGB: ISP Universitat de Valencia, proyek TACO. Citra, label, dan turunannya digunakan untuk pendidikan nonkomersial dengan [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/); pertahankan atribusi dan lisensi saat membagikan hasil. Peta memakai Leaflet 1.9.4, lisensi BSD-2-Clause.

## Pemeriksaan hasil dan tampilan

Font laporan, halaman, metrik, integritas sumber, pemisahan citra latihan/uji, dan ID sampel diperiksa. Perhitungan Kappa diverifikasi dengan scikit-learn; angka website dihitung lagi di JavaScript dari sampel, lalu dibandingkan dengan hasil Python. Semua file uji, render, dependensi sementara dan salinan Git ditempatkan di TEMP.

Tampilan memakai ENERGY 1 / RHYTHM 2 / MOTION 1: hierarki sederhana, peta sebagai fokus, tabel dan rumus sesuai kebutuhan tugas, tanpa animasi dekoratif. Warna kelas konsisten; status salah juga ditandai teks dan garis putus-putus. Data dan angka berasal dari hasil komputasi yang dapat ditelusuri.

Hasil verifikasi akhir:

- PASS — analisis penuh dijalankan dua kali; enam keluaran data identik berdasarkan SHA-256.
- PASS — 100 ID sampel klasifikasi dan 50 pasangan posisi unik; matriks, Kappa, dan RMSE diperiksa ulang.
- PASS — perhitungan JavaScript sesuai hasil Python; tidak ada error atau warning konsol browser.
- PASS — filter, pergantian citra/lapisan, pencarian, paginasi, tombol hitung ulang, dan navigasi sampel dengan keyboard bekerja.
- PASS — lebar 375, 768, dan 1024 piksel tidak meluap secara horizontal; kontras teks dan fokus diperiksa.
- PASS — empat halaman PDF dan empat halaman hasil render DOCX diperiksa visual; ukuran font dan batas halaman sesuai.

Status PASS di atas adalah pemeriksaan program dan dokumen. Ketelitian hasil model tetap dilaporkan sesuai angka aktual, termasuk target kualitas yang belum terpenuhi.

Folder lokal `arsip-medan` menyimpan berkas proyek lama agar tidak hilang. Folder ini tidak diperlukan untuk menjalankan atau mengumpulkan proyek Palu dan tidak dimasukkan ke pembaruan branch.

Pemeriksaan integrasi menu Peta dan Evaluasi Data:

- PASS — kedua menu memakai `hasil-palu.js` yang sama; jumlah 1.526 poligon hasil dan 728 poligon referensi dibaca langsung dari GeoJSON.
- PASS — filter kelas, pencarian ID, hasil kosong, fokus objek melalui Enter, dan pergantian citra bekerja. Unduhan Palu 17 berisi tepat 803 objek dan atribusi sumber.
- PASS — berpindah menu mempertahankan citra terpilih; memilih sampel membersihkan filter objek agar referensinya terlihat. Perhitungan ulang tetap sesuai Python.
- PASS — menu aktif, judul halaman, dan tautan `evaluasi.html` sesuai; tampilan Peta dan Evaluasi pada lebar 375/768/1024 tidak meluap. Tidak ada error/warning konsol.
- PASS — Hard Gate: kontrol baru memiliki label, status kosong, perilaku nyata dan fokus keyboard; tautan lokal serta ID HTML diperiksa.
- PASS — Purpose-Gate: warna mengikuti kelas spasial, garis dan jarak memisahkan kontrol peta dari hasil hitung, tanpa dekorasi tambahan. Palet dan kontras mempertahankan hasil pemeriksaan sebelumnya.
- PASS — Liveliness: ENERGY 1 / RHYTHM 2 / MOTION 1; poligon dan citra Palu menjadi fokus, warna kelas konsisten pada peta serta tabel.
- PASS — Craftsmanship: sumber data tunggal, pencarian dan ekspor menyaring data yang sama, hasil evaluasi berasal dari sampel tetap dan tidak berubah akibat filter tampilan.

Pembaruan tampilan peta:

- Peta langsung berada di bawah header; kontrol berada di panel samping. Pada ponsel, peta tampil sebelum panel.
- Tanggal analisis dan paragraf pembuka dihapus dari halaman. Judul cukup “Tutupan Lahan Palu”.
- Poligon memakai isi transparan 18% agar citra tetap terbaca. Citra ditampilkan langsung dari berkas lokal tanpa permintaan tile peta dasar eksternal.
- PASS Hard Gate — ukuran desktop 1280×720: peta 980×625 px, halaman tepat 720 px tanpa luapan; ponsel 375×812: peta tinggi 702 px, lebar halaman 360 px; tablet 768 px tanpa luapan.
- PASS Purpose-Gate — peta menjadi area utama; panel memuat kontrol tanpa paragraf pengantar, warna tetap menunjukkan kelas.
- PASS Liveliness — ENERGY 1 / RHYTHM 2 / MOTION 1; citra Palu dan batas objek menjadi fokus, judul ringkas di header.
- PASS Craftsmanship — pergantian citra, filter, pencarian, semua lapisan, navigasi evaluasi/dokumen dan hitung ulang diperiksa melalui browser. Tidak ada error/warning konsol; hasil hitung tetap sesuai Python.

Koreksi peta setelah laporan error 403: permintaan tile OpenStreetMap dihapus. Pembesaran kini menyesuaikan ukuran kontainer melalui ResizeObserver dan setelah perpindahan menu. Batas zoom keluar mengikuti ukuran citra; pan dibatasi di sekitar cuplikan sumber.

- PASS Hard Gate — tidak ada elemen tile atau URL layanan tile; citra, poligon dan atribusi tetap tersedia dari berkas proyek.
- PASS Craftsmanship — pada desktop 1920×1080, citra tampil sekitar 918 px pada area peta 985 px; sesudah zoom keluar dua kali tetap sekitar 799 px. Pada tampilan evaluasi, citra sekitar 565 px pada area 620 px. Pada ponsel 375 px, citra menyesuaikan lebar 325 px tanpa luapan. Pergantian menu dan ukuran layar serta hitung ulang diperiksa tanpa error konsol.
