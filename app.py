import json
import functools
import logging
import os  # Untuk operasi sistem file
import sys
import threading
import time
from datetime import datetime, timedelta
from dotenv import load_dotenv
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.exceptions import BadRequest
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename  # Untuk mengamankan nama file
from flask_migrate import Migrate
from sqlalchemy import func, create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import joinedload
from urllib.parse import urlparse
from models import (
    db as sqlalchemy_db,
    User as UserModel,
    Campaign as CampaignModel,
    Donation as DonationModel,
    Pledge as PledgeModel,
    Transaction as TransactionModel,
)

try:
    import sentry_sdk
except ImportError:
    sentry_sdk = None
    FlaskIntegration = None
else:
    try:
        from sentry_sdk.integrations.flask import FlaskIntegration
    except ImportError as e:
        FlaskIntegration = None
        print("⚠️ FlaskIntegration tidak tersedia:", e)

try:
    from web3 import Web3
except (ImportError, AttributeError):
    Web3 = None

app = Flask(__name__)
# Load environment from .env file (if present)
load_dotenv()
# Secret should come from environment in production
app.secret_key = os.getenv("FLASK_SECRET_KEY", "dev-secret")
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SECURE"] = os.getenv("SESSION_COOKIE_SECURE", "0") == "1"
app.config["SESSION_COOKIE_SAMESITE"] = os.getenv("SESSION_COOKIE_SAMESITE", "Lax")
app.config["PREFERRED_URL_SCHEME"] = os.getenv("PREFERRED_URL_SCHEME", "https")
# Ensure Flask-WTF CSRF is disabled (defensive in case extension is present)
app.config["WTF_CSRF_ENABLED"] = False
app.config["WTF_CSRF_CHECK_DEFAULT"] = False


# Template-safe url_for wrapper: return url_for when available,
# otherwise provide a sensible literal fallback for known endpoints.
def safe_url_for(endpoint, **values):
    try:
        return url_for(endpoint, **values)
    except Exception:
        # Known fallback for admin campaign sync
        if endpoint == "admin_campaign_sync" and "campaign_id" in values:
            return f"/admin/campaigns/sync/{values.get('campaign_id')}"
        # Generic fallback: return hash to avoid breaking the page
        return "#"

app.jinja_env.globals["safe_url_for"] = safe_url_for


@app.context_processor
def inject_safe_url_for():
    return {"safe_url_for": safe_url_for}

# Sentry integration for optional monitoring
if os.getenv("SENTRY_DSN"):
    if sentry_sdk is None:
        print("⚠️ SENTRY_DSN diberikan tetapi sentry-sdk belum terpasang")
    elif FlaskIntegration is None:
        print(
            "⚠️ SENTRY_DSN diberikan tetapi FlaskIntegration tidak tersedia."
            " Pastikan blinker terpasang atau gunakan SENTRY_DSN hanya di lingkungan yang mendukungnya."
        )
    else:
        sentry_sdk.init(
            dsn=os.getenv("SENTRY_DSN"),
            integrations=[FlaskIntegration()],
            traces_sample_rate=float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0.0")),
            environment=os.getenv("FLASK_ENV", "production"),
        )
        app.logger.info("Sentry initialized")

log_level = os.getenv("LOG_LEVEL", "INFO").upper()
logging.basicConfig(level=log_level)
app.logger.setLevel(log_level)

if os.getenv("USE_PROXY_FIX", "0") == "1":
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)

# --- KONFIGURASI UPLOAD ---
UPLOAD_FOLDER = "static/uploads"
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "gif"}

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER

# Buat folder uploads otomatis jika belum ada
os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

rate_limit_store = {}
RATE_LIMIT_WINDOW = int(os.getenv("RATE_LIMIT_WINDOW_SECONDS", "60"))
RATE_LIMIT_MAX_REQUESTS = int(os.getenv("RATE_LIMIT_MAX_REQUESTS", "30"))


def cleanup_rate_limits():
    cutoff = time.time() - RATE_LIMIT_WINDOW
    for key, timestamps in list(rate_limit_store.items()):
        valid = [t for t in timestamps if t > cutoff]
        if valid:
            rate_limit_store[key] = valid
        else:
            del rate_limit_store[key]


@app.before_request
def apply_rate_limit():
    if request.endpoint in ("static", None) or request.method == "OPTIONS":
        return

    client_ip = request.headers.get("X-Forwarded-For", request.remote_addr) or "unknown"
    if "," in client_ip:
        client_ip = client_ip.split(",")[0].strip()

    key = f"{client_ip}:{request.endpoint}"
    now = time.time()
    cleanup_rate_limits()
    timestamps = rate_limit_store.get(key, [])
    timestamps = [ts for ts in timestamps if ts > now - RATE_LIMIT_WINDOW]
    if len(timestamps) >= RATE_LIMIT_MAX_REQUESTS:
        response = jsonify({"error": "Terlalu banyak permintaan. Coba lagi nanti."})
        response.status_code = 429
        return response
    timestamps.append(now)
    rate_limit_store[key] = timestamps


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


# --- 1. KONEKSI BLOCKCHAIN ---
default_ganache_url = os.getenv("GANACHE_URL", "http://127.0.0.1:7545")
try_urls = [default_ganache_url]
if "127.0.0.1:7545" in default_ganache_url:
    try_urls.append("http://host.docker.internal:7545")
elif "host.docker.internal:7545" in default_ganache_url:
    try_urls.append("http://127.0.0.1:7545")

if Web3 is None or os.getenv("DISABLE_BLOCKCHAIN", "0") == "1":
    web3 = None
    ganache_url = default_ganache_url
    print("⚠️ WARNING: Web3 tidak tersedia atau blockchain dinonaktifkan")
