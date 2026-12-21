
SCOPE = """
WITH catalog AS (
    SELECT c.id AS course_id, c.title
    FROM courses c
    WHERE c.tenant_id=:tenant AND (NOT c.versioned OR c.published_number IS NOT NULL)
      AND (CAST(:course AS integer) IS NULL OR c.id=:course)
      AND (:role <> 'teacher' OR c.creator_id=:actor OR EXISTS (
          SELECT FROM course_editors e WHERE e.course_id=c.id AND e.user_id=:actor))
      AND (:role <> 'student' OR EXISTS (
          SELECT FROM course_enrollments e WHERE e.course_id=c.id AND e.user_id=:actor))
), roster AS (
    SELECT e.course_id,e.user_id, u.group_name,
           concat_ws(' ',u.last_name,u.first_name,u.patronymic) AS full_name
    FROM course_enrollments e JOIN catalog c USING(course_id) JOIN users u ON u.id=e.user_id
    WHERE (:role <> 'student' OR e.user_id=:actor)
), lessons AS (
    SELECT m.course_id,a.id AS material_id,a.title
    FROM catalog c JOIN modules m USING(course_id) JOIN materials a ON a.module_id=m.id
    WHERE m.active AND a.active
), completed AS (
    SELECT l.course_id,l.material_id,p.user_id,p.completed_at
    FROM lesson_progress p JOIN lessons l ON l.material_id=p.lesson_id JOIN roster r
      ON r.course_id=l.course_id AND r.user_id=p.user_id
), quizzes AS (
    SELECT l.course_id,l.material_id,t.id AS test_id,t.title,(t.rules->>'max_attempts')::int AS max_attempts,
           (t.rules->>'closes_at')::timestamptz AS due_at
    FROM tests t JOIN lessons l USING(material_id)
    WHERE t.active AND t.status='published'
), results AS (
    SELECT q.course_id,q.material_id,q.test_id,a.user_id,a.started_at,
           coalesce(a.finished_at, a.deadline_at) AS finished_at,coalesce(a.score,0) AS score,
           coalesce(a.passed,false) AS passed
    FROM quizzes q JOIN test_attempts a USING(test_id) JOIN roster r
      ON r.course_id=q.course_id AND r.user_id=a.user_id
    WHERE a.finished_at IS NOT NULL OR a.deadline_at <= now()
), marks AS (
    SELECT g.course_id,g.student_id AS user_id,g.value,g.created_at
    FROM journal_grades g JOIN roster r ON r.course_id=g.course_id AND r.user_id=g.student_id
    LEFT JOIN journal_sessions s ON s.id=g.session_id
    WHERE g.deleted_at IS NULL AND s.deleted_at IS NULL
), attendance AS (
    SELECT s.course_id,a.student_id AS user_id,a.status IN ('present','late') AS attended
    FROM journal_sessions s JOIN journal_attendance a ON a.session_id=s.id
    JOIN roster r ON r.course_id=s.course_id AND r.user_id=a.student_id
    WHERE s.deleted_at IS NULL AND s.starts_at <= now()
), homework AS (
    SELECT l.course_id,h.id AS assignment_id,h.material_id,l.title,h.deadline,r.user_id,r.full_name,
           s.id AS submission_id,s.submitted_at,s.review_result,s.status
    FROM homework_assignments h JOIN lessons l USING(material_id) JOIN roster r ON r.course_id=l.course_id
    LEFT JOIN homework_submissions s ON s.assignment_id=h.id AND s.student_id=r.user_id
    WHERE h.active
), progress AS (
    SELECT r.*,coalesce(l.total,0) AS total,coalesce(d.done,0) AS done,
           round(100.0*coalesce(d.done,0)/nullif(l.total,0),2) AS percent
    FROM roster r LEFT JOIN (SELECT course_id,count(*) AS total FROM lessons GROUP BY course_id) l USING(course_id)
    LEFT JOIN (SELECT course_id,user_id,count(*) AS done FROM completed GROUP BY course_id,user_id) d
      USING(course_id,user_id)
)
"""

