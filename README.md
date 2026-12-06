# Sistem Informasi Toko Maju Jaya

**Nama kelompok** Kelompok 05 · **Nomor kelompok** G05 · **Kelas** K01

**IF3141 Sistem Informasi · Milestone 5**

**Nama sistem** Sistem Informasi Toko Maju Jaya

**Perusahaan** Toko Maju Jaya

## Anggota kelompok

| NIM | Nama |
| --- | --- |
| 13524004 | Muhammad Fatih Irkham Mauludi |
| 13524007 | Muhammad Ashkar |
| 13524013 | Anindya Naufal Pinasthika |
| 13524100 | Arghawisesa Dwinanda Arham |
| 13524103 | Reynard Nathanael |

## Deskripsi sistem

Sistem Informasi Toko Maju Jaya adalah prototipe Odoo untuk mencatat dan memantau pesanan yang diterima melalui WhatsApp. Pencatat memasukkan pelanggan, barang, dan ongkos kirim. Sistem menghitung total tagihan, lalu petugas yang berwenang mencatat hasil pemeriksaan pembayaran secara manual dan memperbarui tahap pemenuhan hingga penyerahan. Peninjau lingkup Pesanan menangani usulan penundaan, pengaktifan kembali, dan pembatalan. Pengguna yang berwenang juga dapat menelusuri riwayat perubahan, mengunduh rekap, atau membuka ringkasan pesanan berlabel **SIMULASI**.

Untuk persediaan, sistem membandingkan dua snapshot sintetis dari Ketoko dan Marketplace. Sistem memeriksa kesesuaian produk, satuan, waktu acuan, dan cakupan sebelum menghitung selisih kuantitas A − B. Petugas Persediaan memeriksa temuan dan Peninjau lingkup Persediaan meninjau penyelesaiannya. Administrator Teknis Uji mengelola katalog, pemetaan satuan, dan penugasan akun. Izin akses mengikuti peran dan lingkup pengguna. Prototipe dijalankan secara lokal dengan data sintetis.

<a name="quick-start"></a>

## Cara menjalankan sistem

