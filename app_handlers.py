import mdb, uuid
import urllib.parse
import math, base64
from datetime import datetime

class PromptSave:
    '''
    CREATE TABLE prompts (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        student_email text NOT NULL,
        assignment uuid,
        data jsonb,
        added timestamptz NOT NULL DEFAULT now()
    );
    '''

    @classmethod
    def save_prompt_submission(cls, payload:dict) -> dict:
        print('save prompt submission')
        print(payload)

        # The frontend base64-encodes ai_log before sending so that pasted
        # shell commands/code in a student's transcript don't trip the edge
        # WAF's command-injection heuristics. Decode it back to plain text
        # here so the stored jsonb stays human-readable.
        if payload.get('ai_log_encoding') == 'base64' and payload.get('ai_log'):
            try:
                payload['ai_log'] = base64.b64decode(payload['ai_log']).decode('utf-8')
            except (ValueError, UnicodeDecodeError):
                return {'success': False, 'error': 'Could not decode ai_log.'}

        payload.pop('ai_log_encoding', None)

        with mdb.DB(as_dict=True) as db:
            db.execute('insert into prompts (student_email, assignment, data) values (%s, %s, %s)', 
                [
                    payload['student_email'],
                    payload['assignment_id'],
                    payload,
                ]
            )
            db.commit()

        return {'success': True}

    @classmethod
    def get_log(cls, user_id:str, submission_id:str) -> dict:
        with mdb.DB(as_dict=True) as db:
            db.execute('''
                select p.data ->> 'ai_log' as ai_log
                from prompts p
                join assignments a on a.id = p.assignment
                join courses c on c.id = a.course
                where p.id = %s and c.user_id = %s
            ''', [submission_id, user_id])

            result = db.fetchone()

        if result is None:
            return {'success': False, 'error': 'Submission not found.'}

        if not result['ai_log']:
            return {'success': False, 'error': 'No AI log was submitted for this student.'}

        return {'success': True, 'ai_log': result['ai_log']}

    @classmethod
    def meta(cls, assignment_id:str) -> dict:
        with mdb.DB(as_dict=True) as db:
            db.execute('''
                select jsonb_build_object(
                    'assignment_name', a.data->> 'name',
                    'course_name', c.data ->> 'name'
                ) data
                from assignments a
                join courses c on c.id = a.course
                where a.id = %s
            ''', [assignment_id])

            return db.fetchone()['data']

class Users:
    '''
    create table users (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        data jsonb,
        added timestamptz NOT NULL DEFAULT now()
    );
    '''
    @classmethod
    def validate_login(cls, payload:dict) -> dict:
        with mdb.DB(as_dict = True) as db:
            db.execute('''
            select u.* from users u where u.data ->>'email' = %s and u.data ->> 'password' = %s
            ''', [payload['email'], payload['password']])

            result = [*db]



        if result:
            return {
                'status': True,
                'payload': result[0],
            }

        with mdb.DB(as_dict = True) as db:
            db.execute('''
            select exists (select 1 from users u where u.data ->> 'email' = %s) has_email
            ''', [payload['email']])
            result = db.fetchone()

        if result['has_email']:
            return {
                'status': False,
                'message': 'Password is incorrect.',
            }

        return {
            'status': False,
            'message': 'Email not found.',
        }

    @classmethod
    def add_user(cls, name:str, email:str, password:str) -> None:
        '''
        Insert a new user into the users table, storing name, email, and
        password together as the row's jsonb data.
        '''

        with mdb.DB(as_dict=True) as db:
            db.execute('''
                insert into users (data) values (
                    jsonb_build_object(
                        'name', %s,
                        'email', %s,
                        'password', %s
                    )
                )
            ''', [name, email, password])

            db.commit()

    @classmethod
    def add_user_google_oauth(cls, name:str, email:str) -> dict:
        with mdb.DB(as_dict = True) as db:
            db.execute('''
            select u.* from users u where u.data ->> 'email' = %s
            ''', [email])

            result = [*db]

        if result:
            return {
                'status': True,
                'payload': result[0],
            }

        with mdb.DB(as_dict=True) as db:
            db.execute('''
                insert into users (data) values (
                    jsonb_build_object(
                        'name', %s,
                        'email', %s
                    )
                ) returning *
            ''', [name, email])

            payload = db.fetchone()
            db.commit()

        return {
            'status': True,
            'payload': payload,
        }