COURSES = """
SELECT c.course_id,c.title,count(p.user_id) AS enrolled,
       count(*) FILTER (WHERE p.total>0 AND p.done=p.total) AS finished,
       round(100.0*count(*) FILTER (WHERE p.total>0 AND p.done=p.total)/nullif(count(p.user_id),0),2)
          AS completion_percent,
       coalesce(sum(p.done),0) AS completed_materials,coalesce(sum(p.total),0) AS assigned_materials,
       round(avg(p.percent),2) AS progress_percent,
       g.average_grade,a.attendance_percent
FROM catalog c LEFT JOIN progress p USING(course_id)
LEFT JOIN (SELECT course_id,round(avg(value),2) AS average_grade FROM marks GROUP BY course_id) g USING(course_id)
LEFT JOIN (SELECT course_id,round(100*avg(attended::int),2) AS attendance_percent
           FROM attendance GROUP BY course_id) a USING(course_id)
GROUP BY c.course_id,c.title,g.average_grade,a.attendance_percent ORDER BY enrolled DESC,c.course_id
"""

SUMMARY = """
SELECT (SELECT count(DISTINCT user_id) FROM roster) AS students,
       (SELECT round(avg(value),2) FROM marks) AS average_grade,
       (SELECT round(avg(score),2) FROM results) AS average_test_score,
       (SELECT count(*) FROM attendance) AS marked_sessions,
       (SELECT round(100*avg(attended::int),2) FROM attendance) AS attendance_percent
"""

GROUPS = """
SELECT p.group_name,count(DISTINCT p.user_id) AS students,round(avg(p.percent),2) AS progress_percent,
       round(sum(g.points)::numeric/nullif(sum(g.n),0),2) AS average_grade,
       round(100.0*sum(a.visits)/nullif(sum(a.n),0),2) AS attendance_percent
FROM progress p
LEFT JOIN (SELECT course_id,user_id,sum(value) AS points,count(*) AS n FROM marks GROUP BY 1,2) g
  USING(course_id,user_id)
LEFT JOIN (SELECT course_id,user_id,sum(attended::int) AS visits,count(*) AS n FROM attendance GROUP BY 1,2) a
  USING(course_id,user_id)
GROUP BY p.group_name ORDER BY p.group_name
"""

BEHIND = """
SELECT course_id,user_id,full_name,group_name,percent AS progress_percent,round(baseline,2) AS group_percent,
       count(*) OVER () AS total
FROM (SELECT p.*,avg(percent) OVER (PARTITION BY course_id,group_name) AS baseline FROM progress p) ranked
WHERE group_name IS NOT NULL AND baseline-percent >= 15
ORDER BY baseline-percent DESC,course_id,user_id LIMIT 50
"""

WORK = """
SELECT course_id,assignment_id,material_id,title,user_id,full_name,submission_id,deadline,submitted_at,
       CASE WHEN status='pending_review' THEN 'pending' ELSE 'overdue' END AS state
FROM homework
WHERE status='pending_review' OR (deadline < now() AND (submission_id IS NULL OR review_result='no_credit'))
"""


STOPS = """
, visits AS (
    SELECT l.course_id,v.user_id,l.material_id,l.title,max(v.last_visit) AS seen
    FROM material_visits v JOIN lessons l USING(material_id) JOIN roster r
      ON r.course_id=l.course_id AND r.user_id=v.user_id GROUP BY 1,2,3,4
), latest AS (
    SELECT DISTINCT ON (course_id,user_id) * FROM visits
    ORDER BY course_id,user_id,seen DESC,material_id DESC
), inactive AS (
    SELECT v.* FROM latest v
    WHERE seen < now()-interval '7 days'
      AND NOT EXISTS (SELECT FROM completed d WHERE d.user_id=v.user_id AND d.course_id=v.course_id
                      AND (d.material_id=v.material_id OR d.completed_at>=v.seen))
      AND NOT EXISTS (SELECT FROM homework h WHERE h.user_id=v.user_id AND h.course_id=v.course_id
                      AND h.submitted_at>=v.seen)
      AND NOT EXISTS (SELECT FROM quizzes q JOIN test_attempts t USING(test_id)
                      WHERE q.course_id=v.course_id AND t.user_id=v.user_id
                        AND greatest(t.started_at,t.finished_at)>=v.seen)
)
SELECT course_id,material_id,title,count(*) AS students
FROM inactive GROUP BY 1,2,3 ORDER BY students DESC,material_id LIMIT 20
"""

