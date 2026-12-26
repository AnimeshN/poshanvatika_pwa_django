"""Password-protected list of every PoshanVatika, with Delete, Restore and Edit.

No vatika table is ever changed. Changes are kept in two log tables of their own,
and the map and the counts read through views (PostgreSQL) built on them. This
module creates them the first time it is used (or: python manage.py create_vatika_views):

    poshanvatika_delete_log  One row per Delete or Restore (source, key, time).
    poshanvatika_edit_log    One row per edited field: record id, old value,
                             new value, the table's original value, time.
    poshanvatika_removed     View: vatikas whose latest delete-log entry is "delete".
    poshanvatika_edits       View: the current edited value of each field.
    poshanvatika_everything  View: every vatika from the four source tables, with
                             the edits laid over them, in one set of columns.
    poshanvatika_all         View: poshanvatika_everything without the removed ones.
                             The list page reads this; the map reads the source
                             tables through visible(), which applies the same rules.

The four sources, and the key each row is known by in the views:
    photo   UploadPictureModel    (vatikas captured with a photo, incl. AFIF)  id
    kobo2   KoboPoshan2           (online PoshanVatika form and Kobo form)     id
    kobo    KoboPoshan            (old Kobo form; its primary key is endtime1)  endtime1 as YYYYMMDDHHMMSSuuuuuu
    online  PoshanFormInformation (old online form; its id is free text)       md5(id)

The same SQL is in home/sql/poshanvatika_views.sql, for running by hand.
"""
import hashlib
import hmac
import re
from datetime import timezone as dt_timezone

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection, transaction
from django.db.models import CharField, TextField
from django.db.models.query import ModelIterable
from django.utils import timezone
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from .models import KoboPoshan, KoboPoshan2, PoshanFormInformation, UploadPictureModel



def _password():
    """The page password: MANAGE_VATIKAS_PASSWORD from the .env file next to settings.py
    (the same file DB_NAME etc. come from), or from the environment. There is no default
    in the code: if it is not set, nobody can open the page."""
    import os
    import sys
    from django.conf import settings as dj_settings
    value = getattr(dj_settings, 'MANAGE_VATIKAS_PASSWORD', '') or os.environ.get('MANAGE_VATIKAS_PASSWORD', '')
    if not value:
        try:
            from decouple import AutoConfig
            mod = sys.modules.get(os.environ.get('DJANGO_SETTINGS_MODULE', ''))
            folder = os.path.dirname(os.path.abspath(mod.__file__)) if mod else str(dj_settings.BASE_DIR)
            value = AutoConfig(search_path=folder)('MANAGE_VATIKAS_PASSWORD', default='')
        except Exception:
            value = ''
    return (value or '').strip()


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


# Columns each source's part of the views reads, and which of them Edit may change.
_USED = {
    'photo': ['name', 'organization', 'school_name', 'village', 'district', 'pincode', 'state',
              'picture', 'type', 'submission_date', 'lat', 'lng'],
    'kobo2': ['owner', 'village', 'tehsil', 'district', 'pincode', 'state', 'picture', 'support',
              'endtime1', 'lat_lng'],
    'kobo': ['organization', 'org_name_school', 'district', 'pincode', 'picture', 'level_nutri',
             'endtime1', 'lat_lng'],
    'online': ['organization_name', 'name_of_ngo', 'district_village_taluka_name', 'pin_code',
               'level_nutri_garden', 'lat', 'lng'],
}
EDITABLE = {
    'photo': [('name', 'Beneficiary name'), ('organization', 'Organisation'), ('school_name', 'School name'),
              ('village', 'Village'), ('district', 'District'), ('state', 'State'),
              ('pincode', 'Pincode'), ('lat', 'Latitude'), ('lng', 'Longitude')],
    'kobo2': [('owner', 'Owner name'), ('village', 'Village'), ('tehsil', 'Tehsil'),
              ('district', 'District'), ('state', 'State'), ('pincode', 'Pincode'),
              ('lat_lng', 'Location (lat lng)')],
    'kobo': [('organization', 'Organisation'), ('org_name_school', 'School / organisation name'),
             ('district', 'District'), ('pincode', 'Pincode'), ('lat_lng', 'Location (lat lng)')],
    'online': [('organization_name', 'Organisation'), ('name_of_ngo', 'NGO'),
               ('district_village_taluka_name', 'District / village / taluka'), ('pin_code', 'Pincode'),
               ('lat', 'Latitude'), ('lng', 'Longitude')],
}
_MAX_VALUE = 250