class Courses:
    '''
    create table courses (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id uuid,
        data jsonb,
        added timestamptz NOT NULL DEFAULT now()
    );
    '''
    # Courses (and assignments) with more prompt submissions than this
    # can't be deleted.
    MAX_DELETABLE_SUBMISSIONS = 12

    @classmethod
    def delete_course(cls, user_id:str, course_id:str) -> dict:
        '''
        Delete a course, all of its assignments, and every prompt collected
        for them (plus annotation tags/comments on those prompts), scoped to
        the owning instructor. Refused if the course has more than
        MAX_DELETABLE_SUBMISSIONS submissions. The course row is locked so
        the count and the delete happen in one consistent transaction.
        '''
        if not Annotation._valid_uuid(course_id):
            return {'success': False, 'error': 'Course not found.'}

        in_course = 'p.assignment in (select a.id from assignments a where a.course = %s)'

        with mdb.DB(as_dict=True) as db:
            db.execute('''
                select c.id from courses c
                where c.id = %s and c.user_id = %s
                for update
            ''', [course_id, user_id])

            if db.fetchone() is None:
                return {'success': False, 'error': 'Course not found.'}

            db.execute(f'select count(*) n from prompts p where {in_course}', [course_id])
            total = db.fetchone()['n']
            if total > cls.MAX_DELETABLE_SUBMISSIONS:
                return {
                    'success': False,
                    'error': f'This course has {total} submissions. Only courses with '
                             f'{cls.MAX_DELETABLE_SUBMISSIONS} or fewer submissions can be deleted.',
                }

            _delete_prompts(db, in_course, [course_id])
            db.execute('delete from assignments a where a.course = %s', [course_id])
            db.execute('delete from courses c where c.id = %s', [course_id])
            db.commit()

        return {'success': True}

    @classmethod
    def create_course(cls, user_id:str, payload:dict) -> dict:
        course_id = str(uuid.uuid4())
        with mdb.DB(as_dict=True) as db:
            db.execute('''
                insert into courses (id, user_id, data) values (
                    %s, %s, %s
                )
            ''', [course_id, user_id, payload])

            db.commit()

        return {'course_id': course_id}

    @classmethod
    def get_courses(
        cls, 
        user_id:str, 
        host_url:str,
        course_id:str = None, 
        assignment_id:str = None) -> dict:

        with mdb.DB(as_dict=True) as db:
            db.execute(
                '''
                select jsonb_build_object(
                    'course_id', c.id
                ) || c.data || jsonb_build_object(
                    'assignments', (
                        select jsonb_agg(
                            jsonb_build_object(
                                'assignment_id', a.id,
                                'submissions', (
                                    select jsonb_agg(
                                        p.data || jsonb_build_object(
                                            'added', p.added,
                                            'submission_id', p.id
                                        )
                                    ) 
                                    from prompts p
                                    where p.assignment = a.id
                                ),
                                'added', a.added
                            ) || a.data
                        ) from assignments a
                        where a.course = c.id
                    )
                ) course_obj
                from courses c 
                where c.user_id = %s
                order by c.added desc
                ''', [user_id]
            )

            _courses = [i['course_obj'] for i in db]

        chosen_assignment = None
        chosen_course = None
        courses = []
        for c_i, course in enumerate(_courses):
            assignments = []
            for a_i, a in enumerate(sorted(course['assignments'] or [], key=lambda x:x['added'])):
                p = {
                    **a,
                    'is_active': 'is-active' if a['assignment_id'] == assignment_id or (assignment_id is None and not c_i and not a_i) else ''
                }

                p['submitted_text'] = f'{(T:=len(a["submissions"] or []))} Submission{"" if T == 1 else "s"}'

                if p['is_active'] == 'is-active':
                    chosen_assignment = p
                    chosen_course = course

                assignments.append(p)

            total_submissions = sum(len(a['submissions'] or []) for a in assignments)
            courses.append({
                **course,
                'assignments': assignments,
                'total_submissions': total_submissions,
                'can_delete': total_submissions <= cls.MAX_DELETABLE_SUBMISSIONS,
            })

        if chosen_assignment:
            chosen_assignment['submission_link'] = urllib.parse.urljoin(
                host_url,
                f'/prompt/{chosen_assignment["assignment_id"]}'
            )

            chosen_assignment['total_submissions'] = len(chosen_assignment['submissions'] or [])
            chosen_assignment['can_delete'] = chosen_assignment['total_submissions'] <= cls.MAX_DELETABLE_SUBMISSIONS
            chosen_assignment['total_submissions_text'] = f'Submission{"s" if chosen_assignment['total_submissions'] != 1 else ""} received'
            submissions = []
            is_ai, not_ai = 0, 0
            for submission in chosen_assignment['submissions'] or []:
                if submission['used_ai']:
                    is_ai += 1
                else:
                    not_ai += 1

                dt = datetime.fromisoformat(submission['added'])

                submissions.append({
                    'email': submission['student_email'],
                    'timestamp': dt.strftime('%b %-d, %Y \u00b7 %-I:%M %p'),
                    'timestamp_sort': submission['added'],
                    'used_ai': submission['used_ai'],
                    'submission_id': submission['submission_id'],
                })

            chosen_assignment['is_ai'] = is_ai
            chosen_assignment['not_ai'] = not_ai
            chosen_assignment['percentage'] = round((is_ai/(is_ai + not_ai or 1))*100, 0)
            chosen_assignment['offset'] = math.pi * 70 * (1 - (is_ai/(is_ai + not_ai or 1)))
            chosen_assignment['submissions'] = submissions

        return {
            'has_courses': bool(courses),
            'courses': courses,
            'has_selected_assignment': bool(chosen_assignment),
            'assignment': chosen_assignment,
            'course': chosen_course,
        }


class Assignments:
    '''
    create table assignments (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        course uuid,
        data jsonb,
        added timestamptz NOT NULL DEFAULT now()
    );
    '''
    @classmethod
    def create_assignment(cls, user_id:str, payload:dict) -> dict:
        assignment_id = str(uuid.uuid4())
        with mdb.DB(as_dict=True) as db:
            db.execute('''
                insert into assignments (id, course, data) values (
                    %s, %s, %s
                )
            ''', [assignment_id, payload['course_id'], payload])

            db.commit()
            
        return {
            'course_id': payload['course_id'],
            'assignment_id': assignment_id
        }

    @classmethod
    def update_assignment(cls, user_id:str, assignment_id:str, name:str) -> dict:
        '''
        Rename an assignment, scoped to the instructor who owns its course -
        same guard as PromptSave.get_log, so one instructor can't rewrite
        another's assignment by guessing/passing a uuid.
        '''
        with mdb.DB(as_dict=True) as db:
            db.execute('''
                update assignments a
                set data = jsonb_set(a.data, '{name}', to_jsonb(%s::text))
                from courses c
                where a.id = %s and a.course = c.id and c.user_id = %s
                returning a.id
            ''', [name, assignment_id, user_id])

            result = db.fetchone()
            db.commit()

        if result is None:
            return {'success': False, 'error': 'Assignment not found.'}

        return {'success': True}

    @classmethod
    def delete_assignment(cls, user_id:str, assignment_id:str) -> dict:
        '''
        Delete an assignment and every prompt submitted for it (plus any
        annotation tags/comments on those prompts), scoped to the
        instructor who owns the assignment's course. Refused if the
        assignment has more than Courses.MAX_DELETABLE_SUBMISSIONS
        submissions. The assignment row is locked so the count and the
        delete happen in one consistent transaction.
        '''
        if not Annotation._valid_uuid(assignment_id):
            return {'success': False, 'error': 'Assignment not found.'}

        limit = Courses.MAX_DELETABLE_SUBMISSIONS
        with mdb.DB(as_dict=True) as db:
            db.execute('''
                select a.id, a.course from assignments a
                join courses c on c.id = a.course
                where a.id = %s and c.user_id = %s
                for update of a
            ''', [assignment_id, user_id])

            result = db.fetchone()
            if result is None:
                return {'success': False, 'error': 'Assignment not found.'}

            db.execute('select count(*) n from prompts p where p.assignment = %s', [assignment_id])
            total = db.fetchone()['n']
            if total > limit:
                return {
                    'success': False,
                    'error': f'This assignment has {total} submissions. Only assignments with '
                             f'{limit} or fewer submissions can be deleted.',
                }

            _delete_prompts(db, 'p.assignment = %s', [assignment_id])
            db.execute('delete from assignments a where a.id = %s', [assignment_id])
            db.commit()

        return {'success': True, 'course_id': str(result['course'])}


