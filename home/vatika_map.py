"""Everything the View Vatikas map needs to draw each vatika.

Used by views.viewVatikas / views.viewAFIFVatikas, and by
`python manage.py check_vatikas`, which lists the vatikas that cannot be shown
properly (no location, photo missing) so that they can be corrected.

Where a vatika is placed:
    1. at its own GPS reading, in any of the ways the forms store it
       ("19.07,72.87", "19.07 72.87 560 4.5", latitude and longitude swapped);
    2. otherwise at the centre of its pincode, as the online form already does.
       Its popup then says that the location is approximate;
    3. with neither, it is not drawn and is counted as "no location".
"""
import math
import os
import re
import time

from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext as _

from .models import PincodeCentroid

# Media folders where vatika photos are kept, in the order they are searched.
PHOTO_FOLDERS = ('PoshanVatikaPics', 'VatikaPics', 'poshanvatika', 'kobo_poshan_pics')

_NUMBER = re.compile(r'\s*([-+]?\d+(?:\.\d+)?)')


# ---- Location ----------------------------------------------------------------

def _in_india(lat, lng):
    return 6 <= lat <= 38 and 68 <= lng <= 98


def _point(lat, lng):
    """(lat, lng) as numbers, or None when they are not a usable position."""
    a, b = _NUMBER.match(str(lat or '')), _NUMBER.match(str(lng or ''))
    if not a or not b:
        return None
    lat, lng = float(a.group(1)), float(b.group(1))
    if not _in_india(lat, lng) and _in_india(lng, lat):
        lat, lng = lng, lat
    if abs(lat) > 90 or abs(lng) > 180 or (lat == 0 and lng == 0):
        return None
    return lat, lng


def parse_lat_lng(text):
    """Point from one text field: 'lat,lng', 'lat lng' or Kobo's 'lat lng altitude accuracy'."""
    parts = [p for p in re.split(r'[,;\s]+', str(text or '').strip()) if p]
    return _point(parts[0], parts[1]) if len(parts) >= 2 else None


def pincode_key(raw):
    """'411001', '411 001' and '411001.0' -> '411001'; anything else -> ''."""
    digits = ''.join(ch for ch in str(raw or '').split('.')[0] if ch.isdigit())
    return digits if len(digits) == 6 else ''


def pincode_points(pincodes):
    """{pincode: (lat, lng)} from the pincode table, using the first office of each pincode."""
    points = {}
    rows = (PincodeCentroid.objects.filter(pincode__in=list(pincodes))
            .order_by('id').values_list('pincode', 'latitude', 'longitude'))
    for pin, lat, lng in rows:
        point = _point(lat, lng)
        if point:
            points.setdefault(pincode_key(pin), point)
    return points


def _spread_same_spot(records):
    """Fan out vatikas that have exactly the same position (e.g. the same pincode).

    Otherwise their icons lie on top of each other and only one can be clicked.
    Each is moved 15 m or a little more; the popup still shows the real position.
    """
    seen = {}
    for r in records:
        spot = (round(r['lat'], 5), round(r['lng'], 5))
        n = seen.get(spot, 0)
        seen[spot] = n + 1
        if n:
            metres, angle = 15 * math.sqrt(n), n * 2.39996
            r['lat'] += metres * math.cos(angle) / 111320
            r['lng'] += metres * math.sin(angle) / (111320 * max(0.1, math.cos(math.radians(r['lat']))))
        r['lat'], r['lng'] = round(r['lat'], 6), round(r['lng'], 6)


# ---- Photos ------------------------------------------------------------------

def _name_key(name):
    """Same key for 'My Photo.JPG', 'My_Photo.jpg' and 'my_photo.jpeg'."""
    stem, ext = os.path.splitext(name.strip().lower())
    return re.sub(r'[^\w\-.]', '', re.sub(r'\s+', '_', stem)) + ('.jpg' if ext == '.jpeg' else ext)


class PhotoIndex:
    """The photo files that are really on the disk."""

    def __init__(self):
        self.paths, self.by_name = set(), {}
        for folder in PHOTO_FOLDERS:
            root = os.path.join(str(settings.MEDIA_ROOT), folder)
            if not os.path.isdir(root):
                continue
            with os.scandir(root) as entries:
                names = sorted(e.name for e in entries if e.is_file())
            for name in names:
                path = folder + '/' + name
                self.paths.add(path)
                self.by_name.setdefault(_name_key(name), []).append(path)

    def find(self, value):
        """The stored picture value -> its path under MEDIA_ROOT, or '' if there is no such file."""
        value = re.sub(r'^(/*media/+|/+)', '', str(value or '').strip().replace('\\', '/'))
        if value in self.paths:
            return value
        found = self.by_name.get(_name_key(value.split('/')[-1]), [])
        same_folder = [p for p in found if p.rsplit('/', 1)[0] == value.rpartition('/')[0]]
        return (same_folder or found or [''])[0]


