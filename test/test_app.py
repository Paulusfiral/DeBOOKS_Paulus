import pytest
from unittest.mock import MagicMock
from werkzeug.security import generate_password_hash

from app import app as flask_app, sqlalchemy_db, send_contract_tx
from models import User, Transaction, Campaign as CampaignModel
from unittest.mock import MagicMock
import app as app_module


@pytest.fixture
def client():
    flask_app.config["TESTING"] = True
    flask_app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"

    with flask_app.app_context():
        sqlalchemy_db.create_all()
        yield flask_app.test_client()
        sqlalchemy_db.session.remove()
        sqlalchemy_db.drop_all()


def create_user(
    username="donatur", password="test123", role="donatur", wallet_address="0x123"
):
    user = User(
        username=username,
        password=generate_password_hash(password),
        role=role,
        wallet_address=wallet_address,
    )
    sqlalchemy_db.session.add(user)
    sqlalchemy_db.session.commit()
    return user


def test_register_and_login_flow(client):
    response = client.post(
        "/register",
        data={
            "username": "testuser",
            "password": "secret123",
            "role": "donatur",
            "wallet_address": "0x1234567890123456789012345678901234567890",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"Registrasi berhasil" in response.data

    response = client.post(
        "/login",
        data={
            "username": "testuser",
            "password": "secret123",
            "wallet_address": "0x1234567890123456789012345678901234567890",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"Dashboard" in response.data or b"logout" in response.data.lower()


def test_protected_route_requires_login(client):
    response = client.get("/donatur/dashboard")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_logged_in_donatur_can_access_dashboard(client):
    user = create_user()

    with client.session_transaction() as sess:
        sess["user_id"] = user.id
        sess["username"] = user.username
        sess["role"] = user.role
        sess["wallet"] = user.wallet_address

    response = client.get("/donatur/dashboard")
    assert response.status_code == 200
    assert b"campaign" in response.data.lower() or b"kampanye" in response.data.lower()


def test_healthz_endpoint(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["status"] == "ok"
    assert "timestamp" in payload
    assert "database" in payload


def test_admin_dashboard_includes_metrics(client):
    admin = create_user(username="adminuser", role="admin", wallet_address="0xabcdefabcdefabcdefabcdefabcdefabcdefabcd")
    tx = Transaction(
        campaign_id=1,
        tx_hash="0xabc",
        sender_id=admin.id,
        sender_wallet=admin.wallet_address,
        recipient_wallet="0xdef",
        amount_eth=0.1,
        amount_wei="100000000000000000",
        status="pending",
    )
    sqlalchemy_db.session.add(tx)
    sqlalchemy_db.session.commit()

    with client.session_transaction() as sess:
        sess["user_id"] = admin.id
        sess["username"] = admin.username
        sess["role"] = admin.role
        sess["wallet"] = admin.wallet_address

    response = client.get("/admin/dashboard")
    assert response.status_code == 200
    # Template wording may vary; assert presence of at least one expected keyword
    assert (b"Total Pengguna" in response.data) or (b"Transaksi" in response.data) or (b"Users" in response.data)


def test_send_contract_tx_success(monkeypatch):
    mocked_web3 = MagicMock()
    mocked_web3.eth.get_transaction_count.return_value = 1
    mocked_web3.eth.gas_price = 1000000000
    mocked_receipt = MagicMock(status=1)
    mocked_web3.eth.wait_for_transaction_receipt.return_value = mocked_receipt

    mocked_contract_fn = MagicMock()
    mocked_contract_fn.estimateGas.return_value = 21000
    mocked_contract_fn.transact.return_value = "0xdeadbeef"

    monkeypatch.setattr("app.web3", mocked_web3)

    tx_hash, receipt = send_contract_tx(mocked_contract_fn, "0x123", value=100)
    assert tx_hash == "0xdeadbeef"
    assert receipt.status == 1
    mocked_contract_fn.estimateGas.assert_called_once()
    mocked_contract_fn.transact.assert_called_once()


def test_donate_closed_campaign_shows_flash(monkeypatch, client):
    # create and login user
    user = create_user()

    with client.session_transaction() as sess:
        sess["user_id"] = user.id
        sess["username"] = user.username
        sess["role"] = user.role
        sess["wallet"] = user.wallet_address

    # Mock contract.functions.campaigns(...).call() to return isOpen = False
    mock_contract = MagicMock()
    mock_campaign_fn = MagicMock()
    mock_campaign_fn.call.return_value = (1, "0xcreator", 100, 0, False)
    mock_contract.functions.campaigns.return_value = mock_campaign_fn
    monkeypatch.setattr(app_module, "contract", mock_contract)

    # Ensure send_contract_tx is not called
    mocked_send = MagicMock()
    monkeypatch.setattr(app_module, "send_contract_tx", mocked_send)

    # create a campaign record so detail page exists after redirect
    campaign = CampaignModel(
        creator_id=user.id,
        title="Help Books",
        description="desc",
        target_amount=1.0,
        status="Active",
    )
    sqlalchemy_db.session.add(campaign)
    sqlalchemy_db.session.commit()

    data = {
        "name": "Tester",
        "email": "t@test.local",
        "phone": "081234",
        "book_title": "Book",
        "book_qty": "1",
        "amount": "0.001",
    }

    resp = client.post(f"/donatur/donate/{campaign.id}", data=data, follow_redirects=True)
    assert resp.status_code == 200
    # Ensure the transaction function was NOT called and a flash alert is present
    mocked_send.assert_not_called()
    assert b"alert" in resp.data
