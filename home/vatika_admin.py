"""Password-protected list of every PoshanVatika, with Delete and Restore.

No table is ever changed. Everything works through three database views
(PostgreSQL), which this module creates the first time it is used:

    poshanvatika_removed   The vatikas that were deleted on the page: one
                           (source, key) row each. The list lives in the view's
                           own definition, so Delete and Restore only redefine
                           this view; no table row is written or removed.
    poshanvatika_everything  Every vatika from the four source tables, with one
                           common set of columns.
    poshanvatika_all       poshanvatika_everything without the removed ones.
                           The map, the counts and the list page read from this.

The four sources, and the key each row is known by in the views:
    photo   UploadPictureModel    (vatikas captured with a photo, incl. AFIF)  id
    kobo2   KoboPoshan2           (online PoshanVatika form and Kobo form)     id
    kobo    KoboPoshan            (old Kobo form; its primary key is endtime1)  endtime1 as YYYYMMDDHHMMSSuuuuuu
    online  PoshanFormInformation (old online form; its id is free text)       md5(id)

The same SQL is in home/sql/poshanvatika_views.sql, for running by hand.
"""
import hmac
import re

from django.contrib import messages
from django.db import connection, transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from .models import KoboPoshan, KoboPoshan2, PoshanFormInformation, UploadPictureModel

# ---- Change this password before going live. ---------------------------------
MANAGE_VATIKAS_PASSWORD = 'Poshan@2026'
# -----------------------------------------------------------------------------

_SESSION_KEY = 'manage_vatikas_ok'
_LOCK_ID = 7461230981  # Postgres advisory lock, so two deletes at once can't undo each other

SOURCES = {
    'photo': UploadPictureModel,
    'kobo2': KoboPoshan2,
    'kobo': KoboPoshan,
    'online': PoshanFormInformation,
}
SOURCE_LABELS = {
    'photo': 'Photo upload',
    'kobo2': 'Online / Kobo form',
    'kobo': 'Old Kobo form',
    'online': 'Old online form',
}
_KEY_RE = re.compile(r'^[0-9a-f]{1,32}$')


def _t(model):
    return connection.ops.quote_name(model._meta.db_table)


def _key_sql(source, alias=None):
    """SQL for a row's key in `source`, the same expression the views use."""
    p = (alias + '.') if alias else ''
    if source == 'kobo':
        return "to_char(%sendtime1, 'YYYYMMDDHH24MISSUS')" % p
    if source == 'online':
        # Its primary key "id" is free text, so the key is its md5 (always plain hex).
        return 'md5((%sid)::text)' % p
    return '(%sid)::text' % p


def _everything_sql():
    return """
CREATE OR REPLACE VIEW poshanvatika_everything AS
SELECT 'photo'::text AS source, {k_photo} AS key,
       concat_ws(', ', nullif(trim(name), ''), nullif(trim(organization), ''), nullif(trim(school_name), ''))::text AS name,
       concat_ws(', ', nullif(trim(village), ''), nullif(trim(district), ''), nullif(trim(pincode), ''))::text AS place,
       state::text AS state, picture::text AS picture, type::text AS kind,
       submission_date::timestamptz AS added_on,
       concat_ws(',', nullif(trim(lat), ''), nullif(trim(lng), ''))::text AS location,
       pincode::text AS pincode
  FROM {photo}
UNION ALL
SELECT 'kobo2', {k_kobo2}, owner::text,
       concat_ws(', ', nullif(trim(village), ''), nullif(trim(tehsil), ''), nullif(trim(district), ''), nullif(trim(pincode), ''))::text,
       state::text, picture::text, support::text, endtime1::timestamptz, lat_lng::text,
       pincode::text
  FROM {kobo2}
UNION ALL
SELECT 'kobo', {k_kobo},
       concat_ws(', ', nullif(trim(organization), ''), nullif(trim(org_name_school), ''))::text,
       concat_ws(', ', nullif(trim(district), ''), nullif(trim(pincode), ''))::text,
       NULL::text, picture::text, level_nutri::text, endtime1::timestamptz, lat_lng::text,
       pincode::text
  FROM {kobo}
UNION ALL
SELECT 'online', {k_online},
       concat_ws(', ', nullif(trim(organization_name), ''), nullif(trim(name_of_ngo), ''))::text,
       concat_ws(', ', nullif(trim(district_village_taluka_name), ''), pin_code::text)::text,
       NULL::text, NULL::text, level_nutri_garden::text, NULL::timestamptz,
       concat_ws(',', nullif(trim(lat), ''), nullif(trim(lng), ''))::text,
       pin_code::text
  FROM {online}
""".format(
        photo=_t(UploadPictureModel), kobo2=_t(KoboPoshan2),
        kobo=_t(KoboPoshan), online=_t(PoshanFormInformation),
        k_photo=_key_sql('photo'), k_kobo2=_key_sql('kobo2'),
        k_kobo=_key_sql('kobo'), k_online=_key_sql('online'))


