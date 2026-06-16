import os
import sys

from app import app, sync_campaign_status_from_chain
from models import Campaign, db


def main(campaign_db_id):
    with app.app_context():
        web3 = app.config.get("WEB3")
        contract = app.config.get("CONTRACT")

        if web3 is None or contract is None:
            print("Blockchain or contract not available. Start app with Ganache and deployed contract.")
            sys.exit(2)

        campaign = Campaign.query.get(campaign_db_id)
        if not campaign:
            print(f"Campaign id={campaign_db_id} not found")
            sys.exit(1)

        b_id = campaign.blockchain_id
        if b_id is None:
            print(f"Campaign {campaign_db_id} has no blockchain_id. Register it first.")
            sys.exit(1)

        owner = None
        try:
            owner = contract.functions.owner().call()
        except Exception as e:
            print("Failed to read owner from contract:", e)
            sys.exit(3)

        accounts = []
        try:
            accounts = web3.eth.accounts
        except Exception:
            pass

        if owner not in accounts:
            print("Owner address not present in Ganache unlocked accounts:", owner)
            print("Available accounts:", accounts[:5])
            print("You must ensure the owner account is unlocked in Ganache or provide a funded admin account.")
            sys.exit(4)

        print(f"Sending approveCampaignAndPay for blockchain_id={b_id} from owner {owner}")
        try:
            tx_hash = contract.functions.approveCampaignAndPay(b_id).transact({"from": owner})
            print("tx sent:", tx_hash)
            receipt = web3.eth.wait_for_transaction_receipt(tx_hash, timeout=120)
            print("receipt status:", receipt.status)
            if receipt.status != 1:
                print("Transaction failed on-chain")
                sys.exit(5)

            # Sync DB status from chain
            sync_campaign_status_from_chain(campaign)
            print(f"Campaign {campaign_db_id} synced. New status: {campaign.status}")
            # ensure committed
            db.session.add(campaign)
            db.session.commit()

        except Exception as e:
            print("Error during approve tx:", e)
            sys.exit(6)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python scripts/approve_campaign_onchain.py <campaign_db_id>")
        sys.exit(1)
    main(int(sys.argv[1]))
