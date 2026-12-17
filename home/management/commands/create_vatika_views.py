"""python manage.py create_vatika_views          create the three PoshanVatika views
python manage.py create_vatika_views --print  only print the SQL

Creates poshanvatika_removed (only if missing, so earlier deletions are kept),
poshanvatika_everything and poshanvatika_all. No table is changed.
The site also creates them by itself the first time they are needed.
"""
from django.core.management.base import BaseCommand

from home import vatika_admin


class Command(BaseCommand):
    help = 'Create the PoshanVatika database views (no table is changed).'

    def add_arguments(self, parser):
        parser.add_argument('--print', action='store_true', help='Only print the SQL.')

    def handle(self, *args, **opts):
        if opts['print']:
            self.stdout.write(vatika_admin.all_views_sql())
            return
        vatika_admin.ensure_views()
        self.stdout.write(self.style.SUCCESS(
            'Views ready: poshanvatika_removed, poshanvatika_everything, poshanvatika_all'))