def _source_sql(source):
    """SELECT of one source table with the edited values laid over the original ones."""
    editable = {f for f, _ in EDITABLE[source]}
    key = _key_sql(source, 't0')
    cols = []
    for c in _USED[source]:
        if c in editable:
            cols.append("coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = '%s' "
                        "AND l.record_key = %s AND l.field = '%s' ORDER BY l.id DESC LIMIT 1), t0.%s::text) AS %s"
                        % (source, key, c, c, c))
        else:
            cols.append('t0.%s' % c)
    return '(SELECT %s AS _key,\n          %s\n     FROM %s t0)' % (
        key, ',\n          '.join(cols), _t(SOURCES[source]))


def _everything_sql():
    return """
CREATE OR REPLACE VIEW poshanvatika_everything AS
SELECT 'photo'::text AS source, _key AS key,
       concat_ws(', ', nullif(trim(name), ''), nullif(trim(organization), ''), nullif(trim(school_name), ''))::text AS name,
       concat_ws(', ', nullif(trim(village), ''), nullif(trim(district), ''), nullif(trim(pincode), ''))::text AS place,
       state::text AS state, picture::text AS picture, type::text AS kind,
       submission_date::timestamptz AS added_on,
       concat_ws(',', nullif(trim(lat), ''), nullif(trim(lng), ''))::text AS location,
       pincode::text AS pincode
  FROM {photo} p
UNION ALL
SELECT 'kobo2', _key, owner::text,
       concat_ws(', ', nullif(trim(village), ''), nullif(trim(tehsil), ''), nullif(trim(district), ''), nullif(trim(pincode), ''))::text,
       state::text, picture::text, support::text, endtime1::timestamptz, lat_lng::text,
       pincode::text
  FROM {kobo2} k2
UNION ALL
SELECT 'kobo', _key,
       concat_ws(', ', nullif(trim(organization), ''), nullif(trim(org_name_school), ''))::text,
       concat_ws(', ', nullif(trim(district), ''), nullif(trim(pincode), ''))::text,
       NULL::text, picture::text, level_nutri::text, endtime1::timestamptz, lat_lng::text,
       pincode::text
  FROM {kobo} k
UNION ALL
SELECT 'online', _key,
       concat_ws(', ', nullif(trim(organization_name), ''), nullif(trim(name_of_ngo), ''))::text,
       concat_ws(', ', nullif(trim(district_village_taluka_name), ''), pin_code::text)::text,
       NULL::text, NULL::text, level_nutri_garden::text, NULL::timestamptz,
       concat_ws(',', nullif(trim(lat), ''), nullif(trim(lng), ''))::text,
       pin_code::text
  FROM {online} o
""".format(photo=_source_sql('photo'), kobo2=_source_sql('kobo2'),
           kobo=_source_sql('kobo'), online=_source_sql('online'))


def _sql_text(value):
    """A safe SQL string literal for a value typed on the Edit form."""
    value = str(value).replace('\x00', '')[:_MAX_VALUE]
    return "'" + value.replace("'", "''") + "'"


