from celery_worker import celery_app
from transactions.routes import process_pending_transactions
from app import sync_campaign_status_from_chain, CampaignModel


@celery_app.task(name='process_pending_transactions')
def process_pending_transactions_task():
    """Celery task wrapper untuk memanggil helper yang sudah ada."""
    return process_pending_transactions()


@celery_app.task(name='sync_campaigns_from_chain')
def sync_campaigns_from_chain_task():
    """Iterate campaigns with blockchain_id and sync their status from chain."""
    campaigns = CampaignModel.query.filter(CampaignModel.blockchain_id.isnot(None)).all()
    results = []
    for c in campaigns:
        try:
            sync_campaign_status_from_chain(c)
            results.append((c.id, 'ok'))
        except Exception as e:
            results.append((c.id, f'err:{e}'))
    return results