else:
    web3 = None
    ganache_url = None
    connected = False
    for url in try_urls:
        candidate = Web3(Web3.HTTPProvider(url))
        is_connected = False
        if hasattr(candidate, "is_connected"):
            is_connected = candidate.is_connected()
        elif hasattr(candidate, "isConnected"):
            is_connected = candidate.isConnected()

        print(f"🔎 Mencoba Ganache di {url}: {'OK' if is_connected else 'GAGAL'}")
        if is_connected:
            web3 = candidate
            ganache_url = url
            connected = True
            break

    if not connected:
        web3 = Web3(Web3.HTTPProvider(default_ganache_url))
        ganache_url = default_ganache_url
        print("⚠️ WARNING: Ganache tidak terhubung")
    else:
        print(f"✅ Ganache terhubung via {ganache_url}")


def load_contract():
    if web3 is None:
        return None

    try:
        with open("build/contracts/BookDonation.json") as f:
            contract_json = json.load(f)
        contract_abi = contract_json["abi"]
        network_ids = list(contract_json.get("networks", {}).keys())
        if len(network_ids) > 0:
            latest_id = network_ids[-1]
            contract_address = contract_json["networks"][latest_id]["address"]
            return web3.eth.contract(address=contract_address, abi=contract_abi)
        else:
            return None
    except Exception:
        return None


contract = load_contract()
print("CONTRACT LOADED:", contract)

if contract is None:
    print("⚠️ WARNING: Smart contract belum ter-load")
else:
    print("✅ Smart contract siap digunakan")


def is_blockchain_ready():
    return web3 is not None and contract is not None


def sync_campaign_status_from_chain(campaign):
    """
    Query the on-chain campaign and update CampaignModel.status accordingly.
    IMPORTANT: Only mark as Closed if deadline has passed (local deadline takes precedence).
    """
    if web3 is None or contract is None:
        return
    if campaign is None or campaign.blockchain_id is None:
        return
    try:
        onchain = contract.functions.campaigns(campaign.blockchain_id).call()
        is_open = bool(onchain[4])
        
        # Priority: Local deadline takes precedence over blockchain status
        if campaign.is_expired():
            new_status = "Closed"
        else:
            new_status = "Active" if is_open else "Active"  # Keep Active unless deadline passed
        
        if (campaign.status or "").strip().capitalize() != new_status:
            campaign.status = new_status
            sqlalchemy_db.session.add(campaign)
            sqlalchemy_db.session.commit()
    except Exception:
        app.logger.debug("Failed to sync campaign status from chain for id %s", campaign.id)


def is_valid_wallet_address(address):
    if web3 is None:
        return (
            isinstance(address, str) and address.startswith("0x") and len(address) == 42
        )

    return web3.is_address(address)


# Ekspos objek blockchain ke konfigurasi aplikasi agar blueprint dapat mengaksesnya
app.config["WEB3"] = web3
app.config["CONTRACT"] = contract
# Optional server-side signer (raw private key hex, do NOT commit to repo)
app.config['SERVER_PRIVATE_KEY'] = os.getenv('SERVER_PRIVATE_KEY')

try:
    from eth_account import Account
except Exception:
    Account = None


@app.after_request
def set_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer-when-downgrade")
    response.headers.setdefault("Permissions-Policy", "interest-cohort=()")
    if app.config["PREFERRED_URL_SCHEME"] == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


@app.route("/healthz")
def healthz():
    web3_status = "enabled" if is_blockchain_ready() else "disabled"
    payload = {
        "status": "ok",
        "timestamp": datetime.utcnow().isoformat() + "Z",
        "blockchain": web3_status,
        "database": bool(app.config.get("SQLALCHEMY_DATABASE_URI")),
    }

    if is_blockchain_ready() and contract is not None:
        payload["contract_address"] = contract.address
        payload["contract_balance"] = web3_from_wei(
            web3.eth.get_balance(contract.address), "ether"
        )
        payload["network_id"] = web3.eth.chain_id

    return jsonify(payload)


def web3_to_wei(value, unit="ether"):
    if web3 is None:
        raise RuntimeError("Web3 belum diinisialisasi")

    if hasattr(web3, "to_wei"):
        return web3.to_wei(value, unit)
    if hasattr(web3, "toWei"):
        return web3.toWei(value, unit)
    if hasattr(Web3, "to_wei"):
        return Web3.to_wei(value, unit)
    if hasattr(Web3, "toWei"):
        return Web3.toWei(value, unit)
    raise AttributeError("Web3 object has no wei conversion method")


def web3_from_wei(value, unit="ether"):
    if web3 is None:
        raise RuntimeError("Web3 belum diinisialisasi")

    if hasattr(web3, "from_wei"):
        return web3.from_wei(value, unit)
    if hasattr(web3, "fromWei"):
        return web3.fromWei(value, unit)
    if hasattr(Web3, "from_wei"):
        return Web3.from_wei(value, unit)
    if hasattr(Web3, "fromWei"):
        return Web3.fromWei(value, unit)
    raise AttributeError("Web3 object has no fromWei conversion method")


def make_web3_tx_params(from_address, value=0):
    if web3 is None:
        raise RuntimeError("Web3 belum diinisialisasi")

    tx_params = {
        "from": from_address,
        "nonce": web3.eth.get_transaction_count(from_address, "pending"),
    }

    if value:
        tx_params["value"] = value

    gas_price_gwei = os.getenv("WEB3_GAS_PRICE_GWEI")
    if gas_price_gwei:
        tx_params["gasPrice"] = web3_to_wei(int(gas_price_gwei), "gwei")
    else:
        tx_params["gasPrice"] = web3.eth.gas_price

    return tx_params


