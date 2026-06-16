from flask import render_template, request, redirect, url_for, flash, session, current_app, jsonify
from . import bp
from datetime import datetime
import json
import os
from sqlalchemy.exc import OperationalError
from models import Transaction as TransactionModel, Campaign as CampaignModel, User as UserModel
from models import db as sqlalchemy_db


def web3_to_wei(web3, value, unit="ether"):
    if hasattr(web3, "to_wei"):
        return web3.to_wei(value, unit)
    if hasattr(web3, "toWei"):
        return web3.toWei(value, unit)
    raise AttributeError("Web3 object has no wei conversion method")


def process_pending_transactions():
    """Helper: periksa tx pending di DB dan update status berdasarkan receipt dari node.
    Mengembalikan jumlah baris yang diupdate."""
    web3 = current_app.config.get('WEB3')
    try:
        rows = TransactionModel.query.filter_by(status='pending').all()
    except OperationalError:
        return 0

    updated = 0
    for r in rows:
        tx_hash = r.tx_hash
        try:
            receipt = web3.eth.get_transaction_receipt(tx_hash)
            if receipt is None:
                continue

            status = 'confirmed' if receipt.status == 1 else 'failed'
            r.status = status
            sqlalchemy_db.session.add(r)
            updated += 1
        except Exception:
            continue

    if updated:
        sqlalchemy_db.session.commit()
    return updated