def _removed_sql(pairs):
    """Definition of poshanvatika_removed holding exactly `pairs` [(source, key), ...]."""
    pairs = sorted({(s, k) for s, k in pairs if s in SOURCES and _KEY_RE.match(k)})
    if not pairs:
        body = 'SELECT NULL::text AS source, NULL::text AS key WHERE false'
    else:
        values = ',\n       '.join("('%s', '%s')" % (s, k) for s, k in pairs)
        body = ('SELECT v.source::text AS source, v.key::text AS key\n'
                '  FROM (VALUES %s) AS v(source, key)' % values)
    return 'CREATE OR REPLACE VIEW poshanvatika_removed AS\n' + body


_ALL_SQL = """
CREATE OR REPLACE VIEW poshanvatika_all AS
SELECT e.* FROM poshanvatika_everything e
 WHERE NOT EXISTS (SELECT 1 FROM poshanvatika_removed r
                    WHERE r.source = e.source AND r.key = e.key)
"""

_views_ready = False


def ensure_views():
    """Create the three views if they are missing. Never touches a table."""
    global _views_ready
    if _views_ready:
        return
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute('SELECT pg_advisory_xact_lock(%s)', [_LOCK_ID])
        cur.execute("SELECT to_regclass('poshanvatika_removed') IS NOT NULL")
        if not cur.fetchone()[0]:
            cur.execute(_removed_sql([]))
        cur.execute(_everything_sql())
        cur.execute(_ALL_SQL)
    _views_ready = True


def all_views_sql():
    """The full SQL, for the management command and the .sql file."""
    removed_if_missing = (
        "-- poshanvatika_removed is created only if missing, so earlier deletions are kept.\n"
        "DO $$ BEGIN\n  IF to_regclass('poshanvatika_removed') IS NULL THEN\n"
        "    EXECUTE 'CREATE VIEW poshanvatika_removed AS "
        "SELECT NULL::text AS source, NULL::text AS key WHERE false';\n"
        "  END IF;\nEND $$")
    return ';\n'.join([removed_if_missing, _everything_sql().strip(), _ALL_SQL.strip()]) + ';\n'


def removed_pairs():
    ensure_views()
    with connection.cursor() as cur:
        cur.execute('SELECT source, key FROM poshanvatika_removed')
        return {(s, k) for s, k in cur.fetchall()}


def visible(source, queryset=None):
    """`queryset` (default: every row of `source`), keeping only rows in poshanvatika_all."""
    ensure_views()
    if queryset is None:
        queryset = SOURCES[source].objects.all()
    table = SOURCES[source]._meta.db_table
    key = _key_sql(source, connection.ops.quote_name(table))
    return queryset.extra(where=[
        "%s IN (SELECT key FROM poshanvatika_all WHERE source = '%s')" % (key, source)])