EDIT_LOG_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS poshanvatika_edit_log (
    id             bigserial PRIMARY KEY,
    source         text NOT NULL,          -- photo, kobo2, kobo or online (which table the vatika is in)
    record_key     text NOT NULL,          -- the vatika's key in the views
    record_id      text NOT NULL,          -- the vatika's own id (primary key) in its table
    field          text NOT NULL,          -- the column that was edited
    old_value      text,                   -- what the page showed before this change
    new_value      text,                   -- what the page shows after this change
    original_value text,                   -- what the vatika's own table holds (never changed)
    action         text NOT NULL,          -- edit or undo
    edited_by      text NOT NULL DEFAULT '',
    edited_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS poshanvatika_edit_log_lookup
    ON poshanvatika_edit_log (source, record_key, field, id DESC)
"""

# The current value of every edited field: the latest log entry, when it differs from the table.
EDITS_VIEW_SQL = """
CREATE OR REPLACE VIEW poshanvatika_edits AS
SELECT source, key, field, value FROM (
    SELECT DISTINCT ON (source, record_key, field)
           source::text AS source, record_key::text AS key, field::text AS field,
           new_value::text AS value, original_value
      FROM poshanvatika_edit_log
     ORDER BY source, record_key, field, id DESC) latest
 WHERE value IS DISTINCT FROM original_value
"""


def _ensure_edit_log(cur):
    """Create the edit-log table. Edits kept in the older poshanvatika_edits view are copied in."""
    cur.execute("SELECT to_regclass('poshanvatika_edit_log') IS NOT NULL")
    if cur.fetchone()[0]:
        return
    old = []
    cur.execute("SELECT c.relkind FROM pg_class c WHERE c.oid = to_regclass('poshanvatika_edits')")
    kind = cur.fetchone()
    if kind and kind[0] == 'v':
        cur.execute('SELECT source, key, field, value FROM poshanvatika_edits')
        old = cur.fetchall()
    for statement in EDIT_LOG_TABLE_SQL.strip().split(';'):
        cur.execute(statement)
    for source, key, field, value in old:
        if source not in SOURCES or field not in dict(EDITABLE[source]):
            continue
        obj = _original(source, key)
        if obj is None:
            continue
        orig = _as_text(getattr(obj, field))
        cur.execute('INSERT INTO poshanvatika_edit_log (source, record_key, record_id, field, old_value, '
                    "new_value, original_value, action, edited_by) VALUES (%s, %s, %s, %s, %s, %s, %s, 'edit', %s)",
                    [source, key, str(obj.pk), field, orig, value, orig, 'copied from earlier edits'])


DELETE_LOG_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS poshanvatika_delete_log (
    id          bigserial PRIMARY KEY,
    source      text NOT NULL,           -- photo, kobo2, kobo or online
    record_key  text NOT NULL,           -- the vatika's key in the views
    action      text NOT NULL,           -- delete or restore
    done_by     text NOT NULL DEFAULT '',
    done_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS poshanvatika_delete_log_lookup
    ON poshanvatika_delete_log (source, record_key, id DESC)
"""

# Deleted vatikas: those whose latest entry in the delete log is "delete".
REMOVED_VIEW_SQL = """
CREATE OR REPLACE VIEW poshanvatika_removed AS
SELECT source, key FROM (
    SELECT DISTINCT ON (source, record_key) source::text AS source, record_key::text AS key, action
      FROM poshanvatika_delete_log
     ORDER BY source, record_key, id DESC) latest
 WHERE action = 'delete'
"""


def _ensure_delete_log(cur):
    """Create the delete-log table. Deletions kept in the older poshanvatika_removed view are copied in."""
    cur.execute("SELECT to_regclass('poshanvatika_delete_log') IS NOT NULL")
    if cur.fetchone()[0]:
        return
    old = []
    cur.execute("SELECT to_regclass('poshanvatika_removed') IS NOT NULL")
    if cur.fetchone()[0]:
        cur.execute('SELECT source, key FROM poshanvatika_removed')
        old = [r for r in cur.fetchall() if r[0] in SOURCES and r[1] and _KEY_RE.match(r[1])]
    for statement in DELETE_LOG_TABLE_SQL.strip().split(';'):
        cur.execute(statement)
    for source, key in old:
        cur.execute("INSERT INTO poshanvatika_delete_log (source, record_key, action, done_by) "
                    "VALUES (%s, %s, 'delete', 'copied from earlier deletions')", [source, key])


_ALL_SQL = """
CREATE OR REPLACE VIEW poshanvatika_all AS
SELECT e.* FROM poshanvatika_everything e
 WHERE NOT EXISTS (SELECT 1 FROM poshanvatika_removed r
                    WHERE r.source = e.source AND r.key = e.key)
"""

_views_ready = False


def _views_version():
    import hashlib as _h
    text = '\n'.join([REMOVED_VIEW_SQL, EDITS_VIEW_SQL, _everything_sql(), _ALL_SQL])
    return 'poshanvatika views ' + _h.md5(text.encode('utf-8')).hexdigest()


def _views_up_to_date(cur, version):
    cur.execute("SELECT to_regclass('poshanvatika_edit_log') IS NOT NULL "
                "AND to_regclass('poshanvatika_delete_log') IS NOT NULL "
                "AND obj_description(to_regclass('poshanvatika_all'), 'pg_class') = %s", [version])
    return bool(cur.fetchone()[0])


def ensure_views():
    """Create the two log tables and the views if they are missing or out of date.

    The views are only redefined when their definition has changed (a version
    note is kept on poshanvatika_all), so ordinary page loads never run DDL and
    cannot deadlock with each other. Never touches a vatika table.
    """
    global _views_ready
    if _views_ready:
        return
    version = _views_version()
    with connection.cursor() as cur:
        if _views_up_to_date(cur, version):
            _views_ready = True
            return
    try:
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute('SELECT pg_advisory_xact_lock(%s)', [_LOCK_ID])
            if not _views_up_to_date(cur, version):  # another worker may have just done it
                cur.execute("SET LOCAL lock_timeout = '10s'")
                _ensure_delete_log(cur)
                cur.execute(REMOVED_VIEW_SQL)
                _ensure_edit_log(cur)
                cur.execute(EDITS_VIEW_SQL)
                cur.execute(_everything_sql())
                cur.execute(_ALL_SQL)
                cur.execute("COMMENT ON VIEW poshanvatika_all IS %s", [version])
    except DatabaseError:
        # Busy (another request held the views): use them as they are if they exist; retry next time.
        with connection.cursor() as cur:
            cur.execute("SELECT to_regclass('poshanvatika_all') IS NOT NULL "
                        "AND to_regclass('poshanvatika_edit_log') IS NOT NULL "
                        "AND to_regclass('poshanvatika_delete_log') IS NOT NULL")
            if not cur.fetchone()[0]:
                raise
        return
    _views_ready = True


def all_views_sql():
    """The full SQL, for the management command and the .sql file (tables use IF NOT EXISTS)."""
    return ';\n'.join([DELETE_LOG_TABLE_SQL.strip(), REMOVED_VIEW_SQL.strip(), EDIT_LOG_TABLE_SQL.strip(),
                       EDITS_VIEW_SQL.strip(), _everything_sql().strip(), _ALL_SQL.strip()]) + ';\n'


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
    queryset = queryset.extra(where=[
        "%s IN (SELECT key FROM poshanvatika_all WHERE source = '%s')" % (key, source)])
    if queryset._iterable_class is ModelIterable:
        queryset._iterable_class = _EDITED_ITERABLES[source]
    return queryset


def obj_key(source, obj):
    """The key of a model object, the same as _key_sql gives for its row."""
    if source == 'kobo':
        return timezone.localtime(obj.endtime1, dt_timezone.utc).strftime('%Y%m%d%H%M%S%f') \
            if timezone.is_aware(obj.endtime1) else obj.endtime1.strftime('%Y%m%d%H%M%S%f')
    if source == 'online':
        return hashlib.md5(str(obj.pk).encode('utf-8')).hexdigest()
    return str(obj.pk)


def load_edits():
    """{(source, key, field): value} of every edit made on the page."""
    ensure_views()
    with connection.cursor() as cur:
        cur.execute('SELECT source, key, field, value FROM poshanvatika_edits')
        return {(s, k, f): v for s, k, f, v in cur.fetchall()}


def apply_edits(source, obj, edits_by_key):
    """Set the edited values on a model object (in memory only; nothing is saved)."""
    for field, value in edits_by_key.get(obj_key(source, obj), {}).items():
        try:
            value = obj._meta.get_field(field).to_python(value if value != '' else None) \
                if not isinstance(obj._meta.get_field(field), (CharField, TextField)) else value
        except (ValidationError, ValueError):
            pass
        setattr(obj, field, value)
    return obj


def _edits_by_key(source):
    out = {}
    for (s, k, f), v in load_edits().items():
        if s == source:
            out.setdefault(k, {})[f] = v
    return out


def _edited_iterable(source):
    class EditedIterable(ModelIterable):
        """Model objects with the page's edits laid over them, so the map shows edited values."""
        def __iter__(self):
            edits = _edits_by_key(source)
            for obj in super().__iter__():
                yield apply_edits(source, obj, edits) if edits else obj
    return EditedIterable


_EDITED_ITERABLES = {s: _edited_iterable(s) for s in SOURCES}


def visible_count(source):
    ensure_views()
    with connection.cursor() as cur:
        cur.execute('SELECT count(*) FROM poshanvatika_all WHERE source = %s', [source])
        return cur.fetchone()[0]


def _set_removed(source, key, remove, done_by=''):
    """Delete or restore: one row in poshanvatika_delete_log (no DDL, no vatika table touched)."""
    with connection.cursor() as cur:
        cur.execute('INSERT INTO poshanvatika_delete_log (source, record_key, action, done_by) '
                    'VALUES (%s, %s, %s, %s)', [source, key, 'delete' if remove else 'restore', done_by[:150]])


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
        expected = _password()
        if not expected:
            messages.error(request, 'This page is not set up yet: add MANAGE_VATIKAS_PASSWORD to the .env file and restart the server.')
        elif hmac.compare_digest(given.encode(), expected.encode()):
            request.session.cycle_key()
            request.session[_SESSION_KEY] = True
        else:
            messages.error(request, 'Wrong password.')
        return redirect('manage_vatikas')

    if not request.session.get(_SESSION_KEY):
        return render(request, 'home/manageVatikas.html', {'need_password': True})

    ensure_views()
    from django.core.paginator import Paginator

    if request.GET.get('edit'):
        return _edit_page(request)

    all_rows = _rows('poshanvatika_all')
    edited = {(s, k) for s, k, _ in load_edits()}
    for r in all_rows:
        r['edited'] = (r['source'], r['key']) in edited
    removed = removed_pairs()
    deleted_rows = [r for r in _rows('poshanvatika_everything')
                    if (r['source'], r['key']) in removed]
    stamp = timezone.localtime().strftime('%Y-%m-%d')

    if request.GET.get('download') == 'edits':
        return _history_csv(edit_history(), 'poshanvatika_edit_log_%s.csv' % stamp)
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
        'back_here': params.urlencode() + ('&page=%d' % page.number if page.number > 1 else ''),
        'states': states,
        'years': years,
        'has_no_year': any(not r['year'] for r in all_rows),
        'sources': list(SOURCE_LABELS.items()),
        'deleted_rows': deleted_rows,
    })


