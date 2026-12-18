import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0009_mediaasset'),
        ('crawler', '0002_crawlrun'),
    ]

    operations = [
        migrations.CreateModel(
            name='DiscoveredFact',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('field_key', models.CharField(max_length=128, verbose_name='путь поля')),
                ('value', models.JSONField(verbose_name='значение')),
                ('source_url', models.URLField(max_length=2048, verbose_name='URL источника')),
                ('fetched_at', models.DateTimeField(verbose_name='время получения')),
                ('extractor_version', models.CharField(max_length=64, verbose_name='версия извлечения')),
                ('evidence', models.CharField(blank=True, default='', max_length=500, verbose_name='подтверждение')),
                ('confidence', models.FloatField(blank=True, default=None, null=True, verbose_name='уверенность')),
                ('fingerprint', models.CharField(max_length=64, verbose_name='отпечаток')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='создано')),
                ('run', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='facts', to='crawler.crawlrun', verbose_name='запуск')),
                ('server', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='crawled_facts', to='catalog.server', verbose_name='сервер')),
            ],
            options={
                'verbose_name': 'обнаруженный факт',
                'verbose_name_plural': 'обнаруженные факты',
                'ordering': ('run_id', 'server_id', 'field_key', 'pk'),
                'indexes': [models.Index(fields=['server', 'field_key'], name='crawl_fact_server_field_idx'), models.Index(fields=['run', 'server'], name='crawl_fact_run_server_idx')],
                'constraints': [models.UniqueConstraint(fields=('run', 'fingerprint'), name='crawl_fact_unique_run_fingerprint')],
            },
        ),
    ]
