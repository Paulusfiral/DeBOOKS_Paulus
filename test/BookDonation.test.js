const BookDonation = artifacts.require("BookDonation");
const { assert } = require("chai");

contract("BookDonation", (accounts) => {
  const owner = accounts[0];
  const creator = accounts[1];
  const donor = accounts[2];

  it("deploys the contract", async () => {
    const instance = await BookDonation.deployed();
    assert(instance.address, "contract has address");
  });

  it("creates a campaign with fee payment", async () => {
    const instance = await BookDonation.deployed();
    const fee = web3.utils.toWei("0.01", "ether");
    const target = web3.utils.toWei("1", "ether");

    const result = await instance.createCampaignPaid(target, {
      from: creator,
      value: fee,
    });
    assert(result.receipt.status, true);

    const campaign = await instance.campaigns(1);
    assert.equal(campaign.creator, creator);
    assert.equal(campaign.targetAmount.toString(), target);
    assert.equal(campaign.currentAmount.toString(), "0");
    assert.equal(campaign.isOpen, true);
  });

  it("allows donations to an open campaign", async () => {
    const instance = await BookDonation.deployed();
    const donationValue = web3.utils.toWei("0.05", "ether");

    const result = await instance.donate(1, "Buku donation test", {
      from: donor,
      value: donationValue,
    });
    assert(result.receipt.status, true);

    const campaign = await instance.campaigns(1);
    assert.equal(campaign.currentAmount.toString(), donationValue);

    const donation = await instance.donations(1);
    assert.equal(donation.campaignId.toString(), "1");
    assert.equal(donation.donor, donor);
  });

  it("only owner can approve campaign and pay fee", async () => {
    const instance = await BookDonation.deployed();
    try {
      await instance.approveCampaignAndPay(1, { from: donor });
      assert.fail("Expected error not received");
    } catch (error) {
      assert(error.message.includes("Bukan admin"));
    }

    const receipt = await instance.approveCampaignAndPay(1, { from: owner });
    assert(receipt.receipt.status, true);
  });
});