def _original(source, key):
    """The table row for (source, key), exactly as stored (no edits), or None."""
    model = SOURCES[source]
    key_sql = _key_sql(source, connection.ops.quote_name(model._meta.db_table))
    return model.objects.extra(where=['%s = %%s' % key_sql], params=[key]).first()


def _as_text(value):
    return '' if value is None else str(value)


def _edit_fields(source, key):
    """[(field, label, original, current)] for the Edit form, or None if the row is gone."""
    obj = _original(source, key)
    if obj is None:
        return None
    edits = load_edits()
    out = []
    for field, label in EDITABLE[source]:
        original = _as_text(getattr(obj, field))
        current = edits.get((source, key, field), original)
        out.append({'field': field, 'label': label, 'original': original, 'value': current,
                    'changed': current != original})
    return out


def _edit_page(request):
    source, _, key = request.GET.get('edit', '').partition(':')
    if source not in SOURCES or not _KEY_RE.match(key):
        messages.error(request, 'Unknown vatika.')
        return redirect('manage_vatikas')
    fields = _edit_fields(source, key)
    if fields is None:
        messages.error(request, 'That vatika was not found.')
        return redirect('manage_vatikas')
    back = request.GET.get('back', '')
    if not re.match(r'^[A-Za-z0-9_=&%+.\-]*$', back):
        back = ''
    return render(request, 'home/manageVatikas.html', {
        'edit': True, 'source': source, 'key': key, 'source_label': SOURCE_LABELS[source],
        'fields': fields, 'any_changed': any(f['changed'] for f in fields), 'back': back,
        'max_value': _MAX_VALUE, 'history': edit_history(source, key),
    })