def visible_count(source):
    ensure_views()
    with connection.cursor() as cur:
        cur.execute('SELECT count(*) FROM poshanvatika_all WHERE source = %s', [source])
        return cur.fetchone()[0]


def _set_removed(source, key, remove):
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute('SELECT pg_advisory_xact_lock(%s)', [_LOCK_ID])
        cur.execute('SELECT source, key FROM poshanvatika_removed')
        pairs = {(s, k) for s, k in cur.fetchall()}
        (pairs.add if remove else pairs.discard)((source, key))
        cur.execute(_removed_sql(pairs))


NOT_SPECIFIED = 'Not specified'
PAGE_SIZE = 50


def _pincode_key(raw):
    digits = ''.join(ch for ch in str(raw or '').split('.')[0] if ch.isdigit())
    return digits if len(digits) == 6 else ''


def _states_from_pincodes(pins):
    """{pincode: state} from the postal pincode table, for rows that have no state."""
    from .models import PincodeCentroid
    out = {}
    if not pins:
        return out
    try:
        for pin, circle in (PincodeCentroid.objects.filter(pincode__in=list(pins))
                            .values_list('pincode', 'circle')):
            if circle:
                out[_pincode_key(pin)] = ' '.join(w for w in circle.split() if w.lower() != 'circle')
    except Exception:
        pass
    return out


