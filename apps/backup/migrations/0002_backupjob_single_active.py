from django.db import migrations, models
from django.db.models import Q, Value


class Migration(migrations.Migration):
    dependencies = [("backup", "0001_initial")]

    operations = [
        migrations.AddConstraint(
            model_name="backupjob",
            constraint=models.UniqueConstraint(
                Value(1),
                condition=Q(status__in=["queued", "running"]),
                name="backup_job_single_active",
            ),
        ),
    ]
