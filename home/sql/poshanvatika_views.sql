-- poshanvatika_removed is created only if missing, so earlier deletions are kept.
DO $$ BEGIN
  IF to_regclass('poshanvatika_removed') IS NULL THEN
    EXECUTE 'CREATE VIEW poshanvatika_removed AS SELECT NULL::text AS source, NULL::text AS key WHERE false';
  END IF;
END $$;
CREATE OR REPLACE VIEW poshanvatika_everything AS
SELECT 'photo'::text AS source, (id)::text AS key,
       concat_ws(', ', nullif(trim(name), ''), nullif(trim(organization), ''), nullif(trim(school_name), ''))::text AS name,
       concat_ws(', ', nullif(trim(village), ''), nullif(trim(district), ''), nullif(trim(pincode), ''))::text AS place,
       state::text AS state, picture::text AS picture, type::text AS kind,
       submission_date::timestamptz AS added_on,
       concat_ws(',', nullif(trim(lat), ''), nullif(trim(lng), ''))::text AS location,
       pincode::text AS pincode
  FROM "home_uploadpicturemodel"
UNION ALL
SELECT 'kobo2', (id)::text, owner::text,
       concat_ws(', ', nullif(trim(village), ''), nullif(trim(tehsil), ''), nullif(trim(district), ''), nullif(trim(pincode), ''))::text,
       state::text, picture::text, support::text, endtime1::timestamptz, lat_lng::text,
       pincode::text
  FROM "kobo_poshan_2"
UNION ALL
SELECT 'kobo', to_char(endtime1, 'YYYYMMDDHH24MISSUS'),
       concat_ws(', ', nullif(trim(organization), ''), nullif(trim(org_name_school), ''))::text,
       concat_ws(', ', nullif(trim(district), ''), nullif(trim(pincode), ''))::text,
       NULL::text, picture::text, level_nutri::text, endtime1::timestamptz, lat_lng::text,
       pincode::text
  FROM "kobo_poshan"
UNION ALL
SELECT 'online', md5((id)::text),
       concat_ws(', ', nullif(trim(organization_name), ''), nullif(trim(name_of_ngo), ''))::text,
       concat_ws(', ', nullif(trim(district_village_taluka_name), ''), pin_code::text)::text,
       NULL::text, NULL::text, level_nutri_garden::text, NULL::timestamptz,
       concat_ws(',', nullif(trim(lat), ''), nullif(trim(lng), ''))::text,
       pin_code::text
  FROM "home_poshanforminformation";
CREATE OR REPLACE VIEW poshanvatika_all AS
SELECT e.* FROM poshanvatika_everything e
 WHERE NOT EXISTS (SELECT 1 FROM poshanvatika_removed r
                    WHERE r.source = e.source AND r.key = e.key);