@bp.route('/new/<int:campaign_id>', methods=['GET', 'POST'])
def new_transaction(campaign_id):
    if 'user_id' not in session:
        flash('Silakan login terlebih dahulu.')
        return redirect(url_for('login'))

    # Validasi campaign ada di database
    campaign = CampaignModel.query.get(campaign_id)
    if not campaign:
        flash(f'Campaign tidak ditemukan. Mengalihkan ke campaign yang tersedia...')
        # Redirect ke campaign pertama yang sudah terdaftar di blockchain
        fallback_campaign = CampaignModel.query.filter(CampaignModel.blockchain_id != None).first()
        if fallback_campaign:
            return redirect(url_for('transactions.new_transaction', campaign_id=fallback_campaign.id))
        else:
            flash('Tidak ada campaign dengan blockchain registration tersedia.')
            return redirect(url_for('home'))
    
    # Validasi campaign terdaftar di blockchain
    if campaign.blockchain_id is None:
        flash(f'Campaign "{campaign.title}" belum terdaftar di blockchain. Hubungi admin atau buat ulang campaign dengan blockchain aktif.')
        return redirect(url_for('donatur_campaign_detail', campaign_id=campaign_id))

    if request.method == 'POST':
        try:
            amount_eth = float(request.form.get('amount', '0'))
        except ValueError:
            flash('Jumlah tidak valid')
            return redirect(url_for('transactions.new_transaction', campaign_id=campaign_id))

        book_title = request.form.get('book_title', '')
        book_qty = int(request.form.get('book_qty', 1))
        note = f"{book_title} (Qty: {book_qty})"

        # Jika client sudah melakukan transaksi (MetaMask), mereka akan mengirimkan `tx_hash`.
        tx_hash_post = request.form.get('tx_hash')
        web3 = current_app.config['WEB3']

        if tx_hash_post:
            # Simpan catatan transaksi yang sudah di-broadcast oleh client (ORM)
            t = TransactionModel(
                campaign_id=campaign_id,
                tx_hash=tx_hash_post,
                sender_id=session.get('user_id'),
                sender_wallet=session.get('wallet'),
                recipient_wallet=request.form.get('recipient_wallet', ''),
                amount_eth=amount_eth,
                amount_wei=str(web3_to_wei(web3, amount_eth, 'ether')),
                status='pending',
                created_at=datetime.utcnow(),
            )
            sqlalchemy_db.session.add(t)
            sqlalchemy_db.session.commit()

            flash('Transaksi dikirim dari wallet Anda—menunggu konfirmasi jaringan.')
            return redirect(url_for('transactions.history'))

        if amount_eth <= 0:
            flash('Jumlah donasi harus lebih besar dari 0.')
            return redirect(url_for('transactions.new_transaction', campaign_id=campaign_id))

        contract = current_app.config['CONTRACT']
        amount_wei = web3_to_wei(web3, amount_eth, 'ether')

        # Validasi kampanye ada di database dan memiliki blockchain_id
        campaign = CampaignModel.query.get(campaign_id)
        if not campaign or campaign.blockchain_id is None:
            flash('Kampanye tidak ditemukan atau belum terdaftar di blockchain.')
            return redirect(url_for('transactions.new_transaction', campaign_id=campaign_id))

        # Validasi deadline belum terlewati
        from datetime import datetime
        if campaign.deadline:
            deadline_dt = datetime.fromisoformat(campaign.deadline)
            if datetime.now() > deadline_dt:
                flash(f'Kampanye "{campaign.title}" sudah melewati deadline ({campaign.deadline}). Tidak dapat melakukan donasi lagi.')
                return redirect(url_for('donatur_campaign_detail', campaign_id=campaign_id))

        # Periksa status kampanye on-chain sebelum mengirim transaksi
        try:
            onchain_campaign = contract.functions.campaigns(campaign.blockchain_id).call()
            # Struktur Campaign: (id, creator, targetAmount, currentAmount, isOpen)
            is_open = bool(onchain_campaign[4])
            if not is_open:
                flash('Kampanye sudah ditutup. Pastikan campaign masih terbuka di blockchain.')
                return redirect(url_for('donatur_campaign_detail', campaign_id=campaign_id))
        except Exception as e:
            flash(f'Gagal memeriksa status kampanye di blockchain: {e}')
            return redirect(url_for('transactions.new_transaction', campaign_id=campaign_id))

        try:
            from app import send_contract_tx, sign_and_send_contract_tx

            # Determine from_address: prefer explicit form value, then session wallet, then node account
            form_from = request.form.get('from_wallet') or None
            session_wallet = session.get('wallet') or None
            from_address = form_from or session_wallet

            server_private = current_app.config.get('SERVER_PRIVATE_KEY')

            if server_private:
                # If server private key configured, sign & send using that key
                # Use from_address if provided, else derive from private key
                if not from_address:
                    try:
                        from eth_account import Account
                        acct = Account.from_key(server_private)
                        from_address = acct.address
                    except Exception:
                        from_address = None

                if not from_address:
                    flash('Server tidak punya alamat pengirim yang valid untuk signing. Periksa konfigurasi SERVER_PRIVATE_KEY.')
                    return redirect(url_for('transactions.new_transaction', campaign_id=campaign_id))

                # Before signing, ensure server account has enough balance to cover value+gas
                try:
                    web3 = current_app.config['WEB3']
                    gas_est = contract.functions.donate(campaign.blockchain_id, note).estimateGas({'from': from_address, 'value': amount_wei})
                    gas_price = getattr(web3.eth, 'gas_price', None) or web3.eth.gasPrice
                    required = int(amount_wei) + int(gas_est) * int(gas_price)
                    bal = web3.eth.get_balance(from_address)
                    if bal < required:
                        flash(f'Alamat server ({from_address}) saldo tidak cukup: have {web3.fromWei(bal, "ether")} ETH, but need ~{web3.fromWei(required, "ether")} ETH (value+gas).')
                        return redirect(url_for('transactions.new_transaction', campaign_id=campaign_id))
                except Exception as e:
                    # If balance check fails, continue and let sign/send handle it
                    current_app.logger.debug('Balance check failed: %s', e)

                tx_hash, receipt = sign_and_send_contract_tx(
                    contract.functions.donate(campaign.blockchain_id, note),
                    from_address,
                    server_private,
                    value=amount_wei,
                )
            else:
                # Fallback: try to use provided from_address or node unlocked account
                if not from_address:
                    try:
                        accounts = current_app.config['WEB3'].eth.accounts
                        if accounts and len(accounts) > 0:
                            from_address = accounts[0]
                    except Exception:
                        from_address = None

                if not from_address:
                    flash('Tidak ada alamat pengirim tersedia untuk server-side payment. Isi "Alamat Pengirim" di form atau konfigurasikan SERVER_PRIVATE_KEY atau pastikan node memiliki akun unlocked.')
                    return redirect(url_for('transactions.new_transaction', campaign_id=campaign_id))

                # Before using node unlocked account, ensure balance sufficient
                try:
                    web3 = current_app.config['WEB3']
                    gas_est = contract.functions.donate(campaign.blockchain_id, note).estimateGas({'from': from_address, 'value': amount_wei})
                    gas_price = getattr(web3.eth, 'gas_price', None) or web3.eth.gasPrice
                    required = int(amount_wei) + int(gas_est) * int(gas_price)
                    bal = web3.eth.get_balance(from_address)
                    if bal < required:
                        flash(f'Alamat {from_address} saldo tidak cukup: have {web3.fromWei(bal, "ether")} ETH, but need ~{web3.fromWei(required, "ether")} ETH (value+gas).')
                        return redirect(url_for('transactions.new_transaction', campaign_id=campaign_id))
                except Exception as e:
                    current_app.logger.debug('Balance check failed: %s', e)

                tx_hash, receipt = send_contract_tx(
                    contract.functions.donate(campaign.blockchain_id, note),
                    from_address,
                    value=amount_wei,
                )

            txhash = str(
                tx_hash.hex() if hasattr(tx_hash, 'hex') else tx_hash
            )
            t = TransactionModel(
                campaign_id=campaign_id,
                tx_hash=txhash,
                sender_id=session.get('user_id'),
                sender_wallet=from_address or session.get('wallet'),
                recipient_wallet=request.form.get('recipient_wallet', ''),
                amount_eth=amount_eth,
                amount_wei=str(amount_wei),
                status='confirmed',
                created_at=datetime.utcnow(),
            )
            sqlalchemy_db.session.add(t)
            sqlalchemy_db.session.commit()

            flash('Transaksi berhasil dilakukan dan tercatat (on-chain).')
            return redirect(url_for('transactions.history'))

        except Exception as e:
            msg = str(e)
            if 'revert' in msg.lower() and 'ditutup' in msg.lower():
                flash('Transaksi gagal: Kampanye sudah ditutup. Hubungi admin untuk membuka kembali.')
            elif 'revert' in msg.lower():
                flash(f'Transaksi dibatalkan oleh smart contract: {msg}')
            else:
                flash(f'Gagal melakukan transaksi: {e}')
            return redirect(url_for('transactions.new_transaction', campaign_id=campaign_id))

    # GET -> tampilkan form
    campaign = CampaignModel.query.get(campaign_id)
    if not campaign:
        flash(f'Kampanye dengan ID {campaign_id} tidak ditemukan.')
        return redirect(url_for('kreator_dashboard') if session.get('role') == 'kreator' else url_for('home'))
    
    if campaign.blockchain_id is None:
        flash('Kampanye ini belum terdaftar di blockchain. Hubungi admin untuk setup awal.')
        return redirect(url_for('donatur_campaign_detail', campaign_id=campaign_id))
    
    from datetime import datetime
    if campaign.deadline:
        deadline_dt = datetime.fromisoformat(campaign.deadline)
        if datetime.now() > deadline_dt:
            flash(f'Kampanye "{campaign.title}" sudah melewati deadline ({campaign.deadline}). Tidak dapat melakukan donasi.')
            # Redirect ke campaign lain yang masih belum lewat deadline
            for camp in CampaignModel.query.filter(CampaignModel.deadline != None).all():
                try:
                    deadline_dt_check = datetime.fromisoformat(camp.deadline)
                except Exception:
                    continue
                if datetime.now() <= deadline_dt_check and camp.blockchain_id is not None:
                    return redirect(url_for('transactions.new_transaction', campaign_id=camp.id))
            flash('Tidak ada campaign dengan deadline yang belum terlewati.')
            return redirect(url_for('home'))

    if current_app.config.get('WEB3') is None or current_app.config.get('CONTRACT') is None:
        flash(
            'Blockchain belum tersedia. Pastikan Ganache atau node blockchain berjalan dan smart contract sudah ter-deploy.'
        )
        return redirect(url_for('donatur_campaign_detail', campaign_id=campaign_id))

    contract = current_app.config['CONTRACT']
    try:
        onchain_campaign = contract.functions.campaigns(campaign.blockchain_id).call()
        is_open = bool(onchain_campaign[4])
        if not is_open:
            flash('Kampanye sudah ditutup. Pastikan campaign masih terbuka di blockchain.')
            return redirect(url_for('donatur_campaign_detail', campaign_id=campaign_id))
    except Exception as e:
        flash(f'Gagal memeriksa status kampanye di blockchain: {e}')
        return redirect(url_for('donatur_campaign_detail', campaign_id=campaign_id))

    return render_template(
        'transactions/form.html',
        campaign_id=campaign_id,
        blockchain_id=str(campaign.blockchain_id) if campaign.blockchain_id is not None else '',
    )


