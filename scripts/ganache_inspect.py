import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, PROJECT_ROOT)

from app import app


def main(block_range=50):
    with app.app_context():
        web3 = app.config.get("WEB3")
        contract = app.config.get("CONTRACT")
        if web3 is None or contract is None:
            print("Web3 or contract not available in app config")
            sys.exit(1)

        addr = contract.address.lower()
        latest = web3.eth.block_number
        start = max(0, latest - block_range)
        print(f"Scanning blocks {start}..{latest} for transactions to contract {addr}")

        found = 0
        for bn in range(start, latest + 1):
            try:
                block = web3.eth.get_block(bn, full_transactions=True)
            except Exception:
                continue
            for tx in block.transactions:
                to = tx.to
                if to and to.lower() == addr:
                    found += 1
                    h = tx.hash.hex() if hasattr(tx.hash, 'hex') else tx.hash
                    print("---")
                    print(f"Block {bn} Tx: {h}")
                    print(f"  from: {tx['from']}")
                    print(f"  to: {tx.to}")
                    try:
                        print(f"  value (wei): {tx.value}")
                    except Exception:
                        try:
                            print(f"  value (wei): {tx['value']}")
                        except Exception:
                            pass
                    try:
                        receipt = web3.eth.get_transaction_receipt(tx.hash)
                        print(f"  receipt status: {receipt.status}")
                        if receipt.logs:
                            print(f"  logs count: {len(receipt.logs)}")
                            for i, log in enumerate(receipt.logs):
                                print(f"    log[{i}]:\n      address: {log.address}\n      topics: {log.topics}\n      data: {log.data}")
                        else:
                            print("  no logs")
                    except Exception as e:
                        print("  failed to get receipt:", e)

        if found == 0:
            print("No transactions to contract found in scanned range.")
        else:
            print(f"Found {found} transactions to contract.")


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 50
    main(n)
