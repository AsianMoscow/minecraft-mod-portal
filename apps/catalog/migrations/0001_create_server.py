from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
    ]

    operations = [
        migrations.CreateModel(
            name='Server',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('slug', models.SlugField(max_length=100, unique=True, verbose_name='slug')),
                ('name', models.CharField(max_length=150, verbose_name='название')),
                ('edition', models.CharField(choices=[('java', 'Java'), ('bedrock', 'Bedrock')], max_length=16, verbose_name='издание')),
                ('minecraft_version', models.CharField(blank=True, default='', max_length=64, verbose_name='версия Minecraft')),
                ('description', models.TextField(blank=True, default='', verbose_name='описание')),
                ('logo', models.CharField(blank=True, default='', max_length=500, verbose_name='логотип')),
                ('visibility', models.CharField(choices=[('hidden', 'Скрыт'), ('published', 'Опубликован'), ('archived', 'Архив')], db_index=True, default='hidden', max_length=16, verbose_name='видимость')),
                ('version', models.PositiveIntegerField(default=1, verbose_name='версия')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='создано')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='обновлено')),
            ],
            options={
                'verbose_name': 'сервер',
                'verbose_name_plural': 'серверы',
                'ordering': ('name', 'pk'),
                'constraints': [models.CheckConstraint(condition=models.Q(('edition__in', ['java', 'bedrock'])), name='catalog_server_edition_valid'), models.CheckConstraint(condition=models.Q(('visibility__in', ['hidden', 'published', 'archived'])), name='catalog_server_visibility_valid'), models.CheckConstraint(condition=models.Q(('version__gte', 1)), name='catalog_server_version_positive')],
            },
        ),
    ]
