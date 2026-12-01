"""Effective timetable occupancy SQL, shared by SQLite and the V9 PostgreSQL migration.

Keep this query version immutable for upgrades through k2v9_academic_slots.
"""


def occupancy_conflict_query(postgres: bool) -> str:
    # Generate weekly occurrences within each term, then apply the most specific
    # exception and substitution to each occurrence before comparing intervals.
    if postgres:
        first = "t.start_date + ((s.day_of_week - extract(isodow from t.start_date)::int + 8) % 7)"
        next_week = "source_day + 7"
        target = ("target_offering", "target_slot", "target_day")
    else:
        first = """date(t.start_date, '+' || ((s.day_of_week - cast(strftime('%w', t.start_date) as int) + 8) % 7) || ' days')"""
        next_week = "date(source_day, '+7 days')"
        target = (":offering_id", ":slot_id", ":source_day")
    offering, slot, day = target
    return f"""
        WITH RECURSIVE weeks (slot_id, source_day, last_day) AS (
            SELECT s.id, {first}, t.end_date
            FROM timetable_slots s
            JOIN subject_offerings o ON o.id = s.offering_id
            JOIN terms t ON t.id = o.term_id
            WHERE s.is_active AND {first} <= t.end_date
            UNION ALL
            SELECT slot_id, {next_week}, last_day FROM weeks WHERE {next_week} <= last_day
        ), occurrences AS (
            SELECT s.id, s.offering_id, s.class_group_id, o.primary_cohort_id, w.source_day,
                   coalesce(e.rescheduled_date, w.source_day) AS actual_day,
                   coalesce(e.rescheduled_start_time, s.start_time) AS starts,
                   coalesce(e.rescheduled_end_time, s.end_time) AS ends,
                   lower(trim(coalesce(e.rescheduled_room_code, s.room_code))) AS room,
                   coalesce(cover.substitute_faculty_id, s.faculty_id) AS faculty
            FROM weeks w
            JOIN timetable_slots s ON w.slot_id = s.id
            JOIN subject_offerings o ON o.id = s.offering_id
            LEFT JOIN timetable_exceptions e ON e.id = (
                SELECT x.id FROM timetable_exceptions x
                WHERE x.offering_id = s.offering_id AND x.exception_date = w.source_day
                  AND (x.slot_id IS NULL OR x.slot_id = s.id)
                ORDER BY CASE WHEN x.slot_id IS NULL THEN 1 ELSE 0 END, x.created_at DESC, x.id DESC LIMIT 1)
            LEFT JOIN faculty_substitutions cover ON cover.id = (
                SELECT f.id FROM faculty_substitutions f
                WHERE f.offering_id = s.offering_id AND f.original_faculty_id = s.faculty_id
                  AND f.status = 'APPROVED' AND f.substitution_date = coalesce(e.rescheduled_date, w.source_day)
                  AND (f.slot_id IS NULL OR f.slot_id = s.id)
                ORDER BY CASE WHEN f.slot_id IS NULL THEN 1 ELSE 0 END, f.created_at DESC, f.id DESC LIMIT 1)
            WHERE e.id IS NULL OR e.exception_type <> 'CANCELLED'
        ), members AS (
            SELECT s.id, o.primary_cohort_id AS cohort_id
            FROM timetable_slots s JOIN subject_offerings o ON o.id = s.offering_id
            WHERE s.class_group_id IS NULL
            UNION ALL
            SELECT s.id, m.cohort_id FROM timetable_slots s
            JOIN class_group_member_cohorts m ON m.group_id = s.class_group_id
        )
        SELECT EXISTS (
            SELECT 1 FROM occurrences a JOIN occurrences b ON b.actual_day = a.actual_day
                AND (a.id <> b.id OR a.source_day <> b.source_day)
                AND a.starts < b.ends AND b.starts < a.ends
            WHERE a.offering_id = {offering}
              AND ({slot} IS NULL OR a.id = {slot})
              AND ({day} IS NULL OR a.source_day = {day} OR a.actual_day = {day})
              AND (a.faculty = b.faculty OR a.room = b.room OR EXISTS (
                  SELECT 1 FROM members ma JOIN members mb ON mb.cohort_id = ma.cohort_id
                  WHERE ma.id = a.id AND mb.id = b.id))
        )
    """
