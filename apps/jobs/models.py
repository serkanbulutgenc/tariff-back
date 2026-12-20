"""What became of each job. Kept here: Redis is not written to disk."""

from django.db import models
from django.utils import timezone


class JobQuerySet(models.QuerySet):
    # Each move is one UPDATE that names the states it may leave, so a job that
    # has already ended is never changed.
    def start(self, job_id: int) -> bool:
        return bool(
            self.filter(pk=job_id, state=Job.State.QUEUED).update(
                state=Job.State.RUNNING,
                started_at=timezone.now(),
            ),
        )

    def succeed(self, job_id: int) -> None:
        self.filter(pk=job_id, state=Job.State.RUNNING).update(
            state=Job.State.SUCCEEDED,
            finished_at=timezone.now(),
        )

    def fail(self, job_id: int, error: str) -> None:
        self.filter(
            pk=job_id,
            state__in=[Job.State.QUEUED, Job.State.RUNNING],
        ).fail_all(error)

    def fail_all(self, error: str) -> int:
        return self.update(
            state=Job.State.FAILED,
            error=error[:2000],
            finished_at=timezone.now(),
        )


class Job(models.Model):
    class State(models.TextChoices):
        QUEUED = "queued", "Sırada"
        RUNNING = "running", "Çalışıyor"
        SUCCEEDED = "succeeded", "Tamamlandı"
        FAILED = "failed", "Başarısız"

    name = models.CharField(max_length=200)
    state = models.CharField(max_length=10, choices=State, default=State.QUEUED)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    objects = JobQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self) -> str:
        return f"{self.name} #{self.pk} ({self.state})"
