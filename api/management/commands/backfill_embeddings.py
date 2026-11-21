import time

from django.core.management.base import BaseCommand

from api import embeddings
from api.models import LifeItem


class Command(BaseCommand):
    help = "Generate embeddings for LifeItems that do not have one yet."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=0, help="Stop after this many items (0 = all).")
        parser.add_argument("--pause", type=float, default=0.2, help="Seconds to wait between AI calls.")

    def handle(self, *args, limit, pause, **options):
        pending = (
            LifeItem.objects.filter(embedding__isnull=True)
            .only("id", "title", "category", "summary")
            .order_by("id")
        )
        if limit:
            pending = pending[:limit]
        done = failed = 0
        for item in pending.iterator(chunk_size=50):
            vector = embeddings.embed_item_fields(item.title, item.category, item.summary)
            if vector is None:
                failed += 1
            else:
                LifeItem.objects.filter(pk=item.pk).update(embedding=vector)
                done += 1
            time.sleep(pause)
        self.stdout.write(self.style.SUCCESS(f"Embedded {done} item(s); {failed} could not be embedded (run again later)."))