TIMELINE = """
, boundaries AS (
    SELECT date_trunc(:bucket,timezone(:zone,now())) AS last,
           CAST(CAST(:step AS text) AS interval) AS step
), periods AS (
    SELECT generate_series(last-step*CAST(:back AS integer),last,step) AS period FROM boundaries
), activity AS (
    SELECT v.user_id,v.last_visit AS happened FROM material_visits v JOIN lessons l USING(material_id)
      JOIN roster r ON r.course_id=l.course_id AND r.user_id=v.user_id
    UNION ALL SELECT user_id,completed_at FROM completed
    UNION ALL SELECT a.user_id,a.started_at FROM test_attempts a JOIN quizzes q USING(test_id)
      JOIN roster r ON r.course_id=q.course_id AND r.user_id=a.user_id
    UNION ALL SELECT user_id,submitted_at FROM homework WHERE submitted_at IS NOT NULL
), active AS (
    SELECT date_trunc(:bucket,timezone(:zone,happened)) AS period,count(DISTINCT user_id) AS students
    FROM activity WHERE happened>=timezone(:zone,(SELECT min(period) FROM periods)) GROUP BY 1
), grades AS (
    SELECT date_trunc(:bucket,timezone(:zone,created_at)) AS period,round(avg(value),2) AS average_grade
    FROM marks GROUP BY 1
), scores AS (
    SELECT date_trunc(:bucket,timezone(:zone,finished_at)) AS period,round(avg(score),2) AS average_test_score
    FROM results GROUP BY 1
)
SELECT period::date AS period,coalesce(students,0) AS active_students,average_grade,average_test_score
FROM periods LEFT JOIN active USING(period) LEFT JOIN grades USING(period) LEFT JOIN scores USING(period)
ORDER BY period
"""

STUDENT_TASKS = """
, tasks AS (
    SELECT course_id,material_id,assignment_id AS entity_id,'homework' AS kind,title,deadline AS due_at,
           coalesce(review_result='no_credit',false) AS revision_required,false AS exhausted
    FROM homework WHERE submission_id IS NULL OR review_result='no_credit'
    UNION ALL
    SELECT q.course_id,q.material_id,q.test_id,'test',q.title,q.due_at,false,
           coalesce(a.attempts>=q.max_attempts,false)
    FROM quizzes q LEFT JOIN (
        SELECT test_id,count(*) AS attempts,bool_or(passed) AS passed FROM results GROUP BY test_id
    ) a USING(test_id)
    WHERE NOT coalesce(a.passed,false) AND (q.due_at IS NOT NULL OR a.attempts>=q.max_attempts)
)
SELECT *,revision_required OR exhausted OR due_at<=now() AS debt FROM tasks ORDER BY due_at,kind,entity_id
"""

SESSIONS = """
SELECT course_id,id AS session_id,topic,starts_at,timezone FROM journal_sessions JOIN catalog USING(course_id)
WHERE deleted_at IS NULL AND starts_at>=now() ORDER BY starts_at,id LIMIT 20
"""

TOPICS = """
, best AS (
    SELECT material_id,test_id,max(score) AS score,bool_or(passed) AS passed FROM results GROUP BY 1,2
)
SELECT l.course_id,l.material_id,l.title,count(*) AS tests,round(avg(score),2) AS best_score_average,
       CASE WHEN bool_and(passed) THEN 'strong' ELSE 'weak' END AS level
FROM best JOIN lessons l USING(material_id) GROUP BY 1,2,3 ORDER BY best_score_average,l.material_id
"""

DISTRIBUTION = """
SELECT least(value/10,9) AS bin,count(*) AS n FROM marks GROUP BY 1
"""

WORK_QUEUE = ', queue AS (' + WORK + """), ranked AS (
    SELECT *,count(*) OVER (PARTITION BY state) AS total,
           row_number() OVER (PARTITION BY state ORDER BY coalesce(submitted_at,deadline),assignment_id,user_id) AS rn
    FROM queue
)
SELECT * FROM ranked WHERE rn<=50 ORDER BY state,rn
"""

ORGANIZATION = """
SELECT count(*) FILTER (WHERE r.name='student') AS students,
       count(*) FILTER (WHERE r.name='teacher') AS teachers,
       (SELECT count(*) FROM courses WHERE tenant_id=:tenant) AS courses
FROM tenant_memberships m JOIN roles r ON r.id=m.role_id WHERE m.tenant_id=:tenant
"""

AI_USAGE = """
SELECT count(*) FILTER (WHERE kind='test') AS tests,
       count(*) FILTER (WHERE kind='bank') AS bank_generations,
       count(*) FILTER (WHERE kind='feedback') AS feedback,
       (SELECT count(*) FROM lecture_summary_artifacts WHERE tenant_id=:tenant) AS summaries,
       (SELECT coalesce(sum(request_count),0) FROM lecture_summary_artifacts WHERE tenant_id=:tenant) AS summary_requests
FROM ai_generations WHERE tenant_id=:tenant
"""