@bp.route('/history')
def history():
    if 'user_id' not in session:
        flash('Silakan login terlebih dahulu.')
        return redirect(url_for('login'))

    rows = TransactionModel.query.filter_by(sender_id=session.get('user_id')).order_by(TransactionModel.id.desc()).all()
    # Convert to simple objects for template compatibility (attach campaign_title)
    results = []
    for r in rows:
        campaign = CampaignModel.query.get(r.campaign_id)
        results.append({
            'id': r.id,
            'campaign_title': campaign.title if campaign else '-',
            'amount_eth': r.amount_eth,
            'tx_hash': r.tx_hash,
            'created_at': r.created_at,
            'status': r.status
        })
    return render_template('transactions/history.html', transactions=results)


@bp.route('/contract_info')
def contract_info():
    # Endpoint kecil untuk memberikan ABI & address ke client-side JS
    build_path = os.path.join(current_app.root_path, 'build', 'contracts', 'BookDonation.json')
    try:
        with open(build_path) as f:
            cj = json.load(f)
            abi = cj.get('abi')
            networks = cj.get('networks', {})
            address = None
            if networks:
                # pilih network terakhir yang tersedia
                latest = list(networks.keys())[-1]
                address = networks[latest].get('address')

            return jsonify({'abi': abi, 'address': address})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bp.route('/blockchain_info/<int:campaign_id>')
