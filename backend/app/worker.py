import anthropic
import openai
from celery import Celery
from celery.signals import worker_init, worker_process_init

from .config import settings
from .pipeline import mark_failed, run

celery = Celery("docintel", broker=settings.redis_url)
celery.conf.update(
    task_acks_late=True,  # a crashed worker's job goes back on the queue
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,  # OCR jobs are long; don't hoard them on one worker
    task_ignore_result=True,
)

TRANSIENT = (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.InternalServerError,
             openai.APIConnectionError, openai.RateLimitError, openai.InternalServerError)


@worker_init.connect
def _init(**_):
    from .db import init_db

    init_db()


@worker_process_init.connect
def _fresh_db_pool(**_):
    from .db import engine

    # Forked children inherit the parent's open DB sockets; sharing them corrupts connections.
    engine.dispose(close=False)


@celery.task(bind=True, name="process_document")
def process_document(self, doc_id: int) -> None:
    try:
        run(doc_id)
    except TRANSIENT as e:  # LLM outage / rate limit: retry later; the SDK already retried a few times
        if self.request.retries < 3:
            raise self.retry(exc=e, countdown=30 * 2 ** self.request.retries) from e
        mark_failed(doc_id, e)
    except Exception as e:  # anything else is permanent; the user can reprocess from the UI
        mark_failed(doc_id, e)
