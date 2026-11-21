import pgvector.django.indexes
import pgvector.django.vector
from django.db import migrations



def enable_vector_extension(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("CREATE EXTENSION IF NOT EXISTS vector")


def create_hnsw_index(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.add_index(apps.get_model("api", "LifeItem"), _hnsw_index())


def drop_hnsw_index(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.remove_index(apps.get_model("api", "LifeItem"), _hnsw_index())


def _hnsw_index():
    return pgvector.django.indexes.HnswIndex(
        ef_construction=64,
        fields=["embedding"],
        m=16,
        name="lifeitem_embedding_hnsw",
        opclasses=["vector_cosine_ops"],
    )


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0003_user_avatar"),
    ]

    operations = [
        migrations.RunPython(enable_vector_extension, migrations.RunPython.noop),
        migrations.AddField(
            model_name="lifeitem",
            name="embedding",
            field=pgvector.django.vector.VectorField(blank=True, dimensions=768, null=True),
        ),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AddIndex(model_name="lifeitem", index=_hnsw_index()),
            ],
            database_operations=[
                migrations.RunPython(create_hnsw_index, drop_hnsw_index),
            ],
        ),
    ]