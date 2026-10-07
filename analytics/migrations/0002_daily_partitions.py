"""PostgreSQL-only detail partitions; SQLite keeps ordinary development tables.

Django uses UUID identities; PostgreSQL enforces (UUID, recorded_on), since every
partitioned uniqueness constraint must include its partition key. All identities
are generated server-side and all mutations constrain both UUID and day.
"""
from datetime import timedelta

from django.db import migrations
from django.utils import timezone

MODEL_NAMES = ('PageView', 'UploadAttempt', 'FileProcessingSample')


def convert(apps, schema_editor, *, partitioned):
    if schema_editor.connection.vendor != 'postgresql':
        return
    q = schema_editor.quote_name
    with schema_editor.connection.cursor() as cursor:
        for name in MODEL_NAMES:
            model = apps.get_model('analytics', name)
            table = model._meta.db_table
            old = table + '_previous'
            cursor.execute(f'ALTER TABLE {q(table)} RENAME TO {q(old)}')
            suffix = ' PARTITION BY RANGE (recorded_on)' if partitioned else ''
            cursor.execute(f'CREATE TABLE {q(table)} (LIKE {q(old)} INCLUDING DEFAULTS INCLUDING CONSTRAINTS INCLUDING STORAGE){suffix}')
            cursor.execute(f'ALTER TABLE {q(table)} ADD PRIMARY KEY (id{", recorded_on" if partitioned else ""})')
            if partitioned:
                cursor.execute(f'SELECT DISTINCT recorded_on FROM {q(old)}')
                days = {row[0] for row in cursor.fetchall()} | {timezone.localdate()}
                for day in sorted(days):
                    child = table + '_d' + day.strftime('%Y%m%d')
                    cursor.execute(f'CREATE TABLE {q(child)} PARTITION OF {q(table)} '
                                   f"FOR VALUES FROM ('{day.isoformat()}') TO ('{(day + timedelta(days=1)).isoformat()}')")
            cursor.execute(f'INSERT INTO {q(table)} SELECT * FROM {q(old)}')
            cursor.execute(f'DROP TABLE {q(old)}')
            for statement in schema_editor._model_indexes_sql(model):
                cursor.execute(str(statement))


def forwards(apps, schema_editor):
    convert(apps, schema_editor, partitioned=True)


def backwards(apps, schema_editor):
    convert(apps, schema_editor, partitioned=False)


class Migration(migrations.Migration):
    dependencies = [('analytics', '0001_initial')]
    operations = [migrations.RunPython(forwards, backwards)]