def _delete_prompts(db:mdb.DB, where:str, vals:list) -> int:
    '''
    Delete the prompts matching `where` (aliased as p) along with their
    annotation tags and comments. Runs on the caller's connection and does
    not commit. Returns the number of prompts deleted.
    '''
    prompts = f'select p.id from prompts p where {where}'
    db.execute(f'delete from log_tag_annotations lta where lta.prompt_id in ({prompts})', vals)
    db.execute(f'delete from log_comments lc where lc.prompt_id in ({prompts})', vals)
    db.execute(f'delete from prompts p where {where}', vals)
    return db.cur.rowcount

class Annotators:
    '''
    create table if not exists annotators (
        id uuid,
        data jsonb default jsonb_build_object()
    )
    '''
    @classmethod
    def add_annotator(cls, email:str) -> None:
        with mdb.DB(as_dict=True) as db:
            db.execute('''
            select u.* from users u where lower(u.data ->> 'email') = %s
            ''', [email])

            usr = db.fetchone()

        with mdb.DB(as_dict=True) as db:
            db.execute(
                'insert into annotators (id) values (%s)', [usr['id']]
            )

            db.commit()

    @classmethod
    def is_annotator(cls, user_id:str) -> bool:
        with mdb.DB(as_dict=True) as db:
            db.execute('''
            select exists (select 1 from annotators a where a.id = %s) is_annotator
            ''', [user_id])

            return db.fetchone()['is_annotator']

