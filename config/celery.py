import os
from pathlib import Path

from celery.beat import PersistentScheduler

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("mmp")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


class HealthScheduler(PersistentScheduler):
    def tick(self, *args, **kwargs):
        delay = super().tick(*args, **kwargs)
        Path("/tmp/beat-progress").touch()
        return min(delay, 10)


@app.task(ignore_result=True)
def worker_probe():
    Path("/tmp/worker-progress").touch()
