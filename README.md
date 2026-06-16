# DeBOOKS - Local Development

Instruksi singkat untuk menjalankan project ini termasuk fitur transaksi on-chain.

Prasyarat:

- Python 3.10+
- Ganache (atau node Ethereum lokal)
- Truffle
- Virtualenv (opsional)

Langkah singkat:

1. Compile & deploy smart contract ke Ganache:

```bash
truffle compile
truffle migrate --network development
```

2. Pastikan `build/contracts/BookDonation.json` ter-update.

Database & Migrations

- Konfigurasi database via environment variable `DATABASE_URL` (contoh Postgres):
  `postgresql://user:password@localhost:5432/debooks`
- Untuk inisialisasi tanpa Alembic, app dapat membuat tabel dari model SQLAlchemy.
- Untuk migrasi terkontrol, gunakan Flask-Migrate (alembic):

```bash
set FLASK_APP=app.py
flask db migrate -m "initial"
flask db upgrade
```

Security & runtime environment

- `FLASK_SECRET_KEY` harus diatur di environment.
- `WTF_CSRF_ENABLED=1` mengaktifkan proteksi CSRF untuk form POST.
- `SESSION_COOKIE_SECURE=1` dan `SESSION_COOKIE_SAMESITE=Lax` disarankan untuk production.
- `USE_PROXY_FIX=1` aktifkan ketika aplikasi dijalankan di belakang reverse proxy.
- `PREFERRED_URL_SCHEME=https` mendukung URL dan cookie secure pada deployment HTTPS.

Docker & Local Stack

- Copy `.env.example` menjadi `.env` dan sesuaikan nilai.
- Web3 transaction tuning dibaca dari:
  - `WEB3_GAS_PRICE_GWEI`
  - `WEB3_GAS_MULTIPLIER`
  - `WEB3_TX_RETRY_COUNT`
  - `WEB3_TX_TIMEOUT`
- Health endpoint tersedia di `/healthz`.
- Monitoring optional via `SENTRY_DSN` dan `SENTRY_TRACES_SAMPLE_RATE`.
- Rate limit default dapat dikonfigurasi dengan:
  - `RATE_LIMIT_WINDOW_SECONDS`
  - `RATE_LIMIT_MAX_REQUESTS`
- Jalankan seluruh stack lokal dengan Docker Compose:

```bash
docker-compose build
docker-compose up -d db redis ganache
docker-compose run --rm web flask db upgrade
docker-compose up -d
```

- Service yang dijalankan:
  - `web` : Flask + Gunicorn
  - `db` : PostgreSQL
  - `redis` : Redis broker
  - `ganache` : Local blockchain node
  - `worker` : Celery worker
  - `beat` : Celery beat scheduler

- Untuk melihat log worker/beat:

```bash
docker-compose logs -f worker
docker-compose logs -f beat
```

Production

- Pastikan environment variables berikut diset di production:
  - `FLASK_SECRET_KEY`
  - `DATABASE_URL`
  - `CELERY_BROKER_URL`
  - `CELERY_RESULT_BACKEND`
  - `DEFAULT_ADMIN_WALLET`
  - `SESSION_COOKIE_SECURE=1`
  - `WTF_CSRF_ENABLED=1`
  - `USE_PROXY_FIX=1`
  - `PREFERRED_URL_SCHEME=https`
  - `SENTRY_DSN` (opsional)
- Untuk reverse proxy production, gunakan Nginx dan titik masuk `gunicorn -b 0.0.0.0:8000 app:app --workers 3`.
- Contoh konfigurasi Nginx ada di `nginx.conf`.
- Pastikan `ganache` diganti dengan provider Web3 yang andal seperti Infura atau Alchemy di production.

Payments / Wallet Connect

- Platform mendukung alur donasi on-chain melalui wallet seperti MetaMask dan Ganache.
- Untuk production, integrasikan gateway payment seperti Midtrans, Stripe, atau Xendit di lapisan frontend/backend.
- Halaman detail kampanye memberikan opsi "Bayar lewat Wallet" sebagai on-ramp untuk donatur.

Testing

- Pasang dependency Python:

```bash
pip install -r requirements.txt
```

- Jalankan unit tests Python:

```bash
pytest
```

Continuous Integration

- GitHub Actions sudah dikonfigurasi di `.github/workflows/ci.yml`.
- CI menjalankan `pytest`, `flake8`, dan `black --check`.

- Jika menggunakan Ganache + Truffle, pasang dependency Node:

```bash
npm install
npm test
```

3. Siapkan environment Python (opsional):

```bash
python -m venv venv
venv\Scripts\activate   # Windows
pip install -r requirements.txt
```

4. Jalankan Flask:

```bash
python app.py
```

5. Buka browser, hubungkan MetaMask ke RPC Ganache (http://127.0.0.1:7545), dan login ke aplikasi menggunakan wallet address yang sama.

Catatan: Aplikasi menjalankan background checker yang otomatis memeriksa transaksi `pending` setiap 30 detik.

Fitur transaksi:

- Halaman pembayaran: `/transactions/new/<campaign_id>` (atau lewat tombol di halaman detail campaign)
- MetaMask: gunakan tombol "Bayar dengan MetaMask" untuk menandatangani transaksi dari browser.
- Server juga dapat melakukan transaksi sebagai fallback.
- Untuk memeriksa status transaksi pending, panggil endpoint:

```
GET /transactions/check_pending
```

Catatan keamanan & produksi:

- Jangan menyimpan private keys di server.
- Untuk production, gunakan provider yang andal (Infura/Alchemy), TLS, dan verifikasi input lebih ketat.
