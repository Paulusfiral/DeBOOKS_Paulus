import os
import sys
import time

from app import app
from models import db, Campaign


def main(campaign_id):
    with app.app_context():
        web3 = app.config.get("WEB3")
        contract = app.config.get("CONTRACT")

        if web3 is None or contract is None:
            print("Blockchain or contract not available in app config. Start app with Ganache and deployed contract.")
            sys.exit(2)

        campaign = Campaign.query.get(campaign_id)
        if not campaign:
            print(f"Campaign id={campaign_id} not found in DB")
            sys.exit(1)

        if campaign.blockchain_id is not None:
            print(f"Campaign id={campaign_id} already has blockchain_id={campaign.blockchain_id}")
            return

        # choose account: prefer CREATOR_WALLET env, else first Ganache account
        creator_wallet = os.getenv("CREATOR_WALLET")
        accounts = []
        try:
            accounts = web3.eth.accounts
        except Exception:
            pass

        from_account = creator_wallet or (accounts[0] if accounts else None)
        if not from_account:
            print("No usable from-account found. Set CREATOR_WALLET env or ensure Ganache exposes accounts.")
            sys.exit(3)

        try:
            target = campaign.target_amount or 0
            target_wei = web3.to_wei(target, "ether") if hasattr(web3, "to_wei") else web3.toWei(target, "ether")
        except Exception:
            # fallback: interpret as float
            target_wei = int(float(campaign.target_amount or 0) * (10 ** 18))

        try:
            campaign_fee = contract.functions.campaignFee().call()
        except Exception as e:
            print("Failed to read campaign fee from contract:", e)
            sys.exit(4)

        print(f"Sending createCampaignPaid(tx) from {from_account} with target={target} ETH (fee={campaign_fee} wei)")
        try:
            tx_hash = contract.functions.createCampaignPaid(target_wei).transact({"from": from_account, "value": campaign_fee})
            print("tx sent:", tx_hash)
            receipt = web3.eth.wait_for_transaction_receipt(tx_hash, timeout=120)
            print("tx receipt status:", receipt.status)
            if receipt.status != 1:
                print("Transaction failed on-chain")
                sys.exit(5)

            # get latest campaign id
            blockchain_id = contract.functions.campaignCount().call()
            print("On-chain campaignCount() ->", blockchain_id)

            campaign.blockchain_id = blockchain_id
            db.session.add(campaign)
            db.session.commit()
            print(f"Campaign {campaign_id} linked to blockchain id {blockchain_id}")

        except Exception as e:
            print("Error sending transaction:", e)
            sys.exit(6)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python scripts/register_campaign_onchain.py <campaign_db_id>")
        sys.exit(1)
    main(int(sys.argv[1]))
