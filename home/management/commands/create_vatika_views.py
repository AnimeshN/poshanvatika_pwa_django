"""python manage.py create_vatika_views          create the three PoshanVatika views
python manage.py create_vatika_views --print  only print the SQL

Creates the tables poshanvatika_delete_log and poshanvatika_edit_log (earlier
deletions and edits are copied in) and the views poshanvatika_removed, poshanvatika_edits,
poshanvatika_everything and poshanvatika_all. No table is changed.
The site also creates them by itself the first time they are needed.
"""
from django.core.management.base import BaseCommand

from home import vatika_admin


class Command(BaseCommand):
    help = 'Create the PoshanVatika edit-log table and views (no vatika table is changed).'

    def add_arguments(self, parser):
        parser.add_argument('--print', action='store_true', help='Only print the SQL.')

    def handle(self, *args, **opts):
        if opts['print']:
            self.stdout.write(vatika_admin.all_views_sql())
            return
        vatika_admin.ensure_views()
        self.stdout.write(self.style.SUCCESS(
            'Ready: tables poshanvatika_delete_log, poshanvatika_edit_log; views poshanvatika_removed, poshanvatika_edits, poshanvatika_everything, poshanvatika_all'))
