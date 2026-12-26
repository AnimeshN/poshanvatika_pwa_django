CREATE TABLE IF NOT EXISTS poshanvatika_delete_log (
    id          bigserial PRIMARY KEY,
    source      text NOT NULL,           -- photo, kobo2, kobo or online
    record_key  text NOT NULL,           -- the vatika's key in the views
    action      text NOT NULL,           -- delete or restore
    done_by     text NOT NULL DEFAULT '',
    done_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS poshanvatika_delete_log_lookup
    ON poshanvatika_delete_log (source, record_key, id DESC);
CREATE OR REPLACE VIEW poshanvatika_removed AS
SELECT source, key FROM (
    SELECT DISTINCT ON (source, record_key) source::text AS source, record_key::text AS key, action
      FROM poshanvatika_delete_log
     ORDER BY source, record_key, id DESC) latest
 WHERE action = 'delete';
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
    ON poshanvatika_edit_log (source, record_key, field, id DESC);
CREATE OR REPLACE VIEW poshanvatika_edits AS
SELECT source, key, field, value FROM (
    SELECT DISTINCT ON (source, record_key, field)
           source::text AS source, record_key::text AS key, field::text AS field,
           new_value::text AS value, original_value
      FROM poshanvatika_edit_log
     ORDER BY source, record_key, field, id DESC) latest
 WHERE value IS DISTINCT FROM original_value;
CREATE OR REPLACE VIEW poshanvatika_everything AS
SELECT 'photo'::text AS source, _key AS key,
       concat_ws(', ', nullif(trim(name), ''), nullif(trim(organization), ''), nullif(trim(school_name), ''))::text AS name,
       concat_ws(', ', nullif(trim(village), ''), nullif(trim(district), ''), nullif(trim(pincode), ''))::text AS place,
       state::text AS state, picture::text AS picture, type::text AS kind,
       submission_date::timestamptz AS added_on,
       concat_ws(',', nullif(trim(lat), ''), nullif(trim(lng), ''))::text AS location,
       pincode::text AS pincode
  FROM (SELECT (t0.id)::text AS _key,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'photo' AND l.record_key = (t0.id)::text AND l.field = 'name' ORDER BY l.id DESC LIMIT 1), t0.name::text) AS name,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'photo' AND l.record_key = (t0.id)::text AND l.field = 'organization' ORDER BY l.id DESC LIMIT 1), t0.organization::text) AS organization,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'photo' AND l.record_key = (t0.id)::text AND l.field = 'school_name' ORDER BY l.id DESC LIMIT 1), t0.school_name::text) AS school_name,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'photo' AND l.record_key = (t0.id)::text AND l.field = 'village' ORDER BY l.id DESC LIMIT 1), t0.village::text) AS village,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'photo' AND l.record_key = (t0.id)::text AND l.field = 'district' ORDER BY l.id DESC LIMIT 1), t0.district::text) AS district,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'photo' AND l.record_key = (t0.id)::text AND l.field = 'pincode' ORDER BY l.id DESC LIMIT 1), t0.pincode::text) AS pincode,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'photo' AND l.record_key = (t0.id)::text AND l.field = 'state' ORDER BY l.id DESC LIMIT 1), t0.state::text) AS state,
          t0.picture,
          t0.type,
          t0.submission_date,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'photo' AND l.record_key = (t0.id)::text AND l.field = 'lat' ORDER BY l.id DESC LIMIT 1), t0.lat::text) AS lat,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'photo' AND l.record_key = (t0.id)::text AND l.field = 'lng' ORDER BY l.id DESC LIMIT 1), t0.lng::text) AS lng
     FROM "home_uploadpicturemodel" t0) p
UNION ALL
SELECT 'kobo2', _key, owner::text,
       concat_ws(', ', nullif(trim(village), ''), nullif(trim(tehsil), ''), nullif(trim(district), ''), nullif(trim(pincode), ''))::text,
       state::text, picture::text, support::text, endtime1::timestamptz, lat_lng::text,
       pincode::text
  FROM (SELECT (t0.id)::text AS _key,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'kobo2' AND l.record_key = (t0.id)::text AND l.field = 'owner' ORDER BY l.id DESC LIMIT 1), t0.owner::text) AS owner,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'kobo2' AND l.record_key = (t0.id)::text AND l.field = 'village' ORDER BY l.id DESC LIMIT 1), t0.village::text) AS village,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'kobo2' AND l.record_key = (t0.id)::text AND l.field = 'tehsil' ORDER BY l.id DESC LIMIT 1), t0.tehsil::text) AS tehsil,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'kobo2' AND l.record_key = (t0.id)::text AND l.field = 'district' ORDER BY l.id DESC LIMIT 1), t0.district::text) AS district,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'kobo2' AND l.record_key = (t0.id)::text AND l.field = 'pincode' ORDER BY l.id DESC LIMIT 1), t0.pincode::text) AS pincode,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'kobo2' AND l.record_key = (t0.id)::text AND l.field = 'state' ORDER BY l.id DESC LIMIT 1), t0.state::text) AS state,
          t0.picture,
          t0.support,
          t0.endtime1,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'kobo2' AND l.record_key = (t0.id)::text AND l.field = 'lat_lng' ORDER BY l.id DESC LIMIT 1), t0.lat_lng::text) AS lat_lng
     FROM "kobo_poshan_2" t0) k2
