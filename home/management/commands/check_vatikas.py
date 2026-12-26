"""python manage.py check_vatikas [--csv vatikas_to_fix.csv]

Counts the vatikas that are on the map, and lists the ones that are not shown
properly: no usable location, or a photo that cannot be displayed.
It only reads the database and the media folder; nothing is changed.
"""
import csv

from django.core.management.base import BaseCommand

from home import vatika_map
from home.vatika_admin import SOURCE_LABELS, visible


def _location_text(source, v):
    return '%s, %s' % (v.lat, v.lng) if source == 'photo' else (v.lat_lng or '')


def _photo_problem(value, photos):
    value = str(value or '')
    if not vatika_map.has_photo(value):
        return 'no photo was uploaded'
    if vatika_map.is_link(value):
        return 'photo is a web link, which may need a login (e.g. KoboToolbox)'
    path = photos.find(value)
    if not path:
        return 'photo file is not in the media folder'
    if path.lower().endswith(('.heic', '.heif')):
        return 'photo is HEIC, which most browsers cannot show; convert it to JPG'
    return ''


class Command(BaseCommand):
    help = 'List the vatikas that have no location or no visible photo (changes nothing).'

    def add_arguments(self, parser):
        parser.add_argument('--csv', default='vatikas_to_fix.csv', help='File to write the list to.')

    def handle(self, *args, **opts):
        photos = vatika_map.PhotoIndex()
        counts, problems = {}, []
        placed = vatika_map.locate({s: visible(s) for s in ('photo', 'kobo2', 'kobo')})
        for source, v, point, approximate in placed:
            c = counts.setdefault(source, {})
            c['total'] = c.get('total', 0) + 1
            notes = []
            if not point:
                notes.append('no usable GPS or pincode: not on the map')
            elif approximate:
                notes.append('no GPS: placed at the centre of its pincode')
            photo = _photo_problem(v.picture, photos)
            if photo:
                notes.append(photo)
            for note in notes:
                c[note] = c.get(note, 0) + 1
            if notes:
                problems.append([SOURCE_LABELS[source], v.pk, getattr(v, 'name', None)
                                 or getattr(v, 'owner', None) or getattr(v, 'organization', None),
                                 getattr(v, 'state', ''), v.district, v.pincode,
                                 _location_text(source, v), v.picture, '; '.join(notes)])

        for source, c in counts.items():
            self.stdout.write('%s: %d vatikas' % (SOURCE_LABELS[source], c.pop('total')))
            for note, n in sorted(c.items()):
                self.stdout.write('    %5d  %s' % (n, note))
        shown = sum(1 for _s, _v, point, _a in placed if point)
        self.stdout.write('On the map: %d of %d' % (shown, len(placed)))
        old = visible('online').count()
        if old:
            self.stdout.write('Not counted and not on the map: %d from the old online form' % old)

        with open(opts['csv'], 'w', newline='', encoding='utf-8-sig') as f:
            w = csv.writer(f)
            w.writerow(['Source', 'Record id', 'Name', 'State', 'District', 'Pincode',
                        'Location', 'Photo', 'What is wrong'])
            w.writerows(problems)
        self.stdout.write(self.style.SUCCESS('%d vatikas listed in %s' % (len(problems), opts['csv'])))
