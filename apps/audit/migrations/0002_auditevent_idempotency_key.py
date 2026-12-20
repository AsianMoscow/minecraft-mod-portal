from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("audit", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="auditevent",
            name="idempotency_key",
            field=models.CharField(
                blank=True,
                default=None,
                max_length=64,
                null=True,
                unique=True,
                verbose_name="ключ идемпотентности",
            ),
        ),
    ]