def send_contract_tx(
    contract_function,
    from_address,
    value=0,
    retries=None,
    gas_multiplier=1.2,
    timeout=120,
):
    max_retries = int(os.getenv("WEB3_TX_RETRY_COUNT", retries or 3))
    tx_timeout = int(os.getenv("WEB3_TX_TIMEOUT", timeout))
    buffer = float(os.getenv("WEB3_GAS_MULTIPLIER", gas_multiplier))

    last_error = None
    for attempt in range(1, max_retries + 1):
        tx_params = make_web3_tx_params(from_address, value=value)

        try:
            try:
                gas_estimate = contract_function.estimateGas(tx_params)
                tx_params["gas"] = int(gas_estimate * buffer)
            except Exception:
                pass

            tx_hash = contract_function.transact(tx_params)
            receipt = web3.eth.wait_for_transaction_receipt(tx_hash, timeout=tx_timeout)

            if receipt.status == 1:
                return tx_hash, receipt

            last_error = ValueError(
                f"Transaction receipt status indicates failure: {receipt.status}"
            )
        except Exception as e:
            last_error = e
            if attempt == max_retries:
                break

            if (
                "replacement transaction underpriced" in str(e).lower()
                or "nonce too low" in str(e).lower()
            ):
                tx_params["gasPrice"] = int(
                    tx_params.get("gasPrice", web3.eth.gas_price) * 1.25
                )

            time.sleep(attempt * 1.5)
            continue

    raise last_error


def sign_and_send_contract_tx(contract_function, from_address, private_key, value=0, timeout=120):
    """Build, sign (with private key) and send raw transaction via web3.
    Returns (tx_hash, receipt)
    """
    if web3 is None:
        raise RuntimeError("Web3 belum diinisialisasi")
    if Account is None:
        raise RuntimeError("eth_account library tidak tersedia untuk signing")

    # Build base params
    tx_params = {
        'from': from_address,
        'value': value,
        'nonce': web3.eth.get_transaction_count(from_address, 'pending'),
        'chainId': getattr(web3.eth, 'chain_id', None) or web3.net.version,
        'gasPrice': web3.eth.gas_price,
    }

    try:
        # Estimate gas if possible
        gas_est = contract_function.estimateGas({'from': from_address, 'value': value})
        tx_params['gas'] = int(gas_est * float(os.getenv('WEB3_GAS_MULTIPLIER', '1.2')))
    except Exception:
        # Leave gas to default if estimate fails
        pass

    # Build transaction dict
    tx = contract_function.buildTransaction(tx_params)

    signed = Account.sign_transaction(tx, private_key)
    tx_hash = web3.eth.send_raw_transaction(signed.rawTransaction)
    receipt = web3.eth.wait_for_transaction_receipt(tx_hash, timeout=timeout)
    return tx_hash, receipt


# --- 2. DATABASE SETUP ---
# Database file can be overridden via environment variable
DATABASE = os.getenv("DATABASE", "debooks.db")

# Simpan nama database di konfigurasi untuk akses dari blueprint
app.config["DATABASE"] = DATABASE

# Determine the best database URI for local development and Docker
def build_database_uri():
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        return f"sqlite:///{DATABASE}"

    parsed = urlparse(database_url)
    if parsed.hostname == "db":
        try:
            engine = create_engine(database_url, connect_args={"connect_timeout": 2})
            with engine.connect() as connection:
                pass
            return database_url
        except OperationalError as e:
            fallback_uri = f"sqlite:///{DATABASE}"
            print(
                "⚠️ DATABASE_URL points to Docker service 'db' but it is unreachable.",
                f"Falling back to local SQLite: {fallback_uri}",
            )
            return fallback_uri

    return database_url

app.config["SQLALCHEMY_DATABASE_URI"] = build_database_uri()
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

# Initialize SQLAlchemy (models.py declares db = SQLAlchemy())
sqlalchemy_db.init_app(app)
migrate = Migrate(app, sqlalchemy_db)


def init_db():
    # Use SQLAlchemy to create tables; keep compatibility for environment without alembic
    try:
        sqlalchemy_db.create_all()
    except OperationalError as e:
        print(
            "⚠️ Gagal menginisialisasi database:",
            e,
            "Pastikan `DATABASE_URL` benar atau gunakan local SQLite untuk pengembangan."
        )
        raise

    # Ensure default admin exists
    from models import User as UserModel

    if not UserModel.query.filter_by(username="admin").first():
        pw_hash = generate_password_hash("admin123")
        wallet_address = os.getenv(
            "DEFAULT_ADMIN_WALLET", "0xe6313e6aAf3ac43F951bE89EeF70FBA42f201Be9"
        )
        admin = UserModel(
            username="admin",
            password=pw_hash,
            role="admin",
            wallet_address=wallet_address,
        )
        sqlalchemy_db.session.add(admin)
        sqlalchemy_db.session.commit()


# Create database tables and default admin on every app startup (including Gunicorn)
# Allow tests and other callers to skip automatic DB initialization by setting
# the `SKIP_DB_INIT=1` environment variable. Also detect when pytest is
# running and skip initialization to avoid accidental network DB connections
# during test collection.
RUNNING_PYTEST = any("pytest" in str(p) for p in sys.argv)
if os.getenv("SKIP_DB_INIT", "0") != "1" and not RUNNING_PYTEST:
    with app.app_context():
        init_db()


