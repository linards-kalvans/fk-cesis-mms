import hashlib

from django.db import migrations, models


def backfill_dedup_keys(apps, schema_editor):
    Quarantine = apps.get_model("billing", "NativeStatementQuarantine")
    for row in Quarantine.objects.all().iterator():
        row.dedup_key = hashlib.sha256(
            f"legacy:{row.pk}:{row.reason}:{row.amount}:{row.currency}".encode("utf-8")
        ).hexdigest()
        row.save(update_fields=["dedup_key"])


class Migration(migrations.Migration):

    dependencies = [
        ("billing", "0024_nativestatementimport_nativestatementquarantine"),
    ]

    operations = [
        migrations.AddField(
            model_name="nativestatementquarantine",
            name="dedup_key",
            field=models.CharField(default="", max_length=64),
        ),
        migrations.RunPython(backfill_dedup_keys, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="nativestatementquarantine",
            name="dedup_key",
            field=models.CharField(max_length=64, unique=True),
        ),
    ]