def _save_edits(source, key, new_values, action='edit', edited_by=''):
    """Log every field whose shown value changes. new_values {field: value}. Returns how many changed."""
    obj = _original(source, key)
    if obj is None:
        return 0
    changed = 0
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute('SELECT pg_advisory_xact_lock(%s)', [_LOCK_ID])
        current = {f: v for (s, k, f), v in load_edits().items() if s == source and k == key}
        for field, _ in EDITABLE[source]:
            if field not in new_values:
                continue
            original = _as_text(getattr(obj, field))
            shown = current.get(field, original)
            value = str(new_values[field]).replace('\x00', '').strip()[:_MAX_VALUE]
            if value == shown.strip()[:_MAX_VALUE]:
                continue  # not changed
            if value == original.strip()[:_MAX_VALUE]:
                value = original
            cur.execute('INSERT INTO poshanvatika_edit_log (source, record_key, record_id, field, old_value, '
                        'new_value, original_value, action, edited_by) '
                        'VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)',
                        [source, key, str(obj.pk), field, shown, value, original, action, edited_by[:150]])
            changed += 1
    return changed


def edit_history(source=None, key=None):
    """Rows of poshanvatika_edit_log, newest first (for one vatika, or all)."""
    ensure_views()
    sql = ('SELECT id, source, record_key, record_id, field, old_value, new_value, original_value, '
           'action, edited_by, edited_at FROM poshanvatika_edit_log')
    params = []
    if source:
        sql += ' WHERE source = %s AND record_key = %s'
        params = [source, key]
    with connection.cursor() as cur:
        cur.execute(sql + ' ORDER BY id DESC', params)
        cols = [c[0] for c in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    labels = {s: dict(EDITABLE[s]) for s in SOURCES}
    for r in rows:
        r['source_label'] = SOURCE_LABELS.get(r['source'], r['source'])
        r['field_label'] = labels.get(r['source'], {}).get(r['field'], r['field'])
    return rows


def _history_csv(rows, filename):
    import csv
    from django.http import HttpResponse
    resp = HttpResponse(content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = 'attachment; filename="%s"' % filename
    resp.write('\ufeff')
    w = csv.writer(resp)
    w.writerow(['Log id', 'Edited at', 'Source', 'Record id', 'Record key', 'Field', 'Old value',
                'New value', 'Original value in table', 'Action', 'Edited by'])
    for r in rows:
        w.writerow([r['id'], timezone.localtime(r['edited_at']).strftime('%Y-%m-%d %H:%M'), r['source_label'],
                    r['record_id'], r['record_key'], r['field_label'], r['old_value'], r['new_value'],
                    r['original_value'], r['action'], r['edited_by']])
    return resp


@require_POST
def manage_vatikas_action(request):
    """Delete (take out of the views) or restore one vatika. Password needed first."""
    if not request.session.get(_SESSION_KEY):
        return redirect('manage_vatikas')
    source = request.POST.get('source', '')
    key = request.POST.get('key', '')
    action = request.POST.get('action', '')
    if source not in SOURCES or action not in ('delete', 'restore', 'edit', 'undo_edits') \
            or not _KEY_RE.match(key):
        messages.error(request, 'Unknown request.')
        return redirect('manage_vatikas')
    ensure_views()
    with connection.cursor() as cur:
        cur.execute('SELECT 1 FROM poshanvatika_everything WHERE source = %s AND key = %s',
                    [source, key])
        found = cur.fetchone()
    if not found and action in ('delete', 'edit', 'undo_edits'):
        messages.error(request, 'That vatika was not found.')
        return redirect('manage_vatikas')
    who = request.user.username if getattr(request, 'user', None) and request.user.is_authenticated else ''
    if action == 'edit':
        n = _save_edits(source, key, {f: request.POST[f] for f, _ in EDITABLE[source] if f in request.POST},
                        edited_by=who)
        messages.success(request, ('%d change(s) saved in the edit log. The vatika\'s own table row is unchanged.' % n)
                         if n else 'Nothing was changed.')
    elif action == 'undo_edits':
        obj = _original(source, key)
        _save_edits(source, key, {f: _as_text(getattr(obj, f)) for f, _ in EDITABLE[source]},
                    action='undo', edited_by=who)
        messages.success(request, 'Edits undone. The vatika shows its original values again.')
    else:
        _set_removed(source, key, remove=(action == 'delete'), done_by=who)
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