# --- 3. DECORATORS ---
def login_required(f):
    @functools.wraps(f)
    def decorated_function(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return f(*args, **kwargs)

    return decorated_function


def role_required(required_role):
    def decorator(f):
        @functools.wraps(f)
        def decorated_function(*args, **kwargs):
            if "role" not in session or session["role"] != required_role:
                flash("Akses Ditolak")
                return redirect(url_for("index"))
            return f(*args, **kwargs)

        return decorated_function

    return decorator


# --- 4. ROUTES PUBLIC & AUTH ---


@app.route("/")
def index():
    campaigns = (
        CampaignModel.query.filter_by(status="Active")
        .order_by(CampaignModel.id.desc())
        .all()
    )
    return render_template("index.html", campaigns=campaigns)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form["username"]
        password = request.form["password"]
        wallet = request.form["wallet_address"]
        user = UserModel.query.filter_by(
            username=username, wallet_address=wallet
        ).first()

        if user and check_password_hash(user.password, password):
            session["user_id"] = user.id
            session["role"] = user.role
            session["username"] = user.username
            session["wallet"] = user.wallet_address

            if user.role == "admin":
                return redirect(url_for("admin_dashboard"))
            elif user.role == "kreator":
                return redirect(url_for("kreator_dashboard"))
            else:
                return redirect(url_for("donatur_dashboard"))
        else:
            flash("Username atau Password salah.")

    return render_template("login.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form["username"]
        password = request.form["password"]
        role = request.form["role"]
        wallet = request.form["wallet_address"]
        admin_code = request.form.get("admin_code", "").strip()
        error = None

        if not username:
            error = "Username wajib diisi."
        elif not password:
            error = "Password wajib diisi."
        elif role not in ["donatur", "kreator", "admin"]:
            error = "Peran tidak valid."
        elif not is_valid_wallet_address(wallet):
            error = "Wallet address tidak valid."
        elif UserModel.query.filter_by(username=username).first() is not None:
            error = f"Username '{username}' sudah dipakai."
        elif role == "admin":
            admin_code_expected = os.getenv("ADMIN_REGISTRATION_CODE", "admin123")
            if not admin_code:
                error = "Kode admin wajib diisi untuk mendaftar sebagai admin."
            elif admin_code != admin_code_expected:
                error = "Kode admin tidak valid."

        if error is None:
            hashed_pw = generate_password_hash(password)
            user = UserModel(
                username=username, password=hashed_pw, role=role, wallet_address=wallet
            )
            sqlalchemy_db.session.add(user)
            sqlalchemy_db.session.commit()
            flash(f"Registrasi berhasil! Wallet: {wallet[:6]}...")
            return redirect(url_for("login"))

        flash(error)

    return render_template("register.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


# --- 5. ROUTES DONATUR ---


@app.route("/donatur/dashboard")
@login_required
@role_required("donatur")
def donatur_dashboard():
    campaigns = (
        CampaignModel.query
        .filter(CampaignModel.status.in_(["Active", "Pending"]))
        .order_by(CampaignModel.id.desc())
        .all()
    )
    return render_template("donatur_dashboard.html", campaigns=campaigns)


# >>> ROUTE BARU: DETAIL KAMPANYE DONATUR (Lihat Profil Dulu) <<<
@app.route("/donatur/campaign/<int:campaign_id>")
@login_required
@role_required("donatur")
def donatur_campaign_detail(campaign_id):
    campaign = CampaignModel.query.get(campaign_id)
    if not campaign:
        flash("Kampanye tidak ditemukan.")
        return redirect(url_for("donatur_dashboard"))

    creator = UserModel.query.get(campaign.creator_id)
    campaign_data = campaign
    if creator:
        campaign_data.creator_name = creator.username

    confirmed_transactions = (
        TransactionModel.query.filter_by(
            campaign_id=campaign_id,
            status="confirmed",
        ).all()
    )
    total_amount = sum((t.amount_eth or 0) for t in confirmed_transactions)
    progress_percent = 0
    if campaign.target_amount and campaign.target_amount > 0:
        progress_percent = min(
            100,
            round((total_amount / campaign.target_amount) * 100, 1),
        )

    recent_donors = (
        DonationModel.query
        .filter_by(campaign_id=campaign_id)
        .order_by(DonationModel.id.desc())
        .limit(5)
        .all()
    )
    faq_items = [
        {
            "question": "Bagaimana cara kampanye ini divalidasi?",
            "answer": "Admin meninjau dokumentasi kreator dan bukti kebutuhan sebelum kampanye diaktifkan.",
        },
        {
            "question": "Apa yang terjadi jika donasi gagal?",
            "answer": "Jika transaksi on-chain gagal, donasi tidak akan tercatat, dan Anda dapat mencoba lagi nanti.",
        },
        {
            "question": "Bagaimana donatur tahu bukunya sampai?",
            "answer": (
                "Admin akan mengupdate status pengiriman dan kreator dapat melihat "
                "status logistik di dashboard mereka."
            ),
        },
    ]

    return render_template(
        "donatur_campaign_detail.html",
        campaign=campaign_data,
        progress_percent=progress_percent,
        total_amount=total_amount,
        recent_donors=recent_donors,
        faq_items=faq_items,
    )


@app.route("/donatur/donate/<int:campaign_id>", methods=["GET", "POST"])
@login_required
@role_required("donatur")
def donatur_form(campaign_id):
    if request.method == "POST":
        if not is_blockchain_ready():
            flash(
                "Blockchain belum tersedia. Pastikan Ganache dan smart contract sudah dideploy."
            )
            return redirect(url_for("donatur_campaign_detail", campaign_id=campaign_id))

        name = request.form["name"]
        email = request.form["email"]
        phone = request.form["phone"]
        title = request.form["book_title"]
        qty = request.form["book_qty"]

        book_summary = f"{title} (Qty: {qty})"
        amount_eth = float(request.form.get("amount", 0.001))
        amount_wei = web3_to_wei(amount_eth, "ether")
        # --- Periksa HANYA deadline (bukan blockchain status) sebelum mengirim transaksi ---
        try:
            campaign = CampaignModel.query.get(campaign_id)
            if not campaign or campaign.blockchain_id is None:
                flash(
                    "Campaign belum terdaftar di blockchain. Harap hubungi admin atau buat ulang campaign dengan blockchain aktif."
                )
                return redirect(url_for("donatur_campaign_detail", campaign_id=campaign_id))

            # ONLY check local deadline - campaigns close only when deadline passes
            if campaign.is_expired():
                flash("Kampanye sudah melewati deadline. Tidak dapat melakukan donasi.")
                return redirect(url_for("donatur_campaign_detail", campaign_id=campaign_id))
        except Exception as e:
            app.logger.debug("Error checking campaign status: %s", e)
            flash("Gagal memeriksa status kampanye. Coba lagi nanti.")
            return redirect(url_for("donatur_campaign_detail", campaign_id=campaign_id))

        try:
            # Use the on-chain campaign id when creating the transaction
            onchain_id = campaign.blockchain_id
            tx_hash, receipt = send_contract_tx(
                contract.functions.donate(onchain_id, book_summary),
                session["wallet"],
                value=amount_wei,
            )

            donation = DonationModel(
                campaign_id=campaign_id,
                donor_id=session["user_id"],
                donor_name=name,
                donor_email=email,
                donor_phone=phone,
                book_title=title,
                book_qty=qty,
                book_details=book_summary,
                tx_hash=tx_hash,
            )
            sqlalchemy_db.session.add(donation)
            sqlalchemy_db.session.commit()

            flash("Donasi Langsung Berhasil! Tercatat di Blockchain.")
            return redirect(url_for("donatur_status"))

        except Exception as e:
            # Tampilkan pesan yang lebih ramah; deteksi revert umum
            msg = str(e)
            if "revert" in msg.lower():
                flash("Error Blockchain: transaksi dibatalkan oleh smart contract (mungkin kampanye ditutup).")
            else:
                flash(f"Error Blockchain: {msg}")

    campaign = CampaignModel.query.get(campaign_id)
    return render_template("donatur_form.html", campaign=campaign)


@app.route("/donatur/pledge/<int:campaign_id>", methods=["GET", "POST"])
@login_required
@role_required("donatur")
def donatur_pledge(campaign_id):
    if request.method == "POST":
        name = request.form["name"]
        email = request.form["email"]
        phone = request.form["phone"]
        book_title = request.form["book_title"]
        book_qty = request.form["book_qty"]

        shipping_date = request.form["shipping_date"]
        method = request.form["method"]
        condition = request.form["condition"]
        weight = request.form["weight"]

        pledge = PledgeModel(
            campaign_id=campaign_id,
            donor_id=session["user_id"],
            donor_name=name,
            donor_email=email,
            donor_phone=phone,
            book_title=book_title,
            book_qty=book_qty,
            shipping_date=shipping_date,
            shipping_method=method,
            book_condition=condition,
            estimated_weight=weight,
        )
        sqlalchemy_db.session.add(pledge)
        sqlalchemy_db.session.commit()

        flash("Janji Donasi Berhasil Disimpan! Silakan kirim buku Anda sesuai jadwal.")
        return redirect(url_for("donatur_status"))

    campaign = CampaignModel.query.get(campaign_id)
    return render_template("donatur_pledge.html", campaign=campaign)


@app.route("/donatur/status")
@login_required
@role_required("donatur")
def donatur_status():
    donations = (
        DonationModel.query.options(joinedload(DonationModel.campaign))
        .filter_by(donor_id=session["user_id"])
        .order_by(DonationModel.id.desc())
        .all()
    )
    pledges = (
        PledgeModel.query.filter_by(donor_id=session["user_id"])
        .order_by(PledgeModel.id.desc())
        .all()
    )
    return render_template("donatur_status.html", donations=donations, pledges=pledges)


# --- 6. ROUTES KREATOR ---


@app.route("/kreator/dashboard")
@login_required
@role_required("kreator")
def kreator_dashboard():
    rows = CampaignModel.query.filter_by(creator_id=session["user_id"]).all()

    campaigns = []
    for c in rows:
        donation_count = DonationModel.query.filter_by(campaign_id=c.id).count()
        pledge_count = PledgeModel.query.filter_by(campaign_id=c.id).count()
        campaigns.append(
            {
                "id": c.id,
                "title": c.title,
                "category": c.category or "-",
                "location": c.location or "-",
                "image_filename": c.image_filename,
                "target_amount": c.target_amount or 0,
                "deadline": c.deadline or "-",
                "status": (c.status or "Pending").strip().capitalize(),
                "donation_count": donation_count,
                "pledge_count": pledge_count,
            }
        )

    return render_template("kreator_dashboard.html", campaigns=campaigns)


@app.route("/kreator/create", methods=["GET", "POST"])
@login_required
@role_required("kreator")
def kreator_create():
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        category = request.form.get("category", "").strip()
        location = request.form.get("location", "").strip()
        deadline = request.form.get("deadline", "").strip()
        desc = request.form.get("desc", "").strip()
        creator_bio = request.form.get("creator_bio", "").strip()
        instagram_link = request.form.get("instagram_link", "").strip()
        image_filename = None
        errors = []

        if not title or len(title) < 10:
            errors.append("Judul kampanye harus minimal 10 karakter.")
        if len(title) > 120:
            errors.append("Judul kampanye terlalu panjang (maks 120 karakter).")
        if not desc:
            errors.append("Deskripsi kampanye wajib diisi.")
        if not creator_bio or len(creator_bio) < 20:
            errors.append("Deskripsi kreator harus lebih jelas dan minimal 20 karakter.")
        if not category:
            errors.append("Kategori kampanye wajib dipilih.")
        if not location:
            errors.append("Lokasi kampanye wajib diisi.")
        if not deadline:
            errors.append("Deadline kampanye wajib diisi.")
        try:
            target = float(request.form.get("target", "0"))
            if target <= 0:
                errors.append("Target ETH harus bernilai lebih dari 0.")
        except ValueError:
            target = 0
            errors.append("Target ETH harus berupa angka yang valid.")

        if instagram_link and not instagram_link.replace("_", "").isalnum():
            errors.append("Username Instagram hanya boleh huruf, angka, dan underscore.")

        if "image" in request.files:
            file = request.files["image"]
            if file and allowed_file(file.filename):
                filename = secure_filename(file.filename)
                file.save(os.path.join(app.config["UPLOAD_FOLDER"], filename))
                image_filename = filename
            elif file and file.filename:
                errors.append("Format gambar tidak didukung. Gunakan PNG, JPG, JPEG, atau GIF.")

        if errors:
            for err in errors:
                flash(err)
            return render_template("kreator_create.html")

        if not is_blockchain_ready():
            campaign = CampaignModel(
                blockchain_id=None,
                creator_id=session["user_id"],
                title=title,
                description=desc,
                creator_bio=creator_bio,
                instagram_link=instagram_link,
                category=category,
                location=location,
                deadline=deadline,
                image_filename=image_filename,
                target_amount=target,
                status="Pending",
            )
            sqlalchemy_db.session.add(campaign)
            sqlalchemy_db.session.commit()

            flash(
                "Kampanye disimpan. Blockchain belum tersedia, tetapi data sudah tercatat di platform."
            )
            return redirect(url_for("kreator_dashboard"))

        try:
            target_wei = web3_to_wei(target, "ether")
            campaign_fee_wei = web3_to_wei(0.01, "ether")

            tx_hash, receipt = send_contract_tx(
                contract.functions.createCampaignPaid(target_wei),
                session["wallet"],
                value=campaign_fee_wei,
            )

            blockchain_id = contract.functions.campaignCount().call()
            campaign = CampaignModel(
                blockchain_id=blockchain_id,
                creator_id=session["user_id"],
                title=title,
                description=desc,
                creator_bio=creator_bio,
                instagram_link=instagram_link,
                category=category,
                location=location,
                deadline=deadline,
                image_filename=image_filename,
                target_amount=target,
                status="Active",
            )
            sqlalchemy_db.session.add(campaign)
            sqlalchemy_db.session.commit()

            flash("Kampanye Berhasil Dibuat! Sudah bisa menerima donasi.")
            return redirect(url_for("kreator_dashboard"))

        except Exception as e:
            app.logger.exception("Blockchain campaign creation error")
            flash(f"Gagal deploy ke Blockchain: {e}")

    return render_template("kreator_create.html")


@app.route("/kreator/campaign/<int:campaign_id>")
@login_required
@role_required("kreator")
def kreator_campaign_detail(campaign_id):
    campaign = CampaignModel.query.filter_by(
        id=campaign_id, creator_id=session["user_id"]
    ).first()
    if not campaign:
        flash("Kampanye tidak ditemukan atau Anda tidak memiliki akses.")
        return redirect(url_for("kreator_dashboard"))

    donations = (
        DonationModel.query.filter_by(campaign_id=campaign_id)
        .order_by(DonationModel.id.desc())
        .all()
    )
    pledges = (
        PledgeModel.query.filter_by(campaign_id=campaign_id)
        .order_by(PledgeModel.id.desc())
        .all()
    )

    donation_status_counts = {"Pending": 0, "Shipped": 0, "Received": 0}
    for item in donations:
        if item.shipping_status in donation_status_counts:
            donation_status_counts[item.shipping_status] += 1

    return render_template(
        "kreator_campaign_detail.html",
        campaign=campaign,
        donations=donations,
        pledges=pledges,
        donation_status_counts=donation_status_counts,
    )


# --- 7. ROUTES ADMIN ---


@app.route("/admin/dashboard")
@login_required
@role_required("admin")
def admin_dashboard():
    total_users = UserModel.query.count()
    total_campaigns = CampaignModel.query.count()
    total_donations = DonationModel.query.count()
    pending_campaigns = CampaignModel.query.filter_by(status="Pending").count()
    pending_transactions = TransactionModel.query.filter_by(status="pending").count()
    active_campaigns = CampaignModel.query.filter_by(status="Active").count()
    conversion_rate = (
        round((total_donations / total_campaigns) * 100, 1)
        if total_campaigns > 0
        else 0.0
    )

    contract_ready = is_blockchain_ready() and contract is not None
    contract_address = contract.address if contract_ready else None
    contract_balance_eth = None
    chain_id = None
    if contract_ready:
        try:
            contract_balance_eth = web3_from_wei(
                web3.eth.get_balance(contract.address), "ether"
            )
            chain_id = web3.eth.chain_id
        except Exception:
            contract_balance_eth = None

    return render_template(
        "admin_dashboard.html",
        total_donatur=total_users,
        total_campaigns=total_campaigns,
        total_donations=total_donations,
        pending_campaigns=pending_campaigns,
        pending_transactions=pending_transactions,
        active_campaigns=active_campaigns,
        conversion_rate=conversion_rate,
        contract_ready=contract_ready,
        ganache_provider=ganache_url,
        contract_address=contract_address,
        contract_balance_eth=contract_balance_eth,
        chain_id=chain_id,
    )


@app.route("/admin/analytics")
@login_required
@role_required("admin")
def admin_analytics():
    today = datetime.utcnow().date()
    days = [today - timedelta(days=i) for i in range(6, -1, -1)]
    labels = [d.strftime("%d %b") for d in days]

    rows = (
        sqlalchemy_db.session.query(
            func.date(TransactionModel.created_at).label("date"),
            func.count(TransactionModel.id).label("count"),
        )
        .filter(TransactionModel.created_at >= today - timedelta(days=6))
        .group_by(func.date(TransactionModel.created_at))
        .all()
    )
    counts_by_day = {row.date: row.count for row in rows}
    donations_by_day = [counts_by_day.get(d, 0) for d in days]

    total_campaigns = CampaignModel.query.count()
    active_campaigns = CampaignModel.query.filter_by(status="Active").count()
    pending_campaigns = CampaignModel.query.filter_by(status="Pending").count()
    pending_transactions = TransactionModel.query.filter_by(status="pending").count()

    return render_template(
        "admin_analytics.html",
        labels=labels,
        donations_by_day=donations_by_day,
        total_campaigns=total_campaigns,
        active_campaigns=active_campaigns,
        pending_campaigns=pending_campaigns,
        pending_transactions=pending_transactions,
    )


@app.route("/admin/users")
@login_required
@role_required("admin")
def admin_users():
    users = UserModel.query.order_by(UserModel.id.desc()).all()
    return render_template("admin_users.html", users=users)


@app.route("/admin/users/delete/<int:user_id>", methods=["GET", "POST"])
@login_required
@role_required("admin")
def admin_delete_user(user_id):
    user = UserModel.query.get(user_id)
    if not user:
        flash("User tidak ditemukan.")
        return redirect(url_for("admin_users"))
    
    # Prevent deleting the admin account
    if user.username == "admin":
        flash("Akun admin utama tidak dapat dihapus.")
        return redirect(url_for("admin_users"))
    
    username = user.username
    try:
        sqlalchemy_db.session.delete(user)
        sqlalchemy_db.session.commit()
        flash(f"User '{username}' berhasil dihapus.")
    except Exception as e:
        sqlalchemy_db.session.rollback()
        app.logger.exception(f"Error deleting user {user_id}")
        flash(f"Gagal menghapus user: {str(e)}")
    
    return redirect(url_for("admin_users"))


@app.route("/admin/campaigns")
@login_required
@role_required("admin")
def admin_campaigns():
    campaigns = CampaignModel.query.order_by(CampaignModel.id.desc()).all()
    # attach creator_name for template
    for c in campaigns:
        creator = UserModel.query.get(c.creator_id)
        c.creator_name = creator.username if creator else "-"
    return render_template("admin_campaigns.html", campaigns=campaigns)


# >>> ADMIN DETAIL KAMPANYE (LOGISTIK) <<<


@app.route("/admin/campaign/<int:campaign_id>")
@login_required
@role_required("admin")
def admin_campaign_detail(campaign_id):
    campaign = CampaignModel.query.get(campaign_id)
    creator = UserModel.query.get(campaign.creator_id) if campaign else None
    if campaign and creator:
        campaign.creator_name = creator.username
        campaign.creator_wallet = creator.wallet_address

    donations = (
        DonationModel.query.filter_by(campaign_id=campaign_id)
        .order_by(DonationModel.id.desc())
        .all()
    )
    pledges = (
        PledgeModel.query.filter_by(campaign_id=campaign_id)
        .order_by(PledgeModel.id.desc())
        .all()
    )

    donation_status_counts = {"Pending": 0, "Shipped": 0, "Received": 0}
    for d in donations:
        if d.shipping_status in donation_status_counts:
            donation_status_counts[d.shipping_status] += 1

    return render_template(
        "admin_campaign_detail.html",
        campaign=campaign,
        donations=donations,
        pledges=pledges,
        donation_status_counts=donation_status_counts,
    )


# ===============================
# ADMIN APPROVE / REJECT CAMPAIGN
# ===============================
@app.route("/admin/campaign/status/<int:campaign_id>/<string:action>")
@login_required
@role_required("admin")
def admin_campaign_status(campaign_id, action):
    campaign = CampaignModel.query.get(campaign_id)
    if not campaign:
        flash("Campaign tidak ditemukan")
        return redirect(url_for("admin_campaigns"))

    # ===============================
    # APPROVE
    # ===============================
    if action == "approve":
        if not is_blockchain_ready():
            flash(
                "Blockchain belum tersedia. Pastikan Ganache dan smart contract sudah dideploy."
            )
        elif campaign.blockchain_id is None:
            flash(
                "Campaign belum didaftarkan di blockchain. Harap buat campaign ulang dengan blockchain aktif."
            )
        else:
            try:
                contract_balance = web3.eth.get_balance(contract.address)
                campaign_fee = contract.functions.campaignFee().call()

                if contract_balance < campaign_fee:
                    flash(
                        "Gagal approve campaign: kontrak smart contract tidak memiliki dana yang cukup untuk membayar fee. "
                        f"Saldo kontrak saat ini {web3_from_wei(contract_balance, 'ether')} ETH, "
                        f"fee yang dibutuhkan {web3_from_wei(campaign_fee, 'ether')} ETH."
                    )
                else:
                    tx_hash, receipt = send_contract_tx(
                        contract.functions.approveCampaignAndPay(campaign.blockchain_id),
                        session["wallet"],
                    )

                    # setelah transaksi approve di-chain, sinkronkan status dari chain
                    sync_campaign_status_from_chain(campaign)

                    flash("Campaign berhasil DISETUJUI & diaktifkan (status disinkronkan dari blockchain)")

            except Exception as e:
                app.logger.exception("Blockchain approval error")
                flash(f"Gagal approve campaign: {e}")

    # ===============================
    # REJECT
    # ===============================
    elif action == "reject":
        campaign.status = "Rejected"
        sqlalchemy_db.session.add(campaign)
        sqlalchemy_db.session.commit()
        flash("Campaign berhasil DITOLAK")

    # berikan aksi sinkron manual juga
    else:
        flash("Aksi tidak valid")

    return redirect(url_for("admin_campaign_detail", campaign_id=campaign_id))


@app.route("/admin/campaigns/sync/<int:campaign_id>")
@login_required
@role_required("admin")
def admin_campaign_sync(campaign_id):
    campaign = CampaignModel.query.get(campaign_id)
    if not campaign:
        flash("Campaign tidak ditemukan")
        return redirect(url_for("admin_campaigns"))

    try:
        sync_campaign_status_from_chain(campaign)
        flash("Sinkronisasi status kampanye dari blockchain selesai.")
    except Exception as e:
        flash(f"Sinkronisasi gagal: {e}")

    return redirect(url_for("admin_campaign_detail", campaign_id=campaign_id))


@app.route("/admin/logistics/update/<string:type>/<int:id>/<string:status>")
@login_required
@role_required("admin")
def update_logistics(type, id, status):
    if type == "donation":
        d = DonationModel.query.get(id)
        if d:
            d.shipping_status = status
            camp_id = d.campaign_id
            sqlalchemy_db.session.add(d)
            sqlalchemy_db.session.commit()
    elif type == "pledge":
        p = PledgeModel.query.get(id)
        if p:
            p.status = status
            camp_id = p.campaign_id
            sqlalchemy_db.session.add(p)
            sqlalchemy_db.session.commit()

    flash(f"Status logistik berhasil diperbarui menjadi: {status}")
    return redirect(url_for("admin_campaign_detail", campaign_id=camp_id))


# Register transactions blueprint (routes for professional transaction flow)

def _register_transaction_fallback_routes():
    @app.route('/transactions/contract_info')
    def transactions_contract_info():
        build_path = os.path.join(app.root_path, 'build', 'contracts', 'BookDonation.json')
        try:
            with open(build_path) as f:
                cj = json.load(f)
                abi = cj.get('abi')
                networks = cj.get('networks', {})
                address = None
                if networks:
                    latest = list(networks.keys())[-1]
                    address = networks[latest].get('address')
                return jsonify({'abi': abi, 'address': address})
        except Exception as inner_e:
            return jsonify({'error': str(inner_e)}), 500

    @app.route('/transactions/blockchain_info/<int:campaign_id>')
    def transactions_blockchain_info(campaign_id):
        campaign = CampaignModel.query.get(campaign_id)
        if campaign is None or campaign.blockchain_id is None:
            return jsonify({
                'blockchain_id': None,
                'error': 'Campaign belum terdaftar di blockchain atau tidak ditemukan.',
            }), 404
        return jsonify({'blockchain_id': campaign.blockchain_id})

    print('✅ Fallback transaction routes registered directly on app')

try:
    from transactions import bp as transactions_bp

    app.register_blueprint(transactions_bp)

    if os.getenv("SKIP_PENDING_SCHEDULER", "0") != "1":
        # Background scheduler: periksa pending tx setiap 30 detik
        def _background_pending_checker():
            from transactions.routes import process_pending_transactions

            with app.app_context():
                while True:
                    try:
                        updated = process_pending_transactions()
                        if updated:
                            print(f"[scheduler] Updated {updated} pending tx(s)")
                    except Exception as e:
                        print("[scheduler] error:", e)
                    time.sleep(30)

        t = threading.Thread(target=_background_pending_checker, daemon=True)
        t.start()
    else:
        print(
            "⚠️ SKIP_PENDING_SCHEDULER enabled: background pending checker tidak dijalankan"
        )
except Exception as e:
    print("Could not register transactions blueprint:", e)
    _register_transaction_fallback_routes()
else:
    # Ensure routes exist even when blueprint import succeeds
    if '/transactions/blockchain_info/<int:campaign_id>' not in [str(rule) for rule in app.url_map.iter_rules()]:
        _register_transaction_fallback_routes()

@app.errorhandler(400)
def handle_400(e):
    try:
        # werkzeug HTTPException may have description
        msg = getattr(e, 'description', str(e))
    except Exception:
        msg = ''
    if msg and 'csrf' in msg.lower():
        flash(
            "Terjadi masalah CSRF (token hilang/invalid). Silakan refresh halaman atau login kembali."
        )
        return redirect(request.referrer or url_for("index"))
    return e


@app.errorhandler(BadRequest)
def handle_bad_request(e):
    # fallback for BadRequest exceptions
    try:
        msg = str(e)
    except Exception:
        msg = ''
    if msg and 'csrf' in msg.lower():
        flash(
            "Terjadi masalah CSRF (token hilang/invalid). Silakan refresh halaman atau login kembali."
        )
        return redirect(request.referrer or url_for("index"))
    return e


if __name__ == "__main__":
    with app.app_context():
        init_db()
    app.run(debug=True, use_reloader=False, port=int(os.getenv("PORT", "5000")))

if contract is not None:
    print("Contract address:", contract.address)
else:
    print("Contract address: unavailable")