def _rows(view):
    with connection.cursor() as cur:
        cur.execute('SELECT source, key, name, place, state, picture, kind, added_on, location, pincode '
                    'FROM %s ORDER BY added_on DESC NULLS LAST, source, key' % view)
        cols = [c[0] for c in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    try:
        from .views import _clean_state_name  # one spelling per state, as in the map stats
    except ImportError:
        def _clean_state_name(raw):
            return ' '.join((raw or '').replace('_', ' ').split()).title()
    pin_state = _states_from_pincodes(
        {_pincode_key(r['pincode']) for r in rows if not (r['state'] or '').strip()} - {''})
    for r in rows:
        r['source_label'] = SOURCE_LABELS.get(r['source'], r['source'])
        state = (r['state'] or '').strip() or pin_state.get(_pincode_key(r['pincode']), '')
        r['state'] = _clean_state_name(state) if state else NOT_SPECIFIED
        r['year'] = str(r['added_on'].year) if r['added_on'] else ''
    return rows


def _filter(rows, params):
    """Filters from the page's query string: q, source, state, year."""
    q = params.get('q', '').strip().lower()
    source = params.get('source', '')
    state = params.get('state', '')
    year = params.get('year', '')
    out = []
    for r in rows:
        if source and r['source'] != source:
            continue
        if state and r['state'] != state:
            continue
        if year and r['year'] != (year if year != 'none' else ''):
            continue
        if q and q not in ' '.join(str(r[k] or '') for k in
                                   ('name', 'place', 'state', 'kind', 'source_label', 'pincode')).lower():
            continue
        out.append(r)
    return out


def _page_numbers(current, last, around=2):
    """Page links like 1 … 4 5 [6] 7 8 … 20. None marks a gap (…). Works on any Django version."""
    shown = {1, last} | set(range(current - around, current + around + 1))
    out, prev = [], 0
    for n in sorted(x for x in shown if 1 <= x <= last):
        if n - prev > 1:
            out.append(None)
        out.append(n)
        prev = n
    return out


def _csv_response(rows, filename):
    import csv
    from django.http import HttpResponse
    from django.utils import timezone
    resp = HttpResponse(content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = 'attachment; filename="%s"' % filename
    resp.write('\ufeff')  # so Excel shows Hindi / Marathi text correctly
    w = csv.writer(resp)
    w.writerow(['Name / Organisation', 'Village / District / Pincode', 'Pincode', 'State',
                'Added on', 'Type', 'Location (lat,lng)', 'Photo', 'Source', 'Record key'])
    for r in rows:
        added = timezone.localtime(r['added_on']).strftime('%Y-%m-%d %H:%M') if r['added_on'] else ''
        w.writerow([r['name'], r['place'], r['pincode'] or '', r['state'], added, r['kind'],
                    r['location'], r['picture'], r['source_label'], '%s:%s' % (r['source'], r['key'])])
    return resp


# ---- Views -------------------------------------------------------------------

def manage_vatikas(request):
    """/manage-vatikas/ : password form, then the list of all vatikas."""
    if request.method == 'POST' and 'password' in request.POST:
        given = request.POST.get('password', '')
        if hmac.compare_digest(given.encode(), MANAGE_VATIKAS_PASSWORD.encode()):
            request.session.cycle_key()
            request.session[_SESSION_KEY] = True
        else:
            messages.error(request, 'Wrong password.')
        return redirect('manage_vatikas')

    if not request.session.get(_SESSION_KEY):
        return render(request, 'home/manageVatikas.html', {'need_password': True})

    ensure_views()
    from django.core.paginator import Paginator
    from django.utils import timezone

    all_rows = _rows('poshanvatika_all')
    removed = removed_pairs()
    deleted_rows = [r for r in _rows('poshanvatika_everything')
                    if (r['source'], r['key']) in removed]
    stamp = timezone.localtime().strftime('%Y-%m-%d')

    if request.GET.get('download') == 'deleted':
        return _csv_response(deleted_rows, 'poshanvatikas_deleted_%s.csv' % stamp)
    rows = _filter(all_rows, request.GET)
    if request.GET.get('download') == 'csv':
        return _csv_response(rows, 'poshanvatikas_%s.csv' % stamp)

    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get('page'))
    params = request.GET.copy()
    params.pop('page', None)
    params.pop('download', None)
    states = sorted({r['state'] for r in all_rows} - {NOT_SPECIFIED})
    if any(r['state'] == NOT_SPECIFIED for r in all_rows):
        states.append(NOT_SPECIFIED)
    years = sorted({r['year'] for r in all_rows} - {''}, reverse=True)
    return render(request, 'home/manageVatikas.html', {
        'page': page,
        'page_numbers': _page_numbers(page.number, page.paginator.num_pages),
        'grand_total': len(all_rows),
        'filtered_total': len(rows),
        'filters': {k: request.GET.get(k, '') for k in ('q', 'source', 'state', 'year')},
        'query': params.urlencode(),
        'states': states,
        'years': years,
        'has_no_year': any(not r['year'] for r in all_rows),
        'sources': list(SOURCE_LABELS.items()),
        'deleted_rows': deleted_rows,
    })


@require_POST
def manage_vatikas_action(request):
    """Delete (take out of the views) or restore one vatika. Password needed first."""
    if not request.session.get(_SESSION_KEY):
        return redirect('manage_vatikas')
    source = request.POST.get('source', '')
    key = request.POST.get('key', '')
    action = request.POST.get('action', '')
    if source not in SOURCES or action not in ('delete', 'restore') or not _KEY_RE.match(key):
        messages.error(request, 'Unknown request.')
        return redirect('manage_vatikas')
    ensure_views()
    with connection.cursor() as cur:
        cur.execute('SELECT 1 FROM poshanvatika_everything WHERE source = %s AND key = %s',
                    [source, key])
        found = cur.fetchone()
    if not found and action == 'delete':
        messages.error(request, 'That vatika was not found.')
        return redirect('manage_vatikas')
    _set_removed(source, key, remove=(action == 'delete'))
    messages.success(request, 'Vatika deleted. It no longer shows on the map.'
                     if action == 'delete' else 'Vatika restored to the map.')
    back = request.POST.get('back', '')
    if back and re.match(r'^[A-Za-z0-9_=&%+.\-]*$', back):
        return redirect('%s?%s' % (reverse('manage_vatikas'), back))
    return redirect('manage_vatikas')


@require_POST
def manage_vatikas_logout(request):
    request.session.pop(_SESSION_KEY, None)
    return redirect('manage_vatikas')