class Annotation:
    '''
    create table log_tags (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        annotator uuid,
        name text,
        data jsonb default jsonb_build_object(),
        added timestamptz NOT NULL DEFAULT now()
    );

    create table log_tag_annotations (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        log_tag uuid,
        prompt_id uuid,
        annotator uuid,
        data jsonb default jsonb_build_object(),
        added timestamptz NOT NULL DEFAULT now()
    );

    create table log_comments (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        prompt_id uuid, 
        annotator uuid,
        comment text,
        data jsonb default jsonb_build_object(),
        added timestamptz NOT NULL DEFAULT now()
    );

    -- Token-level annotations. A span is a character range of a log's
    -- current text (prompts.data ->> 'ai_log'), shared by every annotator who
    -- tags or comments on that same range. Offsets count Unicode code points
    -- (Python string indices) and are half-open: [start_offset, end_offset).
    -- `text` is the selected text, used to relocate the span when the log is
    -- edited; data.detached is set when it can no longer be found.
    create table log_spans (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        prompt_id uuid,
        annotator uuid,
        start_offset integer NOT NULL,
        end_offset integer NOT NULL,
        text text NOT NULL,
        data jsonb default jsonb_build_object(),
        added timestamptz NOT NULL DEFAULT now()
    );

    create index log_spans_prompt_id_idx on log_spans (prompt_id);

    create table log_span_tag_annotations (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        log_span uuid REFERENCES log_spans (id) ON DELETE CASCADE,
        log_tag uuid,
        annotator uuid,
        data jsonb default jsonb_build_object(),
        added timestamptz NOT NULL DEFAULT now()
    );

    create index log_span_tag_annotations_log_span_idx on log_span_tag_annotations (log_span);

    create table log_span_comments (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        log_span uuid REFERENCES log_spans (id) ON DELETE CASCADE,
        annotator uuid,
        comment text,
        data jsonb default jsonb_build_object(),
        added timestamptz NOT NULL DEFAULT now()
    );

    create index log_span_comments_log_span_idx on log_span_comments (log_span);
    '''
    MAX_TAG_LENGTH = 60
    MAX_COMMENT_LENGTH = 5000

    # A "log" is a prompts row whose ai_log is non-empty: submissions where
    # the student reported no AI usage have nothing to annotate.
    HAS_LOG = "coalesce(p.data ->> 'ai_log', '') <> ''"

    @staticmethod
    def _valid_uuid(value:str) -> bool:
        try:
            uuid.UUID(str(value))
            return True
        except ValueError:
            return False

    @staticmethod
    def _fmt_ts(ts:datetime) -> str:
        return ts.strftime('%b %-d, %Y · %-I:%M %p')

    @classmethod
    def get_courses(cls, course_id:str = None, assignment_id:str = None) -> dict:
        '''
        Every course (across all instructors), each with its assignments and
        the number of uploaded logs per assignment. If an assignment is
        chosen, also return the ordered ids of its logs.
        '''
        with mdb.DB(as_dict=True) as db:
            db.execute(f'''
                select
                    c.id course_id,
                    c.data ->> 'name' course_name,
                    c.data ->> 'code' course_code,
                    coalesce((
                        select jsonb_agg(
                            jsonb_build_object(
                                'assignment_id', a.id,
                                'name', a.data ->> 'name',
                                'log_count', (
                                    select count(*) from prompts p
                                    where p.assignment = a.id and {cls.HAS_LOG}
                                )
                            ) order by a.added
                        )
                        from assignments a where a.course = c.id
                    ), '[]'::jsonb) assignments
                from courses c
                order by c.data ->> 'code', c.added
            ''')

            courses = [dict(i) for i in db]

        chosen_course, chosen_assignment = None, None
        for course in courses:
            course['course_id'] = str(course['course_id'])
            for a in course['assignments']:
                a['log_count_text'] = f'{a["log_count"]} log{"" if a["log_count"] == 1 else "s"}'
                a['is_active'] = a['assignment_id'] == assignment_id
                if a['is_active']:
                    chosen_assignment, chosen_course = a, course

            if chosen_course is None and course['course_id'] == course_id:
                chosen_course = course

        for course in courses:
            course['is_expanded'] = course is chosen_course

        # The first assignment after the chosen one, in sidebar order (and so
        # possibly in a later course), that has logs: where "Next" goes after
        # the chosen assignment's last log.
        next_assignment = None
        if chosen_assignment:
            passed = False
            for course in courses:
                for a in course['assignments']:
                    if passed and a['log_count']:
                        next_assignment = {
                            'course_id': course['course_id'],
                            'course_code': course['course_code'],
                            'assignment_id': str(a['assignment_id']),
                            'name': a['name'],
                        }
                        break
                    if a is chosen_assignment:
                        passed = True
                if next_assignment:
                    break

        log_ids = []
        if chosen_assignment:
            with mdb.DB(as_dict=True) as db:
                db.execute(f'''
                    select p.id from prompts p
                    where p.assignment = %s and {cls.HAS_LOG}
                    order by p.added, p.id
                ''', [chosen_assignment['assignment_id']])

                log_ids = [str(i['id']) for i in db]

        return {
            'courses': courses,
            'course': chosen_course,
            'assignment': chosen_assignment,
            'log_ids': log_ids,
            'next_assignment': next_assignment,
        }

    @classmethod
    def list_tags(cls) -> list:
        with mdb.DB(as_dict=True) as db:
            db.execute('select t.id::text tag_id, t.name from log_tags t order by lower(t.name)')
            return [dict(i) for i in db]

    @classmethod
    def _annotations(cls, prompt_id:str, annotator_id:str) -> dict:
        '''
        Tags applied to a log (grouped by tag, with who applied each) and
        all comments on it, oldest first.
        '''
        with mdb.DB(as_dict=True) as db:
            db.execute('''
                select t.id::text tag_id, t.name,
                    jsonb_agg(
                        jsonb_build_object(
                            'annotator_id', lta.annotator,
                            'name', coalesce(u.data ->> 'name', u.data ->> 'email')
                        ) order by lta.added
                    ) applied_by,
                    bool_or(lta.annotator = %s) mine
                from log_tag_annotations lta
                join log_tags t on t.id = lta.log_tag
                left join users u on u.id = lta.annotator
                where lta.prompt_id = %s
                group by t.id, t.name
                order by min(lta.added)
            ''', [annotator_id, prompt_id])

            tags = [dict(i) for i in db]

            db.execute('''
                select lc.id::text comment_id, lc.comment, lc.added,
                    coalesce(u.data ->> 'name', u.data ->> 'email') author,
                    lc.annotator = %s mine
                from log_comments lc
                left join users u on u.id = lc.annotator
                where lc.prompt_id = %s
                order by lc.added
            ''', [annotator_id, prompt_id])

            comments = [{**i, 'added': cls._fmt_ts(i['added'])} for i in db]

        return {'tags': tags, 'comments': comments}

    @classmethod
    def _log_exists(cls, prompt_id:str) -> bool:
        if not cls._valid_uuid(prompt_id):
            return False

        with mdb.DB(as_dict=True) as db:
            db.execute(f'select exists (select 1 from prompts p where p.id = %s and {cls.HAS_LOG}) e', [prompt_id])
            return db.fetchone()['e']

    @classmethod
    def get_log(cls, annotator_id:str, prompt_id:str) -> dict:
        if not cls._valid_uuid(prompt_id):
            return {'success': False, 'error': 'Log not found.'}

        with mdb.DB(as_dict=True) as db:
            db.execute(f'''
                select p.data ->> 'ai_log' ai_log, p.added,
                    p.data ->> 'ai_log_original' ai_log_original,
                    jsonb_array_length(coalesce(p.data -> 'ai_log_edits', '[]'::jsonb)) version,
                    (p.data -> 'ai_log_edits' -> -1 ->> 'added')::timestamptz last_edit_added,
                    coalesce(u.data ->> 'name', u.data ->> 'email') last_edit_by
                from prompts p
                left join users u on u.id::text = p.data -> 'ai_log_edits' -> -1 ->> 'annotator'
                where p.id = %s and {cls.HAS_LOG}
            ''', [prompt_id])

            result = db.fetchone()

        if result is None:
            return {'success': False, 'error': 'Log not found.'}

        return {
            'success': True,
            'log_id': prompt_id,
            'ai_log': result['ai_log'],
            'added': cls._fmt_ts(result['added']),
            'version': result['version'],
            'last_edit': {
                'by': result['last_edit_by'],
                'added': cls._fmt_ts(result['last_edit_added']),
            } if result['last_edit_added'] else None,
            # The student's submission as it was before any annotator edits;
            # None when the log has never been edited.
            'ai_log_original': result['ai_log_original'] if result['last_edit_added'] else None,
            **cls._annotations(prompt_id, annotator_id),
            'spans': cls._spans(prompt_id, annotator_id),
        }

    @classmethod
    def update_log(cls, annotator_id:str, prompt_id:str, ai_log:str, version:int) -> dict:
        '''
        Replace a log's text with an annotator's edit. The student's original
        submission is kept in data.ai_log_original (set on the first edit only),
        and every edit is recorded in data.ai_log_edits as {annotator, added}.

        `version` is the number of edits the annotator's copy was based on; if
        someone else has saved an edit since, nothing is written and the
        response is marked as a conflict.
        '''
        if not isinstance(ai_log, str) or not ai_log.strip():
            return {'success': False, 'error': 'The log cannot be empty.'}

        if not isinstance(version, int):
            return {'success': False, 'error': 'Missing log version.'}

        current = cls.get_log(annotator_id, prompt_id)
        if not current['success']:
            return current

        if current['version'] != version:
            return {
                'success': False,
                'conflict': True,
                'error': 'Another annotator edited this log while you were working. Reload it to see their changes.',
            }

        if current['ai_log'] == ai_log:
            return current

        with mdb.DB(as_dict=True) as db:
            db.execute(f'''
                update prompts p
                set data = p.data
                    || jsonb_build_object('ai_log', %s::text)
                    || case when p.data ? 'ai_log_original' then '{{}}'::jsonb
                            else jsonb_build_object('ai_log_original', p.data -> 'ai_log') end
                    || jsonb_build_object(
                        'ai_log_edits',
                        coalesce(p.data -> 'ai_log_edits', '[]'::jsonb) || jsonb_build_array(
                            jsonb_build_object('annotator', %s::text, 'added', now())
                        )
                    )
                where p.id = %s and {cls.HAS_LOG}
                    and jsonb_array_length(coalesce(p.data -> 'ai_log_edits', '[]'::jsonb)) = %s
                returning p.id
            ''', [ai_log, annotator_id, prompt_id, version])

            updated = db.fetchone()
            if updated is not None:
                cls._relocate_spans(db, prompt_id, current['ai_log'], ai_log)

            db.commit()

        if updated is None:
            return {
                'success': False,
                'conflict': True,
                'error': 'Another annotator edited this log while you were working. Reload it to see their changes.',
            }

        return cls.get_log(annotator_id, prompt_id)

    @classmethod
    def create_tag(cls, annotator_id:str, name:str) -> dict:
        '''
        Tags are shared across all annotators. Names are unique ignoring
        case, so creating an existing name returns the existing tag.
        '''
        name = ' '.join((name or '').split())
        if not name:
            return {'success': False, 'error': 'Tag name is required.'}

        if len(name) > cls.MAX_TAG_LENGTH:
            return {'success': False, 'error': f'Tag names must be {cls.MAX_TAG_LENGTH} characters or fewer.'}

        with mdb.DB(as_dict=True) as db:
            db.execute('select t.id::text tag_id, t.name from log_tags t where lower(t.name) = lower(%s)', [name])
            existing = db.fetchone()
            if existing:
                return {'success': True, 'tag': dict(existing), 'created': False}

            db.execute('''
                insert into log_tags (annotator, name) values (%s, %s)
                returning id::text tag_id, name
            ''', [annotator_id, name])

            tag = dict(db.fetchone())
            db.commit()

        return {'success': True, 'tag': tag, 'created': True}

    @classmethod
    def add_tag(cls, annotator_id:str, prompt_id:str, tag_id:str) -> dict:
        if not cls._log_exists(prompt_id):
            return {'success': False, 'error': 'Log not found.'}

        if not cls._valid_uuid(tag_id):
            return {'success': False, 'error': 'Tag not found.'}

        with mdb.DB(as_dict=True) as db:
            db.execute('select exists (select 1 from log_tags t where t.id = %s) e', [tag_id])
            if not db.fetchone()['e']:
                return {'success': False, 'error': 'Tag not found.'}

            # One application of a given tag per annotator per log.
            db.execute('''
                insert into log_tag_annotations (log_tag, prompt_id, annotator)
                select %s, %s, %s
                where not exists (
                    select 1 from log_tag_annotations lta
                    where lta.log_tag = %s and lta.prompt_id = %s and lta.annotator = %s
                )
            ''', [tag_id, prompt_id, annotator_id, tag_id, prompt_id, annotator_id])

            db.commit()

        return {'success': True, **cls._annotations(prompt_id, annotator_id)}

    @classmethod
    def remove_tag(cls, annotator_id:str, prompt_id:str, tag_id:str) -> dict:
        '''
        An annotator can only remove their own application of a tag.
        '''
        if not (cls._valid_uuid(prompt_id) and cls._valid_uuid(tag_id)):
            return {'success': False, 'error': 'Tag not found.'}

        with mdb.DB(as_dict=True) as db:
            db.execute('''
                delete from log_tag_annotations lta
                where lta.log_tag = %s and lta.prompt_id = %s and lta.annotator = %s
            ''', [tag_id, prompt_id, annotator_id])

            db.commit()

        return {'success': True, **cls._annotations(prompt_id, annotator_id)}

    @classmethod
    def delete_tag(cls, tag_id:str) -> dict:
        '''
        Delete a tag outright: its row in log_tags and every application of
        it, by any annotator, on whole logs and on spans. Spans left with no
        tags or comments are deleted too. Runs in one transaction.
        '''
        if not cls._valid_uuid(tag_id):
            return {'success': False, 'error': 'Tag not found.'}

        with mdb.DB(as_dict=True) as db:
            db.execute('delete from log_tag_annotations lta where lta.log_tag = %s', [tag_id])
            log_tags_removed = db.cur.rowcount

            db.execute('''
                delete from log_span_tag_annotations st
                where st.log_tag = %s
                returning st.log_span::text span_id
            ''', [tag_id])
            span_tags_removed = db.cur.rowcount
            span_ids = {i['span_id'] for i in db.fetchall()}

            for span_id in span_ids:
                cls._delete_span_if_empty(db, span_id)

            db.execute('delete from log_tags t where t.id = %s', [tag_id])
            if not db.cur.rowcount:
                # Closing without commit discards the deletes above.
                return {'success': False, 'error': 'Tag not found.'}

            db.commit()

        return {
            'success': True,
            'tag_id': tag_id,
            'log_tags_removed': log_tags_removed,
            'span_tags_removed': span_tags_removed,
        }

    @classmethod
    def add_comment(cls, annotator_id:str, prompt_id:str, comment:str) -> dict:
        comment = (comment or '').strip()
        if not comment:
            return {'success': False, 'error': 'Comment cannot be empty.'}

        if len(comment) > cls.MAX_COMMENT_LENGTH:
            return {'success': False, 'error': f'Comments must be {cls.MAX_COMMENT_LENGTH} characters or fewer.'}

        if not cls._log_exists(prompt_id):
            return {'success': False, 'error': 'Log not found.'}

        with mdb.DB(as_dict=True) as db:
            db.execute('''
                insert into log_comments (prompt_id, annotator, comment) values (%s, %s, %s)
            ''', [prompt_id, annotator_id, comment])

            db.commit()

        return {'success': True, **cls._annotations(prompt_id, annotator_id)}

    @classmethod
    def get_comments(cls, annotator_id:str, prompt_id:str) -> dict:
        if not cls._log_exists(prompt_id):
            return {'success': False, 'error': 'Log not found.'}

        return {'success': True, 'comments': cls._annotations(prompt_id, annotator_id)['comments']}

    # ------------------------------------------------------------------
    # Token-level annotations: tags and comments on a selected range of a
    # log's text (a "span"). A span row is created the first time anyone
    # tags or comments on a range, and removed once it has neither.
    # ------------------------------------------------------------------
    CONFLICT_ERROR = 'Another annotator edited this log while you were working. Reload it to see their changes.'

    @classmethod
    def _spans(cls, prompt_id:str, annotator_id:str) -> list:
        '''
        Every span on a log, in text order, each with its tags (grouped like
        log-level tags) and comments (oldest first).
        '''
        with mdb.DB(as_dict=True) as db:
            db.execute('''
                select s.id::text span_id, s.start_offset, s.end_offset, s.text,
                    coalesce((s.data ->> 'detached')::boolean, false) detached
                from log_spans s
                where s.prompt_id = %s
                order by s.start_offset, s.end_offset, s.added
            ''', [prompt_id])

            spans = [{**i, 'tags': [], 'comments': []} for i in db]
            if not spans:
                return []

            by_id = {s['span_id']: s for s in spans}

            db.execute('''
                select st.log_span::text span_id, t.id::text tag_id, t.name,
                    jsonb_agg(
                        jsonb_build_object(
                            'annotator_id', st.annotator,
                            'name', coalesce(u.data ->> 'name', u.data ->> 'email')
                        ) order by st.added
                    ) applied_by,
                    bool_or(st.annotator = %s) mine
                from log_span_tag_annotations st
                join log_spans s on s.id = st.log_span
                join log_tags t on t.id = st.log_tag
                left join users u on u.id = st.annotator
                where s.prompt_id = %s
                group by st.log_span, t.id, t.name
                order by min(st.added)
            ''', [annotator_id, prompt_id])

            for i in db:
                by_id[i.pop('span_id')]['tags'].append(dict(i))

            db.execute('''
                select sc.log_span::text span_id, sc.id::text comment_id, sc.comment, sc.added,
                    coalesce(u.data ->> 'name', u.data ->> 'email') author,
                    sc.annotator = %s mine
                from log_span_comments sc
                join log_spans s on s.id = sc.log_span
                left join users u on u.id = sc.annotator
                where s.prompt_id = %s
                order by sc.added
            ''', [annotator_id, prompt_id])

            for i in db:
                i = dict(i)
                by_id[i.pop('span_id')]['comments'].append({**i, 'added': cls._fmt_ts(i['added'])})

        return [s for s in spans if s['tags'] or s['comments']]

    @staticmethod
    def _relocate(old:str, new:str, start:int, end:int, text:str, detached:bool) -> tuple | None:
        '''
        Where the span [start, end) of `old` (whose text is `text`) is in
        `new`, or None if it can't be found. Spans entirely before or after
        the edited region keep their text and just shift; spans touching it
        (or already detached) are matched by their text, choosing the
        occurrence closest to where they were.
        '''
        if not detached:
            prefix = 0
            limit = min(len(old), len(new))
            while prefix < limit and old[prefix] == new[prefix]:
                prefix += 1

            suffix = 0
            while suffix < limit - prefix and old[-1 - suffix] == new[-1 - suffix]:
                suffix += 1

            if end <= prefix:
                return start, end

            if start >= len(old) - suffix:
                delta = len(new) - len(old)
                return start + delta, end + delta

        best, i = None, new.find(text)
        while i != -1:
            if best is None or abs(i - start) < abs(best - start):
                best = i
            i = new.find(text, i + 1)

        return None if best is None else (best, best + len(text))

    @classmethod
    def _relocate_spans(cls, db:mdb.DB, prompt_id:str, old:str, new:str) -> None:
        '''Called (inside update_log's transaction) after a log's text changes.'''
        db.execute('''
            select s.id, s.start_offset, s.end_offset, s.text,
                coalesce((s.data ->> 'detached')::boolean, false) detached
            from log_spans s where s.prompt_id = %s
        ''', [prompt_id])

        for s in [dict(i) for i in db]:
            moved = cls._relocate(old, new, s['start_offset'], s['end_offset'], s['text'], s['detached'])
            if moved is None:
                db.execute('''
                    update log_spans set data = data || jsonb_build_object('detached', true) where id = %s
                ''', [s['id']])
            else:
                db.execute('''
                    update log_spans
                    set start_offset = %s, end_offset = %s, data = data - 'detached'
                    where id = %s
                ''', [*moved, s['id']])

    @staticmethod
    def _is_offset(value) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and value >= 0

    @classmethod
    def _span_target(cls, annotator_id:str, prompt_id:str, span_id:str, start:int, end:int, version:int) -> dict:
        '''
        The span to annotate: `span_id` if it still exists on this log,
        otherwise the span over [start, end) of the log text the annotator is
        looking at (`version` = its number of edits), created if need be.
        '''
        if not cls._valid_uuid(prompt_id):
            return {'success': False, 'error': 'Log not found.'}

        with mdb.DB(as_dict=True) as db:
            if span_id and cls._valid_uuid(span_id):
                db.execute('''
                    select s.id::text span_id from log_spans s
                    where s.id = %s and s.prompt_id = %s and not coalesce((s.data ->> 'detached')::boolean, false)
                ''', [span_id, prompt_id])

                row = db.fetchone()
                if row:
                    return {'success': True, 'span_id': row['span_id']}

            if not (cls._is_offset(start) and cls._is_offset(end) and isinstance(version, int)):
                return {'success': False, 'error': 'Select some text in the log first.'}

            db.execute(f'''
                select p.data ->> 'ai_log' ai_log,
                    jsonb_array_length(coalesce(p.data -> 'ai_log_edits', '[]'::jsonb)) version
                from prompts p where p.id = %s and {cls.HAS_LOG}
            ''', [prompt_id])

            log = db.fetchone()
            if log is None:
                return {'success': False, 'error': 'Log not found.'}

            if log['version'] != version:
                return {'success': False, 'conflict': True, 'error': cls.CONFLICT_ERROR}

            text = log['ai_log'][start:end]
            if not (start < end <= len(log['ai_log'])) or not text.strip():
                return {'success': False, 'error': 'Select some text in the log first.'}

            db.execute('''
                select s.id::text span_id from log_spans s
                where s.prompt_id = %s and s.start_offset = %s and s.end_offset = %s
                    and not coalesce((s.data ->> 'detached')::boolean, false)
                order by s.added limit 1
            ''', [prompt_id, start, end])

            row = db.fetchone()
            if row:
                return {'success': True, 'span_id': row['span_id']}

            db.execute('''
                insert into log_spans (prompt_id, annotator, start_offset, end_offset, text)
                values (%s, %s, %s, %s, %s)
                returning id::text span_id
            ''', [prompt_id, annotator_id, start, end, text])

            row = db.fetchone()
            db.commit()

        return {'success': True, 'span_id': row['span_id']}

    @classmethod
    def _delete_span_if_empty(cls, db:mdb.DB, span_id:str) -> None:
        db.execute('''
            delete from log_spans s
            where s.id = %s
                and not exists (select 1 from log_span_tag_annotations st where st.log_span = s.id)
                and not exists (select 1 from log_span_comments sc where sc.log_span = s.id)
        ''', [span_id])

    @classmethod
    def add_span_tag(cls, annotator_id:str, prompt_id:str, tag_id:str,
            span_id:str = None, start:int = None, end:int = None, version:int = None) -> dict:
        if not cls._valid_uuid(tag_id):
            return {'success': False, 'error': 'Tag not found.'}

        with mdb.DB(as_dict=True) as db:
            db.execute('select exists (select 1 from log_tags t where t.id = %s) e', [tag_id])
            if not db.fetchone()['e']:
                return {'success': False, 'error': 'Tag not found.'}

        target = cls._span_target(annotator_id, prompt_id, span_id, start, end, version)
        if not target['success']:
            return target

        with mdb.DB(as_dict=True) as db:
            # One application of a given tag per annotator per span.
            db.execute('''
                insert into log_span_tag_annotations (log_span, log_tag, annotator)
                select %s, %s, %s
                where not exists (
                    select 1 from log_span_tag_annotations st
                    where st.log_span = %s and st.log_tag = %s and st.annotator = %s
                )
            ''', [target['span_id'], tag_id, annotator_id, target['span_id'], tag_id, annotator_id])

            db.commit()

        return {'success': True, 'span_id': target['span_id'], 'spans': cls._spans(prompt_id, annotator_id)}

    @classmethod
    def remove_span_tag(cls, annotator_id:str, prompt_id:str, span_id:str, tag_id:str) -> dict:
        '''
        An annotator can only remove their own application of a tag. A span
        left with no tags or comments is deleted.
        '''
        if not (cls._valid_uuid(prompt_id) and cls._valid_uuid(span_id) and cls._valid_uuid(tag_id)):
            return {'success': False, 'error': 'Tag not found.'}

        with mdb.DB(as_dict=True) as db:
            db.execute('''
                delete from log_span_tag_annotations st
                using log_spans s
                where s.id = st.log_span and s.prompt_id = %s
                    and st.log_span = %s and st.log_tag = %s and st.annotator = %s
            ''', [prompt_id, span_id, tag_id, annotator_id])

            cls._delete_span_if_empty(db, span_id)
            db.commit()

        return {'success': True, 'span_id': span_id, 'spans': cls._spans(prompt_id, annotator_id)}

    @classmethod
    def add_span_comment(cls, annotator_id:str, prompt_id:str, comment:str,
            span_id:str = None, start:int = None, end:int = None, version:int = None) -> dict:
        comment = (comment or '').strip() if isinstance(comment, str) else ''
        if not comment:
            return {'success': False, 'error': 'Comment cannot be empty.'}

        if len(comment) > cls.MAX_COMMENT_LENGTH:
            return {'success': False, 'error': f'Comments must be {cls.MAX_COMMENT_LENGTH} characters or fewer.'}

        target = cls._span_target(annotator_id, prompt_id, span_id, start, end, version)
        if not target['success']:
            return target

        with mdb.DB(as_dict=True) as db:
            db.execute('''
                insert into log_span_comments (log_span, annotator, comment) values (%s, %s, %s)
            ''', [target['span_id'], annotator_id, comment])

            db.commit()

        return {'success': True, 'span_id': target['span_id'], 'spans': cls._spans(prompt_id, annotator_id)}

    # ------------------------------------------------------------------
    # Tasks: overview of annotation progress, the table of annotated logs,
    # and "start annotating" (the first log nobody has touched yet).
    # ------------------------------------------------------------------
    TASKS_PAGE_SIZE = 25
    TAG_COLOR_COUNT = 8  # keep in sync with TAG_COLOR_COUNT in annotate.js

    # Every annotation action on a log, as (prompt_id, annotator, added):
    # tags applied and comments (on the whole log or a span of it), and
    # edits to the log text. A log with no rows
    # here has not been annotated in any way.
    ACTIVITY = '''
        select lta.prompt_id, lta.annotator::text annotator, lta.added from log_tag_annotations lta
        union all
        select lc.prompt_id, lc.annotator::text, lc.added from log_comments lc
        union all
        select s.prompt_id, st.annotator::text, st.added
        from log_span_tag_annotations st join log_spans s on s.id = st.log_span
        union all
        select s.prompt_id, sc.annotator::text, sc.added
        from log_span_comments sc join log_spans s on s.id = sc.log_span
        union all
        select ep.id, e ->> 'annotator', (e ->> 'added')::timestamptz
        from prompts ep, jsonb_array_elements(coalesce(ep.data -> 'ai_log_edits', '[]'::jsonb)) e
    '''

    # Whether log {log} has tag {tag}, on the whole log or on a span of it.
    TAGGED_WITH = '''
        exists (select 1 from log_tag_annotations x where x.prompt_id = {log} and x.log_tag = {tag})
        or exists (
            select 1 from log_span_tag_annotations xs join log_spans s on s.id = xs.log_span
            where s.prompt_id = {log} and xs.log_tag = {tag}
        )
    '''

    # Logs numbered within their assignment in the same order the annotation
    # view walks them (added, id), so log_index matches /annotate?log=N.
    LOGS = f'''
        select p.id, p.assignment, p.added,
            row_number() over (partition by p.assignment order by p.added, p.id) log_index
        from prompts p where {HAS_LOG}
    '''

    @classmethod
    def tag_color(cls, tag_id:str) -> str:
        '''Same hash as tagColorClass() in annotate.js.'''
        h = 0
        for ch in tag_id:
            h = (h * 31 + ord(ch)) & 0xFFFFFFFF

        return f'tag-color-{h % cls.TAG_COLOR_COUNT}'

    @classmethod
    def _task_filters(cls, course_id:str = None, assignment_id:str = None, tag_id:str = None) -> tuple:
        '''
        SQL "and ..." clauses (over aliases l, a, c) plus their values.
        Ids that aren't valid uuids are ignored rather than erroring.
        '''
        clauses, vals = [], []
        if course_id and cls._valid_uuid(course_id):
            clauses.append('c.id = %s')
            vals.append(course_id)

        if assignment_id and cls._valid_uuid(assignment_id):
            clauses.append('a.id = %s')
            vals.append(assignment_id)

        if tag_id and cls._valid_uuid(tag_id):
            clauses.append(f'({cls.TAGGED_WITH.format(log="l.id", tag="%s")})')
            vals.extend([tag_id, tag_id])

        return ''.join(f' and {c}' for c in clauses), vals

    @staticmethod
    def _page_links(page:int, pages:int) -> list:
        '''Page numbers to show, with None where a gap (…) goes.'''
        shown = sorted({1, pages, *range(max(1, page - 1), min(pages, page + 1) + 1)})
        links = []
        for n in shown:
            if links and n - links[-1] > 1:
                links.append(None)
            links.append(n)

        return links

    @classmethod
    def task_overview(cls) -> dict:
        '''
        Every course with its assignments, each with its number of logs and
        how many of those have not been annotated yet, plus overall totals.
        '''
        with mdb.DB(as_dict=True) as db:
            db.execute(f'''
                select c.id::text course_id, c.data ->> 'code' course_code, c.data ->> 'name' course_name,
                    a.id::text assignment_id, a.data ->> 'name' assignment_name,
                    count(l.id) log_count,
                    count(l.id) filter (where ann.prompt_id is null) remaining
                from courses c
                left join assignments a on a.course = c.id
                left join ({cls.LOGS}) l on l.assignment = a.id
                left join (select distinct act.prompt_id from ({cls.ACTIVITY}) act) ann on ann.prompt_id = l.id
                group by c.id, a.id
                order by c.data ->> 'code', c.added, a.added nulls first
            ''')

            rows = [dict(i) for i in db]

        courses = {}
        for r in rows:
            course = courses.setdefault(r['course_id'], {
                'course_id': r['course_id'],
                'course_code': r['course_code'],
                'course_name': r['course_name'],
                'log_count': 0,
                'remaining': 0,
                'assignments': [],
            })
            if r['assignment_id'] is None:
                continue  # a course with no assignments yet

            course['log_count'] += r['log_count']
            course['remaining'] += r['remaining']
            course['assignments'].append({
                'assignment_id': r['assignment_id'],
                'name': r['assignment_name'],
                'log_count': r['log_count'],
                'remaining': r['remaining'],
                'remaining_text': f'''{r['remaining']} log{'s' if r['remaining'] != 1 else ''}'''
            })

        courses = list(courses.values())
        for c in courses:
            c['remaining_text'] = f'''{c['remaining']} log{'s' if c['remaining'] != 1 else ''}'''

        total = sum(c['log_count'] for c in courses)
        remaining = sum(c['remaining'] for c in courses)

        return {
            'courses': courses,
            'total': total,
            'remaining': remaining,
            'remaining_text': f'''{remaining} log{'s' if remaining != 1 else ''}''',
            'annotated': total - remaining,
            'percentage': round((total - remaining) / (total or 1) * 100),
        }

    @classmethod
    def list_tasks(cls, course_id:str = None, assignment_id:str = None, tag_id:str = None, page:int = 1) -> dict:
        '''
        One page of the logs that have been annotated in any way (tagged,
        commented on or edited), most recently active first, optionally
        filtered by course, assignment and tag.
        '''
        where, vals = cls._task_filters(course_id, assignment_id, tag_id)
        base = f'''
            from ({cls.LOGS}) l
            join assignments a on a.id = l.assignment
            join courses c on c.id = a.course
            join (
                select act.prompt_id, max(act.added) last_activity
                from ({cls.ACTIVITY}) act group by act.prompt_id
            ) la on la.prompt_id = l.id
            where true {where}
        '''

        with mdb.DB(as_dict=True) as db:
            db.execute(f'select count(*) n {base}', vals)
            total = db.fetchone()['n']

            pages = max(1, math.ceil(total / cls.TASKS_PAGE_SIZE))
            page = min(max(1, page), pages)
            offset = (page - 1) * cls.TASKS_PAGE_SIZE

            db.execute(f'''
                select l.id::text log_id, l.log_index, la.last_activity,
                    c.id::text course_id, c.data ->> 'code' course_code, c.data ->> 'name' course_name,
                    a.id::text assignment_id, a.data ->> 'name' assignment_name,
                    coalesce((
                        select jsonb_agg(jsonb_build_object('tag_id', t.id::text, 'name', t.name) order by lower(t.name))
                        from log_tags t
                        where {cls.TAGGED_WITH.format(log='l.id', tag='t.id')}
                    ), '[]'::jsonb) tags,
                    (select count(*) from log_comments lc where lc.prompt_id = l.id) comment_count,
                    coalesce((
                        select jsonb_agg(distinct coalesce(u.data ->> 'name', u.data ->> 'email'))
                        from ({cls.ACTIVITY}) act
                        join users u on u.id::text = act.annotator
                        where act.prompt_id = l.id
                    ), '[]'::jsonb) annotators
                {base}
                order by la.last_activity desc, l.id
                limit %s offset %s
            ''', [*vals, cls.TASKS_PAGE_SIZE, offset])

            rows = [dict(i) for i in db]

        for r in rows:
            r['last_activity'] = cls._fmt_ts(r['last_activity'])
            r['annotators'] = sorted(r['annotators'], key=str.lower)
            for t in r['tags']:
                t['color'] = cls.tag_color(t['tag_id'])

        return {
            'rows': rows,
            'total': total,
            'page': page,
            'pages': pages,
            'page_links': cls._page_links(page, pages),
            'first': offset + 1 if total else 0,
            'last': offset + len(rows),
        }

    @classmethod
    def first_unannotated(cls, course_id:str = None, assignment_id:str = None, include_annotated:bool = False) -> dict | None:
        '''
        Where to start annotating: the first log (in course, assignment, log
        order) with no tags, comments or edits, within the given course /
        assignment if any. None when every such log has been annotated.
        With include_annotated, the first log in the selection whether or not
        it has been annotated (None only when the selection has no logs).
        '''
        where, vals = cls._task_filters(course_id, assignment_id)
        unannotated = '' if include_annotated else \
            f'and not exists (select 1 from ({cls.ACTIVITY}) act where act.prompt_id = l.id)'

        with mdb.DB(as_dict=True) as db:
            db.execute(f'''
                select c.id::text course_id, a.id::text assignment_id, l.log_index
                from ({cls.LOGS}) l
                join assignments a on a.id = l.assignment
                join courses c on c.id = a.course
                where true {unannotated} {where}
                order by c.data ->> 'code', c.added, a.added, l.log_index
                limit 1
            ''', vals)

            row = db.fetchone()

        return dict(row) if row else None

if __name__ == '__main__':
    '''
    Users.add_user(
        'James Petullo', 
        'jamespetullo@brandeis.edu', 
        'Gobronxbombers2'
    )
    '''
    #print(Courses.get_courses('fb22220c-bb47-4fa6-bbbb-1f64b962208a'))
    #Annotators.add_annotator('jamespetullo@brandeis.edu')
    #Courses.delete_course('394be580-f317-49f9-975d-46f12d5adb43', '5634035e-7617-404c-b260-3809dd9eb32e')
    #Courses.delete_course('394be580-f317-49f9-975d-46f12d5adb43', '49ecd5b4-ee98-4059-8453-95cdeb687449')
    Annotation.delete_tag('7fd3da55-a015-4cb2-a00b-1d64188434e6')
    Annotation.delete_tag('62c99c30-d899-4bda-8beb-1c7298149f6d')
    Annotation.delete_tag('f8fc1ab9-c195-4c98-abbd-41f21ff00518')