Siapkan Git dan Docker dengan plugin Compose, lalu pastikan Docker berjalan. Gunakan checkout cabang `main` yang sudah memuat build terintegrasi. Tangkapan layar di bawah diambil dari instalasi bersih build [`acbf9fe`](https://github.com/arghaarham/IF3141-odoo-K01-G05/commit/acbf9fe4a5906b858d0601f467a6ae7cec6a26b6), dengan Odoo Community 17 dan PostgreSQL 16.

### 1. Pasang modul dan buka halaman masuk

Dari akar repository, salin `.env.example` ke `.env` jika berkas tersebut belum ada. Gunakan `cp .env.example .env` di macOS/Linux atau `copy .env.example .env` di Windows Command Prompt. Isi `POSTGRES_PASSWORD` dengan kata sandi PostgreSQL lokal yang dipilih sendiri. Contoh di bawah memakai `ODOO_DB_NAME=odoo_app` dan `ODOO_PORT=8069`. Sesuaikan nama basis data dan port jika berbeda.

```bash
docker compose up -d --wait db
docker compose run --rm -T web odoo -d odoo_app -i mtj_prototype --load-language=id_ID --stop-after-init --without-demo=all
docker compose up -d web
docker compose ps
```

Perintah instalasi memuat akun dan data awal sintetis dari modul. Jika `mtj_prototype` sudah terpasang dan perlu diperbarui, jalankan perintah instalasi dengan `-u mtj_prototype` menggantikan `-i mtj_prototype`.

Hasil yang diharapkan adalah layanan `db` berstatus *healthy*, layanan `web` berjalan, dan halaman masuk bermerek **Toko Maju Jaya** tampil di [http://localhost:8069/web/login](http://localhost:8069/web/login). Pada *startup* pertama, tunggu Odoo selesai memuat lalu segarkan halaman.

![Keluaran docker compose ps dengan layanan db sehat dan web berjalan](docs/screenshots/00-status-docker.png)

![Halaman masuk Odoo dengan logo Toko Maju Jaya](docs/screenshots/01-halaman-masuk.png)

### 2. Siapkan kata sandi akun uji

Masuk dengan akun awal Odoo `admin` / `admin` pada basis data baru. Buka **Toko Maju Jaya → Akun dan Penugasan**, lalu pilih akun berdasarkan kolom **Nama Login**. Klik **Atur Kata Sandi**, masukkan kata sandi dari [tabel kredensial](#kredensial-akun-uji), dan klik **Simpan Kata Sandi**. Ulangi untuk tujuh akun pada tabel karena akun tersebut dibuat dengan kata sandi kosong. Jika memakai basis data yang sudah ada, gunakan kredensial administrator yang berlaku.

Hasil yang diharapkan adalah dialog **Atur Kata Sandi** menampilkan akun yang dipilih dan kembali ke formulir akun setelah disimpan. Contoh berikut memakai akun `mtj.admin.uji`.

![Dialog Atur Kata Sandi untuk akun Administrator Teknis Uji](docs/screenshots/02-atur-kata-sandi.png)

### 3. Masuk dan buka menu sesuai peran

Keluar dari sesi administrator atau buka jendela privat baru. Ketik **Nama login** dari tabel di kolom **Email**, masukkan kata sandi demo, lalu klik **Log masuk**. Di aplikasi **Toko Maju Jaya**, buka menu pada kolom **Menu untuk dicoba**. Gunakan sesi terpisah saat berganti akun.

Hasil yang diharapkan adalah menu dan data mengikuti penugasan akun. Sebagai contoh, Pencatat dapat membuka **Pesanan WhatsApp** dan melihat `ORD-UJI-001` serta `ORD-UJI-002`. Petugas Persediaan dapat membuka **Persediaan → Sesi Rekonsiliasi** dan melihat `SES-UJI-001`.

![Daftar Pesanan WhatsApp untuk Pencatat Pesanan](docs/screenshots/03-pesanan-whatsapp.png)

![Daftar sesi rekonsiliasi untuk Petugas Persediaan](docs/screenshots/04-sesi-rekonsiliasi.png)

## Kredensial akun uji

Tetapkan kata sandi berikut pada langkah 2. Kata sandi ini khusus untuk basis data demo lokal dengan data sintetis.

| Peran | Lingkup | Nama login | Kata sandi demo | Menu untuk dicoba |
| --- | --- | --- | --- | --- |
| A-01 Pencatat Pesanan | Pesanan | `mtj.pencatat` | `MTJ-Demo-2026!` | **Pesanan WhatsApp** |
| A-02 Pemeriksa Pembayaran | Pesanan | `mtj.pembayaran` | `MTJ-Demo-2026!` | **Pemeriksaan Pembayaran** |
| A-03 Petugas Pemenuhan | Pesanan | `mtj.pemenuhan` | `MTJ-Demo-2026!` | **Antrean Pemenuhan** |
| A-04 Petugas Persediaan | Persediaan | `mtj.persediaan` | `MTJ-Demo-2026!` | **Persediaan → Sesi Rekonsiliasi** |
| A-05 Koordinator atau Peninjau | Pesanan | `mtj.peninjau.pesanan` | `MTJ-Demo-2026!` | **Peninjauan Pesanan** |
| A-05 Koordinator atau Peninjau | Persediaan | `mtj.peninjau.persediaan` | `MTJ-Demo-2026!` | **Persediaan → Peninjauan Temuan Stok** |
| A-06 Administrator Teknis Uji | Teknis | `mtj.admin.uji` | `MTJ-Demo-2026!` | **Akun dan Penugasan** |

Untuk uji pembatasan akses pesanan, tersedia akun tambahan `mtj.pencatat.lain`, `mtj.pembayaran.lain`, dan `mtj.pemenuhan.lain`. Ketiganya ditugaskan ke `ORD-UJI-003`. Tetapkan kata sandi demo yang sama jika ingin mencoba akun tambahan tersebut.

Untuk menghentikan layanan dan menyimpan data lokal, jalankan `docker compose down`. Untuk melihat log Odoo, jalankan `docker compose logs -f web`.

## Pemecahan masalah

- Jika port 8069 terpakai, ubah `ODOO_PORT` di `.env`, jalankan `docker compose up -d web`, lalu buka halaman masuk pada port baru.
- Jika Docker belum berjalan, mulai Docker Desktop atau daemon Docker. Jika muncul `variable is missing a value`, pastikan `.env` tersedia dan `POSTGRES_USER` serta `POSTGRES_PASSWORD` terisi.
- Jika muncul `password authentication failed` atau `role "odoo" does not exist` setelah mengubah `.env`, gunakan lagi kredensial PostgreSQL dari saat volume tersebut dibuat. Mengedit `.env` hanya mengubah konfigurasi container. Role dan kata sandi yang tersimpan di volume tetap berlaku. Untuk mengganti kata sandi role tersebut sambil mempertahankan data, buka `docker compose exec db psql -U ROLE_AWAL -d postgres` dengan mengganti `ROLE_AWAL` sesuai nama pengguna awal, biasanya `odoo`. Jalankan `\password` untuk mengatur kata sandi baru dan `\q` untuk keluar. Samakan `POSTGRES_PASSWORD` di `.env` dengan nilai baru, lalu jalankan `docker compose up -d db web`. Perintah `docker compose down -v` menghapus volume dan data lokal.
- Jika skrip `.sh` gagal dengan `Permission denied` atau galat `\r`, jalankan `chmod +x scripts/*.sh` dan pastikan berkas menggunakan akhir baris LF. Di Windows, jalankan skrip `.cmd` dari Command Prompt atau skrip `.sh` melalui WSL.
- Jika modul belum muncul di **Apps**, aktifkan **Developer Mode**, lalu pilih **Apps → Update Apps List**.

## Konfigurasi deployment

Docker Compose pada repository ini menyediakan lingkungan pengembangan lokal dan mengakses PostgreSQL melalui jaringan internal Compose. Untuk deployment, gunakan [contoh konfigurasi Odoo](config/odoo.prod.conf.example), isi `admin_passwd`, atur `list_db = False`, sesuaikan pengaturan proxy, worker, dan batas memori, serta jalankan Odoo tanpa `--dev`.

## Kesimpulan dan saran

Prototipe menyatukan pencatatan pesanan, pemeriksaan pembayaran, pemenuhan, dan rekonsiliasi persediaan dalam Odoo. Penugasan peran membatasi tindakan pengguna, sementara riwayat dan rekap membantu tim menelusuri perubahan. Pengembangan berikutnya sebaiknya memprioritaskan uji menyeluruh lintas peran, khususnya pemeriksaan ulang setelah tagihan berubah, penanganan selisih stok, dan kesesuaian data pada layar dengan hasil ekspor.
