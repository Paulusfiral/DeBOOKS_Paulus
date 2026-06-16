import os
import sys
import time

from werkzeug.security import generate_password_hash

PROJECT_ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, PROJECT_ROOT)

from app import app
from models import db, User as UserModel, Campaign as CampaignModel, Donation as DonationModel


def main(campaign_db_id=3):
    with app.app_context():
        web3 = app.config.get("WEB3")
        contract = app.config.get("CONTRACT")

        if web3 is None or contract is None:
            print("Blockchain/contract not available in app config")
            sys.exit(2)

        # Ensure campaign exists
        campaign = CampaignModel.query.get(campaign_db_id)
        if not campaign:
            print("Campaign not found in DB")
            sys.exit(1)
        if campaign.blockchain_id is None:
            print("Campaign has no blockchain_id; please register on-chain first")
            sys.exit(1)

        # Pick donor account from Ganache
        accounts = []
        try:
            accounts = web3.eth.accounts
        except Exception as e:
            print("Failed to list web3 accounts:", e)
            sys.exit(3)

        if len(accounts) < 2:
            print("Need at least 2 Ganache accounts. Found:", accounts)
            sys.exit(4)

        donor_wallet = accounts[1]
        donor_username = "e2e_donor"
        donor_password = "donor123"

        # Create donor user if not exists
        donor = UserModel.query.filter_by(username=donor_username).first()
        if not donor:
            donor = UserModel(
                username=donor_username,
                password=generate_password_hash(donor_password),
                role="donatur",
                wallet_address=donor_wallet,
            )
            db.session.add(donor)
            db.session.commit()
            print("Created donor user", donor_username, donor_wallet)
        else:
            print("Using existing donor", donor_username, donor.wallet_address)

        # Use Flask test client to login and post donate
        client = app.test_client()

        login_resp = client.post(
            "/login",
            data={"username": donor_username, "password": donor_password, "wallet_address": donor_wallet},
            follow_redirects=True,
        )
        print("Login response status:", login_resp.status_code)

        # Build donation form
        form = {
            "name": "E2E Donor",
            "email": "e2e@example.com",
            "phone": "08123456789",
            "book_title": "E2E Book",
            "book_qty": "1",
            "amount": "0.01",
        }

        donate_resp = client.post(f"/donatur/donate/{campaign_db_id}", data=form, follow_redirects=True)
        print("Donate response status:", donate_resp.status_code)
        try:
            print("Donate response body:\n", donate_resp.data.decode('utf-8')[:2000])
        except Exception:
            pass

        # Check DB for donation
        donations = DonationModel.query.filter_by(donor_id=donor.id).order_by(DonationModel.id.desc()).limit(5).all()
        if donations:
            d = donations[0]
            print("Donation recorded in DB id=", d.id, "campaign_id=", d.campaign_id, "book=", d.book_title)
        else:
            print("No donation record found in DB for donor")

        # Check on-chain campaign currentAmount
        onchain = contract.functions.campaigns(campaign.blockchain_id).call()
        print("On-chain campaign struct:", onchain)


if __name__ == "__main__":
    cid = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    main(cid)