UNION ALL
SELECT 'kobo', _key,
       concat_ws(', ', nullif(trim(organization), ''), nullif(trim(org_name_school), ''))::text,
       concat_ws(', ', nullif(trim(district), ''), nullif(trim(pincode), ''))::text,
       NULL::text, picture::text, level_nutri::text, endtime1::timestamptz, lat_lng::text,
       pincode::text
  FROM (SELECT to_char(t0.endtime1, 'YYYYMMDDHH24MISSUS') AS _key,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'kobo' AND l.record_key = to_char(t0.endtime1, 'YYYYMMDDHH24MISSUS') AND l.field = 'organization' ORDER BY l.id DESC LIMIT 1), t0.organization::text) AS organization,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'kobo' AND l.record_key = to_char(t0.endtime1, 'YYYYMMDDHH24MISSUS') AND l.field = 'org_name_school' ORDER BY l.id DESC LIMIT 1), t0.org_name_school::text) AS org_name_school,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'kobo' AND l.record_key = to_char(t0.endtime1, 'YYYYMMDDHH24MISSUS') AND l.field = 'district' ORDER BY l.id DESC LIMIT 1), t0.district::text) AS district,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'kobo' AND l.record_key = to_char(t0.endtime1, 'YYYYMMDDHH24MISSUS') AND l.field = 'pincode' ORDER BY l.id DESC LIMIT 1), t0.pincode::text) AS pincode,
          t0.picture,
          t0.level_nutri,
          t0.endtime1,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'kobo' AND l.record_key = to_char(t0.endtime1, 'YYYYMMDDHH24MISSUS') AND l.field = 'lat_lng' ORDER BY l.id DESC LIMIT 1), t0.lat_lng::text) AS lat_lng
     FROM "kobo_poshan" t0) k
UNION ALL
SELECT 'online', _key,
       concat_ws(', ', nullif(trim(organization_name), ''), nullif(trim(name_of_ngo), ''))::text,
       concat_ws(', ', nullif(trim(district_village_taluka_name), ''), pin_code::text)::text,
       NULL::text, NULL::text, level_nutri_garden::text, NULL::timestamptz,
       concat_ws(',', nullif(trim(lat), ''), nullif(trim(lng), ''))::text,
       pin_code::text
  FROM (SELECT md5((t0.id)::text) AS _key,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'online' AND l.record_key = md5((t0.id)::text) AND l.field = 'organization_name' ORDER BY l.id DESC LIMIT 1), t0.organization_name::text) AS organization_name,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'online' AND l.record_key = md5((t0.id)::text) AND l.field = 'name_of_ngo' ORDER BY l.id DESC LIMIT 1), t0.name_of_ngo::text) AS name_of_ngo,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'online' AND l.record_key = md5((t0.id)::text) AND l.field = 'district_village_taluka_name' ORDER BY l.id DESC LIMIT 1), t0.district_village_taluka_name::text) AS district_village_taluka_name,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'online' AND l.record_key = md5((t0.id)::text) AND l.field = 'pin_code' ORDER BY l.id DESC LIMIT 1), t0.pin_code::text) AS pin_code,
          t0.level_nutri_garden,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'online' AND l.record_key = md5((t0.id)::text) AND l.field = 'lat' ORDER BY l.id DESC LIMIT 1), t0.lat::text) AS lat,
          coalesce((SELECT l.new_value FROM poshanvatika_edit_log l WHERE l.source = 'online' AND l.record_key = md5((t0.id)::text) AND l.field = 'lng' ORDER BY l.id DESC LIMIT 1), t0.lng::text) AS lng
     FROM "home_poshanforminformation" t0) o;
CREATE OR REPLACE VIEW poshanvatika_all AS
SELECT e.* FROM poshanvatika_everything e
 WHERE NOT EXISTS (SELECT 1 FROM poshanvatika_removed r
                    WHERE r.source = e.source AND r.key = e.key);