_photo_index = (0, None)


def photo_index(max_age=300):
    """The index, re-read from the disk at most every five minutes."""
    global _photo_index
    made, index = _photo_index
    if index is None or time.monotonic() - made > max_age:
        index = PhotoIndex()
        _photo_index = (time.monotonic(), index)
    return index


def is_link(value):
    return bool(re.match(r'https?://', str(value or '').strip(), re.I))


def has_photo(value):
    """False for an empty value and for the 'noImage' placeholder."""
    name = str(value or '').strip().replace('\\', '/').split('/')[-1]
    return bool(name) and not name.lower().startswith('noimage')


# ---- Records -----------------------------------------------------------------

def _photo_rows(v):
    return [(_('Beneficiary name'), v.name), (_('Organization name'), v.organization),
            (_('State'), v.state), (_('District'), v.district), (_('Village'), v.village),
            (_('Pincode'), v.pincode),
            (_('Submitted on'), v.submission_date and timezone.localtime(v.submission_date).strftime('%d %b %Y'))]


def _kobo2_rows(v):
    return [(_('Beneficiary name'), v.owner), (_('State'), v.state), (_('District'), v.district),
            (_('Tehsil'), v.tehsil), (_('Village'), v.village), (_('Pincode'), v.pincode),
            (_('Area of nutrigarden'), v.nutri_area), (_('Number of varieties grown'), v.variety_num),
            (_('List of varieties'), v.variety_list), (_('Type of seed'), v.seed_type),
            (_('Source of seed'), v.seed_source), (_('Estimated yield'), v.est_yield),
            (_('External support'), v.support), (_('Support from AFIF'), v.afif_support)]


def _kobo_rows(v):
    return [(_('Beneficiary name'), v.organization), (_('Organization name'), v.org_name_school),
            (_('District'), v.district), (_('Pincode'), v.pincode),
            (_('Type of nutrigarden'), v.type_nutri), (_('Area of nutrigarden'), v.nutri_area),
            (_('Local NGO giving support'), v.local_ngo), (_('Level of nutrigarden'), v.level_nutri),
            (_('Scale of nutrigarden'), v.nutri_scale), (_('Seasonal vegetables'), v.seasonal_veg),
            (_('Perennial vegetables'), v.perennial_veg), (_('Earning per month'), v.earning_per_month),
            (_('Expenses per month'), v.monthly_expenses), (_('Source of irrigation'), v.water_source)]


# source -> (map layer, popup rows, own position, date field)
_SOURCES = {
    'photo': ('photo', _photo_rows, lambda v: _point(v.lat, v.lng), 'submission_date'),
    'kobo2': ('kobo', _kobo2_rows, lambda v: parse_lat_lng(v.lat_lng), 'endtime1'),
    'kobo': ('kobo', _kobo_rows, lambda v: parse_lat_lng(v.lat_lng), 'endtime1'),
}


def locate(querysets):
    """Every vatika in {source: queryset} as (source, object, point or None, approximate)."""
    found = [(source, v, _SOURCES[source][2](v)) for source, qs in querysets.items() for v in qs]
    pins = {pincode_key(v.pincode) for _source, v, point in found if not point} - {''}
    centres = pincode_points(pins) if pins else {}
    return [(source, v, point or centres.get(pincode_key(v.pincode)), not point)
            for source, v, point in found]


def map_data(querysets):
    """Context for viewVatikas.html: the markers, and how many could be placed."""
    photos = photo_index()
    records, years = [], {}
    total = 0
    for source, v, point, approximate in locate(querysets):
        layer, rows, _own, date_field = _SOURCES[source]
        date = getattr(v, date_field)
        year = timezone.localtime(date).year if date else 0
        years[year] = years.get(year, 0) + 1
        total += 1
        if not point:
            continue
        picture = str(v.picture or '') if has_photo(v.picture) else ''
        if picture and not is_link(picture):
            picture = photos.find(picture) or picture
        details = [[label, str(value).strip()] for label, value in rows(v)
                   if value and str(value).strip()]
        details.append([_('Location'),
                        _('Approximate (centre of the pincode)') if approximate
                        else '%.6f, %.6f' % point])
        records.append({'layer': layer, 'lat': point[0], 'lng': point[1], 'year': year,
                        'picture': picture, 'approximate': approximate, 'rows': details})
    _spread_same_spot(records)
    return {
        'map_records': records,
        'map_years': [{'year': y, 'count': c} for y, c in sorted(years.items(), reverse=True)],
        'map_total': total,
        'map_shown': len(records),
        'map_approximate': sum(r['approximate'] for r in records),
        'map_no_location': total - len(records),
    }
