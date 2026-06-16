import os
from celery import Celery
from app import app as flask_app


def make_celery(app):
    broker = os.getenv('CELERY_BROKER_URL', 'redis://redis:6379/0')
    backend = os.getenv('CELERY_RESULT_BACKEND', broker)
    celery = Celery(app.import_name, broker=broker, backend=backend)
    celery.conf.update(app.config)

    TaskBase = celery.Task

    class ContextTask(TaskBase):
        def __call__(self, *args, **kwargs):
            with app.app_context():
                return TaskBase.__call__(self, *args, **kwargs)

    celery.Task = ContextTask
    return celery


celery_app = make_celery(flask_app)
# Simple periodic schedule: run pending-tx checker every 30 seconds
try:
    from celery.schedules import schedule
    celery_app.conf.beat_schedule = {
        'process-pending-every-30s': {
            'task': 'process_pending_transactions',
            'schedule': 30.0,
        }
        ,
        'sync-campaigns-every-5min': {
            'task': 'sync_campaigns_from_chain',
            'schedule': 300.0,  # 5 minutes
        }
    }
except Exception:
    pass