def blockchain_info(campaign_id):
    campaign = CampaignModel.query.get(campaign_id)
    if campaign is None or campaign.blockchain_id is None:
        return jsonify(
            {
                'blockchain_id': None,
                'error': 'Campaign belum terdaftar di blockchain atau tidak ditemukan.',
            }
        ), 404
    return jsonify({'blockchain_id': campaign.blockchain_id})


@bp.route('/check_pending')
def check_pending():
    """Route wrapper untuk memanggil helper process_pending_transactions."""
    updated = process_pending_transactions()
    return jsonify({'updated': updated})


@bp.route('/admin/list')
def admin_transactions():
    # Simple admin guard
    if session.get('role') != 'admin':
        flash('Akses Ditolak')
        return redirect(url_for('index'))

    status_filter = request.args.get('status')
    if status_filter:
        rows = TransactionModel.query.filter_by(status=status_filter).order_by(TransactionModel.id.desc()).all()
    else:
        rows = TransactionModel.query.order_by(TransactionModel.id.desc()).all()

    results = []
    for r in rows:
        campaign = CampaignModel.query.get(r.campaign_id)
        sender = UserModel.query.get(r.sender_id)
        results.append({
            'id': r.id,
            'campaign_title': campaign.title if campaign else '-',
            'sender_name': sender.username if sender else '-',
            'amount_eth': r.amount_eth,
            'tx_hash': r.tx_hash,
            'status': r.status,
            'created_at': r.created_at
        })

    return render_template('admin_transactions.html', transactions=results)
