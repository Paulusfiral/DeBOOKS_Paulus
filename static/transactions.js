async function connectWallet() {
  if (window.ethereum) {
    try {
      const accounts = await window.ethereum.request({
        method: "eth_requestAccounts",
      });
      return accounts[0];
    } catch (err) {
      console.error("User rejected", err);
      throw err;
    }
  } else {
    alert(
      "MetaMask tidak ditemukan. Silakan install MetaMask atau gunakan fallback server.",
    );
    throw new Error("No MetaMask");
  }
}

async function loadContractInfo() {
  const res = await fetch("/transactions/contract_info");
  if (!res.ok) throw new Error("Gagal mengambil contract info");
  return await res.json();
}

async function loadBlockchainId(campaignId) {
  if (!campaignId) {
    throw new Error("campaignId tidak tersedia untuk loadBlockchainId.");
  }

  const res = await fetch(`/transactions/blockchain_info/${campaignId}`);
  let data = null;
  let text = null;
  try {
    text = await res.text();
    data = JSON.parse(text);
  } catch (err) {
    throw new Error(`Gagal mem-parsing response blockchain_info. Response: ${text || '<empty>'}`);
  }

  if (!res.ok) {
    throw new Error(data.error || `Gagal mengambil blockchain campaign ID (status ${res.status}).`);
  }

  if (!data || !data.blockchain_id) {
    throw new Error("blockchain_id tidak ditemukan di respons server.");
  }

  return String(data.blockchain_id).trim();
}

async function payWithMetaMask(campaignId, blockchainId) {
  try {
    campaignId = String(campaignId || "").trim();
    if (!campaignId) {
      const segments = window.location.pathname.split("/").filter(Boolean);
      campaignId = segments[segments.length - 1] || "";
    }

    if (!campaignId) {
      throw new Error("campaignId tidak tersedia. Tidak dapat melanjutkan transaksi.");
    }

    blockchainId = String(blockchainId || "").trim();
    if (!blockchainId) {
      console.debug("Fetching blockchain ID for campaign", campaignId);
      blockchainId = await loadBlockchainId(campaignId);
    }

    console.debug("Using campaignId", campaignId, "blockchainId", blockchainId);

    if (!blockchainId) {
      throw new Error(
        "Blockchain campaign ID tidak tersedia. Campaign belum terdaftar di blockchain atau tidak dapat dimuat."
      );
    }

    const account = await connectWallet();
    const info = await loadContractInfo();
    const abi = info.abi;
    const address = info.address;
    if (!address) throw new Error("Contract address tidak tersedia");

    const provider = window.ethereum;
    const web3 = new Web3(provider);
    const contract = new web3.eth.Contract(abi, address);

    const amountEth =
      document.querySelector('input[name="amount"]').value || "0.01";
    const bookTitle =
      document.querySelector('input[name="book_title"]').value || "";
    const bookQty =
      document.querySelector('input[name="book_qty"]').value || "1";
    const note = `${bookTitle} (Qty: ${bookQty})`;

    const chainId = parseInt(blockchainId, 10);
    if (Number.isNaN(chainId) || chainId <= 0) {
      throw new Error("Blockchain campaign ID tidak valid.");
    }

    const value = web3.utils.toWei(amountEth.toString(), "ether");

    const tx = contract.methods.donate(chainId, note);
    const gas = await tx.estimateGas({ from: account, value });
    // Before sending, check account balance vs value + gas*gasPrice
    try {
      const gasPrice = await web3.eth.getGasPrice();
      const gasBN = web3.utils.toBN(gas);
      const gasPriceBN = web3.utils.toBN(gasPrice);
      const valueBN = web3.utils.toBN(value.toString());
      const totalCost = valueBN.add(gasBN.mul(gasPriceBN));
      const balance = web3.utils.toBN(await web3.eth.getBalance(account));
      if (balance.lt(totalCost)) {
        const needEth = web3.utils.fromWei(totalCost.sub(balance), 'ether');
        alert(`Saldo tidak mencukupi. Butuh tambahan ~${needEth} ETH untuk gas + value.`);
        return;
      }
    } catch (err) {
      console.warn('Gagal memeriksa saldo sebelum kirim:', err);
      // proceed; the transaction may still fail and MetaMask will show error
    }

    // Disable button + show processing state
    const btn = document.getElementById("mmPay");
    const prevText = btn.innerText;
    btn.disabled = true;
    btn.innerText = "Memproses...";

    const receipt = await tx.send({ from: account, value, gas });

    // Kirim tx hash ke server untuk pencatatan
    await fetch(`/transactions/new/${campaignId}`, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        amount: amountEth,
        book_title: bookTitle,
        book_qty: bookQty,
        tx_hash: receipt.transactionHash,
      }),
    });

    alert("Transaksi dikirim. Hash: " + receipt.transactionHash);
    window.location.href = "/transactions/history";
  } catch (e) {
    console.error(e);
    alert("Gagal melakukan transaksi: " + e.message);
  }
}
